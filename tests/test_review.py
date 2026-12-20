from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import unittest

from review import kcdata_source as source
from review import kcwiki_source as wiki
from review.kcwiki_corrections import RemodelFacts, correct_ships, correct_series, correct_materials
from review.kcwiki_merge import Document, merge
from review.kcwiki_report import export
from review.abyss_data_parser import merge_incrementally as enemy_ships
from review.abyss_equip_parser import merge_incrementally as enemy_items


class MergeTests(unittest.TestCase):
    def test_numeric_pair_same_and_disjoint_edits(self):
        def row(lo, hi, name):
            return {'527': {'数据': {'对潜': [lo, hi]}, '中文名': name}}

        actual, delta = merge('舰娘数据', row(0, 40, '甲'), row(1, 40, '乙'), row(0, 45, '乙'))
        self.assertEqual(actual, row(1, 45, '乙'))
        self.assertCountEqual([e.action for e in delta], ['双方一致', '线上保留', '采用'])

    def test_invalid_combination_reverts_to_live(self):
        base = {'a': {'数据': {'对潜': [2, 50]}}}
        local = {'a': {'数据': {'对潜': [49, 50]}}}
        live = {'a': {'数据': {'对潜': [2, 48]}}}
        result, edits = merge('舰娘数据', base, local, live)
        self.assertEqual(result, live)
        self.assertIn('冲突', [e.action for e in edits])

    def test_conflict_does_not_overwrite_or_discard_unrelated_field(self):
        base = {'x': {'备注': '甲', '速力': 1}}
        local = {'x': {'备注': '乙', '速力': 2}}
        live = {'x': {'备注': '丙', '速力': 1}}
        keep = deepcopy([base, local, live])
        result, changes = merge('舰娘数据', base, local, live)
        self.assertEqual(result, {'x': {'备注': '丙', '速力': 2}})
        self.assertCountEqual([e.action for e in changes], ['采用', '冲突'])
        self.assertEqual([base, local, live], keep)

    def test_live_deletion_cannot_be_resurrected(self):
        a, b = {'k': {'text': 'T'}}, {'k': {'text': 'T2'}}
        for old, updated, live, choice in (
            (a, b, {}, '冲突'),
            (a, a, {}, '线上保留'),
            ({}, a, b, '冲突'),
            (a, {}, a, '冲突'),
            ({}, b, b, '双方一致'),
        ):
            result, changes = merge('舰娘数据', old, updated, live)
            self.assertEqual(result, live)
            self.assertEqual(changes[0].action, choice)

    def test_identity_change_and_locked_rows(self):
        a = {'a': {'ID': 3, '稀有': 1}, 'b': {'ID': 5, '稀有': 1}}
        b = {'a': {'ID': 3, '稀有': 2}, 'b': {'ID': 5, '稀有': 2}}
        c = {'a': {'ID': 4, '稀有': 1}, 'b': {'ID': 5, '稀有': 1}}
        rows, edits = merge('舰娘数据', a, b, c, locked={'b'})
        self.assertEqual(rows, c)
        self.assertEqual([e.action for e in edits].count('冲突'), 2)

    def test_companion_lists_move_together(self):
        a = {'k': {'补强增设': {'通用': ['甲'], '通用类型': [1]}}}
        b = {'k': {'补强增设': {'通用': ['乙'], '通用类型': [2]}}}
        c = {'k': {'补强增设': {'通用': ['丙'], '通用类型': [1]}}}
        result, delta = merge('舰娘装备格数据', a, b, c)
        self.assertEqual(result, c)
        self.assertEqual([e.action for e in delta], ['冲突', '冲突'])

    def test_reversible_ordered_list_is_not_positional(self):
        a = {'a': {'编号': ['甲', '乙'], '符号': ['→', 'end']}}
        b = {'a': {'编号': ['甲', '乙', '丙'], '符号': ['→', '→', 'end']}}
        c = {'a': {'编号': ['甲', '丁'], '符号': ['→', 'end']}}
        result, delta = merge('舰娘系列数据', a, b, c)
        self.assertEqual(result, c)
        self.assertEqual([e.action for e in delta], ['冲突', '冲突'])

    def test_comments_and_unrelated_runtime_lua_survive(self):
        t = (
            'local d = {}\r\nd.shipDataTb = { ["x"]={ID=2, ["数据"]={["回避"]={1, -- 手注\r\n'
            ' 9}}, ["中文名"]="甲"} }\r\nd.other = extension(42)\r\nreturn d\r\n'
        ).encode()
        doc = Document('舰娘数据', t)
        b = deepcopy(doc.rows)
        b['x']['数据']['回避'][1] = 11
        self.assertEqual(doc.render(b), t.replace(b' 9}', b' 11}'))
        self.assertEqual(doc.render(doc.rows), t)

    def test_duplicate_row_and_duplicate_key_are_locked(self):
        for row in ('["a"]={ID=1},["a"]={ID=1}', '["a"]={ID=1,k=2,k=3}'):
            body = ('d.shipDataTb = {' + row + '}').encode()
            doc = Document('舰娘数据', body)
            self.assertIn('a', doc.locked)
            self.assertEqual(doc.render(doc.rows), body)
            with self.assertRaises(ValueError):
                doc.render({'a': {'ID': 2}})

    def test_opaque_editorial_key_blocks_overwriting(self):
        doc = Document('舰娘装备数据改', b'd.equipDataTb = { ["001"]={ID=1, bonus=calc(2)} }')
        self.assertIn('001', doc.locked)

    def test_replay_preserves_valiant_online_fix(self):
        a = {'527': {'改造': {'改造前': '527a', '改造后': '527a'}, '数据': {'对潜': [2, 50]}}}
        b, c = deepcopy(a), deepcopy(a)
        b['527']['数据']['对潜'][0] = 3
        c['527']['改造']['改造前'] = -1
        merged, actions = merge('舰娘数据', a, b, c)
        self.assertEqual(merged['527']['改造']['改造前'], -1)
        self.assertEqual(merged['527']['数据']['对潜'][0], 3)
        self.assertEqual(merge('舰娘数据', a, b, merged)[0], merged)


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        edges = {927: 733, 733: 0, 10: 11, 11: 12, 12: 11, 20: 21, 21: 20}
        self.raw = {
            i: {'api_id': i, 'api_sortno': i, 'api_stype': 2, 'api_aftershipid': str(j)}
            for i, j in edges.items()
        }
        self.api = {'api_mst_ship': list(self.raw.values()), 'api_mst_slotitem': []}
        ships = {
            i: {'remodel': {'next': j}, 'base_lvl': 1 if i in (927, 10, 20) else 50} for i, j in edges.items()
        }
        for i, j in ((733, 927), (12, 11), (21, 20)):
            ships[i]['remodel']['prev'] = j
        self.snap = source.Snapshot(
            'x',
            {'start2_data_sha256': source.master_hash(self.api)},
            ships,
            {},
            {i: {k: {} for k in ('asw', 'los', 'evasion')} for i in ships},
            {i: {'to': j} for i, j in edges.items() if j},
            {},
            {},
            {927: 927, 733: 927, 10: 10, 11: 10, 12: 10, 20: 20, 21: 20},
        )
        self.facts = RemodelFacts.from_master(self.api, self.snap)
        self.names = {i: ('527' if i == 927 else '527a' if i == 733 else str(i)) for i in self.raw}
        self.old = {
            self.names[i]: {
                'ID': i,
                '图鉴号': i,
                '舰种': 2,
                '改造': {
                    '改造前': '527a',
                    '改造后': self.names.get(j, -1),
                    '系列': self.names[self.snap.families[i]],
                },
                '获得': {'改造': 0},
            }
            for i, j in edges.items()
        }

    def test_nonreversible_and_reversible(self):
        self.assertEqual(self.facts.previous, {927: -1, 733: 927, 10: -1, 12: 11, 21: 20})
        out = deepcopy(self.old)
        correct_ships(self.old, out, self.raw, self.facts)
        self.assertEqual(out['527']['改造']['改造前'], -1)
        self.assertEqual(out['527a']['改造']['改造前'], '527')
        self.assertEqual(out['527a']['获得']['改造'], 1)
        for key in ('11', '20'):
            self.assertEqual(out[key], self.old[key])
        again = deepcopy(out)
        correct_ships(out, again, self.raw, self.facts)
        self.assertEqual(again, out)

    def test_unknown_reference_and_partial_identity(self):
        self.old['527']['改造']['改造前'] = '新形态'
        self.old['527a']['图鉴号'] = 123
        self.old['527a']['日文名'] = '另一艘'
        out = deepcopy(self.old)
        correct_ships(self.old, out, self.raw, self.facts)
        self.assertEqual(out['527']['改造']['改造前'], '新形态')
        self.assertEqual(out['527a'], self.old['527a'])

    def test_series_preserves_marks_and_handles_cycles(self):
        origin = {
            '10': {'编号': ['10', '11', '12'], '符号': ['→', '→', 'end'], '手注': 1},
            '20': {'编号': ['20', '21'], '符号': ['特殊', 'end']},
        }
        result = deepcopy(origin)
        correct_series(origin, result, self.old, self.facts)
        self.assertEqual(
            result['10'], {'编号': ['10', '11', '12', '11'], '符号': ['→', '⇒', '⇒', 'end'], '手注': 1}
        )
        self.assertEqual(result['20'], origin['20'])

    def test_incomplete_or_contradictory_evidence(self):
        self.snap.ships[733]['remodel'].pop('prev')
        facts = RemodelFacts.from_master(self.api, self.snap)
        self.assertNotIn(733, facts.previous)
        self.snap.ships[927]['remodel']['next'] = 20
        with self.assertRaises(ValueError):
            RemodelFacts.from_master(self.api, self.snap)

    def test_numeric_material_can_decrease_but_unknown_text_survives(self):
        self.assertEqual(
            correct_materials('高速建造资材x40 特殊要求x1 保留', '高速建造材x38'),
            '高速建造资材x38 特殊要求x1 保留',
        )
        self.assertEqual(correct_materials('待定x1 待定x2', '待定x9'), '待定x1 待定x2')

    def test_abyss_requires_exact_identity(self):
        old = {'1625': {'日文名': '水母棲姫', '属性': {'速力': '高速'}}}
        row = {'api_id': 1625, 'api_soku': 5, 'api_name': '水母棲姫'}
        self.assertEqual(enemy_ships(old, {'1625': row})['1625']['属性']['速力'], '低速')
        row['api_name'] = '别名'
        self.assertEqual(enemy_ships(old, {'1625': row}), old)
        self.assertEqual(
            enemy_items(
                {'511': {'日文名': '甲', '火力': 5, '雷装': 4}},
                {'1511': {'api_id': 1511, 'api_name': '甲', 'api_houg': 3, 'api_raig': 0}},
            )['511'],
            {'日文名': '甲', '火力': 3, '雷装': 4},
        )


class PinTests(unittest.TestCase):
    def test_only_get_and_pin_exact_revision(self):
        body = 'abc'.encode()
        row = {
            'title': '模块:舰娘数据',
            'file': '舰娘数据.lua',
            'revid': 8,
            'sha1': hashlib.sha1(body).hexdigest(),
        }
        with TemporaryDirectory() as tmp, patch.object(wiki, 'PAGES', ['舰娘数据']), patch.object(
            wiki, 'query'
        ) as get:
            get.side_effect = [
                [{'title': row['title'], 'revisions': [{'revid': 8, 'sha1': row['sha1']}]}],
                [{'title': row['title'], 'revisions': [{'revid': 8, 'content': 'abc'}]}],
            ]
            dest = Path(tmp) / 'rev'
            wiki.snapshot(dest)
            self.assertEqual(get.call_args.kwargs['revids'], 8)
            self.assertEqual(wiki.read_revisions(dest)['舰娘数据'], row)
            (dest / '舰娘数据.lua').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                wiki.read_revisions(dest)

    def test_wiki_get(self):
        from urllib.parse import urlparse, parse_qs

        with patch.object(wiki, 'request', return_value=(b'{"query":{"pages":[]}}', {})) as get:
            self.assertEqual(wiki.query(titles='模块:舰娘数据'), [])
            url = urlparse(get.call_args.args[0])
            self.assertEqual(parse_qs(url.query)['action'], ['query'])
            self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'zh.kcwiki.cn', '/api.php'))


class ReviewPolicyTests(unittest.TestCase):
    def test_prepended_source_preserves_line_format_and_punctuation(self):
        before = 'd.shipDataTb = {["a"]={ID=1, names={"甲", "乙"}, source={\n  "手工", -- 注释\n}}}'
        doc = Document('舰娘数据', before.encode())
        updated = deepcopy(doc.rows)
        updated['a']['source'].insert(0, '实测')
        updated['a']['names'].append('丙')
        self.assertEqual(
            doc.render(updated).decode(),
            before.replace('"手工"', '"实测",\n  "手工"').replace('"乙"', '"乙", "丙"'),
        )

    def test_stale_wiki_or_conflict_never_enters_delivery_zip(self):
        import zipfile

        for stale, conflict in ((True, False), (False, True), (False, False)):
            with self.subTest(stale=stale, conflict=conflict), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / 'updated').mkdir()
                (folder / 'diff').mkdir()
                (folder / 'updated/ShipClass.lua').write_text('return {}')
                (folder / 'diff/ShipClass.diff').write_text('sample')
                meta = {
                    'commit': 'e' * 40,
                    'sources': {'version': '1.0'},
                    'recent_conditions': 0,
                    'protected': [],
                    'verified': 1,
                }
                summary = {
                    'ShipClass': dict(
                        base=1, live=2, edited_rows=1, conflict_rows=int(conflict), actions={'采用': 1}
                    )
                }
                pending = [
                    dict(
                        module='ShipClass',
                        code='甲',
                        old='</script><img src=s>',
                        field='备注',
                        reason='不清楚',
                    )
                ]
                export(folder, meta, summary, [], pending, [], {'ShipClass': [2, 3]} if stale else {}, False)
                with zipfile.ZipFile(folder / 'kcwiki-review.zip') as archive:
                    self.assertEqual('updated/ShipClass.lua' in archive.namelist(), not (stale or conflict))
                    self.assertNotIn('</script><img', archive.read('index.html').decode())
                    self.assertIsNone(archive.testzip())

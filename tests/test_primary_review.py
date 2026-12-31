from copy import deepcopy
from datetime import datetime
import struct
import unittest
from unittest.mock import Mock, patch
import zlib

from collector import cards, equipment
from review import kcwiki_proofs as proof
from review.kcwiki_improvements import observed_days
from review.abyss_equip_parser import merge_incrementally
from review.kcwiki_merge import Document, merge
from review.wiki_supplement_parser import SlotLabels, update_classes


class CardTests(unittest.TestCase):
    def test_components_and_rejection_of_an_occluded_star(self):
        def pattern(x, y):
            return {(x + a, y + b) for a in range(-14, 15) for b in range(-14, 15) if abs(a) + abs(b) <= 14}

        points = pattern(41, 335) | pattern(73, 357)
        self.assertEqual(cards.recognize(points), 2)
        self.assertIsNone(cards.recognize(pattern(41, 335)))
        self.assertIsNone(cards.recognize(pattern(41, 335) | pattern(89, 360)))

    def test_png_size_filter_and_crc(self):
        def chunk(name, body):
            return struct.pack('>I', len(body)) + name + body + struct.pack('>I', zlib.crc32(name + body))

        header = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 390, 390, 8, 6, 0, 0, 0))
        data = b''.join(bytes([n % 5]) + bytes(390 * 4) for n in range(390))
        blank = header + chunk(b'IDAT', zlib.compress(data)) + chunk(b'IEND', b'')
        self.assertIsNone(cards.count_stars(blank))
        for bad in [
            b'not png',
            blank[:-1],
            blank[:-1] + b'!',
            header + chunk(b'IEND', b''),
            header + chunk(b'IDAT', zlib.compress(data * 2)) + chunk(b'IEND', b''),
        ]:
            with self.assertRaises(ValueError):
                cards.count_stars(bad)

    def test_version_gate_and_api_rarity_are_independent(self):
        old = {'ID': 32, '日文名': '電探', '稀有度': '☆☆☆☆☆'}
        raw = dict(api_id=32, api_rare=4, api_version=2, api_name='電探')
        obs = dict(
            id=32,
            name={'ja_jp': '電探'},
            rarity=4,
            card=dict(method=1, file='0032_1234.png?version=2', sha256='a' * 64, stars=3),
        )
        self.assertEqual(proof.apply_card('032', old, raw, obs), old['稀有度'])
        new = {'ID': 32, '日文名': '電探'}
        self.assertEqual(proof.apply_card('032', new, raw, obs, new=True), '☆☆☆')
        self.assertIsNone(proof.apply_card('032', new, raw, obs))
        self.assertEqual(proof.apply_card('032', dict(old, 稀有度='☆☆☆ '), raw, obs), '☆☆☆ ')
        self.assertEqual(proof.apply_card('032', dict(old, 稀有度='待核'), raw, obs), '待核')
        for bad in (dict(raw, api_version=3), dict(raw, api_id=33), dict(raw, api_name='他')):
            self.assertIsNone(proof.apply_card('032', new, bad, obs, new=True))
            self.assertEqual(proof.apply_card('032', old, bad, obs), old['稀有度'])
        self.assertEqual(proof.apply_card('032', old, raw, {}), old['稀有度'])
        self.assertEqual(proof.apply_card('032', old, raw, dict(obs, card={})), old['稀有度'])

    def test_cache_uses_the_exact_card_and_refetches_after_version_change(self):
        api = {'api_mst_slotitem': [dict(api_id=1)]}
        items = {1: dict(id=1, name={'ja_jp': 'test'}, rarity=1)}
        with patch.object(cards, 'resource_table', return_value=[4000] * 100), patch.object(
            cards, 'count_stars', return_value=2
        ):
            cards.annotate(items, api, {}, 'js', lambda _: b'one')
            old = {'1': deepcopy(items[1])}
            cards.annotate(items, api, old, 'js', lambda _: self.fail('unexpected fetch'))
            self.assertEqual(items[1], old['1'])
            api['api_mst_slotitem'][0]['api_version'] = 2
            cards.annotate(items, api, old, 'js', lambda _: b'two')
            self.assertNotEqual(items[1]['card']['sha256'], old['1']['card']['sha256'])

    def test_note_collision_allows_audit_but_no_write(self):
        text = 'd.equipDataTb={["151"]={ID=151,["备注"]="a",["稀有度"]="☆☆",["备注"]="b"}}'
        doc = Document('舰娘装备数据改', text.encode())
        self.assertEqual(doc.stars_only, {'151'})
        candidate = deepcopy(doc.rows)
        candidate['151']['稀有度'] = '☆'
        merged, edits = merge('舰娘装备数据改', doc.rows, candidate, doc.rows, doc.locked)
        self.assertFalse(edits)
        self.assertEqual(doc.render(merged).decode(), text)
        with self.assertRaises(ValueError):
            doc.render(candidate)
        candidate['151']['备注'] = 'changed'
        with self.assertRaises(ValueError):
            doc.render(candidate)
        for ambiguous in (
            text.replace('备注', '稀有度'),
            text.replace('ID=151', 'ID=1,ID=151'),
            text.replace('ID=151', 'ID=151,x=fn(2)'),
        ):
            self.assertFalse(Document('舰娘装备数据改', ambiguous.encode()).stars_only)


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.end = int(datetime(2026, 12, 21, 12, tzinfo=proof.JST).timestamp() * 1000)
        self.row = [self.end - 7 * proof.DAY, self.end, self.end, 5]

    def test_day_must_be_current_distinct_and_not_near_rollover(self):
        self.assertTrue(proof.list_window(self.row, 1, self.end)[0])
        self.assertFalse(proof.list_window(self.row, 2, self.end)[0])
        self.assertFalse(proof.list_window(self.row, 1, self.end + 15 * proof.DAY)[0])
        midnight = self.end - 12 * 3600000
        self.assertFalse(proof.list_window([midnight, midnight, midnight, 1], 1, self.end)[0])
        self.assertFalse(proof.list_window([self.end - 50, self.end, self.end, 1], 1, self.end)[0])
        self.assertFalse(proof.list_window([self.end - 50, self.end, self.end, 2], 1, self.end)[0])
        self.assertTrue(
            proof.list_window([self.end - 50, self.end, self.end, 2], 1, self.end, has_cost=True)[0]
        )

    def test_zero_helper_alone_does_not_prove_a_free_slot(self):
        ids = list(range(33))
        cost = {'cost': {'changeFlag': 0}, 'seen': {str(i): {'1': [0, 1]} for i in ids}}
        r = {'77': {'days': {'1': ids}, 'costs': {'abc': cost}}}
        ships = {h: {'api_stype': h % 3 + 1} for h in ids[1:]}
        pairs = {(2, '77', 1, h) for h in ids}

        def decide(p):
            return proof.weekday(2, r, 1, p, self.end, {}, ships)[0]

        self.assertEqual(decide(pairs), ['〇'])
        self.assertIsNone(decide({(2, '77', 1, 0)}))
        self.assertIsNone(decide(pairs - {(2, '77', 1, 0)}))
        cost['cost']['changeFlag'] = 1
        self.assertIsNone(decide(pairs))

    def test_12_7cm_daily_improvement_does_not_rely_on_upgrade_note(self):
        helpers = list(range(31))
        recipe = {
            'days': {str(day): helpers for day in range(7)},
            'costs': {'ordinary': {
                'cost': {'changeFlag': 0},
                'seen': {str(h): {str(day): [0, 6] for day in range(7)} for h in helpers},
            }},
            'upgrades': [[63, 0]],
        }
        g = Mock()
        g.raw = {h: {'api_stype': h % 3 + 1} for h in helpers if h}
        g.snap.recent_pairs = {(2, '101', day, h) for day in range(7) for h in helpers}
        branch = {'日期': {d: ['×'] for d in proof.DAYS}, '改修备注': '可更新舰娘：<b>〇</b>',
                  '更新装备': {'装备': '063', '等级': 0}}
        item = {'ID': 2, '装备改修': branch}
        proof.review_recipes(g, '002', item, {'101': recipe}, {})
        self.assertEqual(branch['日期'], {d: ['〇'] for d in proof.DAYS})
        self.assertEqual(g.confirm.call_count, 7)
        self.assertEqual(branch['改修备注'], '可更新舰娘：<b>〇</b>')
        branch['日期']['三'] = ['×']
        g.snap.recent_pairs.remove((2, '101', 3, 0))
        proof.review_recipes(g, '002', item, {'101': recipe}, {})
        self.assertEqual(branch['日期']['三'], ['×'])
        g.issue.assert_called_once()

    def test_both_reported_samidare_forms_survive_on_friday(self):
        names = {43: '时雨', 243: '时雨改', 246: '五月雨改', 757: '五月雨改补', 46: '五月雨'}
        families = {name: 43 if i in (43, 243) else 46 for i, name in names.items()}
        costs = {'buildkit': 1, 'changeFlag': 0}

        def recipe(ids):
            return {
                'days': {'5': ids},
                'costs': {'ordinary': {'cost': costs, 'seen': {str(i): {'5': [0, 7]} for i in ids}}},
            }

        recipes = {'2061': recipe([246, 757]), '232': recipe([43, 243])}
        pairs = {(27, '2061', 5, 246), (27, '2061', 5, 757), (27, '232', 5, 243)}
        row = {'日期': {'五': ['时雨']}}
        for _ in range(2):
            observed_days(row, recipes, names, 27, pairs, families)
            self.assertEqual(row['日期']['五'], ['时雨', '五月雨改', '五月雨改补'])
        row = {'日期': {'五': ['时雨']}}
        observed_days(row, recipes, names, 27, {(27, '2061', 5, 757)}, families)
        self.assertEqual(row['日期']['五'], ['时雨', '五月雨改补'])

    def test_only_exact_listed_form_and_aggregate_without_private_ids(self):
        table = {}
        row = dict(
            day=1,
            itemId=252,
            recipeId=752,
            observedSecondShipId=713,
            sources=['list'],
            firstClientObservedAt=self.row[0],
            lastClientObservedAt=self.end,
            lastReported=self.end,
            count=5,
            private='never',
        )
        equipment.positive(table, 'availability', row, {'252'}, {'713'})
        equipment.positive(table, 'availability', row, {'252'}, {'713'})
        self.assertEqual(table['252']['752']['lists'], {'1/713': self.row})
        change, _ = proof.weekday(252, table['252'], 1, set(), self.end, {713: '胜利改'}, {713: {}})
        self.assertEqual(change, ['胜利改'])
        self.assertNotIn('never', str(table))
        self.assertIsNone(proof.weekday(252, table['252'], 1, set(), self.end, {}, {713: {}})[0])

    def test_group_only_when_all_existing_ids_map_to_one_type(self):
        old = {'甲': [1]}
        raw = {1: dict(api_ctype=9), 2: dict(api_ctype=9)}
        book = {'x': {'ID': 1, '级别': ['甲型', 1]}, 'y': {'ID': 2, '级别': ['改甲型', 1]}}
        self.assertEqual(update_classes(old, book, raw), {'甲': [1, 2]})
        bad = {'甲': [1, 3]}
        self.assertEqual(update_classes(bad, book, raw), bad)
        live = {'甲': [1], '新组': [2]}
        merged, edits = merge('ShipClass', old, {'甲': [1, 2]}, live)
        self.assertEqual(merged, live)
        self.assertEqual(edits[0].action, '冲突')

    def test_enemy_slot_evidence_and_unoccupied_tail(self):
        raw = dict(api_id=1579, api_slot_num=3, api_name='空母ヲ級', api_yomi='flagship')
        e = {'日文名': '空母ヲ級flagship', '装备': {'格数': 4, '装备': [547, 548, 549, 549]}}
        self.assertTrue(proof.extra_slots('1579', raw, e)[0])
        e['装备']['装备'][-1] = -1
        self.assertFalse(proof.extra_slots('1579', raw, e)[0])
        e = {'日文名': '軽巡ホ級flagship', '装备': {'格数': 4, '装备': [1504, 542, 543, -1]}}
        raw.update(api_id=1554, api_name='軽巡ホ級')
        self.assertFalse(proof.extra_slots('1554', raw, e)[0])

    def test_enemy_zero_metadata_does_not_reset_combat_stats(self):
        raw = dict(api_id=1505, api_name='砲', api_type=[1, 1, 2, 2, 0], api_rare=0, api_houg=0)
        entry = {'日文名': '砲', '类型': raw['api_type'], '稀有度': 2, '火力': 3}
        result = merge_incrementally({'1505': entry}, {'1505': raw})['1505']
        self.assertEqual((result['稀有度'], result['火力']), (0, 3))
        self.assertEqual(merge_incrementally({'505': entry}, {'1505': raw})['505']['稀有度'], 2)

    def test_radar_abbreviation_is_ambiguous_if_two_items_match(self):
        raw = {506: {'api_id': 506, 'api_type': [5, 8, 12, 11, 0]}}
        self.assertEqual(
            SlotLabels({506: '电探装备桅(13号改+22号电探改四)'}, raw).identify('电探装备桅'), {506}
        )
        self.assertIsNone(
            SlotLabels({506: '电探装备桅(甲)', 600: '电探装备桅(乙)'}, raw).identify('电探装备桅')
        )

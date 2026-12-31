from hashlib import sha1
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from review import kcwiki_report as report
from review.kcwiki_report import EQUIPMENT, equipment_changes, export, resolve
from review.kcwiki_merge import merge


def edit(code, field='日期', action='采用', live='旧', final='新'):
    return dict(module=EQUIPMENT, code=code, name='test', field=field, action=action,
                base=live, local=final, live=live, final=final, reason='test')


class EquipmentReportTests(unittest.TestCase):
    def test_overlap_and_replay_are_counted_by_value(self):
        rows = [edit('001'), edit('002'), edit('002', '甲'), edit('003', '甲'),
                edit('003', '乙'), edit('004', action='冲突'), edit('005', action='双方一致')]
        old = [edit('001'), edit('002', final='另'), edit('002', '甲', live='另'),
               edit('003', '甲', action='冲突'), dict(edit('003', '乙'), reason='old evidence')]
        self.assertNotIn('batch', equipment_changes(rows))
        info = equipment_changes(rows, old)
        self.assertEqual((info['rows'], info['fields']), (3, 5))
        self.assertEqual(info['batch'], {'上批已有': 2, '新增': 1, '值有变化': 2})
        self.assertNotIn('batch', rows[-1])

    def test_only_new_equipment_can_receive_initial_stars(self):
        old = {'001': {'ID': 1}}
        proposed = {'001': {'ID': 1, '稀有度': '☆'}, '002': {'ID': 2, '稀有度': '☆☆'}}
        result, edits = merge(EQUIPMENT, old, proposed, old)
        self.assertEqual(result['001'], old['001'])
        self.assertEqual(result['002'], proposed['002'])
        self.assertEqual([x.path for x in edits], [('002',)])
        self.assertEqual(proposed['001']['稀有度'], '☆')
        self.assertEqual(merge('深海装备数据', old, {'001': {'ID': 1, '稀有度': 0}}, old)[0]['001']['稀有度'], 0)

    def test_old_frozen_proposal_replays_against_current_stars(self):
        original = ('d.equipDataTb={["001"]={ID=1,["稀有度"]="☆☆ ",n=1}, -- live\n'
                    '["002"]={ID=2,["备注"]="a",["稀有度"]="☆☆",["备注"]="b"}}')
        proposal = original.replace('☆☆ ', '☆').replace('☆☆', '☆')
        for mixed, current, expected in [(False, '☆☆ ', 2), (True, '☆☆☆', 2), (True, '☆ ', 1)]:
            with self.subTest(mixed=mixed, current=current), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                name = EQUIPMENT + '.lua'
                live = original.replace('☆☆ ', current)
                for sub, text in [('base', original), ('live', live),
                                  ('proposal', proposal.replace('n=1', 'n=2') if mixed else proposal)]:
                    (folder / sub).mkdir()
                    (folder / sub / name).write_bytes(text.encode())
                facts = [dict(module=EQUIPMENT, field='稀有度', category='卡面星数', code=k, reason='verified',
                              old='☆☆', value='☆', source='sample') for k in ('001', '002')]
                meta = dict(commit='f' * 40, sources={'version': '1'}, recent_conditions=0, findings=facts,
                            protected=[], verified=0, client_rules=False)
                base_ids = {EQUIPMENT: dict(revid=1)}
                live_ids = {EQUIPMENT: dict(revid=2, sha1=sha1(live.encode()).hexdigest())}
                with patch.object(report, 'TABLES', [EQUIPMENT]):
                    changes, pending, rules, summary = resolve(folder, folder / 'base', folder / 'proposal',
                                                              folder / 'live', base_ids, live_ids, meta)
                self.assertEqual(summary[EQUIPMENT]['edited_rows'], int(mixed))
                self.assertEqual(summary[EQUIPMENT]['conflict_rows'], 0)
                replay = dict(manifest=dict(modules={EQUIPMENT: dict(before_sha1='another')}), changes=[])
                export(folder, meta, summary, changes, pending, rules, {}, replay=replay)
                with zipfile.ZipFile(folder / 'kcwiki-review.zip') as archive:
                    info = json.loads(archive.read('review.json'))
                    self.assertNotIn('batch', info['manifest']['equipment'])
                    self.assertEqual(len(info['stars']), expected)
                    self.assertEqual(len(archive.read('stars.tsv').splitlines()), expected + 1)
                    self.assertNotIn('稀有度', archive.read('changes.tsv').decode())
                    self.assertEqual('updated/' + name in archive.namelist(), mixed)
                    if mixed:
                        self.assertEqual(archive.read('updated/' + name), live.replace('n=1', 'n=2').encode())
                    else:
                        self.assertFalse(any(n.endswith(('.diff', '.lua')) for n in archive.namelist()))

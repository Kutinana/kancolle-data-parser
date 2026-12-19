"""Small offline regression cases plus invariants on the versioned snapshot."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collector import catalog, client, equipment, growth, sources
from collector.__main__ import audit, export, live, read, render
from collector.sources import sha


def observation(level, value, cap=65, timestamp=1, count=1):
    return {'lv': level, 'asw': value, 'asw_max': cap,
            'last_timestamp': timestamp, 'count': count}


class GrowthTests(unittest.TestCase):
    def test_rounding(self):
        for cap in (0, 5, 65, 99, 120):
            for level in (1, 41, 88, 98, 99, 100, 158, 188):
                by_value = {}
                for base in range(cap + 1):
                    by_value.setdefault(base + (cap - base) * level // 99, []).append(base)
                for value, options in by_value.items():
                    self.assertEqual(growth.solve([(level, value)], cap), options)

    def test_tokitsukaze(self):
        pairs = [(88, 60), (90, 61), (99, 65), (158, 87), (178, 95)]
        self.assertEqual(growth.solve(pairs, 65), [27])
        self.assertEqual(growth.solve([(88, 37), (99, 41), (158, 60), (178, 66)], 41), [9])
        self.assertEqual(growth.solve([(88, 85), (99, 90), (178, 123)], 90), [48])

    def test_ambiguity_and_missing(self):
        self.assertEqual(growth.infer([], 'asw')['status'], 'missing')
        self.assertEqual(growth.infer([observation(99, 65)], 'asw')['status'], 'insufficient')
        rows = [observation(lv, val, 82) for lv, val in [(65, 65), (67, 66), (99, 82)]]
        self.assertEqual(growth.infer(rows, 'asw')['candidates'], [33, 34, 35])
        self.assertEqual(growth.infer(rows + [observation(49, 58, 82)], 'asw')['base'], 35)

    def test_changed_cap_and_true_zero(self):
        old = observation(88, 80, 90, 1, 10000)
        new = [observation(88, 0, 0, 2), observation(120, 0, 0, 3)]
        self.assertEqual(growth.infer([old, *new], 'asw')['base'], 0)
        self.assertEqual(growth.infer([old, observation(1, 0, 0)], 'asw')['status'], 'cap_conflict')

    def test_conflict(self):
        rows = [observation(1, 25), observation(1, 27, timestamp=2, count=6), observation(99, 65)]
        self.assertIn('excluded', growth.infer(rows, 'asw'))
        rows[0]['count'] = 2
        self.assertEqual(growth.infer(rows, 'asw')['status'], 'conflict')

    def test_master_precedence(self):
        data = {7: {'stat': {'asw': 42}}}
        samples = [dict(observation(lv, n), los=0, los_max=0, evasion=0, evasion_max=0)
                   for lv, n in [(1, 30), (99, 65)]]
        _, pending = growth.attach(data, {7: samples}, 2)
        self.assertEqual(pending[7]['asw']['status'], 'master_conflict')
        self.assertEqual(data[7]['stat']['asw'], 42)
        self.assertNotIn('asw_max', data[7]['stat'])


class ClientTests(unittest.TestCase):
    def test_remodel_switch(self):
        cases = client.cases('case 10:case 11:return 2;case 911:return 136==this.mst_id_before?3:0;')
        rules = ({'gun': cases}, {12: 88}, {}, {13})
        self.assertEqual(client.additional(rules, 136, 911, 0, 1)['gun'], 3)
        self.assertNotIn('gun', client.additional(rules, 916, 911, 0, 1))
        self.assertEqual(client.additional(rules, 12, 10, 0, 0)['devkit'], 88)
        self.assertEqual(client.additional(rules, 13, 11, 5500, 2)['devkit'], 15)
        self.assertEqual(client.additional(rules, 14, 11, 5500, 2)['devkit'], 0)
        with self.assertRaises(ValueError):
            client.cases('case 12:return unknown();')
        with self.assertRaises(ValueError):
            client.extract('invalid')

    def test_cycles(self):
        ships = {1: {'remodel': {'next': 2, 'next_lvl': 30}},
                 2: {'remodel': {'next': 3, 'next_lvl': 50}},
                 3: {'remodel': {'next': 2, 'next_lvl': 65}}}
        result = catalog.series(ships, {1}, {2: [1, 3], 3: [2]})
        self.assertEqual(result[1], {'ids': [1, 2, 3], 'loop_to': 2})
        self.assertNotIn('prev', ships[2]['remodel'])


class SourceTests(unittest.TestCase):
    def test_no_bulk_download_on_unchanged_or_delayed_input(self):
        old = audit(Path('data'))['sources']
        t = datetime.fromtimestamp(old['poi_epoch'], timezone.utc)
        for version in (old['version'], '9999.1.1.1'):
            with (patch.object(sources, 'version', return_value=version),
                  patch.object(sources, 'master_ref', return_value=(old['start2_commit'], old['start2_commit_epoch'])),
                  patch.object(sources, 'request', return_value=(b'', {'Last-Modified': t.strftime('%a, %d %b %Y %H:%M:%S GMT')})),
                  patch.object(sources, 'get_client') as js):
                live(Path('data'))
                js.assert_not_called()

    def test_late_reports_trigger_refresh(self):
        old = audit(Path('data'))['sources']
        with (patch.object(sources, 'version', return_value=old['version']),
              patch.object(sources, 'master_ref', return_value=(old['start2_commit'], old['start2_commit_epoch'])),
              patch.object(sources, 'request', return_value=(b'', {})),
              patch.object(sources, 'modified', return_value=old['poi_epoch'] + 1),
              patch.object(sources, 'get_client', side_effect=RuntimeError('fetch triggered'))):
            with self.assertRaisesRegex(RuntimeError, 'fetch triggered'):
                live(Path('data'))

    def test_equipment_replay(self):
        facts = {}
        row = dict(day=6, observedSecondShipId=7, itemId=1, recipeId=101, itemLevel=10,
                   upgradeObserved=True, upgradeToItemId=3, upgradeToItemLevel=2)
        for _ in range(2):
            for topic in ['availability', 'updates']:
                equipment.positive(facts, topic, row, {'1', '3'}, {'7'})
        self.assertEqual(facts['1']['101'], {'days': {'6': [7]}, 'upgrades': [[3, 2]]})

    def test_public_projection(self):
        folder = Path('data')
        meta = audit(folder)
        ships, gear = read(folder, 'ships'), read(folder, 'items')
        self.assertEqual(len(ships), meta['coverage']['ships'])
        self.assertEqual(set(ships), set(read(folder, 'growth')))
        for sid, s in ships.items():
            self.assertEqual(str(s['id']), sid)
            self.assertEqual(s['stat']['carry'], sum(s['slot']))
            self.assertTrue({'equip', 'links', 'speed_rule'}.isdisjoint(s))
        for sid, edge in read(folder, 'remodel').items():
            self.assertEqual(ships[sid]['remodel']['next'], edge['to'])
            self.assertIn(str(edge['to']), ships)
        facts = read(folder, 'improvements')
        self.assertEqual(sha(render(facts)), read(folder, 'poi_cursors')['sha256'])
        self.assertTrue(facts.keys() <= gear.keys())
        for archive in read(folder, 'development').values():
            self.assertTrue(archive['successes'].keys() <= gear.keys())
        with tempfile.TemporaryDirectory() as tmp:
            export(folder, Path(tmp))
            for name, records in [('ships', ships), ('items', gear)]:
                lines = (Path(tmp) / f'WhoCallsTheFleet_{name}.nedb').read_bytes().splitlines()
                self.assertEqual(len(lines), len(records))


if __name__ == '__main__':
    unittest.main()

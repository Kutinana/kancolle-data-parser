from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from collector.equipment import add_recent, trim_recent, read_recent, WINDOW
from review import history, slot_rules, summary
from review.__main__ import inputs


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.repo = 'owner/name'
        self.runs = {
            i: dict(
                id=i,
                head_branch='main',
                head_repository={'full_name': self.repo},
                path='.github/workflows/collect.yml',
                event='schedule',
                conclusion='success',
            )
            for i in range(1, 7)
        }
        self.artifacts = [
            dict(
                name='kcwiki-state',
                expired=False,
                id=i * 10,
                workflow_run={'id': i},
                created_at=f'2026-12-20T02:24:{i:02}Z',
            )
            for i in self.runs
        ]

    def fetch(self, query):
        if 'artifacts?' in query:
            return dict(artifacts=self.artifacts)
        return self.runs[int(query.split('/')[-1])]

    def test_skip_fork_pr_nonmain_expired_failed_and_other_workflows(self):
        self.runs[6]['head_repository'] = {'full_name': 'fork/name'}
        self.runs[5]['event'] = 'pull_request'
        self.runs[4]['head_branch'] = 'topic'
        self.runs[3]['path'] = '.github/workflows/other.yml'
        self.runs[2]['conclusion'] = 'failure'
        self.assertEqual(history.choose(self.repo, self.fetch)[1], '1')
        self.artifacts[0]['expired'] = True
        self.assertEqual(history.choose(self.repo, self.fetch), (None, None))

    def test_latest_state_by_creation_time_even_when_artifact_ids_decrease(self):
        self.artifacts[-1]['id'] = 1
        self.assertEqual(history.choose(self.repo, self.fetch)[1], '6')
        self.runs[6]['conclusion'] = 'failure'
        self.assertEqual(history.choose(self.repo, self.fetch)[1], '5')

    def test_explicit_run_with_no_embedded_workflow_metadata(self):
        self.artifacts = [self.artifacts[1]]
        self.artifacts[0]['workflow_run'] = None
        self.assertEqual(history.choose(self.repo, self.fetch, '2')[1], '2')
        self.assertEqual(history.choose(self.repo, self.fetch), (None, None))

    def test_explicit_run_never_falls_back_to_latest(self):
        self.runs[2].update(event='workflow_dispatch', path='.github/workflows/kcwiki.yml')
        self.assertEqual(history.choose(self.repo, self.fetch, '2')[1], '2')
        for bad in ['99', '-1', '1/other', '1; exit', 'foo']:
            with self.assertRaises(ValueError):
                history.choose(self.repo, self.fetch, bad)

    def test_state_only_extracts_exact_files_and_verified_archive(self):
        def make(extra=None):
            buf = BytesIO()
            with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
                for name in history.state_files():
                    z.writestr(name, b'test')
                if extra:
                    z.writestr(extra, b'unexpected')
            return buf.getvalue()

        with TemporaryDirectory() as tmp:
            out = Path(tmp) / 'restored'
            for path in ('../escape', 'base/../fake', 'review/__main__.py', 'api_start2_raw.json'):
                blob = make(path)
                with self.assertRaises(ValueError):
                    history.restore(blob, 'sha256:' + sha256(blob).hexdigest(), out)
                self.assertFalse(out.exists())
            blob = make()
            with self.assertRaises(ValueError):
                history.restore(blob, 'sha256:wrong', out)
            history.restore(blob, 'sha256:' + sha256(blob).hexdigest(), out)
            self.assertEqual((out / 'evidence.json').read_bytes(), b'test')

    def test_actions_summary_identifies_the_frozen_source_run(self):
        info = dict(
            commit='a' * 40,
            actions={'线上保留': 1},
            pending=4,
            protected=5,
            priority=0,
            moved={},
            sources={'version': 'v'},
            included=[],
            recent_conditions=0,
            modules={
                name: dict(base=123, live=124, edited_rows=0, actions={}, conflict_rows=0)
                for name in summary.TABLES
            },
        )
        env = dict(
            GITHUB_SERVER_URL='https://github.com',
            GITHUB_REPOSITORY='a/b',
            GITHUB_RUN_ID='999',
            REVIEW_MODE='check',
            PREVIOUS_RUN='777',
            REPORT_URL='https://example.org/report',
        )
        text = summary.summary(info, env)
        self.assertIn('777', text)
        self.assertNotIn('999', text)
        self.assertIn('oldid=124', text)
        self.assertIn('https://example.org/report', text)


class EvidenceTests(unittest.TestCase):
    def test_date_gate_excludes_upgrade_and_expired_pairs(self):
        today = 5 * WINDOW
        row = dict(itemId=1, recipeId=2, day=3, observedSecondShipId=55, lastReported=today)
        facts = {}
        add_recent(facts, 'availability', row)
        add_recent(facts, 'costs', dict(row, changeFlag=1, itemLevel=10))
        self.assertEqual(facts, {'1/2/3/55': [today, 0]})
        add_recent(facts, 'costs', dict(row, changeFlag=0, itemLevel=7))
        self.assertEqual(facts['1/2/3/55'], [today, today])
        self.assertEqual(
            trim_recent(facts, dict(costs=today, availability=today + WINDOW + 1)), {'1/2/3/55': [0, today]}
        )
        self.assertEqual(trim_recent(facts, dict(costs=7 * WINDOW, availability=7 * WINDOW)), {})

    def test_incomplete_or_corrupt_recent_window(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(read_recent(folder, {}), {})
            (folder / 'recent_improvements.json').write_bytes(b'{}')
            with self.assertRaises(ValueError):
                read_recent(folder, {'recent_sha256': 'invalid'})

    def test_static_exclusions_and_unknown_branches(self):
        head = (
            '.excludeEquipList=function(v0,v1,v2){const v3=v4;if(v2)return[];'
            "const v5=v6.default.model.ship.get(v0),v7=v6.default.model.slot.getEquipTypeAll().map(v8=>v8['id']);"
        )
        cond = 'return[777].includes(v5.mstID)&&[2].includes(v1)?v7.filter(v3=>![5].includes(v3)):[];}'
        self.assertEqual(slot_rules.parse_exclusions(head + cond, [2, 5, 7]), [([777], [2], [2, 7])])
        with self.assertRaises(ValueError):
            slot_rules.parse_exclusions(head + 'if(unknown)return[1];' + cond, [2, 5, 7])
        with patch.object(slot_rules, 'properties', return_value=('', '')), patch.object(
            slot_rules, 'fingerprint', return_value='new'
        ):
            with self.assertRaises(ValueError):
                slot_rules.client_slots({}, 'unverified code')

    def test_ref_must_be_commit(self):
        with self.assertRaises(ValueError):
            inputs(Path('data'), 'main')

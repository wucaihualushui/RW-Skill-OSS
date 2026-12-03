"""Synthetic state/coordinate tests. The fixture contains no human speech."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'scripts'))
SPEC = importlib.util.spec_from_file_location('rw_voiceover_followup_audit', PACKAGE / 'scripts/audit_voiceover.py')
qa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(qa)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VoiceoverFollowupTests(unittest.TestCase):
    def setUp(self):
        cache = PACKAGE / 'tests/.cache'
        cache.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=cache)
        self.home = Path(self.temp.name)
        self.project = self.home / 'project'
        self.proof = self.home / 'proof'
        self.project.mkdir()
        self.proof.mkdir()
        sources = []
        for name in ['old', 'current']:
            path = self.project / (name + '.wav')
            with wave.open(str(path), 'wb') as stream:
                stream.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
                stream.writeframes(b'\0\0' * 16000)
            sources.append({'id': name, 'path': str(path), 'version': name,
                            'basis': name + '-seconds', 'sha256': sha(path)})
        self.data = {
            'schema_version': '1.0', 'selected_id': 'current', 'sources': sources,
            'evidence': [], 'script': None, 'transcripts': [], 'observations': [],
            'mappings': [{'id': 'copy', 'from_id': 'old', 'to_id': 'current', 'evidence_id': 'map',
                          'segments': [{'source_start': 0, 'source_end': 2, 'target_start': 0,
                                        'target_end': 2, 'relation': 'copy'}]}],
        }
        self.evidence('map', 'edit_record', '合成映射：旧0到2秒复制到当前0到2秒。')
        self.evidence('old-note', 'human_note', '合成测试预设旧版截断。未发生真实听审。', 'old')
        self.evidence('script', 'script', '今天检查原稿。', 'current')
        self.evidence('asr', 'asr', '今天检查原稿。', 'current')
        self.data['script'] = {'evidence_id': 'script', 'text': '今天检查原稿。', 'same_version': True}
        self.data['transcripts'] = [{'id': 'text', 'evidence_id': 'asr', 'source_id': 'current',
                                    'basis': 'current-seconds', 'method': 'asr',
                                    'segments': [{'start': .1, 'end': 1.8, 'text': '今天检查原稿。'}]}]
        self.data['observations'] = [self.observation('old-tail', 'old', 'old-note')]

    def tearDown(self):
        self.temp.cleanup()

    def evidence(self, key, kind, content, source_id=None):
        path = self.proof / (key + '.txt')
        path.write_text(content, encoding='utf-8')
        row = {'id': key, 'kind': kind, 'path': str(path), 'sha256': sha(path), 'excerpt': content}
        if source_id:
            source = next(s for s in self.data['sources'] if s['id'] == source_id)
            row.update(source_id=source_id, source_sha256=source['sha256'])
        self.data['evidence'].append(row)
        return row

    @staticmethod
    def observation(key, source_id, evidence_id):
        return {'id': key, 'type': 'truncation', 'source_id': source_id,
                'basis': source_id + '-seconds', 'start': .2, 'end': .4,
                'precision': 'documented', 'expected_text': None, 'reported_text': '合成旧版截断问题',
                'confirmed_content': None, 'confirmation': 'historical_human',
                'intent': 'unwanted', 'evidence_ids': [evidence_id]}

    def resolve(self, **overrides):
        self.evidence('current-note', 'human_note', '合成测试预设：该问题已经修复。', 'current')
        current = self.observation('current-confirmation', 'current', 'current-note')
        current.update(intent='correct', confirmation='current_human', confirmed_content='该问题已经修复',
                       resolves=['old-tail'])
        current.update(overrides)
        self.data['observations'].append(current)
        return current

    def audit(self):
        return qa.audit(self.data, self.project, [self.proof])

    def pending(self):
        result = self.audit()
        self.assertEqual('review_required', result['status'])
        followup = next(f for f in result['findings'] if f['id'] == 'old-tail')
        self.assertTrue(followup['human_relisten_required'])
        self.assertIsNone(followup['confirmed_recording_content'])
        self.assertEqual('current', followup['source_id'])
        self.assertTrue(any(row['id'] == 'old-tail' for row in result['audition_table']))
        return result, followup

    def test_mapped_old_issue_enters_current_audition_table(self):
        result, finding = self.pending()
        self.assertEqual([.2, .4], finding['time_window'])
        self.assertEqual('old', finding['origin']['source_id'])
        self.assertEqual([.2, .4], finding['origin']['time_window'])
        self.assertEqual('suspected', finding['status'])
        self.assertFalse(result['genuine_audio_listening_by_script'])

    def test_no_old_issue_keeps_existing_finite_check_result(self):
        self.data['observations'] = []
        result = self.audit()
        self.assertEqual('limited_checks_no_pending_candidates', result['status'])
        self.assertEqual([], result['historical_followups'])

    def test_old_normal_content_is_not_carried_as_error(self):
        for intent in ['correct', 'intentional']:
            with self.subTest(intent=intent):
                self.data['observations'][0]['intent'] = intent
                self.assertEqual([], self.audit()['historical_followups'])

    def test_old_asr_suspect_does_not_become_current_confirmed_error(self):
        old = self.data['observations'][0]
        old.update(confirmation='none', intent='unknown')
        _, finding = self.pending()
        self.assertEqual('suspected', finding['status'])

    def test_missing_direct_mapping_retains_unlocated_issue(self):
        self.data['mappings'] = []
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual([.2, .4], finding['origin']['time_window'])

    def test_unknown_old_time_does_not_fabricate_zero(self):
        self.data['observations'][0].update(start=None, end=None)
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertIsNone(finding['origin']['time_window'])

    def test_wrong_old_basis_keeps_issue_without_current_coordinates(self):
        self.data['observations'][0]['basis'] = 'unrelated-coordinate-system'
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual('source_basis_conflict', finding['mapping_status'])

    def test_invalid_mapping_evidence_does_not_supply_current_coordinates(self):
        next(e for e in self.data['evidence'] if e['id'] == 'map')['sha256'] = '0' * 64
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual('unverified_mapping', finding['mapping_status'])

    def test_changed_old_audio_retains_issue_without_inheriting_coordinates(self):
        (self.project / 'old.wav').write_bytes(b'changed synthetic input')
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual('not_verifiable', finding['status'])

    def test_partial_mapping_keeps_separate_known_pieces(self):
        self.data['observations'][0].update(start=.7, end=1.2)
        self.data['mappings'][0]['segments'] = [
            {'source_start': 0, 'source_end': .8, 'target_start': 0, 'target_end': .8, 'relation': 'copy'},
            {'source_start': 1, 'source_end': 2, 'target_start': .8, 'target_end': 1.8, 'relation': 'copy'},
        ]
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual(2, len(finding['mapped_intervals']))
        self.assertEqual('partial_or_deleted', finding['mapping_status'])

    def test_deleted_region_does_not_automatically_close_issue(self):
        self.data['mappings'][0]['segments'][0].update(source_start=.5, target_start=.5)
        _, finding = self.pending()
        self.assertEqual('not_present', finding['mapping_status'])
        self.assertIsNone(finding['time_window'])

    def test_crossfade_mapping_remains_ambiguous(self):
        self.data['mappings'][0]['segments'][0]['relation'] = 'crossfade'
        _, finding = self.pending()
        self.assertIsNone(finding['time_window'])
        self.assertEqual('ambiguous_crossfade', finding['mapped_intervals'][0]['precision'])

    def test_multiple_mappings_are_not_arbitrarily_chosen(self):
        other = copy.deepcopy(self.data['mappings'][0])
        other['id'] = 'alternative'
        self.data['mappings'].append(other)
        _, finding = self.pending()
        self.assertEqual('conflicting_mappings', finding['mapping_status'])
        self.assertIsNone(finding['time_window'])

    def test_reverse_direct_mapping_is_supported(self):
        self.data['mappings'][0].update(from_id='current', to_id='old')
        _, finding = self.pending()
        self.assertEqual([.2, .4], finding['time_window'])

    def test_explicit_bound_current_human_confirmation_closes_linked_issue(self):
        self.resolve()
        result = self.audit()
        self.assertEqual('limited_checks_no_pending_candidates', result['status'])
        self.assertFalse(any(f['id'] == 'old-tail' for f in result['findings']))
        self.assertEqual('resolved', result['historical_followups'][0]['status'])
        self.assertEqual(['current-confirmation'], result['historical_followups'][0]['resolved_by'])

    def test_normal_asr_and_unlinked_human_note_cannot_close_history(self):
        current = self.resolve()
        current.pop('resolves')
        self.pending()

    def test_assistant_or_unbound_confirmation_cannot_close_history(self):
        self.resolve()
        evidence = next(e for e in self.data['evidence'] if e['id'] == 'current-note')
        for change in [{'kind': 'review_record'}, {'source_sha256': '0' * 64}]:
            with self.subTest(change=change):
                original = copy.deepcopy(evidence)
                evidence.update(change)
                self.pending()
                evidence.clear()
                evidence.update(original)

    def test_partial_current_confirmation_cannot_close_whole_mapped_problem(self):
        self.resolve(start=.2, end=.3)
        self.pending()

    def test_conflicting_current_human_reports_keep_old_issue_pending(self):
        self.resolve()
        self.evidence('conflict', 'human_note', '合成测试预设：当前对应处仍有截断。', 'current')
        self.data['observations'].append(self.observation('still-unwanted', 'current', 'conflict'))
        self.pending()

    def test_invalid_resolution_references_are_rejected(self):
        current = self.resolve()
        for resolves in [['unknown'], ['old-tail', 'old-tail'], ['current-confirmation']]:
            with self.subTest(resolves=resolves):
                current['resolves'] = resolves
                with self.assertRaises(qa.VoiceError):
                    qa.validate(self.data)

    def test_auto_candidate_id_collision_does_not_hide_history(self):
        old = self.data['observations'][0]
        old['id'] = 'AUTO-REPEAT-text-0'
        transcript = self.data['transcripts'][0]['segments'][0]
        transcript['text'] = '今天检查原稿。今天检查原稿。'
        evidence = next(e for e in self.data['evidence'] if e['id'] == 'asr')
        path = Path(evidence['path'])
        path.write_text(transcript['text'], encoding='utf-8')
        evidence.update(sha256=sha(path), excerpt=transcript['text'])
        result = self.audit()
        ids = [f['id'] for f in result['findings']]
        self.assertEqual(len(ids), len(set(ids)))
        inherited = next(f for f in result['findings'] if f.get('origin', {}).get('observation_id') == old['id'])
        self.assertTrue(inherited['human_relisten_required'])
        self.assertEqual(inherited['id'], result['historical_followups'][0]['finding_id'])

    def test_cli_preserves_input_bytes_and_returns_review_required(self):
        source = self.home / 'input.json'
        source.write_text(json.dumps(self.data, ensure_ascii=False), encoding='utf-8')
        before = {str(p): sha(p) for p in self.home.rglob('*') if p.is_file()}
        run = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(PACKAGE / 'scripts/audit_voiceover.py'),
                              '--root', str(self.project), '--evidence-root', str(self.proof), '--input', str(source)],
                             capture_output=True, encoding='utf-8')
        self.assertEqual(1, run.returncode, run.stdout + run.stderr)
        self.assertEqual('review_required', json.loads(run.stdout)['status'])
        self.assertEqual(before, {str(p): sha(p) for p in self.home.rglob('*') if p.is_file()})


if __name__ == '__main__':
    unittest.main()

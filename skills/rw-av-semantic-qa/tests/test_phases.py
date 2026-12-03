"""Graphic timing contracts and synthetic phase replay with generated source/frame fixtures."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'scripts'))
SPEC = importlib.util.spec_from_file_location('rw_av_phases_audit', PACKAGE / 'scripts/semantic_qa.py')
qa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(qa)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png():
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\x00\xff\x00\x00')) + chunk(b'IEND', b''))


class GraphicPhaseTests(unittest.TestCase):
    def setUp(self):
        cache = PACKAGE / 'tests/.cache'
        cache.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=cache)
        self.home = Path(self.temp.name)
        self.project = self.home / 'project'
        self.proof = self.home / 'proof'
        self.project.mkdir()
        self.proof.mkdir()
        self.source = self.project / 'identity.bin'
        self.source.write_bytes(b'synthetic identity; no actual video understanding')
        text = self.proof / 'observations.txt'
        text.write_text('Synthetic speech. Synthetic continuous observation. Test-only display requirement.', encoding='utf-8')
        self.manifest_path = self.proof / 'manifest.json'
        manifest = {'schema_version': '1.0', 'source': {'path': str(self.source), 'sha256': sha(self.source)},
                    'time_basis': 'fixture', 'source_metadata_unchanged': True, 'frames': []}
        evidence = [{'id': 'speech', 'kind': 'user_report', 'path': str(text), 'excerpt': 'Synthetic speech'},
                    {'id': 'stable-record', 'kind': 'user_report', 'path': str(text), 'sha256': sha(text), 'excerpt': 'Synthetic continuous observation'},
                    {'id': 'policy', 'kind': 'user_report', 'path': str(text), 'sha256': sha(text), 'excerpt': 'Test-only display requirement'},
                    {'id': 'timeline', 'kind': 'timeline', 'path': str(text)}]
        for time in [0, .5, 1, 2, 2.3, 3, 4, 5, 6, 7]:
            key = 'frame-' + str(time)
            path = self.proof / (key + '.png')
            path.write_bytes(png())
            manifest['frames'].append({'id': key, 'path': str(path), 'sha256': sha(path), 'actual_pts_seconds': time, 'exit_code': 0})
            evidence.append({'id': key, 'kind': 'frame', 'path': str(path), 'manifest_path': str(self.manifest_path), 'frame_id': key})
        self.manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        self.event = {
            'id': 'graphic',
            'speech': {'text': 'Synthetic speech', 'content_quality': 'confirmed', 'evidence_ids': ['speech'],
                       'cue': self.anchor(1, 'human_annotation', 'speech'), 'end': self.anchor(6, 'human_annotation', 'speech')},
            'expected': {'actor': 'actor', 'action': 'example', 'concept': 'graphic', 'claim': 'visible'},
            'visual': {'availability': 'observed', 'evidence_ids': [e['id'] for e in evidence if e['kind'] == 'frame'],
                       'actor': 'actor', 'action': 'example', 'concept': 'graphic', 'certainty': 'clear',
                       'description': 'Synthetic declared graphic phases', 'start': self.anchor(0), 'readable': self.anchor(1),
                       'stable_start': self.anchor(2), 'stable_end': self.anchor(5), 'exit_start': self.anchor(5),
                       'exit': self.anchor(6), 'readability_basis': 'frame_review', 'stable_evidence_ids': ['stable-record'],
                       'supports': ['visible_action']},
            'check_dimensions': ['actor', 'action', 'concept', 'timing'],
            'timing_rules': {'readable_lead_s': None, 'readable_lag_s': None, 'exit_lag_s': None, 'min_stable_s': 1},
            'timing_policy_evidence_ids': ['policy'], 'mechanism_evidence_ids': [], 'controlled_evidence_ids': [],
        }
        self.data = {'schema_version': '1.0', 'dataset': 'synthetic timing annotations',
                     'review': {'id': 'test', 'file': str(self.source), 'version': 'fixture', 'time_basis': 'fixture',
                                'source_sha256': sha(self.source), 'audio_listened': False},
                     'evidence': evidence, 'events': [self.event]}

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def anchor(time, method='decoded_frame', evidence=None):
        return {'lower': time, 'upper': time, 'basis': 'fixture', 'quality': 'verified', 'method': method,
                'evidence_ids': [evidence or 'frame-' + str(time)]}

    def result(self):
        return qa.audit(self.data, self.project, [self.proof])['events'][0]

    def codes(self, result):
        return {f['code'] for f in result['findings']}

    def test_separate_entry_readable_stable_and_exit(self):
        result = self.result()
        phases = result['phase_timing']
        self.assertEqual('consistent', result['verdict'])
        self.assertEqual(0, phases['times']['entry_start']['lower'])
        self.assertEqual(1, phases['times']['readable']['lower'])
        self.assertEqual([3, 3], phases['stable_duration_range_seconds'])
        self.assertEqual(5, phases['times']['exit_start']['lower'])
        self.assertEqual(6, phases['times']['exit_complete']['lower'])

    def test_explicit_entry_requirement_detects_early_entry(self):
        self.event['timing_rules']['entry_lead_s'] = 0
        result = self.result()
        self.assertIn('ENTRY_EARLY', self.codes(result))
        self.assertEqual('confirmed_error', result['verdict'])

    def test_normal_entry_animation_can_begin_before_readable_cue(self):
        self.event['timing_rules']['readable_lead_s'] = 0
        result = self.result()
        self.assertEqual('consistent', result['verdict'])
        self.assertNotIn('ENTRY_EARLY', self.codes(result))

    def test_early_readability_check_is_preserved(self):
        self.event['visual']['readable'] = self.anchor(0)
        self.event['timing_rules']['readable_lead_s'] = 0
        self.assertIn('CARD_EARLY', self.codes(self.result()))

    def test_short_stable_window_against_explicit_local_requirement(self):
        self.event['visual'].update(stable_end=self.anchor(2.3), exit_start=self.anchor(2.3))
        result = self.result()
        self.assertIn('STABLE_EXPOSURE_SHORT', self.codes(result))
        self.assertEqual('confirmed_error', result['verdict'])
        self.assertEqual([.3, .3], result['phase_timing']['stable_readable_duration_range_seconds'])

    def test_duration_bounds_crossing_requirement_stay_suspected(self):
        self.event['visual']['stable_end'] = {**self.anchor(3), 'lower': 2.5, 'upper': 3.5}
        self.event['visual']['exit_start'] = self.anchor(4)
        result = self.result()
        self.assertEqual('suspected_issue', result['verdict'])

    def test_no_universal_minimum_is_invented(self):
        self.event['timing_rules']['min_stable_s'] = None
        result = self.result()
        self.assertIn('STABLE_REQUIREMENT_UNSPECIFIED', self.codes(result))
        self.assertNotIn('STABLE_EXPOSURE_SHORT', self.codes(result))
        self.assertEqual([3, 3], result['phase_timing']['stable_duration_range_seconds'])

    def test_invalid_policy_cannot_confirm_short_exposure(self):
        next(e for e in self.data['evidence'] if e['id'] == 'policy')['sha256'] = '0' * 64
        self.event['timing_rules'].update(min_stable_s=100, entry_lead_s=0)
        result = self.result()
        self.assertEqual('insufficient_evidence', result['verdict'])
        self.assertNotIn('STABLE_EXPOSURE_SHORT', self.codes(result))
        self.assertNotIn('ENTRY_EARLY', self.codes(result))

    def test_timeline_estimate_does_not_become_precise_actual_exposure(self):
        for key, time in [('stable_start', 2), ('stable_end', 5)]:
            self.event['visual'][key] = self.anchor(time, 'timeline', 'timeline')
        self.event['timing_rules']['min_stable_s'] = 100
        result = self.result()
        self.assertEqual(3, result['phase_timing']['declared_stable_duration_seconds'])
        self.assertIsNone(result['phase_timing']['stable_duration_range_seconds'])
        self.assertNotIn('STABLE_EXPOSURE_SHORT', self.codes(result))

    def test_unverified_entry_still_needs_review_when_stable_measurement_passes(self):
        self.event['visual']['start'] = self.anchor(0, 'timeline', 'timeline')
        result = self.result()
        self.assertTrue(result['phase_timing']['minimum_satisfied'])
        self.assertEqual('insufficient_evidence', result['verdict'])
        self.assertIn('PHASE_TIME_UNVERIFIED', self.codes(result))

    def test_policy_without_frozen_hash_cannot_confirm_a_violation(self):
        next(e for e in self.data['evidence'] if e['id'] == 'policy').pop('sha256')
        self.event['timing_rules']['min_stable_s'] = 100
        result = self.result()
        self.assertIn('STABLE_POLICY_UNVERIFIED', self.codes(result))
        self.assertNotIn('STABLE_EXPOSURE_SHORT', self.codes(result))

    def test_changed_stability_record_stays_unverified(self):
        next(e for e in self.data['evidence'] if e['id'] == 'stable-record')['sha256'] = '0' * 64
        result = self.result()
        self.assertIn('STABLE_MEASUREMENT_UNVERIFIED', self.codes(result))

    def test_unverified_exit_phase_requires_manual_confirmation(self):
        self.event['visual']['exit_start'] = self.anchor(5, 'timeline', 'timeline')
        self.assertIn('PHASE_TIME_UNVERIFIED', self.codes(self.result()))
        self.event['visual']['exit_start'] = None
        self.assertIn('PHASE_TIME_MISSING', self.codes(self.result()))

    def test_unknown_first_readability_is_not_replaced_with_arrival(self):
        self.event['visual']['readable'] = None
        result = self.result()
        self.assertIn('PHASE_TIME_MISSING', self.codes(result))
        self.assertIsNone(result['phase_timing']['stable_readable_duration_range_seconds'])
        for key in ['stable_start', 'stable_end', 'exit_start']:
            self.event['visual'].pop(key)
        self.event['timing_rules'].pop('min_stable_s')
        self.assertIn('PHASE_TIME_MISSING', self.codes(self.result()))

    def test_single_frame_without_stability_record_is_insufficient(self):
        self.event['visual']['stable_evidence_ids'] = ['frame-2']
        result = self.result()
        self.assertIn('STABLE_MEASUREMENT_UNVERIFIED', self.codes(result))

    def test_index_only_does_not_confirm_stable_actual_pixels(self):
        self.event['visual']['availability'] = 'index_only'
        self.event['timing_rules']['min_stable_s'] = 100
        self.assertEqual('insufficient_evidence', self.result()['verdict'])

    def test_different_coordinates_are_not_subtracted(self):
        self.event['visual']['stable_end']['basis'] = 'other-version'
        result = self.result()
        self.assertIn('PHASE_BASIS_CONFLICT', self.codes(result))
        self.assertIsNone(result['phase_timing']['declared_stable_duration_seconds'])

    def test_conflicting_phase_order_requests_confirmation(self):
        self.event['visual'].update(stable_start=self.anchor(5), stable_end=self.anchor(2))
        result = self.result()
        self.assertIn('PHASE_ORDER_CONFLICT', self.codes(result))
        self.assertNotEqual('confirmed_error', result['verdict'])

    def test_early_complete_exit_against_explicit_requirement(self):
        self.event['speech']['end'] = self.anchor(7, 'human_annotation', 'speech')
        self.event['timing_rules']['exit_early_s'] = 0
        self.assertIn('EXIT_EARLY', self.codes(self.result()))

    def test_normal_fade_before_speech_end_is_not_early_complete_exit(self):
        self.event['timing_rules'].update(exit_early_s=0, exit_lag_s=0)
        self.assertEqual('consistent', self.result()['verdict'])

    def test_late_exit_detection_is_preserved(self):
        self.event['visual']['exit'] = self.anchor(7)
        self.event['timing_rules']['exit_lag_s'] = 0
        self.assertIn('CARD_STALE', self.codes(self.result()))

    def test_visual_measurement_remains_separate_from_uncertain_asr(self):
        self.event['speech']['content_quality'] = 'uncertain'
        self.event['speech']['cue'] = self.anchor(1, 'asr', 'speech')
        self.event['timing_rules']['entry_lead_s'] = 0
        result = self.result()
        self.assertEqual([3, 3], result['phase_timing']['stable_duration_range_seconds'])
        entry = next(f for f in result['findings'] if f['code'] == 'ENTRY_EARLY')
        self.assertEqual('suspected_issue', entry['status'])
        self.assertTrue(all(o['precise_offset_seconds'] is None for o in result['timing_offsets']))

    def test_old_inputs_keep_existing_behavior(self):
        for key in ['stable_start', 'stable_end', 'exit_start', 'stable_evidence_ids']:
            self.event['visual'].pop(key)
        self.event['timing_rules'].pop('min_stable_s')
        self.event['timing_rules']['readable_lead_s'] = 0
        result = self.result()
        self.assertEqual('consistent', result['verdict'])
        self.assertNotIn('phase_timing', result)

    def test_unreadable_part_of_stable_interval_does_not_count_as_reading_time(self):
        self.event['visual']['readable'] = self.anchor(4)
        self.event['timing_rules']['min_stable_s'] = 2
        result = self.result()
        self.assertEqual([3, 3], result['phase_timing']['stable_duration_range_seconds'])
        self.assertEqual([1, 1], result['phase_timing']['stable_readable_duration_range_seconds'])
        self.assertIn('STABLE_EXPOSURE_SHORT', self.codes(result))

    def test_reasonable_context_preview_is_not_automatically_an_error(self):
        self.event['visual']['readable'] = self.anchor(.5)
        self.assertEqual('consistent', self.result()['verdict'])

    def test_invalid_values_and_references_are_rejected(self):
        for minimum in [-1, True, float('nan')]:
            with self.subTest(minimum=minimum):
                self.event['timing_rules']['min_stable_s'] = minimum
                with self.assertRaises(qa.QAError):
                    qa.validate(self.data)
        self.event['timing_rules']['min_stable_s'] = 1
        self.event['visual']['stable_evidence_ids'] = ['missing']
        with self.assertRaises(qa.QAError):
            qa.validate(self.data)

    def test_synthetic_phase_replay_without_guessed_readability_or_threshold(self):
        history = json.loads((PACKAGE / 'tests/synthetic_phases.json').read_text(encoding='utf-8'))
        for row in history['cases']:
            with self.subTest(case=row['id']):
                data = copy.deepcopy(self.data)
                event = data['events'][0]
                event['visual'].update(start=self.anchor(row['entry'], 'timeline', 'timeline'), readable=None,
                    stable_start=self.anchor(row['stable_start'], 'timeline', 'timeline'),
                    stable_end=self.anchor(row['exit'], 'timeline', 'timeline'), exit_start=None,
                    exit=self.anchor(row['exit'], 'timeline', 'timeline'))
                event['timing_rules']['min_stable_s'] = None
                result = qa.audit(data, self.project, [self.proof])['events'][0]
                self.assertAlmostEqual(row['stable_frames'] / history['fps'], result['phase_timing']['declared_stable_duration_seconds'], places=7)
                self.assertEqual('insufficient_evidence', result['verdict'])
                self.assertIsNone(result['phase_timing']['times']['readable'])

    def test_cli_is_read_only_and_phase_report_is_present(self):
        source = self.home / 'input.json'
        source.write_text(json.dumps(self.data), encoding='utf-8')
        before = {str(p): sha(p) for p in self.home.rglob('*') if p.is_file()}
        run = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(PACKAGE / 'scripts/semantic_qa.py'),
                              '--root', str(self.project), '--evidence-root', str(self.proof), '--input', str(source)],
                             capture_output=True, encoding='utf-8')
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        self.assertIn('phase_timing', json.loads(run.stdout)['events'][0])
        self.assertEqual(before, {str(p): sha(p) for p in self.home.rglob('*') if p.is_file()})


if __name__ == '__main__':
    unittest.main()

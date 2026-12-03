"""Check samples, shared reads, and conservative direct mapping."""

from array import array
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import audio_tools as audio
from media_guard import find_media_tool
from voice_io import VoiceError, digest


@unittest.skipUnless(find_media_tool('ffmpeg') and find_media_tool('ffprobe'), '需要 FFmpeg 与 FFprobe')
class VoiceoverBatchTests(unittest.TestCase):
    def test_output_claim_must_succeed_even_after_freshness_check(self):
        self.out.mkdir()
        (self.out / 'existing.txt').write_text('keep', encoding='utf-8')
        stage = self.home / 'stage'
        stage.mkdir()
        with patch.object(audio, 'fresh_output', return_value=self.out):
            with self.assertRaises(FileExistsError):
                audio.publish(stage, self.root, self.out, 'batch.json', {})
        self.assertEqual('keep', (self.out / 'existing.txt').read_text(encoding='utf-8'))
        self.assertFalse((self.out / 'batch.json').exists())

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='voice-batch-')
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        self.root = self.home / 'project'
        self.out = self.home / 'batch'
        self.root.mkdir()
        self.before = self.root / 'v04.wav'
        self.after = self.root / 'v03.wav'
        rate = 8000
        frames = array('h', (int((i * 137) % 4580 - 2290) for i in range(rate * 3)))
        self.make_wave(self.before, frames)
        self.make_wave(self.after, frames[:rate] + frames[rate * 3 // 2:])
        note = self.root / 'map.txt'
        note.write_text('从上一个版本删除 1.0–1.5 秒。', encoding='utf-8')
        self.plan = {
            'schema_version': '1.0',
            'sources': [self.source('old', self.before, 'V04'), self.source('new', self.after, 'v03')],
            'evidence': [{'id': 'edit', 'kind': 'edit_record', 'path': note.name, 'sha256': digest(note)}],
            'mappings': [{'id': 'map', 'from_id': 'old', 'to_id': 'new', 'evidence_id': 'edit',
                          'segments': [self.copy(0, 1, 0, 1), self.copy(1.5, 3, 1, 2.5)]}],
        }

    @staticmethod
    def make_wave(path, frames):
        with wave.open(str(path), 'wb') as stream:
            stream.setparams((1, 2, 8000, 0, 'NONE', ''))
            stream.writeframes(frames.tobytes())

    @staticmethod
    def source(id_, path, version):
        return dict(id=id_, path=path.name, version=version, basis=version+' 秒', sha256=digest(path))

    @staticmethod
    def copy(a, b, c, d, relation='copy'):
        return dict(source_start=a, source_end=b, target_start=c, target_end=d, relation=relation)

    @staticmethod
    def request(start, end, **options):
        return dict(id='locus', source_id='old', target_id='new', start=start, end=end, **options)

    def run_batch(self):
        return audio.batch(self.root, self.plan, self.out)

    def test_batch_and_single_have_same_pcm_and_measurements(self):
        self.plan['sources'] = self.plan['sources'][:1]
        self.plan['mappings'] = []
        self.plan['windows'] = [dict(id='w1', source_id='old', start=.125, end=.42, preview=True, seam_at=.25),
                                dict(id='w2', source_id='old', start=2.125, end=2.47, preview=True)]
        result = self.run_batch()
        self.assertEqual(result['read_counts'], {'source_hash_passes': 2, 'source_hash_bytes': self.before.stat().st_size * 2,
                                                 'source_probes': 1, 'source_decode_calls': 2, 'preview_probes': 2})
        for index, item in enumerate(result['windows']):
            options = self.plan['windows'][index]
            old = audio.inspect(self.root, self.before, 'V04', 'V04 秒', options['start'], options['end'],
                                self.home / f'single-{index}', True, seam_at=options.get('seam_at'))
            self.assertEqual(item['measurements'], old['measurements'])
            self.assertEqual(item['preview']['sha256'], old['preview']['sha256'])

    def test_two_aliases_share_media_binding(self):
        self.plan['sources'][1] = {**self.plan['sources'][0], 'id': 'also'}
        self.plan['mappings'] = []
        self.plan['windows'] = [dict(id='first', source_id='old', start=.1, end=.25),
                                dict(id='second', source_id='also', start=.3, end=.4)]
        result = self.run_batch()
        self.assertEqual(result['read_counts']['source_hash_passes'], 2)
        self.assertEqual(result['read_counts']['source_probes'], 1)
        self.assertTrue(all(item['status'] == 'measured' for item in result['windows']))

    def test_wrong_version_does_not_block_unrelated_measurement(self):
        self.plan['sources'][1]['sha256'] = 'e' * 64
        self.plan['pairs'] = [self.request(.2, .5)]
        self.plan['windows'] = [dict(id='ok', source_id='old', start=.1, end=.3)]
        result = self.run_batch()
        self.assertEqual(result['status'], 'review_required')
        self.assertIn('哈希不一致', result['source_identity']['new']['error'])
        self.assertEqual(result['pairs'][0]['mapping_status'], 'source_unverified')
        self.assertEqual(result['windows'][0]['status'], 'measured')
        self.assertFalse((self.out / 'pairs').exists())

    def test_same_path_conflicting_declarations_never_sample(self):
        self.plan['sources'][1] = {**self.plan['sources'][0], 'id': 'new', 'version': 'wrong'}
        self.plan['pairs'] = [self.request(.2, .5)]
        result = self.run_batch()
        self.assertEqual(result['read_counts']['source_hash_passes'], 0)
        self.assertTrue(all(item['status'] == 'version_conflict' for item in result['source_identity'].values()))

    def test_forward_copy_and_reverse_followup_across_deletion_offset(self):
        self.plan['preview_pcm'] = 'pcm_s24le'
        self.plan['pairs'] = [self.request(1.75, 2.125)]
        self.plan['followups'] = [dict(id='reverse', source_id='new', target_id='old', start=1.25, end=1.625)]
        result = self.run_batch()
        pair = result['pairs'][0]
        self.assertEqual(pair['time_window'], [1.25, 1.625])
        self.assertTrue(pair['same_decoded_f32le'])
        with wave.open(pair['B']['preview']['path'], 'rb') as preview:
            self.assertEqual(preview.getsampwidth(), 3)
        followup = result['followups'][0]
        self.assertEqual(followup['time_window'], [1.75, 2.125])
        self.assertEqual(followup['version'], 'V04')
        self.assertEqual(followup['status'], 'pending')
        self.assertTrue(followup['human_relisten_required'])

    def test_explicit_pair_spanning_an_edit_remains_two_native_lengths(self):
        self.plan['pairs'] = [self.request(.75, 1.75, target_window=dict(start=.75, end=1.25, evidence_id='edit'))]
        row = self.run_batch()['pairs'][0]
        self.assertEqual(row['mapping_status'], 'explicit_paired_windows')
        self.assertEqual(row['A']['measurements']['decoded_frames'], 8000)
        self.assertEqual(row['B']['measurements']['decoded_frames'], 4000)
        self.assertFalse(row['same_decoded_f32le'])

    def test_explicit_target_conflicts_with_known_copy_anchor(self):
        self.plan['pairs'] = [self.request(.75, 1.75, target_window=dict(start=.72, end=1.25, evidence_id='edit'))]
        row = self.run_batch()['pairs'][0]
        self.assertEqual(row['mapping_status'], 'paired_window_conflict')
        self.assertIsNone(row['time_window'])
        self.assertFalse((self.out / 'pairs').exists())

    def test_gap_is_not_linearized(self):
        self.plan['pairs'] = [self.request(.75, 1.75)]
        self.plan['followups'] = [self.request(1.1, 1.2)]
        result = self.run_batch()
        row = result['pairs'][0]
        self.assertEqual(row['mapping_status'], 'partial_or_deleted')
        self.assertEqual(len(row['mapped_intervals']), 2)
        self.assertIsNone(row['time_window'])
        historical = result['followups'][0]
        self.assertEqual(historical['origin']['time_window'], [1.1, 1.2])
        self.assertEqual(historical['mapping_status'], 'not_present')
        self.assertFalse((self.out / 'pairs').exists())

    def test_contiguous_copy_segments_share_one_reliable_window(self):
        self.plan['mappings'][0]['segments'] = [self.copy(0, .5, 0, .5), self.copy(.5, 1, .5, 1)]
        self.plan['followups'] = [self.request(.25, .75, precision='approximate')]
        row = self.run_batch()['followups'][0]
        self.assertEqual(row['location_status'], 'located')
        self.assertEqual(row['time_window'], [.25, .75])
        self.assertEqual(row['precision'], 'approximate')

    def test_crossfade_and_target_insertion_stay_pending(self):
        self.plan['mappings'][0]['segments'] = [self.copy(0, .5, 0, .5, 'crossfade'),
                                                 self.copy(.5, 1, .5, 1), self.copy(1, 1.5, 1.25, 1.75)]
        self.plan['followups'] = [
            {**self.request(.1, .2), 'id': 'fade'},
            {**self.request(.75, 1.25), 'id': 'insertion'},
        ]
        result = self.run_batch()['followups']
        self.assertEqual([row['mapping_status'] for row in result], ['ambiguous_crossfade', 'discontinuous_mapping'])
        self.assertTrue(all(row['time_window'] is None for row in result))

    def test_duplicate_direct_mappings_do_not_pick_latest(self):
        self.plan['mappings'].append({**self.plan['mappings'][0], 'id': 'other'})
        self.plan['followups'] = [self.request(.2, .4)]
        row = self.run_batch()['followups'][0]
        self.assertEqual(row['mapping_status'], 'conflicting_mappings')
        self.assertEqual(row['mapping_ids'], ['map', 'other'])

    def test_missing_mapping_keeps_original_location(self):
        self.plan['mappings'] = []
        self.plan['followups'] = [self.request(.2, .4)]
        row = self.run_batch()['followups'][0]
        self.assertEqual(row['mapping_status'], 'missing_direct_mapping')
        self.assertEqual(row['origin']['time_window'], [.2, .4])
        self.assertIsNone(row['time_window'])

    def test_changed_evidence_blocks_the_pair(self):
        (self.root / 'map.txt').write_text('替换过的证据', encoding='utf-8')
        self.plan['pairs'] = [self.request(.2, .4)]
        result = self.run_batch()
        self.assertEqual(result['pairs'][0]['mapping_status'], 'unverified_mapping')
        self.assertEqual(result['read_counts']['source_decode_calls'], 0)

    def test_missing_source_keeps_pending_and_makes_no_previews(self):
        self.plan['sources'][0]['path'] = 'lost.wav'
        self.plan['followups'] = [self.request(.2, .4)]
        result = self.run_batch()
        self.assertEqual(result['followups'][0]['mapping_status'], 'source_unverified')
        self.assertEqual(result['followups'][0]['origin']['time_window'], [.2, .4])
        self.assertEqual(len(list(self.out.iterdir())), 1)

    def test_conflicting_basis_or_unknown_old_location_stay_pending(self):
        self.plan['followups'] = [self.request(.2, .4, basis='章节秒'),
                                  {**self.request(None, None), 'id': 'unknown'}]
        result = self.run_batch()['followups']
        self.assertEqual([row['mapping_status'] for row in result], ['basis_conflict', 'unknown_source_time'])

    def test_out_of_bounds_window_leaves_other_results_available(self):
        self.plan['windows'] = [dict(id='outside', source_id='old', start=2.8, end=3.5, preview=True),
                                dict(id='normal', source_id='new', start=.1, end=.3, preview=True)]
        result = self.run_batch()
        self.assertEqual([row['status'] for row in result['windows']], ['pending', 'measured'])
        self.assertFalse((self.out / 'windows' / '001.wav').exists())
        self.assertTrue((self.out / 'windows' / '002.wav').is_file())

    def test_post_run_identity_failure_does_not_publish_partial_results(self):
        self.plan['pairs'] = [self.request(.2, .4)]
        with patch.object(audio.BoundAudio, 'assert_unchanged', side_effect=VoiceError('source changed')):
            with self.assertRaisesRegex(VoiceError, 'source changed'):
                self.run_batch()
        self.assertFalse(self.out.exists())

    def test_preexisting_output_is_protected(self):
        self.plan['pairs'] = [self.request(.2, .4)]
        self.out.mkdir()
        locked = self.out / 'retained.txt'
        locked.write_text('retained', encoding='utf-8')
        with self.assertRaises(VoiceError):
            self.run_batch()
        self.assertEqual(list(self.out.iterdir()), [locked])


if __name__ == '__main__':
    unittest.main()

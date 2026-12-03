"""All-frame protection controls. Known media, never independent blind-test claims."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from PIL import Image, ImageDraw

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'scripts'))
import regression as qa
import protected_scan as scan
from media_guard import find_media_tool
from visual_io import VisualError


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def command(args):
    subprocess.run(args, capture_output=True, check=True, timeout=60)


def write_mapped_fixture(project, ffmpeg, name, frame_ids, blip=None):
    folder = project / name
    folder.mkdir()
    tones = []
    for index, frame_id in enumerate(frame_ids):
        color = (20 + frame_id * 4, 70, 105) if frame_id >= 0 else (220, -30 * frame_id, 35)
        image = Image.new('RGB', (96, 64), color)
        if index == blip:
            ImageDraw.Draw(image).rectangle((70, 40, 71, 41), fill='black')
        image.save(folder / f'{index:03d}.png')
        tones.append(struct.pack('<h', 150 + 50 * frame_id) * 1000)
    audio = folder / 'audio.wav'
    with wave.open(str(audio), 'wb') as writer:
        writer.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        writer.writeframes(b''.join(tones))
    command([ffmpeg, '-v', 'error', '-nostdin', '-framerate', '8', '-i', str(folder / '%03d.png'),
             '-i', str(audio), '-c:v', 'ffv1', '-pix_fmt', 'bgr0', '-c:a', 'pcm_s16le',
             '-n', str(project / (name + '.mkv'))])


def segment(relation, source=(None, None), target=(None, None)):
    return {'relation': relation, 'source_start': source[0], 'source_end': source[1],
            'target_start': target[0], 'target_end': target[1]}


class ProtectedScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not find_media_tool('ffmpeg') or not find_media_tool('ffprobe'):
            raise unittest.SkipTest('需要本机 FFmpeg 和 FFprobe')
        cache = PACKAGE / 'tests/.cache'
        cache.mkdir(exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(dir=cache)
        cls.home = Path(cls.temporary.name)
        cls.project = cls.home / 'project'
        cls.proof = cls.home / 'proof'
        cls.project.mkdir()
        cls.proof.mkdir()
        tool = find_media_tool('ffmpeg')
        for name in ['before', 'allowed', 'blip', 'boundary', 'tail']:
            folder = cls.project / (name + '-frames')
            folder.mkdir()
            for index in range(48):
                image = Image.new('RGB', (96, 64), (180, 190, 200))
                draw = ImageDraw.Draw(image)
                draw.rectangle((8, 20, 30, 35), fill='blue')
                if name != 'before' and 16 <= index < 32:
                    draw.rectangle((8, 20, 30, 35), fill='red')
                if name == 'blip' and index == 23:
                    draw.rectangle((70, 40, 71, 41), fill='black')
                if name == 'boundary' and index in [15, 32]:
                    draw.rectangle((12, 25, 13, 26), fill='black')
                if name == 'tail' and index == 47:
                    draw.rectangle((12, 25, 13, 26), fill='black')
                image.save(folder / (str(index).zfill(3) + '.png'))
            command([tool, '-v', 'error', '-nostdin', '-framerate', '8', '-i', str(folder / '%03d.png'),
                     '-an', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', '-n', str(cls.project / (name + '.mkv'))])
        command([tool, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=60:duration=20',
                 '-an', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', '-n', str(cls.project / 'long.mkv')])
        for name, offset in [('origin2', '2'), ('origin5', '5')]:
            command([tool, '-v', 'error', '-nostdin', '-i', str(cls.project / 'before.mkv'), '-c:v', 'copy',
                     '-output_ts_offset', offset, '-avoid_negative_ts', 'disabled', '-n', str(cls.project / (name + '.mkv'))])
        for name, color in [('color709', 'bt709'), ('color601', 'smpte170m')]:
            command([tool, '-v', 'error', '-nostdin', '-i', str(cls.project / 'before.mkv'), '-c:v', 'ffv1',
                     '-pix_fmt', 'yuv420p', '-colorspace', color, '-n', str(cls.project / (name + '.mkv'))])
        command([tool, '-v', 'error', '-nostdin', '-i', str(cls.project / 'before.mkv'),
                 '-vf', r'settb=expr=1/1000,setpts=if(lt(N\,3)\,N*125\,(N*2-3)*125)',
                 '-enc_time_base', '1/1000', '-frames:v', '8', '-fps_mode', 'passthrough',
                 '-an', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', '-n', str(cls.project / 'vfr.mkv')])
        for name, quality in [('encoded18', '18'), ('encoded36', '36')]:
            command([tool, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=8:duration=2',
                     '-an', '-c:v', 'libx264', '-qp', quality, '-pix_fmt', 'yuv420p', '-n', str(cls.project / (name + '.mkv'))])
        frame_ids = [*range(8), -1, -2, *range(8, 16), *range(22, 32),
                     -3, -4, -5, *range(34, 48)]
        write_mapped_fixture(cls.project, tool, 'piece-before', range(48))
        write_mapped_fixture(cls.project, tool, 'piece-after', frame_ids)
        write_mapped_fixture(cls.project, tool, 'piece-blip', frame_ids, blip=23)
        (cls.proof / 'piecewise.txt').write_text(
            '合成控制。按帧号插入两段、删除两段，其余对应区间的像素和音频样本应保持。', encoding='utf-8')
        (cls.proof / 'task.txt').write_text('控制样本。只允许左半画面在 [2,4) 秒变化，右半全程及修改前后左区保持原样。', encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.number = 0
        self.output = self.home / self._testMethodName

    def check(self, rect=None, start=0, end=6, mode='stream_exact', check_id='protected'):
        return {'id': check_id, 'role': 'protected', 'rect': rect or [48, 0, 48, 64],
                'start': start, 'end': end, 'sampling': {'mode': mode, 'times': []}, 'objective': 'same',
                'reference': None, 'continuity': None, 'semantic_goal': None,
                'tolerance': {'space': 'rgba', 'pixel_delta': 0, 'max_changed_fraction': 0, 'max_mae': 0,
                              'reason': '无损控制样本，明确要求保护解码像素，不作为有损通用门限'}}

    def plan(self, after='allowed', before='before', checks=None):
        task = self.proof / 'task.txt'
        return {'schema_version': '1.0',
                'before': {'path': str(self.project / (before + '.mkv')), 'version': before, 'sha256': sha(self.project / (before + '.mkv'))},
                'after': {'path': str(self.project / (after + '.mkv')), 'version': after, 'sha256': sha(self.project / (after + '.mkv'))},
                'task': {'path': str(task), 'sha256': sha(task), 'excerpt': task.read_text(encoding='utf-8')},
                'alignment': {'method': 'same_timeline', 'offset_seconds': 0, 'tolerance_seconds': 0.000001, 'evidence': None},
                'checks': checks or [self.check()], 'technical': {'protect': ['width', 'height'], 'duration_tolerance_seconds': 0},
                'audio': {'mode': 'off', 'start': None, 'end': None}}

    def run_plan(self, plan):
        self.number += 1
        return qa.compare(plan, self.project, [self.proof], self.output / str(self.number))

    def piecewise_plan(self, checks, after='piece-after'):
        request = self.plan(after, 'piece-before', checks)
        proof = self.proof / 'piecewise.txt'
        evidence = {'path': str(proof), 'sha256': sha(proof), 'excerpt': proof.read_text(encoding='utf-8')}
        request['task'] = evidence
        request['alignment'] = {'method': 'piecewise', 'tolerance_seconds': 0.000001, 'evidence': evidence,
                                'segments': [
            segment('copy', (0, 1), (0, 1)),
            segment('inserted', target=(1, 1.25)),
            segment('copy', (1, 2), (1.25, 2.25)),
            segment('deleted', (2, 2.75)),
            segment('copy', (2.75, 4), (2.25, 3.5)),
            segment('inserted', target=(3.5, 3.875)),
            segment('deleted', (4, 4.25)),
            segment('copy', (4.25, 6), (3.875, 5.625)),
        ]}
        return request

    def test_piecewise_multiple_edits_match_separate_fixed_runs(self):
        checks = [self.check(start=0, end=1, check_id='opening'),
                  self.check(start=1, end=2, mode='all_frames', check_id='after-insert'),
                  self.check(start=2.75, end=4, check_id='after-delete'),
                  self.check(start=4.25, end=6, mode='times', check_id='tail')]
        checks[-1]['sampling']['times'] = [4.25, 5.875]
        plan = self.piecewise_plan(checks)
        merged = self.run_plan(plan)
        self.assertTrue(merged['numeric_constraints_satisfied'])
        self.assertEqual(['copy', 'inserted', 'copy', 'deleted', 'copy', 'inserted', 'deleted', 'copy'],
                         [row['relation'] for row in merged['alignment']['segments']])
        for check, result, offset in zip(checks, merged['checks'], (0, .25, -.5, -.375), strict=True):
            separate = copy.deepcopy(plan)
            separate['checks'] = [check]
            separate['alignment'] = {'method': 'fixed_offset', 'offset_seconds': offset,
                                     'tolerance_seconds': 0.000001, 'evidence': plan['alignment']['evidence']}
            old = self.run_plan(separate)['checks'][0]
            with self.subTest(check=check['id']):
                for key in ('status', 'result', 'frames', 'mismatch_frames', 'coverage'):
                    self.assertEqual(old[key], result[key])
                self.assertEqual(offset, result['time_mapping']['offset_seconds'])

    def test_piecewise_detects_actual_change_in_a_mapped_guard(self):
        check = self.check(start=2.75, end=4)
        report = self.run_plan(self.piecewise_plan([check], after='piece-blip'))
        self.assertEqual([5], report['checks'][0]['mismatch_frames'])
        self.assertEqual('suspected_anomaly', report['checks'][0]['status'])
        self.assertFalse(report['numeric_constraints_satisfied'])

    def test_piecewise_wrong_offset_is_not_rescued_by_search(self):
        plan = self.piecewise_plan([self.check(start=1, end=2)])
        plan['alignment']['segments'] = [segment('copy', (1, 2), (1.375, 2.375))]
        result = self.run_plan(plan)
        self.assertEqual('suspected_anomaly', result['checks'][0]['status'])
        self.assertEqual(.375, result['checks'][0]['time_mapping']['offset_seconds'])
        self.assertEqual(list(range(8)), result['checks'][0]['mismatch_frames'])
        self.assertFalse(result['numeric_constraints_satisfied'])

    def test_piecewise_missing_deleted_and_uncertain_remain_distinct(self):
        checks = [self.check(start=0, end=1, check_id='unmapped'),
                  self.check(start=2, end=2.5, check_id='deleted'),
                  self.check(start=4.25, end=5, check_id='uncertain'),
                  self.check(start=2.75, end=3, check_id='known')]
        plan = self.piecewise_plan(checks)
        rows = plan['alignment']['segments']
        rows.pop(0)
        rows[-1]['relation'] = 'unresolved'
        report = self.run_plan(plan)
        for result, mapping in zip(report['checks'][:3], ('unmapped', 'deleted', 'unresolved'), strict=True):
            self.assertEqual('not_comparable', result['status'])
            self.assertEqual(mapping, result['time_mapping']['status'])
            self.assertEqual([], result['frames'])
        self.assertEqual('verified', report['checks'][3]['status'])
        self.assertFalse(report['numeric_constraints_satisfied'])

    def test_piecewise_crossing_segments_or_gaps_does_not_get_partial_pass(self):
        checks = [self.check(start=.5, end=1.5, check_id='across-new-only'),
                  self.check(start=1.5, end=3, check_id='across-deletion')]
        report = self.run_plan(self.piecewise_plan(checks))
        self.assertFalse(report['numeric_constraints_satisfied'])
        for result in report['checks']:
            self.assertEqual('not_comparable', result['status'])
            self.assertEqual('crosses_boundaries', result['time_mapping']['status'])
            self.assertEqual([], result['frames'])

    def test_piecewise_bad_evidence_does_not_start_media_comparison(self):
        plan = self.piecewise_plan([self.check(start=0, end=1)])
        plan['alignment']['evidence'] = {**plan['alignment']['evidence'], 'sha256': '0' * 64}
        result = self.run_plan(plan)
        self.assertFalse(result['alignment']['usable_for_pixel_comparison'])
        self.assertEqual('not_comparable', result['checks'][0]['status'])
        self.assertEqual([], result['checks'][0]['frames'])
        self.assertFalse(result['numeric_constraints_satisfied'])

    def test_piecewise_rejects_overlaps_in_either_media(self):
        bad = [
            [segment('copy', (0, 2), (0, 2)), segment('deleted', (1, 2))],
            [segment('copy', (0, 2), (0, 2)), segment('inserted', target=(1, 2))],
        ]
        for rows in bad:
            with self.subTest(rows=rows), self.assertRaisesRegex(VisualError, '重叠'):
                plan = self.piecewise_plan([self.check(start=0, end=1)])
                plan['alignment']['segments'] = rows
                qa.validate(plan)

    def test_piecewise_rejects_missing_evidence_invalid_intervals_and_nonunit_speed(self):
        bad = [
            (segment('copy', (0, 1), (0, 2)), '需等长'),
            (segment('copy', (1, 1), (2, 2)), '正时长'),
            (segment('inserted', (0, 1), (0, 1)), '只能有新版'),
            (segment('deleted', (0, 1), (0, 1)), '只能有旧版'),
            (segment('unresolved'), '至少需要一侧'),
        ]
        for row, reason in bad:
            with self.subTest(row=row), self.assertRaisesRegex(VisualError, reason):
                plan = self.piecewise_plan([self.check(start=0, end=1)])
                plan['alignment']['segments'] = [row]
                qa.validate(plan)
        plan = self.piecewise_plan([self.check(start=0, end=1)])
        plan['alignment']['evidence'] = None
        with self.assertRaisesRegex(VisualError, '需要实际工程映射证据'):
            qa.validate(plan)

    def test_piecewise_audio_uses_its_own_mapped_segment(self):
        plan = self.piecewise_plan([self.check(start=2.75, end=3)])
        plan['audio'] = {'mode': 'decoded_exact', 'start': 1.25, 'end': 1.75}
        result = self.run_plan(plan)
        self.assertTrue(result['numeric_constraints_satisfied'], result['audio'])
        self.assertEqual(-.5, result['checks'][0]['time_mapping']['offset_seconds'])
        self.assertEqual(.25, result['audio']['time_mapping']['offset_seconds'])
        self.assertEqual('same_decoded_samples', result['audio']['result'])

    def test_piecewise_whole_audio_requires_explicit_single_segment(self):
        plan = self.piecewise_plan([self.check(start=0, end=1)])
        plan['audio'] = {'mode': 'decoded_exact', 'start': None, 'end': None}
        result = self.run_plan(plan)
        self.assertEqual('not_comparable', result['audio']['status'])
        self.assertFalse(result['numeric_constraints_satisfied'])

    def test_piecewise_is_not_a_static_image_alignment(self):
        plan = self.piecewise_plan([self.check(start=0, end=0, mode='image')])
        with self.assertRaisesRegex(VisualError, '静态图不使用分段'):
            qa.validate(plan)

    def test_protected_area_checks_every_frame_while_target_changes(self):
        target = self.check([0, 0, 48, 64], 2, 4, 'all_frames', 'target')
        target.update(role='target', objective='changed')
        result = self.run_plan(self.plan(checks=[target, self.check()]))
        self.assertTrue(result['numeric_constraints_satisfied'])
        self.assertEqual(48, result['checks'][1]['coverage']['decoded_pairs'])
        self.assertEqual([], result['checks'][1]['mismatch_frames'])

    def test_one_frame_small_residue_is_detected(self):
        result = self.run_plan(self.plan('blip'))
        self.assertEqual([23], result['checks'][0]['mismatch_frames'])
        self.assertEqual('suspected_anomaly', result['checks'][0]['status'])
        self.assertFalse(result['numeric_constraints_satisfied'])

    def test_sparse_samples_can_miss_the_same_blip_without_claiming_full_coverage(self):
        check = self.check(mode='times')
        check['sampling']['times'] = [0, 2, 5.875]
        result = self.run_plan(self.plan('blip', checks=[check]))
        self.assertEqual('verified', result['checks'][0]['status'])
        self.assertFalse(result['checks'][0]['coverage']['whole_requested_interval'])

    def test_explicit_adjacent_guards_catch_both_sides_of_edit(self):
        checks = [self.check([0, 0, 48, 64], 15/8, 2, check_id='entry-guard'),
                  self.check([0, 0, 48, 64], 4, 33/8, check_id='exit-guard')]
        result = self.run_plan(self.plan('boundary', checks=checks))
        self.assertEqual([[0], [0]], [row['mismatch_frames'] for row in result['checks']])
        self.assertEqual([1.875, 4.0], [row['frames'][0]['before_pts'] for row in result['checks']])

    def test_normal_edit_at_exclusive_endpoint_is_not_wrongly_in_guard(self):
        checks = [self.check([0, 0, 48, 64], 15/8, 2, check_id='entry-guard'),
                  self.check([0, 0, 48, 64], 4, 33/8, check_id='exit-guard')]
        self.assertTrue(self.run_plan(self.plan('allowed', checks=checks))['numeric_constraints_satisfied'])

    def test_last_frame_reappearance_is_included(self):
        result = self.run_plan(self.plan('tail', checks=[self.check([0, 0, 48, 64], 4, 6)]))
        self.assertEqual(5.875, result['checks'][0]['frames'][-1]['before_pts'])
        self.assertEqual([15], result['checks'][0]['mismatch_frames'])

    def test_long_interval_over_old_frame_cap_has_complete_new_coverage(self):
        check = self.check([0, 0, 96, 64], 0, 20)
        result = self.run_plan(self.plan('long', 'long', [check]))
        self.assertEqual(1200, result['checks'][0]['coverage']['decoded_pairs'])
        self.assertTrue(result['checks'][0]['coverage']['whole_requested_interval'])
        legacy = copy.deepcopy(check)
        legacy['sampling']['mode'] = 'all_frames'
        old = self.run_plan(self.plan('long', 'long', [legacy]))
        self.assertEqual('not_comparable', old['checks'][0]['status'])

    def test_chunk_join_does_not_drop_or_duplicate_a_frame(self):
        with patch.object(scan, 'CHUNK_SECONDS', 23/8):
            result = self.run_plan(self.plan('blip'))
        frames = result['checks'][0]['frames']
        self.assertEqual(48, len(frames))
        self.assertEqual(48, len({frame['before_pts'] for frame in frames}))
        self.assertEqual([23], result['checks'][0]['mismatch_frames'])

    def test_nonzero_origins_use_relative_video_coordinates(self):
        result = self.run_plan(self.plan('origin5', 'origin2'))
        self.assertTrue(result['numeric_constraints_satisfied'])
        self.assertEqual('2', result['checks'][0]['frames'][0]['before_source_pts']['exact_seconds'])
        self.assertEqual('5', result['checks'][0]['frames'][0]['after_source_pts']['exact_seconds'])

    def test_vfr_uses_actual_source_pts_and_static_frames_are_valid(self):
        check = self.check([0, 0, 96, 64], 0, 1.5)
        result = self.run_plan(self.plan('vfr', 'vfr', [check]))
        self.assertTrue(result['numeric_constraints_satisfied'])
        self.assertEqual([0, .125, .25, .375, .625, .875, 1.125, 1.375],
                         [frame['before_pts'] for frame in result['checks'][0]['frames']])

    def run_vfr_with_reported_duration(self, duration, end):
        checks = [self.check(end=end, mode=mode, check_id=mode.replace('_', '-'))
                  for mode in ('stream_exact', 'all_frames', 'times')]
        checks[-1]['sampling']['times'] = [0, 1.375]
        probe = qa.probe

        def probe_with_reported_duration(path):
            meta = probe(path)
            meta['duration'] = meta['timeline']['duration'] = duration
            return meta

        # Vary reported duration independently of the actual FFprobe frame index and FFmpeg output.
        with patch.object(qa, 'probe', side_effect=probe_with_reported_duration):
            return self.run_plan(self.plan('vfr', 'vfr', checks))

    def test_underreported_duration_keeps_vfr_tail_and_previews(self):
        result = self.run_vfr_with_reported_duration(1.375, 1.5)
        self.assertTrue(result['numeric_constraints_satisfied'], result['checks'])
        exact, continuous, sampled = result['checks']
        self.assertEqual(8, exact['coverage']['decoded_pairs'])
        self.assertTrue(all(frame['exact_equal'] for frame in exact['frames']))
        self.assertEqual([0, 1.375], [artifact['before_pts'] for artifact in exact['artifacts']])
        self.assertEqual(8, continuous['coverage']['decoded_pairs'])
        self.assertEqual([0, 1.375], [frame['before_pts'] for frame in sampled['frames']])
        self.assertEqual('3/2', sampled['timing_evidence']['before']['last_end_exact'])
        self.assertFalse(sampled['coverage']['whole_requested_interval'])

    def test_overreported_duration_does_not_allow_out_of_bounds_vfr_range(self):
        result = self.run_vfr_with_reported_duration(2, 1.502)
        self.assertFalse(result['numeric_constraints_satisfied'])
        for record in result['checks']:
            with self.subTest(mode=record['sampling']['mode']):
                self.assertEqual('not_comparable', record['status'])
                self.assertIn('末帧持续时间不足', record['reason'])
                self.assertEqual([], record['artifacts'])

    def test_sparse_samples_check_a_distant_range_end(self):
        for end, passed in [(6, True), (6.01, False)]:
            with self.subTest(end=end):
                check = self.check(end=end, mode='times')
                check['sampling']['times'] = [0]
                result = self.run_plan(self.plan('before', 'before', [check]))
                self.assertEqual(passed, result['numeric_constraints_satisfied'], result['checks'])
                record = result['checks'][0]
                if passed:
                    self.assertEqual([0], [frame['before_pts'] for frame in record['frames']])
                    proof = record['timing_evidence']['before']
                    self.assertIn('end_index_command', proof)
                    self.assertEqual('6', proof['last_end_exact'])
                else:
                    self.assertIn('末帧持续时间不足', record['reason'])

    def test_unresolved_alignment_has_no_fabricated_pass(self):
        plan = self.plan()
        plan['alignment']['method'] = 'unresolved'
        result = self.run_plan(plan)
        self.assertEqual('not_comparable', result['checks'][0]['status'])
        self.assertEqual([], result['checks'][0]['frames'])

    def test_wrong_task_evidence_prevents_comparison(self):
        plan = self.plan()
        plan['task']['sha256'] = '0' * 64
        self.assertEqual('not_comparable', self.run_plan(plan)['checks'][0]['status'])

    def test_different_color_interpretation_is_not_silently_normalized(self):
        before_profile = scan.profile(qa.probe(self.project / 'color709.mkv'))
        after_profile = scan.profile(qa.probe(self.project / 'color601.mkv'))
        self.assertEqual(before_profile['pix_fmt'], after_profile['pix_fmt'])
        self.assertNotEqual(before_profile['color_space'], after_profile['color_space'])
        result = self.run_plan(self.plan('color601', 'color709'))
        self.assertEqual('not_comparable', result['checks'][0]['status'])
        self.assertIn('色彩', result['checks'][0]['reason'])

    def test_hdr_tagged_input_is_not_treated_as_standard_8bit(self):
        metadata = qa.probe(self.project / 'before.mkv')
        stream = next(row for row in metadata['probe']['streams'] if row['index'] == metadata['video_index'])
        stream['color_transfer'] = 'smpte2084'
        with self.assertRaises(VisualError):
            scan.profile(metadata)

    def test_compression_difference_is_suspected_not_confirmed_visual_error(self):
        check = self.check([0, 0, 96, 64], 0, 2)
        result = self.run_plan(self.plan('encoded36', 'encoded18', [check]))
        self.assertEqual('suspected_anomaly', result['checks'][0]['status'])
        self.assertTrue(result['checks'][0]['mismatch_frames'])
        self.assertIn('压缩', result['checks'][0]['fingerprint_basis']['limits'])

    def test_existing_lossy_tolerance_is_not_replaced_by_exact_mode(self):
        plan = self.plan()
        plan['checks'][0]['tolerance']['max_mae'] = 2
        with self.assertRaises(VisualError):
            qa.validate(plan)

    def test_exact_mode_cannot_hide_color_in_luma(self):
        plan = self.plan()
        plan['checks'][0]['tolerance']['space'] = 'luma'
        with self.assertRaises(VisualError):
            qa.validate(plan)

    def test_undefined_region_is_not_promoted_to_protection(self):
        plan = self.plan()
        plan['checks'][0].update(role='undefined', objective='observe')
        with self.assertRaises(VisualError):
            qa.validate(plan)

    def test_exact_mode_does_not_claim_semantic_or_continuity_judgment(self):
        result = self.run_plan(self.plan())
        self.assertFalse(result['whole_work_reviewed'])
        self.assertEqual('not_assigned_by_this_tool', result['user_acceptance'])
        self.assertEqual('unverified_requires_agent_review', result['checks'][0]['semantic_status'])
        self.assertEqual([], result['checks'][0]['continuity'])

    def test_shortened_fingerprint_output_cannot_pass(self):
        real_run = scan.run
        def truncated(command):
            response = real_run(command)
            if 'framehash' in command:
                lines = response.stdout.splitlines()
                response.stdout = b'\n'.join(lines[:-1]) + b'\n'
            return response
        with patch.object(scan, 'run', side_effect=truncated):
            result = self.run_plan(self.plan())
        self.assertEqual('not_comparable', result['checks'][0]['status'])
        self.assertFalse(result['checks'][0]['coverage']['whole_requested_interval'])

    def test_wrong_fingerprint_pts_cannot_be_paired_by_order(self):
        real_run = scan.run
        def wrong_pts(command):
            response = real_run(command)
            if 'framehash' in command:
                lines = response.stdout.decode('utf-8').splitlines()
                for index, line in enumerate(lines):
                    if line and not line.startswith('#'):
                        fields = line.split(',')
                        fields[2] = '9999'
                        lines[index] = ','.join(fields)
                        break
                response.stdout = ('\n'.join(lines) + '\n').encode('utf-8')
            return response
        with patch.object(scan, 'run', side_effect=wrong_pts):
            result = self.run_plan(self.plan())
        self.assertEqual('not_comparable', result['checks'][0]['status'])

    def test_later_chunk_failure_keeps_partial_coverage_unverified(self):
        real_decode = scan.decode_hashes
        def fail_later(path, meta, rect, start, end):
            if start >= 3:
                raise VisualError('控制：后续解码中断')
            return real_decode(path, meta, rect, start, end)
        with patch.object(scan, 'CHUNK_SECONDS', 3), patch.object(scan, 'decode_hashes', side_effect=fail_later):
            result = self.run_plan(self.plan())
        self.assertEqual(24, result['checks'][0]['coverage']['decoded_pairs'])
        self.assertFalse(result['checks'][0]['coverage']['whole_requested_interval'])
        self.assertFalse(result['numeric_constraints_satisfied'])

    def test_sources_are_unchanged(self):
        before = {path.name: sha(path) for path in self.project.glob('*.mkv')}
        result = self.run_plan(self.plan('blip'))
        self.assertEqual(before, {path.name: sha(path) for path in self.project.glob('*.mkv')})
        self.assertEqual([], result['source_files_changed'])


if __name__ == '__main__':
    unittest.main()

"""Synthetic PCM tests for the local editor. Real cases run separately."""
import json
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audio_io import AudioError, digest, local_file
from media_guard import find_media_tool
from voiceover import render


def edit(kind, start, end, **options):
    return {"kind": kind, "region": [start, end], "basis": "source_context",
            "note": "synthetic fixture", **options}


class SourcePathBoundaryTests(unittest.TestCase):
    def test_network_path_is_rejected_before_filesystem_probe(self):
        with patch.object(Path, 'is_symlink', side_effect=AssertionError('unexpected filesystem probe')):
            with self.assertRaises(AudioError):
                local_file('//example.invalid/speech.wav', Path.cwd())


@unittest.skipUnless(find_media_tool("ffmpeg") and find_media_tool("ffprobe"), "FFmpeg and FFprobe required")
class VoiceoverRenderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rw-voiceover-test-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.base = self.home / "基准.wav"
        self.samples = [(i * 11 + 100, -i * 23 - 150) for i in range(100)]
        self.wav(self.base, self.samples)
        self.plan = {
            "schema_version": "1.0", "mode": "repair", "sample_rate": 8000, "base": "base",
            "sources": {"base": self.source(self.base, "V04")},
            "allowed": [[20, 50]], "protected": [[0, 20], [50, 100]], "edits": [],
        }
        self.plan_file = self.home / "plan.json"
        self.output = self.home / "export"

    def wav(self, path, samples, channels=2, rate=8000):
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(channels)
            stream.setsampwidth(2)
            stream.setframerate(rate)
            stream.writeframes(b"".join(struct.pack("<" + "h" * channels, *sample) for sample in samples))

    def read(self, path=None, channels=2):
        path = path or self.output / "voiceover.wav"
        with wave.open(str(path), "rb") as stream:
            return list(struct.iter_unpack("<" + "h" * channels, stream.readframes(stream.getnframes())))

    def source(self, path, version):
        return {"path": str(path), "sha256": digest(path), "version": version}

    def run_plan(self):
        self.plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
        return render(self.plan_file, [self.home], self.output)

    def assert_rejected(self, reason):
        with self.assertRaisesRegex(AudioError, reason):
            self.run_plan()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.read(self.base), self.samples)

    def test_production_keeps_complete_takes_and_splits_output_at_sample_boundary(self):
        self.plan.update(mode="production", allowed=[], protected=[[9, 23], [36, 100]],
                         edits=[edit("trim", 0, 9), edit("trim", 25, 34, fade_frames=2)],
                         chapters=[{"name": "前", "region": [0, 14]}, {"name": "后", "region": [14, 80]}])
        report = self.run_plan()
        self.assertEqual(report["output"]["frames"], 80)
        self.assertEqual(report["edits"][1]["effective_input"], [23, 36])
        actual = self.read()
        self.assertEqual(actual[:14], self.samples[9:23])
        self.assertEqual(actual[16:], self.samples[36:])
        left = self.read(self.output / "chapters" / "01.wav")
        right = self.read(self.output / "chapters" / "02.wav")
        self.assertEqual(left + right, actual)
        self.assertEqual(report["auditory_acceptance"], "pending")
        self.assertEqual(self.read(self.base), self.samples)

    def test_silence_keeps_both_channels_and_subsequent_timestamps(self):
        self.plan["edits"] = [edit("silence", 25, 42, fade_frames=2)]
        report = self.run_plan()
        actual = self.read()
        self.assertEqual(len(actual), 100)
        self.assertEqual(actual[:25], self.samples[:25])
        self.assertEqual(actual[27:40], [(0, 0)] * 13)
        self.assertEqual(actual[42:], self.samples[42:])
        self.assertEqual(report["edits"][0]["delta_frames"], 0)

    def test_restores_bound_donor_and_reports_forward_shift(self):
        donor = self.home / "母录.wav"
        self.wav(donor, self.samples[::-1])
        self.plan["sources"]["original"] = self.source(donor, "原录")
        self.plan["edits"] = [edit("replace", 35, 40, donor={"source": "original", "region": [37, 45]})]
        self.plan["allow_retime"] = True
        report = self.run_plan()
        actual = self.read()
        self.assertEqual(actual, self.samples[:35] + self.samples[::-1][37:45] + self.samples[40:])
        self.assertIn({"source": [50, 100], "target": [53, 103]}, report["protected"])
        self.assertEqual(report["sources"]["base"]["version"], "V04")
        self.assertEqual(report["sources"]["original"]["version"], "原录")

    def test_reusing_same_source_as_donor_does_not_create_false_timeline_mapping(self):
        self.plan["edits"] = [edit("replace", 26, 29, donor={"source": "base", "region": [5, 8]})]
        report = self.run_plan()
        self.assertEqual(self.read()[26:29], self.samples[5:8])
        segments = report["audit_copy_segments"]
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[1]["source_start"], 29 / 8000)
        self.assertEqual(segments[1]["target_start"], 29 / 8000)

    def test_rejects_a_crossfade_touching_protected_tail(self):
        self.plan["allowed"] = [[19, 50]]
        self.plan["allow_retime"] = True
        self.plan["edits"] = [edit("trim", 21, 28, fade_frames=2)]
        self.assert_rejected("触及保护区")

    def test_rejects_return_to_same_total_length_via_unauthorized_ripple(self):
        self.plan["edits"] = [
            edit("trim", 22, 24),
            edit("replace", 31, 33, donor={"source": "base", "region": [40, 44]}),
        ]
        self.assert_rejected("时间轴")

    def test_rejects_unbound_edit_and_weak_evidence(self):
        self.plan["edits"] = [edit("silence", 25, 32)]
        self.plan["edits"][0]["basis"] = "energy"
        self.assert_rejected("修改依据")
        self.plan["edits"][0]["basis"] = "human"
        self.plan["allowed"] = []
        self.assert_rejected("授权区间")

    def test_rejects_moved_scope_and_overlapping_fade(self):
        self.plan["edits"] = [edit("silence", 45, 54)]
        self.assert_rejected("越出授权区")
        self.plan["edits"] = [edit("silence", 25, 30, fade_frames=3)]
        self.assert_rejected("淡化侵入")

    def test_source_hash_mismatch_fails_without_export(self):
        self.plan["sources"]["base"]["sha256"] = "0" * 64
        self.assert_rejected("SHA-256 不符")

    def test_existing_export_is_preserved(self):
        self.output.mkdir()
        marker = self.output / "old.txt"
        marker.write_bytes(b"previous")
        with self.assertRaisesRegex(AudioError, "新位置"):
            self.run_plan()
        self.assertEqual(list(self.output.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"previous")

    def test_mono_base_and_unmodified_delivery_do_not_assume_project_stereo_or_rate(self):
        other = self.home / "mono.wav"
        mono = [(12,), (-22,), (0,)]
        self.wav(other, mono, channels=1, rate=16000)
        self.plan.update(sample_rate=16000, allowed=[], protected=[],
                         sources={"base": self.source(other, "sample")})
        report = self.run_plan()
        self.assertEqual(self.read(channels=1), mono)
        self.assertEqual(report["output"]["sample_rate"], 16000)
        self.assertEqual(report["output"]["channels"], 1)

    def test_duplicate_plan_fields_and_input_outside_allowed_root_fail(self):
        self.plan_file.write_text('{"mode":"repair","mode":"production"}', encoding="utf-8")
        with self.assertRaisesRegex(AudioError, "重复"):
            render(self.plan_file, [self.home], self.output)
        self.plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
        root = self.home / "different-root"
        root.mkdir()
        with self.assertRaisesRegex(AudioError, "超出授权"):
            render(self.plan_file, [root], self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_chapter_coordinates_that_leave_gaps(self):
        self.plan["chapters"] = [{"name": "one", "region": [0, 91]}]
        self.assert_rejected("覆盖完整成轨")


if __name__ == "__main__":
    unittest.main()

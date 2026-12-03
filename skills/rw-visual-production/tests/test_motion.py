import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import motion


class MotionTests(unittest.TestCase):
    def test_smootherstep_endpoints_and_clamping(self):
        self.assertEqual([0, 0, 1, 1], [motion.smootherstep(x) for x in [-2, 0, 1, 3]])

    def test_smootherstep_midpoint(self):
        self.assertEqual(0.5, motion.smootherstep(0.5))

    def test_roundoff_keeps_exit_opacity_in_bounds(self):
        for start, duration, first_frame in [(11.35, 0.6, 681), (11.5, 0.45, 690)]:
            with self.subTest(start=start, duration=duration):
                values = [motion.transition_value(frame / 60, start, duration, 1, 0)
                          for frame in range(first_frame, 720)]
                self.assertTrue(all(0 <= value <= 1 for value in values))
                self.assertEqual(0, values[717 - first_frame])

    def test_smootherstep_monotonic(self):
        values = [motion.smootherstep(index / 600) for index in range(601)]
        self.assertEqual(values, sorted(values))

    def test_endpoint_velocity_and_acceleration(self):
        delta = 0.00001
        for endpoint, sign in [(0, 1), (1, -1)]:
            first = motion.smootherstep(endpoint)
            second = motion.smootherstep(endpoint + sign * delta)
            third = motion.smootherstep(endpoint + sign * 2 * delta)
            self.assertLess(abs((second - first) / delta), 0.00001)
            self.assertLess(abs((third - 2 * second + first) / delta ** 2), 0.002)

    def test_transition_before_during_after(self):
        self.assertEqual([32, 16, 0], [motion.transition_value(t, 0.2, 2, 32, 0) for t in [0, 1.2, 3]])

    def test_negative_entry_start_is_supported(self):
        self.assertGreater(motion.transition_value(0, -0.02, 0.7, 0, 1), 0)

    def test_linear_and_smooth_have_distinct_progress(self):
        self.assertEqual(0.25, motion.transition_value(0.25, 0, 1, 0, 1, "linear"))
        self.assertLess(motion.transition_value(0.25, 0, 1, 0, 1), 0.25)

    def test_invalid_duration(self):
        for duration in [0, -1, float("inf"), float("nan")]:
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                motion.transition_value(0, 0, duration, 0, 1)

    def test_unsupported_easing(self):
        with self.assertRaises(ValueError):
            motion.transition_value(0, 0, 1, 0, 1, "unknown")

    def test_nonfinite_and_boolean_inputs(self):
        for value in [True, "0", float("nan"), float("inf")]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                motion.smootherstep(value)

    def test_oversized_integer_is_reported_as_invalid_input(self):
        with self.assertRaises(ValueError):
            motion.smootherstep(10 ** 400)

    def test_oversized_frame_time_is_reported_as_invalid_input(self):
        with self.assertRaises(ValueError):
            motion.frame_time(10 ** 400, 60)

    def test_push_in_has_bounded_monotonic_scale(self):
        values = [motion.push_in(t, 0.029, 8) for t in [-1, 0, 1, 8, 1000]]
        self.assertEqual(1, values[0])
        self.assertEqual(values, sorted(values))
        self.assertLessEqual(values[-1], 1.029)
        self.assertAlmostEqual(1 + 0.029 * (1 - math.exp(-1)), values[3])

    def test_push_in_rejects_invalid_parameters(self):
        for amplitude, constant in [(-0.1, 8), (0.1, 0), (0.1, -1)]:
            with self.subTest(amplitude=amplitude, constant=constant), self.assertRaises(ValueError):
                motion.push_in(1, amplitude, constant)

    def test_floating_values(self):
        self.assertEqual(0, motion.float_offset(0, 7, 0.16))
        self.assertAlmostEqual(7, motion.float_offset(math.pi / 0.32, 7, 0.16))
        self.assertAlmostEqual(-3, motion.float_offset(0, 3, 1, -math.pi / 2))

    def test_floating_rejects_overflowed_angle(self):
        with self.assertRaises(ValueError):
            motion.float_offset(1e308, 1, 1e308)

    def test_chapter_mapping(self):
        row = motion.frame_time(60, 60, 77.35)
        self.assertEqual(1, row["local_time"])
        self.assertAlmostEqual(78.35, row["source_time"])

    def test_noninteger_fps(self):
        self.assertAlmostEqual(1.001, motion.frame_time(30, 30000 / 1001)["local_time"])

    def test_invalid_frame_and_clock(self):
        for frame, fps, source in [(-1, 60, 0), (1.2, 60, 0), (True, 60, 0), (1, 0, 0), (1, 60, -1)]:
            with self.subTest(frame=frame, fps=fps, source=source), self.assertRaises(ValueError):
                motion.frame_time(frame, fps, source)

    def test_sampling_preserves_requested_order_and_quality_scope(self):
        result = motion.sample_motion([60, 0, 60], 60, 77.35, 0, 1, 0, 1)
        self.assertEqual([60, 0, 60], [row["frame"] for row in result["samples"]])
        self.assertFalse(result["media_observed"])
        self.assertEqual("unassigned", result["user_acceptance"])
        self.assertEqual("motion_numbers_only", result["scope"])

    def test_empty_sampling(self):
        with self.assertRaises(ValueError):
            motion.sample_motion([], 60, 0, 0, 1, 0, 1)

    def test_cli_success(self):
        command = [sys.executable, "-B", str(SCRIPTS / "motion.py"), "sample", "--fps", "60",
                   "--frames", "0,30,60", "--start", "0", "--duration", "1", "--initial", "0",
                   "--final", "1", "--source-start", "77.35"]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, result.returncode, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual([0, 0.5, 1], [row["value"] for row in data["samples"]])

    def test_cli_invalid_duration(self):
        command = [sys.executable, "-B", str(SCRIPTS / "motion.py"), "sample", "--fps", "60",
                   "--frames", "0", "--start", "0", "--duration", "0", "--initial", "0", "--final", "1"]
        result = subprocess.run(command, capture_output=True)
        self.assertEqual(2, result.returncode)
        self.assertEqual(b"", result.stdout)

    def test_cli_invalid_frame_list(self):
        command = [sys.executable, "-B", str(SCRIPTS / "motion.py"), "sample", "--fps", "60",
                   "--frames", "0,,2", "--start", "0", "--duration", "1", "--initial", "0", "--final", "1"]
        self.assertEqual(2, subprocess.run(command, capture_output=True).returncode)


if __name__ == "__main__":
    unittest.main()

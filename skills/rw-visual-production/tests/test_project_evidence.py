"""Regression controls rendered from original geometric shapes and synthetic timing."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import motion


FPS = 12
DURATION_FRAMES = 12
SIZE = (48, 32)
PRIMARY = (40, 110, 190, 255)
SECONDARY = (220, 140, 40, 255)


def model(directory):
    path = directory / "shapes.json"
    path.write_text(json.dumps({
        "parts": {"base": [0, 0, 5, 7], "arm": [6, 2, 7, 4]},
        "tracks": {"base": [0, 3, 6], "arm": [0, 2, 0]},
    }), encoding="utf-8")
    return path


def render(source, frame, instance="gallery", revision=False):
    """Render a minimal attached shape. Only the gallery instance animates."""
    rig = json.loads(source.read_text(encoding="utf-8"))
    sample = frame % DURATION_FRAMES
    factor = 2 if revision and instance == "gallery" and 4 <= frame < 8 else 1
    shift = round(rig["tracks"]["base"][-1] * motion.smootherstep(sample / DURATION_FRAMES))
    tilt = round(rig["tracks"]["arm"][1] * motion.smootherstep(sample / DURATION_FRAMES))
    if instance != "gallery":
        shift = tilt = 0
    canvas = Image.new("RGBA", SIZE)
    draw = ImageDraw.Draw(canvas)
    for part, (x0, y0, x1, y1) in rig["parts"].items():
        y = tilt if part == "arm" else 0
        draw.rectangle((6 + shift + x0 * factor, 8 + y + y0 * factor,
                        6 + shift + (x1 + 1) * factor - 1, 8 + y + (y1 + 1) * factor - 1),
                       fill=PRIMARY)
    if instance == "pair":
        draw.rectangle((28, 8, 35, 15), fill=SECONDARY)
    return canvas


def frame_digest(image):
    return hashlib.sha256(image.tobytes()).hexdigest()


class SyntheticProjectEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = model(Path(temporary.name))

    def test_dynamic_gallery_and_static_overview_use_distinct_render_paths(self):
        self.assertNotEqual(frame_digest(render(self.source, 0)), frame_digest(render(self.source, 9)))
        self.assertEqual(frame_digest(render(self.source, 0, "overview")),
                         frame_digest(render(self.source, 9, "overview")))

    def test_attached_part_has_local_motion_beyond_base_translation(self):
        front = render(self.source, 0)
        later = render(self.source, 10)
        self.assertEqual(10, front.getchannel("A").crop((12, 0, 13, 32)).getbbox()[1])
        right_edge = later.getbbox()[2] - 1
        self.assertEqual(12, later.getchannel("A").crop((right_edge, 0, right_edge + 1, 32)).getbbox()[1])

    def test_cycle_envelope_includes_attached_part_and_closes_loop(self):
        boxes = [render(self.source, frame).getbbox() for frame in range(DURATION_FRAMES)]
        self.assertEqual((6, 8, 14, 16), boxes[0])
        self.assertEqual(20, max(box[2] for box in boxes))
        self.assertEqual(frame_digest(render(self.source, 0)), frame_digest(render(self.source, DURATION_FRAMES)))

    def test_scale_revision_only_changes_pixels_in_the_requested_lifecycle(self):
        changed = []
        for frame in range(DURATION_FRAMES):
            original = render(self.source, frame)
            revised = render(self.source, frame, revision=True)
            if ImageChops.difference(original.getchannel("A"), revised.getchannel("A")).getbbox():
                changed.append(frame)
        self.assertEqual([4, 5, 6, 7], changed)
        self.assertEqual(16, render(self.source, 5, revision=True).getbbox()[2] - render(self.source, 5).getbbox()[0])

    def test_proxy_render_preserves_shared_source_and_overview(self):
        before = self.source.read_bytes()
        overview = frame_digest(render(self.source, 5, "overview"))
        render(self.source, 5, revision=True)
        self.assertEqual(before, self.source.read_bytes())
        self.assertEqual(overview, frame_digest(render(self.source, 5, "overview", revision=True)))

    def test_pair_render_uses_nonoverlapping_distinguishable_regions(self):
        pair = render(self.source, 4, "pair")
        self.assertEqual(PRIMARY, pair.getpixel((8, 9)))
        self.assertEqual(SECONDARY, pair.getpixel((30, 9)))
        self.assertEqual((0, 0, 0, 0), pair.getpixel((22, 9)))

    def test_motion_formula_and_chapter_time_remain_continuous(self):
        first_boundary = motion.frame_time(36, FPS, 10)["source_time"]
        second_start = motion.frame_time(0, FPS, 13)["source_time"]
        self.assertEqual(13, first_boundary)
        self.assertEqual(first_boundary, second_start)
        self.assertAlmostEqual(0.103515625, motion.smootherstep(0.25))
        self.assertEqual(0.5, motion.smootherstep(0.5))

    def test_rendered_pixel_evidence_does_not_fill_planned_readability(self):
        template = Path(__file__).resolve().parents[1] / "assets/shot-plan.template.json"
        window = json.loads(template.read_text(encoding="utf-8"))["shots"][0]["reading_windows"][0]
        window["planned_readable"] = 0.4
        rendered_frame = render(self.source, 5)
        self.assertIsNotNone(rendered_frame.getbbox())
        self.assertIsNone(window["observed_readable"])

    def test_saved_frame_identity_detects_an_instance_substitution(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "frame.png"
        original = render(self.source, 5)
        original.save(path)
        with Image.open(path) as saved:
            self.assertEqual(frame_digest(original), frame_digest(saved.convert("RGBA")))
        self.assertNotEqual(frame_digest(original), frame_digest(render(self.source, 5, "overview")))


if __name__ == "__main__":
    unittest.main()

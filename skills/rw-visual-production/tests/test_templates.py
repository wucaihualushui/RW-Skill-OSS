import copy
import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import motion


class TemplateTests(unittest.TestCase):
    def test_local_document_links_resolve(self):
        for path in [ROOT / "SKILL.md", *(ROOT / "references").glob("*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                if "://" not in link:
                    with self.subTest(path=path.name, link=link):
                        self.assertTrue((path.parent / link).resolve().is_file())

    def test_templates_start_with_unselected_project_style(self):
        design = json.loads((ROOT / "assets/design-system.template.json").read_text(encoding="utf-8"))
        self.assertIsNone(design["game_style"]["name"])
        self.assertTrue(all(value is None for value in design["project_configuration"]["colors"].values()))
        self.assertIsNone(design["project_configuration"]["fonts"][0]["family"])
        self.assertEqual("draft", design["approval"]["status"])

    def test_assets_allow_per_occurrence_mode_and_pending_observation(self):
        data = json.loads((ROOT / "assets/visual-assets.template.json").read_text(encoding="utf-8"))
        first = copy.deepcopy(data["instances"][0])
        first.update(id="gallery", actual_mode="native_animation", draw_path="drawNative")
        second = copy.deepcopy(first)
        second.update(id="overview", actual_mode="static_image", draw_path="drawImage")
        self.assertNotEqual(first["actual_mode"], second["actual_mode"])
        self.assertEqual("pending", second["observations"]["status"])

    def test_plan_keeps_observation_separate(self):
        plan = json.loads((ROOT / "assets/shot-plan.template.json").read_text(encoding="utf-8"))
        window = plan["shots"][0]["reading_windows"][0]
        window["planned_readable"] = 1.1
        self.assertIsNone(window["observed_readable"])
        self.assertEqual("planned", plan["production_status"])

    def test_farm_style_replacement_leaves_motion_numbers_independent(self):
        farm = json.loads((ROOT / "tests/fixtures/farm-project.json").read_text(encoding="utf-8"))
        alternative = copy.deepcopy(farm)
        alternative["design"]["colors"] = {"background": "#E9F3FF", "primary_text": "#18344C",
                                            "secondary_text": "#577087", "accent": "#C44D58"}
        event = farm["shot"]["events"][0]
        def sample(project):
            parameters = {key: project["shot"]["events"][0][key]
                          for key in ["start", "duration", "initial", "final", "easing"]}
            return motion.sample_motion([0, 30, 60], 60, 0, **parameters)
        self.assertNotEqual(farm["design"]["colors"], alternative["design"]["colors"])
        self.assertEqual(sample(farm), sample(alternative))
        self.assertEqual("smootherstep", event["easing"])
        self.assertTrue(all(asset["mode"] == "static_image" for asset in farm["assets"]))


if __name__ == "__main__":
    unittest.main()

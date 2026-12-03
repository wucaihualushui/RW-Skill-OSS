"""Check the public catalog, installed license files, and local references."""

import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAMES = {
    "rw-av-semantic-qa", "rw-change-brief", "rw-delivery-audit", "rw-project-archive",
    "rw-script-writing", "rw-visual-production", "rw-visual-regression",
    "rw-voiceover-audit", "rw-voiceover-production",
}


class DistributionTests(unittest.TestCase):
    def test_catalog_matches_complete_skill_directories_and_versions(self):
        catalog = json.loads((ROOT / "release.json").read_text(encoding="utf-8"))
        self.assertEqual(1, catalog["schema"])
        self.assertEqual(PACKAGE_NAMES, set(catalog["skills"]))
        self.assertEqual(PACKAGE_NAMES, {p.name for p in (ROOT / "skills").iterdir() if p.is_dir()})
        for name, version in catalog["skills"].items():
            with self.subTest(skill=name):
                package = ROOT / "skills" / name
                entry = (package / "SKILL.md").read_text(encoding="utf-8")
                frontmatter, end, _ = entry.removeprefix("---\n").partition("\n---\n")
                self.assertTrue(end)
                self.assertRegex(frontmatter, rf'(?m)^name: ["\']?{name}["\']?$')
                self.assertRegex(frontmatter, r"(?m)^description: .+")
                self.assertTrue((package / "agents/openai.yaml").is_file())
                self.assertRegex(version, r"^\d+\.\d+\.\d+$")
                self.assertEqual({"version": version}, json.loads((package / "skill.json").read_text(encoding="utf-8")))

    def test_each_package_carries_the_mit_license(self):
        license_bytes = (ROOT / "LICENSE").read_bytes()
        self.assertTrue(license_bytes.startswith(b"MIT License\n"))
        for name in sorted(PACKAGE_NAMES):
            with self.subTest(skill=name):
                package = ROOT / "skills" / name
                self.assertEqual(license_bytes, (package / "LICENSE").read_bytes())
                entry = (package / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1]
                self.assertRegex(entry, r"(?m)^license: MIT$")

    def test_local_markdown_links_exist_inside_distribution(self):
        docs = [*ROOT.glob("*.md"), *ROOT.glob("skills/**/*.md"), *ROOT.glob("examples/**/*.md"),
                *ROOT.glob(".github/**/*.md")]
        for path in docs:
            text = re.sub(r"(?ms)^```.*?^```", "", path.read_text(encoding="utf-8"))
            for link in re.findall(r"\]\(([^)]+)\)", text):
                target = link.split("#", 1)[0]
                if target and "://" not in target:
                    with self.subTest(document=path.relative_to(ROOT), link=link):
                        resolved = (path.parent / target).resolve()
                        self.assertTrue(resolved.is_relative_to(ROOT) and resolved.exists())

    def test_media_guards_match_across_independent_packages(self):
        names = ('rw-av-semantic-qa', 'rw-visual-regression', 'rw-voiceover-audit', 'rw-voiceover-production')
        guards = {(ROOT / 'skills' / name / 'scripts' / 'media_guard.py').read_bytes() for name in names}
        self.assertEqual(1, len(guards))

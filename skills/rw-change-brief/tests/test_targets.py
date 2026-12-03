"""Object-binding contract checks and synthetic scenario replays."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPT = PACKAGE / "scripts/brief_guard.py"
SPEC = importlib.util.spec_from_file_location("brief_target_guard", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
SCENARIOS = json.loads((Path(__file__).with_name("synthetic_targets.json")).read_text(encoding="utf-8"))


def span(start=70, end=74, basis="review-v01/chapter"):
    return {"start": start, "end": end, "unit": "seconds", "basis": basis}


def target(target_id, role="artifact_instance", position="第二次出现，三卡总结段"):
    return {"id": target_id, "label": target_id, "locator": {
        "role": role, "status": "identified", "baseline_id": "review-v01",
        "asset_id": "shared-chart", "position": position,
        "evidence": ["合成控制输入中用户已指定该位置"]}}


def sample():
    second = target("second")
    second["locator"]["time_window"] = span()
    return {"schema_version": "1.0", "context": {
        "baseline": {"id": "review-v01", "label": "合成审看版 v01", "status": "identified"},
        "targets": [target("first", position="第一次正常展示"), second,
                    target("source", role="source_asset", position="素材文件 shared-chart.png"),
                    target("screenshot", role="reference", position="问题截图，仅供定位"),
                    {"id": "audio", "label": "已确认的声音"}],
        "locks": [{"target_id": "audio", "reason": "本次只改画面", "state": "accepted", "actor": "user"}],
        "attachments": [],
        "scope_rules": [{"id": "local", "allowed_extents": ["single_object"],
                         "allowed_target_ids": ["second"], "description": "仅修改第二次出现，保留首次展示及共享源文件"}],
        "history": []}, "brief": {
        "state": "planned", "baseline_id": "review-v01", "tasks": [{
            "id": "replace", "target": "第二次出现的图解", "location": "本章 70–74 秒，第二次出现",
            "current_error": "用户要求替换该实例", "expected_result": "仅该次展示换为用户指定图片",
            "scope_rule_id": "local", "extent": "single_object", "modifies": ["second"],
            "allowed_changes": ["替换该实例并保留原有正常转场"],
            "checks": [{"kind": "instance", "criterion": "指定实例已替换，首次展示和声音不变",
                        "method": "执行后按版本、时间和对象对照检查"}],
            "attachment_ordinals": [], "time_window": span()}],
        "preserve_ids": ["audio", "first", "source"], "history_claims": [], "questions": []}}


def history_plan(case):
    plan = sample()
    plan["case_id"] = case["id"]
    plan["context"]["baseline"].update(id=case["baseline_id"], label=case["label"])
    second = plan["context"]["targets"][1]
    second["label"] = case["label"]
    second["locator"].update(baseline_id=case["baseline_id"], asset_id=case["asset_id"],
                             position=case["position"], evidence=case["evidence"])
    del second["locator"]["time_window"]
    first = plan["context"]["targets"][0]
    first["label"] = case["protected_label"]
    first["locator"].update(baseline_id=case["baseline_id"], asset_id=case["protected_asset_id"],
                            position=case["protected_position"], evidence=case["evidence"])
    source = plan["context"]["targets"][2]
    source["label"] = "共用源素材，未授权修改"
    source["locator"].update(asset_id=case["asset_id"], baseline_id=None, status="missing",
                             position="历史使用的源素材，具体文件本轮未重新确认",
                             evidence=["仅登记需保护的源素材类别，本轮未重新确认文件身份"])
    reference = plan["context"]["targets"][3]
    reference["locator"].update(status="missing", baseline_id=None, asset_id=None,
                                evidence=["仅作角色区分，本次文字回放不读取截图"])
    plan["context"]["targets"][4]["label"] = "口播音轨，本次定位回放不修改"
    plan["context"]["locks"][0].update(state="protected", reason="回放仅准备画面定位任务，不执行原请求中的音频任务")
    plan["context"]["scope_rules"][0]["description"] = case["allowed_change"] + "；" + case["protected_position"]
    task = plan["brief"]["tasks"][0]
    task.update(target=case["label"], location=case["position"], current_error=case["current_error"],
                expected_result=case["expected_result"], allowed_changes=[case["allowed_change"]])
    task["checks"][0]["criterion"] = case["expected_result"] + "；" + case["protected_label"] + "保持不变"
    del task["time_window"]
    plan["brief"]["baseline_id"] = case["baseline_id"]
    return plan


class ChangeTargetTests(unittest.TestCase):
    def codes(self, plan):
        return {item["code"] for item in guard.assess(plan)["issues"]}

    def test_unique_instance_is_ready_without_repeated_questions(self):
        result = guard.assess(sample())
        self.assertEqual("ready", result["status"])
        self.assertEqual([], result["questions"])
        self.assertEqual("planned", result["state"])

    def test_same_asset_does_not_authorize_first_instance(self):
        plan = sample()
        plan["brief"]["tasks"][0]["modifies"] = ["first"]
        self.assertIn("SCOPE_EXPANDED", self.codes(plan))

    def test_same_asset_does_not_authorize_all_occurrences(self):
        plan = sample()
        plan["brief"]["tasks"][0]["modifies"].append("first")
        self.assertIn("SCOPE_EXPANDED", self.codes(plan))

    def test_instance_request_cannot_become_shared_source_edit(self):
        plan = sample()
        plan["brief"]["tasks"][0]["modifies"] = ["source"]
        self.assertIn("SCOPE_EXPANDED", self.codes(plan))

    def test_reference_is_not_an_edit_target_even_if_draft_allows_it(self):
        plan = sample()
        plan["context"]["scope_rules"][0]["allowed_target_ids"] = ["screenshot"]
        task = plan["brief"]["tasks"][0]
        task["modifies"] = ["screenshot"]
        del task["time_window"]
        self.assertIn("REFERENCE_AS_EDIT_TARGET", self.codes(plan))

    def test_explicit_source_file_request_remains_supported(self):
        plan = sample()
        plan["context"]["scope_rules"][0]["allowed_target_ids"] = ["source"]
        plan["brief"]["tasks"][0]["modifies"] = ["source"]
        plan["brief"]["preserve_ids"].remove("source")
        self.assertEqual("ready", guard.assess(plan)["status"])

    def test_explicit_all_occurrences_request_remains_supported(self):
        plan = sample()
        rule = plan["context"]["scope_rules"][0]
        rule.update(allowed_target_ids=["first", "second"], allowed_extents=["same_type_in_artifact"])
        task = plan["brief"]["tasks"][0]
        task.update(modifies=["first", "second"], extent="same_type_in_artifact")
        plan["context"]["targets"][0]["locator"]["time_window"] = span(10, 14)
        task["time_window"] = span(10, 74)
        plan["brief"]["preserve_ids"].remove("first")
        self.assertEqual("ready", guard.assess(plan)["status"])

    def test_ambiguous_occurrence_is_blocked_without_guessing(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"].update(status="ambiguous", position=None)
        result = guard.assess(plan)
        self.assertEqual("needs_clarification", result["status"])
        self.assertEqual(["replace"], result["blocked_task_ids"])
        self.assertIn("OBJECT_LOCATION_UNRESOLVED", self.codes(plan))

    def test_claimed_identity_without_evidence_stays_unresolved(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"]["evidence"] = []
        self.assertIn("OBJECT_LOCATION_UNRESOLVED", self.codes(plan))

    def test_one_ambiguity_does_not_block_an_independent_task(self):
        plan = sample()
        other = copy.deepcopy(plan["brief"]["tasks"][0])
        other.update(id="known", modifies=["first"])
        del other["time_window"]
        plan["brief"]["tasks"].append(other)
        plan["context"]["scope_rules"][0]["allowed_target_ids"].append("first")
        plan["context"]["targets"][1]["locator"]["status"] = "ambiguous"
        plan["brief"]["preserve_ids"].remove("first")
        result = guard.assess(plan)
        self.assertEqual("partial", result["status"])
        self.assertEqual(["known"], result["ready_task_ids"])
        self.assertEqual(["replace"], result["blocked_task_ids"])

    def test_instance_from_other_version_is_not_reused(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"]["baseline_id"] = "review-v02"
        self.assertIn("INSTANCE_BASELINE_CONFLICT", self.codes(plan))

    def test_missing_instance_version_is_not_filled_in(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"]["baseline_id"] = None
        self.assertIn("INSTANCE_BASELINE_CONFLICT", self.codes(plan))

    def test_chapter_time_cannot_be_used_as_full_video_time(self):
        plan = sample()
        plan["brief"]["tasks"][0]["time_window"]["basis"] = "review-v01/full"
        self.assertIn("INSTANCE_TIME_BASIS_CONFLICT", self.codes(plan))

    def test_first_occurrence_time_cannot_replace_second_occurrence_time(self):
        plan = sample()
        plan["brief"]["tasks"][0]["time_window"] = span(10, 14)
        self.assertIn("INSTANCE_TIME_CONFLICT", self.codes(plan))

    def test_task_range_cannot_silently_expand_to_all_occurrences(self):
        plan = sample()
        plan["brief"]["tasks"][0]["time_window"] = span(10, 74)
        self.assertIn("INSTANCE_TIME_CONFLICT", self.codes(plan))

    def test_known_frame_rate_converts_without_new_questions(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"]["time_window"].update(
            start=4200, end=4440, unit="frames", fps=60)
        self.assertEqual("ready", guard.assess(plan)["status"])

    def test_unknown_frame_rate_keeps_instance_pending(self):
        plan = sample()
        plan["context"]["targets"][1]["locator"]["time_window"]["unit"] = "frames"
        self.assertIn("INSTANCE_TIME_UNRESOLVED", self.codes(plan))

    def test_unique_scene_description_needs_no_invented_numeric_time(self):
        plan = sample()
        del plan["brief"]["tasks"][0]["time_window"]
        del plan["context"]["targets"][1]["locator"]["time_window"]
        result = guard.assess(plan)
        self.assertEqual("ready", result["status"])
        self.assertEqual([], result["questions"])
        self.assertEqual("short", result["mode"])
        output = guard.render(plan, result)
        self.assertIn("第二次出现", output)
        self.assertIn("作品内具体实例", output)
        self.assertLess(len(output), 650)

    def test_render_preserves_identity_time_scope_and_plan_state(self):
        plan = sample()
        output = guard.render(plan)
        for text in ["second", "shared-chart", "review-v01/chapter", "[70, 74)", "第一次", "待执行"]:
            self.assertIn(text, output)
        self.assertEqual("planned", guard.assess(plan)["state"])

    def test_legacy_inputs_still_work(self):
        plan = sample()
        for item in plan["context"]["targets"]:
            item.pop("locator", None)
        self.assertEqual("ready", guard.assess(plan)["status"])

    def test_synthetic_replays_keep_approximation_and_do_not_reask(self):
        self.assertEqual(4, len(SCENARIOS["cases"]))
        for case in SCENARIOS["cases"]:
            with self.subTest(case=case["id"]):
                plan = history_plan(case)
                result = guard.assess(plan)
                self.assertEqual(case["expected_status"], result["status"])
                self.assertEqual([], result["questions"])
                self.assertNotIn("time_window", plan["brief"]["tasks"][0])
                self.assertEqual(["second"], plan["brief"]["tasks"][0]["modifies"])
                self.assertIn(case["position"], guard.render(plan, result))
                self.assertIn(case["allowed_change"], guard.render(plan, result))
                self.assertIn(case["protected_label"], guard.render(plan, result))

    def test_historical_confirmation_withheld_stays_pending(self):
        plan = history_plan(SCENARIOS["cases"][1])
        plan["context"]["targets"][1]["locator"].update(
            status="ambiguous", position="同一图解出现多次，尚不知指哪次", evidence=[])
        self.assertEqual("needs_clarification", guard.assess(plan)["status"])

    def test_eleven_tasks_do_not_require_eleven_attachments(self):
        plan = sample()
        plan["context"]["attachments"] = [
            {"id": "image-" + str(n), "ordinal": n, "label": "控制截图 " + str(n), "available": True}
            for n in range(1, 11)]
        rule = plan["context"]["scope_rules"][0]
        rule["requested_attachment_ordinals"] = []
        original = plan["brief"]["tasks"][0]
        plan["brief"]["tasks"] = []
        for n in range(1, 12):
            task = copy.deepcopy(original)
            task["id"] = "task-" + str(n)
            if n <= 10:
                task["scope_rule_id"] = "rule-" + str(n)
                task["attachment_ordinals"] = [n]
                own_rule = copy.deepcopy(rule)
                own_rule.update(id=task["scope_rule_id"], requested_attachment_ordinals=[n])
                plan["context"]["scope_rules"].append(own_rule)
            plan["brief"]["tasks"].append(task)
        self.assertEqual(11, len(guard.assess(plan)["ready_task_ids"]))
        self.assertEqual([], guard.assess(plan)["questions"])

    def test_actual_missing_attachment_still_blocks_related_task(self):
        plan = sample()
        plan["context"]["scope_rules"][0]["requested_attachment_ordinals"] = [11]
        plan["brief"]["tasks"][0]["attachment_ordinals"] = [11]
        self.assertIn("ATTACHMENT_UNRESOLVED", self.codes(plan))

    def test_invalid_locator_shapes_are_rejected(self):
        for patch in [{"role": "guess"}, {"evidence": "somewhere"}, {"status": "accepted"},
                      {"time_window": span(74, 70)}, {"position": 42}]:
            with self.subTest(patch=patch):
                plan = sample()
                plan["context"]["targets"][1]["locator"].update(patch)
                with self.assertRaises(guard.PlanError):
                    guard.assess(plan)

    def test_cli_renders_without_touching_input_or_workpiece(self):
        cache = PACKAGE / "tests/.cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            path = root / "input.json"
            path.write_text(json.dumps(sample(), ensure_ascii=False), encoding="utf-8")
            (root / "video-placeholder.bin").write_bytes(b"read-only control")
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()}
            process = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT), "render", "--input", str(path)],
                                     capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(0, process.returncode, process.stdout + process.stderr)
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()}
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()

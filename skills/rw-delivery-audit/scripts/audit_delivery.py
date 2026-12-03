"""Read-only delivery identity and evidence audit. Python 3.10+, stdlib only."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HASH = re.compile(r"^[0-9a-f]{64}$")
ACTORS = {"user", "assistant", "tool", "unknown"}
KINDS = {"delivered", "technical_pass", "technical_fail", "accepted", "acceptance_revoked", "published"}
STAGES = {"project", "source", "chapter", "assembly", "postprocess", "final", "unknown"}
BUILTIN_SCOPES = {"overall", "audio", "visual", "content"}


class InputError(ValueError):
    pass


def timestamp(value):
    if value is None:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError("timezone required")
        return result.astimezone(timezone.utc)
    except (AttributeError, ValueError, TypeError) as exc:
        raise InputError(f"时间必须含时区：{value!r}") from exc


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"JSON 重复键：{key}")
        result[key] = value
    return result


def load_input(path):
    source = local_lexical_path(path)
    reject_link_chain(source)
    if not source.is_file():
        raise InputError("清单输入须为可读取的本地普通文件")
    return json.loads(source.read_text(encoding="utf-8-sig"), object_pairs_hook=object_pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(InputError("非法 JSON 常量：" + value)))


def fields(value, required, optional, where):
    if not isinstance(value, dict):
        raise InputError(where + " 必须是对象")
    if set(required) - set(value):
        raise InputError(f"{where} 缺少字段：{sorted(set(required)-set(value))}")
    if set(value) - set(required) - set(optional):
        raise InputError(f"{where} 有未知字段：{sorted(set(value)-set(required)-set(optional))}")


def nonempty(value, where):
    if not isinstance(value, str) or not value.strip():
        raise InputError(where + " 必须是非空字符串")


def hash_value(value, where):
    if value is not None and (not isinstance(value, str) or not HASH.fullmatch(value)):
        raise InputError(where + " 必须是 64 位小写 SHA-256 或 null")


def unique_strings(value, where, minimum=0):
    if not isinstance(value, list) or len(value) < minimum:
        raise InputError(where + " 必须是数组且有足够元素")
    for item in value:
        nonempty(item, where)
    if len(set(value)) != len(value):
        raise InputError(where + " 不能重复")


def validate(data):
    fields(data, {"schema_version", "artifacts", "evidence", "events", "deliverables"}, {"lineage", "title", "dataset", "scope_definitions"}, "根")
    if data["schema_version"] != "1.0":
        raise InputError("不支持的 schema_version")
    rules = {
        "artifacts": ({"id", "path"}, {"label", "version", "role", "expected_sha256", "expected_size", "stage"}),
        "evidence": ({"id", "path", "actor", "excerpt"}, {"expected_sha256"}),
        "events": ({"id", "artifact_id", "kind", "evidence_id"}, {"at", "scope", "artifact_sha256", "binding", "note"}),
        "deliverables": ({"id", "candidate_ids"}, {"selected_id", "required_scopes", "required_source_ids"}),
        "lineage": ({"id", "output_id", "source_ids", "evidence_id"}, {"expected_source_ids", "operation", "content_evidence_id", "source_list_complete"}),
        "scope_definitions": ({"id", "artifact_id", "description"}, {"time_window"}),
    }
    maps = {}
    for group, (required, optional) in rules.items():
        values = data.get(group, [])
        if not isinstance(values, list):
            raise InputError(group + " 必须是数组")
        maps[group] = {}
        for row in values:
            fields(row, required, optional, group)
            nonempty(row["id"], group + ".id")
            if row["id"] in maps[group]:
                raise InputError(group + " 有重复 ID：" + row["id"])
            maps[group][row["id"]] = row
    for row in data["artifacts"]:
        nonempty(row["path"], "artifact.path")
        hash_value(row.get("expected_sha256"), "artifact.expected_sha256")
        for key in ("label", "version", "role"):
            if row.get(key) is not None and not isinstance(row[key], str):
                raise InputError("artifact." + key + " 必须是字符串")
        if row.get("role", "other") not in {"source", "delivery", "published", "other"}:
            raise InputError("未知 artifact.role")
        if "stage" in row:
            nonempty(row["stage"], "artifact.stage")
            if row["stage"] not in STAGES:
                raise InputError("未知制作阶段")
        if "expected_size" in row and (type(row["expected_size"]) is not int or row["expected_size"] < 0):
            raise InputError("expected_size 必须是非负整数")
    for row in data["evidence"]:
        nonempty(row["path"], "evidence.path")
        nonempty(row["excerpt"], "evidence.excerpt")
        nonempty(row["actor"], "evidence.actor")
        if row["actor"] not in ACTORS:
            raise InputError("未知证据角色")
        hash_value(row.get("expected_sha256"), "evidence.expected_sha256")
    for row in data["events"]:
        for key in ("artifact_id", "kind", "evidence_id"):
            nonempty(row[key], "event." + key)
        nonempty(row.get("binding", "unresolved"), "event.binding")
        if row["artifact_id"] not in maps["artifacts"] or row["evidence_id"] not in maps["evidence"]:
            raise InputError("事件引用未声明的文件或证据：" + row["id"])
        if row["kind"] not in KINDS or row.get("binding", "unresolved") not in {"explicit", "contextual", "unresolved"}:
            raise InputError("未知事件或绑定类型")
        nonempty(row.get("scope", "overall"), "event.scope")
        timestamp(row.get("at"))
        hash_value(row.get("artifact_sha256"), "event.artifact_sha256")
        if "note" in row and not isinstance(row["note"], str):
            raise InputError("event.note 必须是字符串")
    for row in data["deliverables"]:
        unique_strings(row["candidate_ids"], "candidate_ids", 1)
        unique_strings(row.get("required_scopes", ["overall"]), "required_scopes", 1)
        if not set(row["candidate_ids"]).issubset(maps["artifacts"]):
            raise InputError("候选引用未声明文件")
        if row.get("selected_id") is not None and row["selected_id"] not in row["candidate_ids"]:
            raise InputError("selected_id 必须属于本组候选")
        unique_strings(row.get("required_source_ids", []), "required_source_ids")
        if not set(row.get("required_source_ids", [])).issubset(maps["artifacts"]):
            raise InputError("必需来源引用未声明文件")
    for row in data.get("lineage", []):
        nonempty(row["output_id"], "lineage.output_id")
        nonempty(row["evidence_id"], "lineage.evidence_id")
        unique_strings(row["source_ids"], "source_ids", 1)
        if "expected_source_ids" in row:
            unique_strings(row["expected_source_ids"], "expected_source_ids", 1)
        refs = [row["output_id"], *row["source_ids"], *row.get("expected_source_ids", [])]
        if not set(refs).issubset(maps["artifacts"]) or row["evidence_id"] not in maps["evidence"]:
            raise InputError("血缘引用未声明的文件或证据")
        if "operation" in row:
            nonempty(row["operation"], "lineage.operation")
        if "content_evidence_id" in row:
            nonempty(row["content_evidence_id"], "lineage.content_evidence_id")
            if row["content_evidence_id"] not in maps["evidence"]:
                raise InputError("内容检查引用未声明证据")
        if "source_list_complete" in row and type(row["source_list_complete"]) is not bool:
            raise InputError("source_list_complete 必须为布尔值")
    for row in data.get("scope_definitions", []):
        nonempty(row["artifact_id"], "scope.artifact_id")
        if row["id"] in BUILTIN_SCOPES or row["artifact_id"] not in maps["artifacts"]:
            raise InputError("局部范围 ID 不能覆盖内置整体维度，且须绑定已声明文件")
        nonempty(row["description"], "scope.description")
        if "time_window" in row:
            window = row["time_window"]
            fields(window, {"start", "end", "basis"}, set(), "scope.time_window")
            if any(type(window[k]) not in (int, float) or not math.isfinite(window[k]) for k in ("start", "end")):
                raise InputError("范围时间必须为有限秒数")
            if not 0 <= window["start"] < window["end"]:
                raise InputError("范围须为半开区间 0 <= start < end")
            nonempty(window["basis"], "scope.time_window.basis")
    return maps


def local_lexical_path(raw):
    value = str(raw)
    if value.startswith(("\\\\", "//")) or "://" in value:
        raise InputError("本地审查不读取网络路径或 URL")
    return Path(os.path.abspath(value))


def reject_link_chain(path):
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise InputError("不跟随符号链接或目录联接")


def audit_root(raw):
    path = local_lexical_path(raw)
    reject_link_chain(path)
    if not path.is_dir():
        raise InputError("根目录不存在或不可读")
    return path.resolve()


def allowed_path(raw, base, roots):
    if str(raw).startswith(("\\\\", "//")) or "://" in str(raw):
        raise InputError("本地审查不读取网络路径或 URL")
    path = Path(raw)
    lexical = local_lexical_path(path if path.is_absolute() else base / path)
    if not any(lexical.is_relative_to(root) for root in roots):
        raise InputError("路径越出本次允许读取的根目录")
    # Check links before resolve(), which would otherwise traverse the target.
    reject_link_chain(lexical)
    resolved = lexical.resolve()
    if not any(resolved.is_relative_to(root) for root in roots):
        raise InputError("解析后的路径越界")
    return resolved


def file_identity(path):
    before = path.stat()
    if not path.is_file():
        raise OSError("目标不是普通文件")
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for blob in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            value.update(blob)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise OSError("文件在读取期间变化")
    return {"bytes": after.st_size, "mtime_ns": after.st_mtime_ns, "sha256": value.hexdigest()}


def latest_state(events, positive, negative, fallback="unconfirmed"):
    if not events:
        return {"state": fallback, "event_ids": []}
    signs = {row["kind"] for row in events}
    if len(signs) > 1 and any(row["_time"] is None for row in events):
        return {"state": "conflicted", "event_ids": [r["id"] for r in events]}
    timed = [r for r in events if r["_time"] is not None]
    if timed:
        latest = max(r["_time"] for r in timed)
        maxima = [r for r in timed if r["_time"] == latest]
    else:
        maxima = events
    kinds = {r["kind"] for r in maxima}
    result = "conflicted" if len(kinds) > 1 else positive if next(iter(kinds)) in {"accepted", "technical_pass"} else negative
    return {"state": result, "event_ids": [r["id"] for r in maxima]}


def audit(data, project_root, evidence_roots=(), as_of=None, max_evidence_bytes=2_000_000):
    maps = validate(data)
    root = audit_root(project_root)
    roots = [root, *(audit_root(p) for p in evidence_roots)]
    cutoff = timestamp(as_of) if as_of else datetime.now(timezone.utc)
    findings = []

    def finding(code, severity, target, message):
        findings.append({"code": code, "severity": severity, "target": target, "message": message})

    artifacts, identity_cache = {}, {}
    for item in data["artifacts"]:
        result = {"id": item["id"], "declared_path": item["path"], "label": item.get("label"), "version": item.get("version"), "role": item.get("role", "other"), "stage": item.get("stage"), "exists": False, "identity_verified": False, "file_checks": {}}
        try:
            path = allowed_path(item["path"], root, [root])
            result["path"] = str(path)
            if not path.exists():
                finding("MISSING_FILE", "error", item["id"], "清单中的文件不存在，不使用近似名称替代")
            else:
                result["exists"] = True
                if str(path) not in identity_cache:
                    identity_cache[str(path)] = file_identity(path)
                result.update(identity_cache[str(path)])
                expected_hash = item.get("expected_sha256")
                result["file_checks"]["sha256_matches_manifest"] = result["sha256"] == expected_hash if expected_hash else None
                expected_size = item.get("expected_size")
                result["file_checks"]["size_matches_manifest"] = result["bytes"] == expected_size if expected_size is not None else None
                result["identity_verified"] = expected_hash is not None and result["sha256"] == expected_hash
                if expected_hash and not result["identity_verified"]:
                    finding("HASH_MISMATCH", "error", item["id"], "真实文件哈希与声明清单不符")
                if expected_size is not None and result["bytes"] != expected_size:
                    finding("SIZE_MISMATCH", "error", item["id"], "真实文件大小与清单不符")
        except (OSError, InputError) as exc:
            finding("FILE_UNREADABLE_OR_OUT_OF_SCOPE", "error", item["id"], str(exc))
        artifacts[item["id"]] = result

    evidence = {}
    for item in data["evidence"]:
        result = {"id": item["id"], "actor": item["actor"], "valid": False, "declared_path": item["path"]}
        try:
            path = allowed_path(item["path"], root, roots)
            if not path.is_file():
                raise InputError("证据须为可读取的本地普通文件")
            if path.stat().st_size > max_evidence_bytes:
                raise InputError("证据文件超过读取上限，请提供可定位的合法摘录")
            blob = path.read_bytes()
            value = hashlib.sha256(blob).hexdigest()
            if item.get("expected_sha256") and value != item["expected_sha256"]:
                raise InputError("证据哈希不一致")
            if item["excerpt"] not in blob.decode("utf-8-sig"):
                raise InputError("证据摘录未出现在该文件")
            result.update(valid=True, path=str(path), sha256=value, excerpt=item["excerpt"])
        except (OSError, UnicodeError, InputError) as exc:
            finding("INVALID_EVIDENCE", "error", item["id"], str(exc))
        evidence[item["id"]] = result

    active_events = defaultdict(list)
    excluded_events = []
    for item in data["events"]:
        event = {**item, "scope": item.get("scope", "overall"), "_time": timestamp(item.get("at"))}
        proof = evidence[item["evidence_id"]]
        if event["_time"] and event["_time"] > cutoff:
            excluded_events.append({"id": item["id"], "reason": "after_audit_time"})
            continue
        if as_of and event["_time"] is None:
            excluded_events.append({"id": item["id"], "reason": "undated_at_historical_cutoff"})
            finding("UNDATED_EVENT_AT_CUTOFF", "warning", item["id"], "历史检查点不采用无法确定发生时间的事件")
            continue
        if not proof["valid"]:
            continue
        event["actor"] = proof["actor"]
        artifact = artifacts[item["artifact_id"]]
        target_hash = artifact.get("sha256") or maps["artifacts"][item["artifact_id"]].get("expected_sha256")
        event["_bound"] = bool(item.get("artifact_sha256") and target_hash == item["artifact_sha256"] and item.get("binding") in {"explicit", "contextual"})
        if item["kind"] in {"accepted", "acceptance_revoked"}:
            definition = maps["scope_definitions"].get(event["scope"])
            if definition and definition["artifact_id"] != item["artifact_id"]:
                finding("SCOPE_ARTIFACT_CONFLICT", "warning", item["id"], "局部人工事件绑定了其他文件的范围，需重新核对版本与坐标")
                continue
            if "scope_definitions" in data and event["scope"] not in BUILTIN_SCOPES and definition is None:
                finding("UNDEFINED_ACCEPTANCE_SCOPE", "warning", item["id"], "局部范围缺少定义，不能推定覆盖哪些内容")
                continue
            if proof["actor"] != "user":
                finding("NON_HUMAN_ACCEPTANCE", "warning", item["id"], "助手或工具不能替代用户接受／撤销")
                continue
            if not event["_bound"]:
                code = "STALE_ACCEPTANCE_CONTENT" if item.get("artifact_sha256") and target_hash != item["artifact_sha256"] else "UNBOUND_HUMAN_EVENT"
                finding(code, "warning", item["id"], "人工事件无法绑定当前内容；保留原记录，不升级当前接受状态")
                continue
            if item.get("binding") == "contextual" and not item.get("note", "").strip():
                finding("MISSING_BINDING_EXPLANATION", "warning", item["id"], "上下文绑定缺少具体版本对应解释")
                continue
        active_events[item["artifact_id"]].append(event)

    for item_id, artifact in artifacts.items():
        events = active_events[item_id]
        human = [r for r in events if r["kind"] in {"accepted", "acceptance_revoked"}]
        scopes = {"overall", *(r["scope"] for r in human)}
        scopes.update(key for key, definition in maps["scope_definitions"].items() if definition["artifact_id"] == item_id)
        for group in data["deliverables"]:
            if item_id in group["candidate_ids"]:
                scopes.update(group.get("required_scopes", ["overall"]))
        states = {}
        for scope in sorted(scopes):
            definition = maps["scope_definitions"].get(scope)
            if definition and definition["artifact_id"] != item_id:
                states[scope] = {"state": "unconfirmed", "event_ids": [], "reason": "scope_belongs_to_another_artifact"}
                continue
            relevant = [r for r in human if r["scope"] == "overall" or r["scope"] == scope]
            states[scope] = latest_state(relevant, "accepted", "revoked")
        direct = latest_state([r for r in human if r["scope"] == "overall"], "accepted", "revoked")
        if direct["state"] == "accepted":
            adverse = [r for scope, r in states.items() if scope != "overall" and r["state"] in {"revoked", "conflicted"}]
            if adverse:
                direct = {"state": "conflicted" if any(r["state"] == "conflicted" for r in adverse) else "revoked", "event_ids": sorted({e for r in adverse for e in r["event_ids"]})}
        states["overall"] = direct
        artifact["human_state"] = direct["state"]
        artifact["human_scopes"] = states
        if any(s["state"] == "conflicted" for s in states.values()):
            finding("HUMAN_STATE_CONFLICT", "warning", item_id, "接受与撤销无法可靠定序，不能采用数组最后一项")
        tech = [r for r in events if r["kind"] in {"technical_pass", "technical_fail"}]
        bound_tech = [r for r in tech if r["actor"] == "tool" and r["_bound"]]
        technical = latest_state(bound_tech, "passed", "failed")
        if not bound_tech and tech:
            reported = latest_state(tech, "reported_pass", "reported_fail")
            technical = reported
        artifact["technical_state"] = technical["state"]
        artifact["technical_evidence"] = [{"event_id": r["id"], "evidence_id": r["evidence_id"], "actor": r["actor"], "scope": r["scope"], "content_bound": r["_bound"], "basis": r.get("note", "provided evidence, not rerun by this script")} for r in tech]
        artifact["delivery_state"] = "reported" if any(r["kind"] == "delivered" for r in events) else "unconfirmed"
        publications = [r for r in events if r["kind"] == "published"]
        artifact["publication_state"] = "reported_by_user" if any(r["actor"] == "user" for r in publications) else "recorded_by_tool" if any(r["actor"] == "tool" for r in publications) else "unconfirmed"
        artifact["publication_evidence_ids"] = [r["evidence_id"] for r in publications if r["actor"] in {"user", "tool"}]
        artifact["event_ids"] = [r["id"] for r in events]
        artifact["identity_usable"] = bool(artifact["exists"] and artifact.get("sha256") and all(v is not False for v in artifact["file_checks"].values()))

    graph, lineage = defaultdict(list), []
    by_output = defaultdict(list)
    blocked_outputs = set()
    for item in data.get("lineage", []):
        actual = set(item["source_ids"])
        expected = set(item.get("expected_source_ids", item["source_ids"]))
        proof_valid = evidence[item["evidence_id"]]["valid"]
        graph[item["output_id"]].extend(item["source_ids"])
        if actual != expected:
            finding("LINEAGE_SOURCE_MISMATCH", "error", item["id"], "声明来源与本次要求不符，可能混入旧来源；不能据此推断未检查的其他来源也错误")
        unusable = [key for key in item["source_ids"] if not artifacts[key]["identity_usable"]]
        if unusable:
            finding("LINEAGE_SOURCE_UNAVAILABLE", "error", item["id"], "来源缺失或身份不一致：" + ", ".join(unusable))
        complete = item.get("source_list_complete", maps["artifacts"][item["output_id"]].get("stage") is None)
        by_output[item["output_id"]].append({"sources": tuple(sorted(actual)), "complete": complete})
        if not complete:
            finding("LINEAGE_INCOMPLETE", "warning", item["id"], "仅掌握部分来源，保留已知关系，不宣称来源链完整")
        content_id = item.get("content_evidence_id")
        content_valid = content_id is None or evidence[content_id]["valid"]
        consistent = actual == expected and proof_valid and not unusable and complete and content_valid
        if not consistent:
            blocked_outputs.add(item["output_id"])
        lineage.append({"id": item["id"], "output_id": item["output_id"], "operation": item.get("operation"), "source_list_complete": item.get("source_list_complete"), "declared_source_ids": item["source_ids"], "unexpected_source_ids": sorted(actual-expected), "missing_expected_ids": sorted(expected-actual), "evidence_valid": proof_valid, "status": "declaration_consistent" if consistent else "unconfirmed_or_mismatch", "content_derivation_verified_by_this_script": False,
                        "content_check": {"evidence_id": content_id, "evidence_valid": evidence[content_id]["valid"] if content_id else None,
                                          "status": "provided_report_requires_review" if content_id and evidence[content_id]["valid"] else "unverified", "rerun_by_this_script": False}})

    for output_id, declarations in by_output.items():
        sources = {row["sources"] for row in declarations if row["complete"]}
        if len(sources) > 1:
            blocked_outputs.add(output_id)
            finding("LINEAGE_OUTPUT_CONFLICT", "error", output_id, "同一输出有互相冲突的完整来源声明，不自动合并为真实来源")
    for item in data["artifacts"]:
        stage = item.get("stage")
        if stage == "unknown" or (stage in {"chapter", "assembly", "postprocess", "final"} and item["id"] not in by_output):
            blocked_outputs.add(item["id"])
            finding("MISSING_LINEAGE", "warning", item["id"], "已登记的派生阶段缺少来源记录，或制作阶段尚未确认")

    def cycle(node, stack, done):
        if node in stack:
            return True
        if node in done:
            return False
        stack.add(node)
        if any(cycle(child, stack, done) for child in graph[node]):
            return True
        stack.remove(node)
        done.add(node)
        return False
    for node in list(graph):
        if cycle(node, set(), set()):
            blocked_outputs.add(node)
            finding("LINEAGE_CYCLE", "error", node, "声明来源存在循环，不能作为可靠交付血缘")
    for item_id, artifact in artifacts.items():
        seen, pending = set(), [item_id]
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            pending.extend(graph.get(current, []))
        artifact["provenance"] = {"upstream_ids": sorted(seen - {item_id}),
                                  "blocking_artifact_ids": sorted(seen & blocked_outputs),
                                  "declaration_usable": not bool(seen & blocked_outputs),
                                  "status": "blocked_or_unconfirmed" if seen & blocked_outputs else "declarations_consistent" if item_id in by_output else "not_declared",
                                  "content_derivation_verified_by_this_script": False}

    groups = []
    for group in data["deliverables"]:
        required = group.get("required_scopes", ["overall"])
        required_sources = group.get("required_source_ids", [])
        missing_sources = {key: sorted(set(required_sources) - {key, *artifacts[key]["provenance"]["upstream_ids"]}) for key in group["candidate_ids"]}
        eligible = [key for key in group["candidate_ids"] if artifacts[key]["identity_usable"]
                    and artifacts[key]["provenance"]["declaration_usable"] and not missing_sources[key]
                    and all(artifacts[key]["human_scopes"].get(s, {"state":"unconfirmed"})["state"] == "accepted" for s in required)]
        selected = group.get("selected_id")
        recommendation = eligible[0] if len(eligible) == 1 else None
        if selected is None:
            if len(eligible) > 1:
                finding("MULTIPLE_ACCEPTED_CANDIDATES", "warning", group["id"], "有多个可用且有接受依据的候选，没有唯一最终选择")
            elif not eligible:
                code = "AMBIGUOUS_CANDIDATES" if len(group["candidate_ids"]) > 1 else "MISSING_HUMAN_ACCEPTANCE"
                finding(code, "warning", group["id"], "没有唯一满足文件、来源声明及请求范围人工接受条件的候选")
        elif selected not in eligible:
            state = artifacts[selected]["human_state"]
            finding("REVOKED_SELECTION" if state == "revoked" else "UNCONFIRMED_SELECTION", "error" if state == "revoked" else "warning", group["id"], "声明选择未满足文件身份、来源链或本次验收范围条件；保留原有人工事件")
        if selected and missing_sources[selected]:
            finding("REQUIRED_SOURCE_NOT_IN_LINEAGE", "warning", group["id"], "声明链中未找到本次明确要求的修复来源：" + ", ".join(missing_sources[selected]))
        groups.append({"id": group["id"], "candidate_ids": group["candidate_ids"], "declared_selection": selected, "recommended_id": recommendation, "eligible_ids": eligible, "required_scopes": required,
                       "required_source_ids": required_sources, "missing_required_sources": missing_sources,
                       "selection_verified": selected in eligible if selected else len(eligible) == 1})
    severe = {r["severity"] for r in findings}
    return {"schema_version":"1.0", "checked_at":datetime.now(timezone.utc).isoformat(), "as_of":cutoff.isoformat(), "title":data.get("title"), "dataset":data.get("dataset"), "project_root":str(root), "status":"issues_found" if "error" in severe else "needs_review" if "warning" in severe else "checks_passed", "artifacts":list(artifacts.values()), "evidence":list(evidence.values()), "deliverables":groups, "lineage":lineage, "scope_definitions":data.get("scope_definitions", []), "publication_authorized_by_this_tool":False, "excluded_events":excluded_events, "findings":findings, "limitations":["Only declared candidates were hashed; no file-name or mtime authority ranking.", "Evidence actor and semantic entailment require agent/human review; this script does not authenticate authors.", "Technical events come from supplied evidence, not media decoding performed here.", "Hashes do not prove visual quality, human acceptance or platform-transcoded byte identity.", "Lineage is a checked declaration; transformation content was not recomputed."]}


def inventory(project_root, recursive=False, suffixes=(), max_files=10000, hash_files=False):
    root = audit_root(project_root)
    if max_files < 1:
        raise InputError("清点根目录或数量上限无效")
    suffixes = {s.lower() if s.startswith(".") else "."+s.lower() for s in suffixes}
    candidates, skipped, errors = [], [], []
    complete = True
    def walk_error(exc):
        errors.append({"path":str(exc.filename), "error":str(exc)})
    for current, directories, files in os.walk(root, followlinks=False, onerror=walk_error):
        keep = []
        for name in sorted(directories):
            path = Path(current) / name
            if name in {".git", "node_modules", "__pycache__", ".venv"}:
                skipped.append({"path":str(path), "reason":"dependency_or_metadata"})
            elif path.is_symlink() or getattr(path, "is_junction", lambda:False)():
                skipped.append({"path":str(path), "reason":"link_not_followed"})
            elif recursive:
                keep.append(name)
        directories[:] = keep
        for name in sorted(files):
            path = Path(current) / name
            if suffixes and path.suffix.lower() not in suffixes:
                continue
            if len(candidates) >= max_files:
                complete = False
                break
            try:
                safe = allowed_path(str(path), root, [root])
                if not safe.is_file():
                    raise InputError("清点目标须为本地普通文件")
                stat = safe.stat()
                row = {"path":str(safe), "relative_path":safe.relative_to(root).as_posix(), "bytes":stat.st_size, "mtime_ns":stat.st_mtime_ns}
                if hash_files:
                    row.update(file_identity(safe))
                candidates.append(row)
            except (OSError, InputError) as exc:
                errors.append({"path":str(path), "error":str(exc)})
        if not complete:
            break
    link_gaps = [row for row in skipped if row["reason"] == "link_not_followed"]
    return {"project_root":str(root), "complete":complete and not errors and not link_gaps, "candidates":candidates, "skipped":skipped, "coverage_gaps":link_gaps, "errors":errors, "authority":"Candidate discovery only; names and modification times do not establish final status."}


def main():
    parser = argparse.ArgumentParser(description="RW 只读交付来源与状态核查")
    sub = parser.add_subparsers(dest="command", required=True)
    discover = sub.add_parser("inventory")
    discover.add_argument("--root", required=True)
    discover.add_argument("--recursive", action="store_true")
    discover.add_argument("--suffix", action="append", default=[])
    discover.add_argument("--max-files", type=int, default=10000)
    discover.add_argument("--hash", action="store_true", dest="hash_files")
    check = sub.add_parser("audit")
    check.add_argument("--root", required=True)
    check.add_argument("--evidence-root", action="append", default=[])
    check.add_argument("--input", required=True)
    check.add_argument("--as-of")
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            result = inventory(args.root, args.recursive, args.suffix, args.max_files, args.hash_files)
            code = 0 if result["complete"] else 1
        else:
            result = audit(load_input(args.input), args.root, args.evidence_root, args.as_of)
            code = 0 if result["status"] == "checks_passed" else 1
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        result, code = {"status":"input_or_runtime_error", "error":str(exc)}, 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

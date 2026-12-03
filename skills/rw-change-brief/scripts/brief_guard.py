"""Validate a declared change plan and render instructions; no work execution or writes."""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
EXTENTS = {"single_region", "single_object", "same_type_in_range", "same_type_in_artifact", "whole_artifact"}
STATES = {"generated", "planned", "not_executed", "executed", "accepted", "revoked", "unknown"}


class PlanError(ValueError):
    pass


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise PlanError("JSON 重复键：" + key)
        result[key] = value
    return result


def load(path):
    if str(path).startswith(("\\\\","//")) or "://" in str(path):
        raise PlanError("只读取明确的本地 JSON，不读取网络地址")
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(PlanError("非法数值：" + value)))


def shape(value, required, optional=(), name="对象"):
    if not isinstance(value, dict) or set(required)-set(value):
        raise PlanError(name + " 缺少必需字段或不是对象")
    if set(value)-set(required)-set(optional):
        raise PlanError(name + " 包含未知字段")


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise PlanError(name + " 必须为非空文本")


def strings(value, name, minimum=0):
    if not isinstance(value, list) or len(value)<minimum:
        raise PlanError(name + " 必须为有足够元素的数组")
    for item in value:
        text(item, name)
    if len(set(value))!=len(value):
        raise PlanError(name + " 不允许重复")


def rows(value, name):
    if not isinstance(value, list):
        raise PlanError(name + " 必须为数组")
    output = {}
    for item in value:
        if not isinstance(item, dict):
            raise PlanError(name + " 元素必须是对象")
        text(item.get("id"), name+".id")
        if item["id"] in output:
            raise PlanError(name + " ID 重复")
        output[item["id"]] = item
    return output


def window(value):
    if value is None:
        return
    shape(value, {"start","end","unit","basis"}, {"fps"}, "time_window")
    for key in ("start","end"):
        if type(value[key]) not in {int,float} or not math.isfinite(value[key]):
            raise PlanError("时间必须为有限数值")
    if not 0 <= value["start"] < value["end"]:
        raise PlanError("时间范围应为 0 <= start < end，出点不含")
    if value["unit"] not in {"seconds","frames"}:
        raise PlanError("未知时间单位")
    text(value["basis"], "时间基准")
    fps=value.get("fps")
    if fps is not None and (type(fps) not in {int,float} or not math.isfinite(fps) or fps<=0):
        raise PlanError("fps 必须为正有限数值或 null")


def locator(value):
    shape(value, {"role", "status", "baseline_id", "asset_id", "position", "evidence"},
          {"time_window"}, "target.locator")
    if value["role"] not in {"reference", "source_asset", "artifact_instance"}:
        raise PlanError("未知定位角色")
    if value["status"] not in {"identified", "ambiguous", "missing"}:
        raise PlanError("未知对象定位状态")
    for key in ("baseline_id", "asset_id", "position"):
        if value[key] is not None:
            text(value[key], "locator." + key)
    strings(value["evidence"], "locator.evidence")
    window(value.get("time_window"))


def validate(plan):
    shape(plan, {"schema_version","context","brief"}, {"case_id"}, "根")
    if plan["schema_version"]!="1.0":
        raise PlanError("不支持的 schema_version")
    context,brief=plan["context"],plan["brief"]
    shape(context,{"baseline","targets","locks","attachments","scope_rules","history"},name="context")
    shape(context["baseline"],{"id","label","status"},name="baseline")
    baseline=context["baseline"]
    text(baseline["label"],"baseline.label")
    if baseline["id"] is not None:text(baseline["id"],"baseline.id")
    if baseline["status"] not in {"identified","ambiguous","missing"}:
        raise PlanError("未知基准状态")
    targets=rows(context["targets"],"targets")
    for item in targets.values():
        shape(item,{"id","label"},{"locator"});text(item["label"],"target.label")
        if "locator" in item:locator(item["locator"])
    if not isinstance(context["locks"],list):raise PlanError("locks 必须为数组")
    for item in context["locks"]:
        shape(item,{"target_id","reason","state","actor"})
        if item["target_id"] not in targets:raise PlanError("锁定未知对象")
        for key in ("reason","state","actor"):text(item[key],"lock."+key)
    attachments=rows(context["attachments"],"attachments")
    ordinals=set()
    for item in attachments.values():
        shape(item,{"id","ordinal","label","available"})
        if type(item["ordinal"]) is not int or item["ordinal"]<1 or item["ordinal"] in ordinals:
            raise PlanError("附件编号必须唯一且为正整数")
        ordinals.add(item["ordinal"])
        text(item["label"],"attachment.label")
        if type(item["available"]) is not bool:raise PlanError("available 必须为布尔值")
    rules=rows(context["scope_rules"],"scope_rules")
    for item in rules.values():
        shape(item,{"id","allowed_extents","allowed_target_ids","description"},{"time_window","requested_attachment_ordinals"})
        strings(item["allowed_extents"],"allowed_extents",1)
        strings(item["allowed_target_ids"],"allowed_target_ids",1)
        if not set(item["allowed_extents"]).issubset(EXTENTS) or not set(item["allowed_target_ids"]).issubset(targets):
            raise PlanError("范围规则包含未知 extent 或对象")
        text(item["description"],"scope.description");window(item.get("time_window"))
        if "requested_attachment_ordinals" in item:
            indices=item["requested_attachment_ordinals"]
            if not isinstance(indices,list) or any(type(n) is not int or n<1 for n in indices) or len(set(indices))!=len(indices):
                raise PlanError("原请求附件集合必须是不重复的正整数数组")
    history=rows(context["history"],"history")
    for item in history.values():
        shape(item,{"id","status","actor","basis"})
        if item["status"] not in STATES:raise PlanError("未知历史状态")
        text(item["actor"],"history.actor");text(item["basis"],"history.basis")
    shape(brief,{"state","baseline_id","tasks","preserve_ids","history_claims","questions"},{"mode"},"brief")
    if not isinstance(brief["state"],str) or brief.get("mode","auto") not in {"auto","short","full"}:
        raise PlanError("状态或输出模式类型错误")
    if brief["baseline_id"] is not None:text(brief["baseline_id"],"brief.baseline_id")
    tasks=rows(brief["tasks"],"tasks")
    if not tasks:raise PlanError("至少提供一项任务或待确认目标")
    for item in tasks.values():
        shape(item,{"id","target","location","current_error","expected_result","scope_rule_id","extent","modifies","allowed_changes","checks","attachment_ordinals"},{"time_window"},"task")
        for key in ("target","location","current_error","expected_result","scope_rule_id","extent"):text(item[key],"task."+key)
        if item["extent"] not in EXTENTS or item["scope_rule_id"] not in rules:
            raise PlanError("任务范围类型或规则引用错误")
        strings(item["modifies"],"modifies",1);strings(item["allowed_changes"],"allowed_changes",1)
        if not set(item["modifies"]).issubset(targets):raise PlanError("任务修改未知对象")
        if not isinstance(item["checks"],list) or not item["checks"]:raise PlanError("缺少验收检查")
        for check in item["checks"]:
            shape(check,{"kind","criterion","method"})
            for key in check:text(check[key],"check."+key)
        if not isinstance(item["attachment_ordinals"],list) or any(type(n) is not int or n<1 for n in item["attachment_ordinals"]):
            raise PlanError("附件引用必须为正整数数组")
        if len(set(item["attachment_ordinals"]))!=len(item["attachment_ordinals"]):raise PlanError("附件引用重复")
        window(item.get("time_window"))
    strings(brief["preserve_ids"],"preserve_ids")
    if not set(brief["preserve_ids"]).issubset(targets):raise PlanError("保护未知对象")
    claims=rows(brief["history_claims"],"history_claims")
    for item in claims.values():
        shape(item,{"id","status"})
        if item["id"] not in history or item["status"] not in STATES:raise PlanError("历史引用或状态无效")
    questions=rows(brief["questions"],"questions")
    for item in questions.values():
        shape(item,{"id","question","affected_task_ids"})
        text(item["question"],"question")
        strings(item["affected_task_ids"],"affected_task_ids",1)
        if not set(item["affected_task_ids"]).issubset(tasks):raise PlanError("问题引用未知任务")
    return targets,rules,history,tasks


def seconds(value):
    if value["basis"] in {"unknown","unspecified"}:return None
    if value["unit"]=="seconds":return value["start"],value["end"]
    if not value.get("fps"):return None
    return value["start"]/value["fps"],value["end"]/value["fps"]


def assess(plan):
    targets,rules,history,tasks=validate(plan)
    context,brief=plan["context"],plan["brief"]
    all_ids=list(tasks);issues=[]
    def issue(code,category,message,affected=None,question=None):
        issues.append({"code":code,"category":category,"message":message,"task_ids":all_ids if affected is None else affected,"question":question})
    if brief["state"]!="planned":issue("STATE_ADVANCED","draft_error","本轮只生成任务，不能写成已执行或已验收")
    baseline=context["baseline"]
    if baseline["status"]!="identified" or not baseline["id"]:
        issue("BASELINE_UNRESOLVED","information_gap","修改基准没有唯一确定",question="请确认本次唯一的作品／版本名称或路径。")
    elif brief["baseline_id"]!=baseline["id"]:
        issue("BASELINE_CHANGED","draft_error","草案没有沿用已指定的修改基准")
    locked={r["target_id"] for r in context["locks"]}
    if not locked.issubset(brief["preserve_ids"]):issue("MISSING_LOCK_PROTECTION","draft_error","遗漏了已知必须保护的对象，应自行补全而不是再问用户")
    for lock in context["locks"]:
        if lock["state"]=="accepted" and lock["actor"]!="user":issue("UNSUPPORTED_ACCEPTANCE","draft_error","助手说接受不能冒充用户接受")
    claims={r["id"]:r["status"] for r in brief["history_claims"]}
    for key,record in history.items():
        if claims.get(key)!=record["status"]:issue("HISTORY_CHANGED","draft_error","相关历史被遗漏或擅自推进："+key)
        if record["status"] in {"accepted","revoked"} and record["actor"]!="user":
            issue("UNSUPPORTED_ACCEPTANCE","draft_error","历史中的接受／撤销没有用户依据："+key)
        if record["status"]=="executed" and record["actor"] not in {"user","tool"}:
            issue("UNVERIFIED_EXECUTION","draft_error","助手的完成声称不能自动当作实际执行记录："+key)
    attachments={r["ordinal"]:r for r in context["attachments"]}
    for key,task in tasks.items():
        rule=rules[task["scope_rule_id"]]
        instance_ids = [target_id for target_id in task["modifies"]
                        if targets[target_id].get("locator", {}).get("role") == "artifact_instance"]
        if set(task["modifies"]) & locked:issue("LOCKED_TARGET_MODIFICATION","draft_error","任务触及当前禁止修改的对象",[key])
        if not set(task["modifies"]).issubset(rule["allowed_target_ids"]):
            issue("SCOPE_EXPANDED","draft_error","任务触及明确范围以外的对象",[key])
        if task["extent"] not in rule["allowed_extents"]:
            issue("SCOPE_EXTENT_MISMATCH","draft_error","任务检查／修改范围不符合要求：不能漏掉同类覆盖，也不能扩大许可",[key])
        requested=rule.get("requested_attachment_ordinals")
        if requested is None and (context["attachments"] or task["attachment_ordinals"]):
            issue("ATTACHMENT_REQUEST_NOT_CAPTURED","draft_error","有附件时应先独立记录原请求附件集合；非附件任务明确填空数组，不能只相信草案自己选择的引用",[key])
        if requested is not None and set(requested)!=set(task["attachment_ordinals"]):
            issue("ATTACHMENT_REFERENCE_CHANGED","draft_error","草案改写或遗漏了原请求附件集合，不能把缺失编号猜成另一张",[key])
        for ordinal in sorted(set(task["attachment_ordinals"]) | set(requested or [])):
            if ordinal not in attachments or not attachments[ordinal]["available"]:
                issue("ATTACHMENT_UNRESOLVED","information_gap",f"第 {ordinal} 张附件没有可用的明确对应",[key],f"当前登记 {len(attachments)} 张附件，请用文件名或内容确认第 {ordinal} 张指哪一张。")
        actual,limit=task.get("time_window"),rule.get("time_window")
        if limit and not actual:
            issue("TIME_RANGE_OMITTED","draft_error","遗漏已知的时间范围约束",[key])
        for value in (actual,limit):
            if value and seconds(value) is None:
                issue("TIMECODE_UNRESOLVED","information_gap","时间基准或帧率不足，不能猜测换算",[key],"请确认该时间码对应的版本、章节／全片基准和帧率。")
                break
        if actual and limit and seconds(actual) is not None and seconds(limit) is not None:
            if actual["basis"]!=limit["basis"]:
                issue("TIME_BASIS_CONFLICT","information_gap","两个时间窗口基准不同，不能直接比较",[key],"请确认这两个时间范围的对应关系，或统一到同一版本／坐标。")
            else:
                a,b=seconds(actual),seconds(limit)
                if a[0]<b[0]-1e-9 or a[1]>b[1]+1e-9:
                    issue("TIME_BOUNDARY_CONFLICT","information_gap","完整对象跨出用户硬边界，不能自行扩界或尾部恢复旧问题",[key],"这个对象延续到允许范围之外；是否仅授权该对象覆盖完整出退场，还是保持硬边界并暂缓它？")
        for target_id in task["modifies"]:
            target = targets[target_id]
            location = target.get("locator")
            if location is None:
                continue
            if location["role"] == "reference":
                issue("REFERENCE_AS_EDIT_TARGET", "draft_error", "参考材料被当成修改对象：" + target_id, [key])
            if location["status"] != "identified" or not location["position"] or not location["evidence"]:
                issue("OBJECT_LOCATION_UNRESOLVED", "information_gap", "对象实例尚未唯一定位：" + target_id, [key],
                      "请确认「" + target["label"] + "」指哪次出现或哪个区域，可提供对应版本的时间／上下文。")
            if location["role"] == "artifact_instance" and location["baseline_id"] != baseline["id"]:
                issue("INSTANCE_BASELINE_CONFLICT", "information_gap", "对象实例没有绑定当前作品版本：" + target_id, [key],
                      "请核对该实例属于哪个版本，或提供映射到当前基准的依据。")
            occurrence = location.get("time_window")
            if occurrence:
                if seconds(occurrence) is None:
                    issue("INSTANCE_TIME_UNRESOLVED", "information_gap", "实例的时间坐标不能可靠换算：" + target_id, [key],
                          "请确认该实例的时间基准和帧率，或使用已有的可靠定位描述。")
                elif actual and seconds(actual) is not None:
                    if actual["basis"] != occurrence["basis"]:
                        issue("INSTANCE_TIME_BASIS_CONFLICT", "information_gap", "任务和实例的时间基准不同：" + target_id, [key],
                              "请核对任务与实例的时间映射，不按相同数字直接套用。")
                    else:
                        task_span, instance_span = seconds(actual), seconds(occurrence)
                        outside_instance = len(instance_ids) == 1 and (task_span[0] < instance_span[0] - 1e-9 or task_span[1] > instance_span[1] + 1e-9)
                        disjoint = task_span[1] <= instance_span[0] or task_span[0] >= instance_span[1]
                        if outside_instance or disjoint:
                            issue("INSTANCE_TIME_CONFLICT", "draft_error", "草案时间超出已指定实例的范围：" + target_id, [key])
    for item in brief["questions"]:
        issue("OPEN_QUESTION","information_gap",item["question"],item["affected_task_ids"],item["question"])
    blocked=sorted({key for item in issues for key in item["task_ids"]})
    ready=[key for key in all_ids if key not in blocked]
    questions=[dict(item) for item in brief["questions"]]
    for item in issues:
        if item["category"]!="information_gap" or not item["question"]:continue
        if any(set(q["affected_task_ids"]) & set(item["task_ids"]) for q in questions):continue
        questions.append({"id":"auto-"+str(len(questions)+1),"question":item["question"],"affected_task_ids":item["task_ids"]})
    if not issues:status="ready"
    elif ready:status="partial"
    elif any(r["category"]=="draft_error" for r in issues):status="needs_revision"
    else:status="needs_clarification"
    only=next(iter(tasks.values())) if len(tasks)==1 else None
    simple=bool(only and not issues and not only.get("time_window") and not only["attachment_ordinals"] and not history and len(only["modifies"])==1 and len(only["checks"])<=2 and len(only["allowed_changes"])<=1 and only["extent"] in {"single_region","single_object"})
    mode="short" if simple and brief.get("mode","auto")!="full" else "full"
    return {"schema_version":"1.0","case_id":plan.get("case_id"),"status":status,"state":"planned","mode":mode,"ready_task_ids":ready,"blocked_task_ids":blocked,"issues":issues,"questions":questions,"limits":"检查声明结构与冲突，不自动理解原始反馈、不认证证据、不证明实际执行或验收；最终文字需语义复核。"}


def describe_location(target):
    location = target.get("locator")
    if location is None:
        return []
    roles = {"reference": "参考材料", "source_asset": "源素材文件", "artifact_instance": "作品内具体实例"}
    details = [f"对象 {target['id']}：{roles[location['role']]}；{location['position'] or '位置待确认'}；定位状态 {location['status']}。"]
    if location["baseline_id"]:
        details.append(f"作品版本：{location['baseline_id']}。")
    if location["asset_id"]:
        details.append(f"关联源素材：{location['asset_id']}；此关联本身不授权改动源文件或其他出现位置。")
    if location.get("time_window"):
        value = location["time_window"]
        details.append(f"实例区间：[{value['start']}, {value['end']}) {value['unit']}；基准 {value['basis']}。")
    if location["evidence"]:
        details.append("定位依据：" + "；".join(location["evidence"]) + "。")
    return details


def render(plan,result=None):
    result=result or assess(plan)
    context,brief=plan["context"],plan["brief"]
    targets={r["id"]:r["label"] for r in context["targets"]}
    target_records={r["id"]:r for r in context["targets"]}
    for target_id in brief["preserve_ids"]:
        location = target_records[target_id].get("locator")
        if location and location["position"]:
            targets[target_id] += "（" + location["position"] + "）"
    protected="；".join(targets[key] for key in brief["preserve_ids"])
    if result["mode"]=="short":
        task=brief["tasks"][0]
        checks="；".join(r["criterion"]+"（"+r["method"]+"）" for r in task["checks"])
        details=" ".join(describe_location(target_records[task['modifies'][0]]))
        return f"以「{context['baseline']['label']}」为基准。位置：{task['location']}；仅修改{task['target']}。{details}当前反馈：{task['current_error']}；目标：{task['expected_result']}。允许：{'；'.join(task['allowed_changes'])}。保持：{protected or '未指定其他变化，不扩大范围'}。验收：{checks}。本次仅生成待执行指令，尚未发送、执行或验收。\n"
    lines=["# 修改任务单（仅生成，待执行）","",f"基准：{context['baseline']['label']}。基准定位状态：{context['baseline']['status']}。","","## 任务与范围",""]
    for task in brief["tasks"]:
        allowed=task["id"] in result["ready_task_ids"]
        lines += [f"### {task['id']}｜{task['target']}｜{'可转交，尚未执行' if allowed else '暂缓，不得按此项修改'}",f"- 位置：{task['location']}",f"- 当前反馈：{task['current_error']}",f"- 预期：{task['expected_result']}",f"- 允许范围：{next(r['description'] for r in context['scope_rules'] if r['id']==task['scope_rule_id'])}",f"- 允许处理：{'；'.join(task['allowed_changes'])}"]
        for target_id in task["modifies"]:
            lines += ["- " + detail for detail in describe_location(target_records[target_id])]
        if task.get("time_window"):
            value=task["time_window"]
            lines.append(f"- 对象候选范围：{value['start']}—{value['end']} {value['unit']}；基准 {value['basis']}；出点不含。与硬边界冲突时此范围未获执行许可。")
        lines += ["- 执行后验收："]+["  - "+r["criterion"]+"；方法："+r["method"] for r in task["checks"]]+[""]
    lines += ["## 必须保护",""]
    for key in brief["preserve_ids"]:
        locks=[r for r in context["locks"] if r["target_id"]==key]
        reason="；".join(r["reason"] for r in locks)
        lines.append("- "+targets[key]+("："+reason if reason else "：本次不改动"))
    if not brief["preserve_ids"]:lines.append("- 未授权的内容不改动。")
    if brief["history_claims"]:
        lines += ["","## 已知历史状态",""]
        for claim in brief["history_claims"]:
            labels={"generated":"仅已生成","planned":"计划中","not_executed":"明确未执行","executed":"已有执行记录，不代表验收","accepted":"有接受记录，范围按原证据","revoked":"原接受已撤销／更正","unknown":"未知"}
            lines.append(f"- {claim['id']}：{labels[claim['status']]}。")
    if result["questions"]:
        lines += ["","## 缺失信息／仅影响对应任务",""]
        lines += ["- "+r["question"]+"（影响 "+"、".join(r["affected_task_ids"])+"）" for r in result["questions"]]
    errors=[r for r in result["issues"] if r["category"]=="draft_error"]
    if errors:
        lines += ["","## 草案内部错误，生成者应先修正",""]+["- "+r["message"] for r in errors]
    lines += ["","本次只生成任务，没有发送给其他 AI，没有修改作品。上述验收均待实际执行后检查，不是已通过结论。",""]
    return "\n".join(lines)


def main():
    parser=argparse.ArgumentParser(description="修改任务结构检查／渲染，不执行任务")
    sub=parser.add_subparsers(dest="command",required=True)
    for name in ("check","render"):
        command=sub.add_parser(name);command.add_argument("--input",required=True)
    args=parser.parse_args()
    try:
        plan=load(args.input);result=assess(plan)
        print(render(plan,result) if args.command=="render" else json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result["status"]=="ready" else 1
    except (OSError,ValueError,TypeError,KeyError) as exc:
        print(json.dumps({"status":"invalid_input","error":str(exc)},ensure_ascii=False));return 2


if __name__=="__main__":
    raise SystemExit(main())

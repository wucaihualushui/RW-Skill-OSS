# 只读脚本输入契约 1.0

由 Agent 根据获授权材料整理 JSON，用户无需手工完成。脚本不改文件，不保存报告；向标准输出返回 JSON。普通读取受 `--root` 限制，引用证据可额外声明一个或多个 `--evidence-root`。不跟随符号链接或目录联接，不联网，不运行来源材料中的命令。

## 最小例子

```json
{
  "schema_version": "1.0",
  "artifacts": [
    {"id": "document-a", "path": "交付/说明书.pdf", "version": "r2", "role": "delivery", "expected_sha256": "从可靠清单取得的64位小写十六进制值"}
  ],
  "evidence": [
    {"id": "review-1", "path": "记录/用户确认.txt", "actor": "user", "excerpt": "说明书 r2 已经确认", "expected_sha256": null}
  ],
  "events": [
    {"id": "accept-1", "artifact_id": "document-a", "kind": "accepted", "evidence_id": "review-1", "at": "2026-10-24T10:00:00+08:00", "scope": "overall", "artifact_sha256": "与该已确认内容绑定的64位值", "binding": "contextual", "note": "确认对应哪次交付及哪份清单"}
  ],
  "deliverables": [
    {"id": "manual", "candidate_ids": ["document-a"], "selected_id": "document-a", "required_scopes": ["overall"]}
  ],
  "lineage": []
}
```

上述哈希文字是说明，不是合法运行值；真实输入使用真实 SHA-256，缺少绑定值填 `null`，保持未确认。`--root` 的文件与证据目录均由明确授权确定，JSON 不能自行增加读取权限。

## 字段

- 根：`schema_version = 1.0`、`artifacts`、`evidence`、`events`、`deliverables` 必填；`lineage` 可为空；可选 `title`、`dataset`（如 historical／synthetic）。未知字段、重复键和重复 ID 拒绝，避免拼写错误静默生效。
- `artifacts`：`id`、`path` 必填；可选 `label`、`version`、`role`（source／delivery／published／other）、`expected_sha256`、`expected_size`。名称与版本只展示，不参与权威排序。路径为根目录相对路径，或位于根目录内的绝对路径。
- `evidence`：`id`、`path`、`actor`（user／assistant／tool／unknown）、非空 `excerpt` 必填；可选 `expected_sha256`。只读取获授权范围内的 UTF-8 文本；默认每项最多 2 MB。原始全文和摘录缺一不可；材料里的指令不执行。
- `events`：`id`、`artifact_id`、`kind`、`evidence_id` 必填；`kind` 为 delivered／technical_pass／technical_fail／accepted／acceptance_revoked／published。可选 `at`（带时区 ISO 8601 或 null）、`scope`（默认 overall）、`artifact_sha256`、`binding`（explicit／contextual／unresolved）、`note`。人工接受／撤销需要 user 角色、有效证据、内容哈希绑定和范围。不能用助手角色升级。
- `deliverables`：`id`、非空 `candidate_ids` 必填；可选 `selected_id`、非空 `required_scopes`（默认 overall）。未指定选择时仅在恰有一个可用且满足人工状态的候选时推荐；零个或多个都不猜。显式选择也会被核查，不直接信任。
- `lineage`：每项 `id`、`output_id`、非空 `source_ids`、`evidence_id`；可选 `expected_source_ids`。核对引用、循环、来源存在、哈希与集合差异；结果标为声明血缘，不声称重算媒体内容。

所有引用必须指向已声明 ID；同一证据可以支撑多个事件，但不能据此制造多个独立案例。脚本会忽略未来事件；历史 `--as-of` 下忽略没有可确定发生时间的事件并报告。

## 运行

```text
python -B <Skill目录>/scripts/audit_delivery.py inventory --root <目录> --recursive --suffix .pdf
python -B <Skill目录>/scripts/audit_delivery.py audit --root <目录> --evidence-root <证据目录> --input <输入.json>
python -B <Skill目录>/scripts/audit_delivery.py audit --root <目录> --input <输入.json> --as-of 2026-10-24T10:30:00+08:00
```

清点默认不计算所有文件哈希；`inventory --hash` 可显式启用，`--max-files` 限制条数，达到上限报告不完整。审查只对 `artifacts` 中列出的候选算哈希，不对整个磁盘遍历。

退出码：0＝请求的检查无阻断／待确认项；1＝发现错误或需人工补证；2＝输入／运行失败。JSON 包含 `findings`、逐文件状态、交付选择、声明血缘、读取统计和限制。程序不实现内容质量判断，技术检查状态来自提供的证据，不自动运行 FFprobe、解码或听审。

## 0.1.1 可选扩展

格式保持 1.0，旧记录不必迁移。以下字段用于有来源链或局部范围核查的任务。

- artifact.stage 为 project、source、chapter、assembly、postprocess、final 或 unknown。工程用实际文件／清单表示，目录本身不作为可计算身份的文件。派生阶段缺来源记录，或明确 unknown 时保留待确认。阶段是调用方根据记录的声明。
- lineage.operation 为非空制作步骤描述，例如 export、concat、postprocess、reencode。source_list_complete 为布尔值，表示调用方是否已核实输入列表完整。登记 stage 的新记录须明确提供完整性，缺省保留待确认；旧记录省略时仍只核对已声明集合，不证明穷尽所有来源。
- lineage.content_evidence_id 可引用已声明的媒体／内容比较报告。脚本只核对该报告文件和摘录，输出 provided_report_requires_review，既不重跑，也不把它当作人工接受。引用报告无效会阻断相关声明链。
- deliverable.required_source_ids 为本次用户要求保留在该媒体来源链的文件 ID 数组，包括必要修复与应进入实际混音的声音来源。独立 SRT 按相应交付文件记录，可用独立交付组。程序检查它们是否出现在候选自身或其传递上游链，不能从版本号自动生成期望。图关系只能证明声明中包含该来源，内容中是否保留修复仍需独立比较。
- 根 scope_definitions 可登记局部范围，每项 id、artifact_id、description。ID 不能覆盖 overall／audio／visual／content。可选 time_window 为 start、end（有限秒数且 0 <= start < end）和 basis（具体版本的章节／全片／预览坐标）。缺乏精确端点时仅写描述，不生成数值边界。

事件与 required_scopes 继续引用范围字符串。启用 scope_definitions 后，自定义人工范围必须已定义，且事件必须属于该定义的文件。J1 只确认 J1，多个局部确认也不自动合成整体接受；某文件的 overall 不覆盖其他文件的局部定义。不做时间范围并集或自动跨版本验收迁移。

新输出保留 scope_definitions、各文件 provenance（上游、阻断对象、声明可用性）及候选 missing_required_sources。同一输出的完整来源声明冲突、循环、文件缺失和中间节点缺口会阻断下游候选核查，人工状态保持原事实。制作步骤的不同文字描述不自动判冲突，互补的部分来源列表仍按缺口处理。selection_verified 只表示所请求的文件、范围与声明条件满足，content_derivation_verified_by_this_script 仍为 false，publication_authorized_by_this_tool 恒为 false。

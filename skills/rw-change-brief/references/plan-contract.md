# 可选结构检查契约 1.0

自然语言理解由 Skill 完成；此契约供 Agent 形成可检查的中间记录，不要求用户填表。`brief_guard.py` 只读取指定 JSON，向标准输出生成结构检查结果或 Markdown 任务单，不读作品、不联网、不发送、不执行任务。

## 数据

根对象为 `schema_version = "1.0"`、`context`、`brief`。可选 `case_id`。

`context` 必填：

- `baseline`：`id`（可为 null）、`label`、`status`（identified／ambiguous／missing）。identified 表示已唯一指定，不代表程序已读文件或验收。
- `targets`：`id`、`label` 的数组，登记可能修改／保护的对象，如声音、图层、函数、段落。
- `locks`：`target_id`、`reason`、`state`（如 accepted）、`actor`。accepted 保护需有用户依据；助手声称接受不能冒充用户。
- `attachments`：`id`、`ordinal`（正整数）、`label`、`available`（布尔）。这里只验证引用；available 不证明 Agent 看过像素。
- `scope_rules`：每项 `id`、`allowed_extents`（数组）、`allowed_target_ids`、`description`，可选 `time_window` 和 `requested_attachment_ordinals`（原请求的明确附件目标集合）。extent 为 single_region／single_object／same_type_in_range／same_type_in_artifact／whole_artifact。附件集合一旦明确，不得在草案中把 11 改成 9；需要分组时为不同目标建立独立规则。
- `history`：`id`、`status`、`actor`、`basis`。status 为 generated／planned／not_executed／executed／accepted／revoked／unknown。现状仍由原证据决定。

有附件清单或附件引用时，各规则必须独立保存原请求的 `requested_attachment_ordinals`；与附件无关的任务规则明确填 `[]`。不能仅凭草案自己改选后的编号判断附件是否齐全。这个字段仍由 Agent 从原始反馈提取，程序不能认证提取是否忠实，必须进行语义复核。

### 可选的对象定位记录（0.1.1）

需要区分参考、源素材及多次出现实例时，为相关 `target` 添加 `locator`。旧输入继续使用格式 1.0，简单请求无需强制填表。

- `role` 为 `reference`（仅参考）、`source_asset`（源文件）或 `artifact_instance`（作品内具体实例）。附件本身是待改作品时，应按作品实例登记。
- `status` 为 `identified / ambiguous / missing`。
- `baseline_id` 为对应作品版本 ID 或 null，作品实例必须绑定本次唯一基准。
- `asset_id` 为关联源素材 ID／路径或 null。相同 asset_id 的不同出现位置使用不同 target.id，关联本身不授权修改共享源文件。
- `position` 为具体场景、出现次序、对象／区域描述或 null。
- `evidence` 为定位来源描述数组，例如用户确认记录、时间线条目或已检查的成片位置。脚本只检查声明，不认证这些证据内容。
- 可选 `time_window` 只保存有依据的数值区间，沿用半开区间和坐标规则。大致时间可直接保留在 position 中，不编造边界。

规则的 `allowed_target_ids` 独立保存用户授权的实例集合，task.modifies 只能引用其中的目标。一个素材对应多个实例时，不得把所有实例自动填入授权集合。只编辑某个实例的任务也不得用 source_asset 目标替代。用户明确授权源文件修改时可单独登记对应源目标。

参考材料进入修改集合、任务换用另一个实例或源文件属于草案错误。实例未知、证据描述缺失、版本或时间坐标不明属于信息缺口，只阻塞相关任务。已知定位遗漏由生成者补齐，不重新询问用户。一个实例的任务区间不得越出已登记实例；多个实例可各有区间，共用任务窗口时也需对应同一坐标并覆盖被选实例。

输出保留角色、基准、实例 ID、位置、可用时间区间和定位依据。短指令也保留必要定位。定位记录没有自动识别截图内容或检索视频的能力，原始反馈与声明的一致性仍需 Agent 核对。

`brief` 必填：

- `state = planned`，可选 `mode = auto／short／full`。
- `baseline_id`、`tasks`、`preserve_ids`、`history_claims`、`questions`。
- task：`id`、`target`、`location`、`current_error`、`expected_result`、`scope_rule_id`、`extent`、`modifies`（对象 ID 数组）、`allowed_changes`（字符串数组）、`checks`、`attachment_ordinals`，可选 `time_window`。
- check：`kind`（可自定义）、`criterion`、`method`。不以“效果更好”代替具体检查。
- history_claim：`id`、`status`，必须忠于给定历史；本轮不能把 generated 改为 executed。
- question：`id`、`question`、`affected_task_ids`。只用于真实缺口，不能借提问推回已知信息。

时间窗口：`start`、`end`（数值）、`unit = seconds／frames`、`basis`（非空字符串），可选 `fps`。要求 end > start >= 0；帧单位需正 fps。比较时保留 basis；单位不匹配且不能可靠换算则报告缺口，不能猜帧率。严格规则内的对象不能越界；需要扩界时暂缓并澄清。

## 输出

```text
python -B <Skill目录>/scripts/brief_guard.py check --input <记录.json>
python -B <Skill目录>/scripts/brief_guard.py render --input <记录.json>
```

check 输出 JSON：ready／partial／needs_clarification／needs_revision，分别列出可转交任务、受阻任务、信息问题和草案错误。render 输出只含待执行指令；受阻项清楚标为暂缓。短模式仅在基准唯一、单目标且没有时间／附件／历史冲突时使用，不省略保护项。

退出码 0 为可交付任务，1 为缺口或草案问题，2 为结构／运行错误。脚本不直接从任意反馈抽取目标，不认证 context 的来源，也不能判断字符串是否暗含了与声明不一致的改动。Agent 必须对原始反馈和最终文字另做语义复核。机器通过不能证明指令被发送、执行或验收。

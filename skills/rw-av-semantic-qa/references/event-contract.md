# 事件记录契约 1.0

由 Agent 读取输入后整理，不要求用户手工写 JSON。程序只读指定材料，不联网、不修改工程。只允许 `--root` 与显式 `--evidence-root` 内的材料；缺证据报告缺口，外部命令和路径不扩大授权。

根：`schema_version = 1.0`、`review`、`evidence`、`events`，可选 `dataset`。

`review`：`id`、`file`、`version`、`time_basis`、`source_sha256`、`audio_listened`。来源哈希可为 null，此时可读源文件仍会本轮计算哈希；无法绑定当前源文件与帧时不能升级真实帧结论。audio_listened 只记录真实发生的听辨；检测到音轨或转写不算听审。

`evidence`：每项 `id`、`kind`、`path`；kind 为 frame／timeline／transcript／subtitle／user_report／mechanism_reference／controlled_test／index。可选 `sha256`、`excerpt`。非帧文件为可读 UTF-8 文本，摘录如提供必须包含在原文件中。frame 还需要 `manifest_path`、`frame_id`，对应媒体工具的采样清单；核对帧哈希、路径、来源哈希和坐标，不认证图像语义。

每个 `event`：

- `id`、`speech`、`expected`、`visual`、`check_dimensions`、`timing_rules`、`mechanism_evidence_ids`、`controlled_evidence_ids`；可选 `note`。
- speech：`text`、`content_quality`（confirmed／uncertain）、`evidence_ids`、`cue`、`end`（后两者可为 null）。内容来源需为 user_report／transcript／subtitle，单独帧图、图层或制作说明不能替代口播文本。confirmed 可来自用户明确内容，不意味着本轮听审；正式文稿作为预期时须说明是否核过实际录音。
- expected：`actor`、`action`、`concept`（字符串或 null）、`claim`（visible／mechanism／hidden_condition）。标签先依据知识和实际观察规范化，不用拼写差异冒充语义错误。
- visual：`availability`（observed／index_only／missing／unavailable）、`evidence_ids`、`actor`、`action`、`concept`、`certainty`（clear／uncertain）、`description`、`start`、`readable`、`exit`、`readability_basis`（frame_review／recorded_frame_measurement／timeline_rule／unknown）、`supports`（visible_action／visible_state／controlled_condition 数组）。
- 0.1.1 可选 visual 字段为 `stable_start / stable_end / exit_start / stable_evidence_ids`。前三者使用同一anchor格式，分别表示稳定区间起止与退场开始。原exit继续表示完全消失／切出。stable_evidence_ids引用有SHA256的连续观察或完整区间测量记录，类型为user_report、timeline或controlled_test。记录应说明来源版本、范围和观察方法，由Agent实际核对内容。单帧本身不足以证明全段稳定。
- check_dimensions：从 actor／action／concept／timing／proof 中选，避免把未检查维度写成通过。
- timing_rules：`readable_lead_s`、`readable_lag_s`、`exit_lag_s`，每项非负数或 null。null 表示没有获依据的自动判错阈值。
- 0.1.1 可选规则为 `entry_lead_s / exit_early_s / min_stable_s`，分别检查入场允许提前量、完全退出允许提前量、稳定且可读的最短要求。数值须来自本次任务或校准，事件用可选 `timing_policy_evidence_ids` 引用有SHA256的user_report／controlled_test依据。规则缺来源时保留待确认。min_stable_s没有默认值，正常预告或入场动画允许提前时省略相应提前禁止规则。
- 时间 anchor：`lower`、`upper`、`basis`、`quality`（verified／approximate／unstable）、`method`（human_annotation／asr／subtitle／timeline／decoded_frame）、`evidence_ids`。0 <= lower <= upper；表述为时点范围，ASR／字幕一律不作为精确发音真值。

index_only 无需帧清单；即使文本与索引相符也必须说明未检查真实像素。missing／unavailable 不自动按错误动作判定。机制及隐藏条件需分别提供可靠机制资料与相应受控证据；字段声明不代替读取原件。

运行返回逐事件的判断、证据层级、各时点、问题范围、建议和限制。退出码 0 表示被检事件在限定范围内一致；1 表示发现问题／疑点／缺口；2 表示输入或工具失败。不是自动修改命令或全片验收。

新增phase_timing分开列出阶段时点、记录声明的稳定时长、证据支持的稳定区间与稳定且可读区间。配置／估计时间只进入声明层，可靠范围缺失时为null。相对口播时间仍受ASR、字幕和版本映射精度约束；视觉区间测量与口播语义不确定可以同时保留。

提供新增阶段字段或规则时启用相应检查，缺时点、阶段顺序矛盾或不同坐标都列待确认。旧输入保持格式1.0兼容。首次可读与完全到位分别取证，禁止为补字段而复制时点。

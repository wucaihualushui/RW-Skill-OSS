# 审查记录契约 1.0

Agent 根据材料整理 JSON，用户不必手写。所有时间为秒，原项目与显式 evidence-root 限定读取范围；所有路径为本地文件，不跟随链接、不联网。未知字段拒绝，避免拼错字段后静默失效。

接收制作记录时，将已核稿件、转写、剪辑记录、技术报告和可定位的历史观察分别列入 `evidence`，按版本绑定 `sources`。用 `observations` 保留疑点原 ID，`mappings` 只填有据的相邻直接段，缺映射保留待定位。无相关项才留空，缺材料在报告中列明。模型观察不填人审，使用 `confirmation: none`、`confirmed_content: null`，按实际证据填 reported_text。授权修改不等于确认修复。已移存文件按可信迁移记录及原哈希核验，新输入用已核实路径，旧证据原样保留。按脚本契约引用已有文件，不重复转写或重新生成等价证据。

根对象：`schema_version: "1.0"`、`selected_id`（字符串或 null）、`sources`、`evidence`、`script`、`transcripts`、`observations`、`mappings`。

- sources：`id / path / version / basis / sha256`，内容哈希必须给出且本轮核对。selected_id 必须明确指定；null 不按文件名、时间或候选顺序选择。
- evidence：`id / kind / path / sha256`，可选 `excerpt / source_id / source_sha256`。kind 为 human_note、asr、script、edit_record、technical、review_record；来源绑定需同时提供 source_id 与 source_sha256。历史消息本身不携带音频哈希时，由 Agent 阅读原始上下文和原文件映射后作绑定说明，不伪称消息原来就含哈希。
- script：null 或 `evidence_id / text / same_version`。text 必须在实际文本证据中；same_version 是明确核对声明，不能猜。
- transcripts：每项 `id / evidence_id / source_id / basis / method / segments`。method 为 asr 或 human_transcript。segments 为 `start / end / text`；ASR 时间一律近似，重复／重叠段保留但降低定位可信度。只有可读且绑定当前内容身份的证据才能使用。段文本需真实包含在该证据中；人工整理过的派生转写另存并说明来源，不能伪造原始 ASR 输出。
- observations：`id / type / source_id / basis / start / end / precision / expected_text / reported_text / confirmed_content / confirmation / intent / evidence_ids`。type 为 repetition、misread、omission、seam、truncation、pause、number_conflict、text_conflict；precision 为 approximate 或 documented。confirmation 为 none、historical_human、current_human；intent 为 unknown、unwanted、intentional、correct。confirmed_content 可为 null；未经人审不填成已听内容。人审需绑定同一 source_id／sha256 的 human_note，不能用制作者自述充当用户确认。documented 只表示记录坐标，不等于真实词音边界。
- observations 可选 `resolves`，为已声明的其他版本问题 ID 列表。只供当前版本的 correct／intentional 观察使用，表示人工明确确认这些具体历史项已修复或应保留。关闭还需要当前文件身份、有效绑定的人审原文和正确坐标。已知映射区间必须完全被本次确认范围覆盖，冲突人审继续待核。Agent 从原始确认及上下文绑定问题，不把助手说明或普通ASR通过写成人审。
- mappings：`id / from_id / to_id / evidence_id / segments`；segments 为 `source_start / source_end / target_start / target_end / relation`，relation 为 copy 或 crossfade。每段时长必须正且源／目标等长，按序不重叠；crossfade 的实际双来源混合只能给近似区段，变速和重排不支持。映射证据必须实际可读。不要省略删除间隙后伪造连续映射。

自动规则只扫描绑定转写中的相邻相同短句和片段内部明显相邻重复。文案差异按字符对齐，只是文本候选；同音词、ASR 幻觉、遗漏与口语改述均可能误报。单字重读、相隔较远重读可能漏报。人审 intentional／correct 在相交区间抑制“需要删改”方向，保留冲突供复核。

无法可靠映射时间时，observation 的 start、end 同时为 null，仍可引用其历史确认，但不生成伪造的 0 秒或剪点。script.text 应为与提供转写相对应的文案范围，不能拿全稿与局部转写差异冒充全稿漏读。

结果包含独立的 findings、coverage、mapping_checks 和人工复听表。分类为 historically_confirmed／human_confirmed／suspected／preserve／not_verifiable。所有建议均 report_only，不返回音频编辑命令。脚本始终 `genuine_audio_listening_by_script = false`。退出码 0 表示有限检查未产生待复听候选，1 表示候选、缺口或版本阻塞，2 表示输入／工具失败；0 也不表示整段音频听审通过。

0.1.1 保持输入格式1.0及旧字段兼容。其他版本中已提供的 unwanted／unknown 观察会生成 historical_followups；未关闭项同时进入当前 findings 和 audition_table，保留 origin 与原问题ID。旧版 correct／intentional 项作为正常内容保留。

一个有效直接copy映射可给当前复听窗口；多段、部分删除及crossfade保留分段 mapped_intervals，未知位置为null。多个直接映射、缺映射、文件或证据失配时仍保留待定位项。当前补丁不串联多跳映射。删除区间、转写一致或技术检查通过本身不关闭历史问题。

确认项示例可在当前观察中写 `"intent": "correct", "confirmation": "current_human", "resolves": ["old-tail"]`，其 evidence_ids 指向绑定当前文件的human_note。关闭结果保存在 historical_followups 的 resolved_by 中。各历史项分别确认，其他问题继续待核。

## 批量测量、A/B 和复听迁移

`scripts/audio_tools.py batch` 独立接收批量计划。根对象需有 `schema_version: "1.0"` 和 `sources`，可包含 `evidence`、`mappings`、`windows`、`pairs`、`followups`、`preview_pcm`。前三个数组的来源、证据和映射字段沿用上述契约。Agent 直接摘用现有审查输入或已核工程记录，统一使用各个文件解码零点起算的半开秒区间。章节时间先核对章在该文件中的起点。

| 列表 | 每项 |
| --- | --- |
| `windows` | `id / source_id / start / end`，可选 `basis / preview / silence_db / silence_min / seam_at`。默认只测量，`preview: true` 同时输出 WAV。 |
| `pairs` | `id / source_id / target_id / start / end`，可选 `basis / target_basis / target_window`。源和目标分别是 A、B。成功时导出两个独立 WAV，保留各自的真实长度。 |
| `followups` | 同 `pairs` 的坐标字段，可选 `precision`（`approximate` 或 `documented`）。未知旧坐标时两个端点均填 null。只迁移位置，原问题保留待复听。 |

`basis` 省略时沿用音源声明，另行填写时必须匹配。连续的直接 `copy` 映射可定位一个目标窗口。缺证据、版本失配、多个直接映射、删除间隙、交叉淡化或目标不连续时保留旧坐标和已知分段。碰到有实际记录的两版端点时，可填 `"target_window": {"start": 10.26, "end": 13.44, "evidence_id": "paired-index"}`，引用写明对应窗口的 `edit_record`。此项适用于有删停顿或等长修改的 A/B、以及已有明确双版本位置的复听记录。已知复制段端点与声明冲突时仍保留待确认。

使用 `rw-voiceover-production` 的 `render-report.json` 时，按实际基准轨和交付轨的路径及 SHA-256 声明两版，把 `audit_copy_segments` 直接填入 `mappings[].segments`，以该报告作为 `edit_record`。可把 `protected` 的源样本范围按报告采样率换成秒再取样。对照中的 float32 PCM 指纹提供指定窗口的技术比较，制作端原生保护区核验继续按原工具的实际字节证明。

`preview_pcm` 默认 `pcm_s16le`，或显式选 `pcm_s24le`。每个源在任务开始、交付前各核对一次内容指纹，任务内共用一次源媒体探测。测量与同窗口的试听副本共用一个 FFmpeg 调用。任一已绑定源在任务过程中变化时，当前批次停止发布。

结果为新目录下的 `batch.json`，含来源身份、分段、逐窗口测量、试听路径及实际读取统计。退出码 0 表示请求的技术测量和位置可用，1 表示有待确认项并保留其余可用结果，2 表示输入或执行失败。人工复听状态独立记录。

### 首剪风险筛查

先按文件身份、坐标、参数复用已有转写、低能量区间和剪点。只补当前决定需要的证据。需要广扫才按实际长度分窗，每窗最长 120 秒，留意切窗是否截断跨界停顿。合并可共用的近邻窗口，一批提交，优先关注剪口和前后字音、反常的停顿、停顿里的突出短响或气声。可用 `seam_at` 测剪口跳变，`preview` 只给需比较或复听的窗口。取一个有完整上下文的气口或留白作保护对照。

低能量只能定位间隔，峰值与跳变只能定位声学变化。短响类别、气口自然度和截字需用完整语境及可靠听辨或已有明确人审确定。缺这些证据时仅给最小复听窗，同一音源和参数的结果可以直接用于制作记录。

### 跨版测量与补查

这是提交 `batch` 前的选窗规则。现有工具只测传入窗口，不自动继承。不改旧报告，不把继承项写成新测，也不把扩展字段塞进 1.0 输入。

1. 核实原录、供体、两版 WAV 的实际 SHA-256 与各自记录，旧计划、报告及工具参数可追溯。要求相邻修订、同轨同时间基、相同音频参数和帧数，完整可靠的直接映射。核实际改动（含淡化、接缝）与授权范围，取得全部区外保护 PCM 逐帧一致的证据。缺证、时长改变、错源、映射歧义、淡化跨界或保护异常，不做跨版继承；扩大至全量复核，异常另报制作端。
2. 在新时间轴标出改动和可能波及的完整前后句、气口、章界、未决项与高风险区。所有剪辑边界重新检查。新增、改变或有疑问的剪口及上述范围相交的窗口必须新测并按原声复听。窗口贴边而缺少一侧上下文时也要扩大。稳定旧剪口只有两侧原生 PCM、位置及边界跳变重新核对一致且无风险时，才可引用其余技术测量。
3. 对其余窗口，要求整窗落在同一连续等位复制段。按实际起止帧、坐标、音轨、声道、解码与测量方法及版本、`silence_db`、`silence_min`、`seam_at` 等参数逐项匹配旧计划和成功结果。缺失、截断、过期、参数不同或冲突就新测。不要用列表下标或相同 ID 代替匹配。请求新试听文件时须从当前版生成。
4. 在已有制作记录里给出「新修订与窗 ID → 旧修订与窗 ID、原报告定位及指纹、等价依据」或「新测原因与结果」。只把待测窗组成新批次，按最终计划核对每窗恰有一个可追溯来源，另列未覆盖范围。结束前复核源身份不变。无有效证据的项不放行。听过的版本与范围单列，不转移听辨、验收或问题关闭状态。

例：仅在停顿内等长替换底声，长窗即使只碰到一个淡化样本也必须重测。远处的普通气口满足全部条件可引用旧值；同样远但有待核数字的窗口仍要新查。

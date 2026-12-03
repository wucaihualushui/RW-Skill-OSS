# review.json 契约 1.0

根：schema_version、before、after、task、alignment、checks、technical、audio。未知字段拒绝。

- before／after：`path / version / sha256`。sha256 为 null 或指定内容值，本轮始终计算；素材只在 root 内读取。
- 视频使用常见的本地单文件容器，如 MP4、MOV、MKV。播放列表、网络协议和符号链接／目录联接不能作为读入入口。FFmpeg／FFprobe 使用可信的绝对 PATH 目录。
- task：`path / sha256 / excerpt`，读取原始任务或其有来源的本地保留副本；excerpt 必须真实存在。
- alignment：`method / offset_seconds / tolerance_seconds / evidence`。method 为 same_timeline、fixed_offset、unresolved。`after_relative = before_relative + offset_seconds`，两侧分别相对各文件首个可靠视频 PTS；same_timeline 必须偏移 0。非零源起点不能直接当成内容偏移。tolerance_seconds 为允许 PTS 误差，不能冒充语义误差。evidence 为 null 或同 task 结构；fixed_offset 必须有实际证据。unresolved 不比较像素或对应音频。
- checks：数组，每项 `id / role / rect / start / end / sampling / objective / reference / tolerance / continuity / semantic_goal`。role 为 target、protected、undefined。rect 为原生 x,y,width,height；start、end 为 before 视频相对秒的半开区间 `[start,end)`，按帧呈现起点归属。静态图两者为 0。范围从帧中间开始时不包含此前已开始呈现的帧，不等于任意时刻的屏幕快照；需覆盖该帧时显式包含其起点。
- sampling：`mode / times`。mode 为 all_frames、times、image；times 模式给出区间内递增时间，其他模式 times 为空。times 取不早于请求且严格早于 end 的首个帧起点，返回实际时点；可能多次定位同一帧，不冒充不同独立画面。all_frames 核对源帧索引与实际输出 PTS，不从 fps 虚造帧数；单次 ROI 原始帧缓冲上限为 128 MiB、最多 1000 帧，索引也有上限，必要时分批覆盖。
- 0.1.2 新增可选采样模式 `stream_exact`，仍使用契约 1.0。仅用于 role=protected、objective=same、space=rgba 且三项数值容差均明确为 0 的视频检查，times 为空，reference 与 continuity 为 null。任务必须支持精确像素保护；有损容差不能改填 0 来启用该通道。原有模式及门限保持原义。
- objective 为 changed、same、reference_match、observe；protected 只能 same，undefined 只能 observe，避免偷偷扩大保护范围。target same 可用于“不该出现／保持状态”的数值核对，但不能自动证明语义。reference_match 需 reference。
- reference：null 或 `path / sha256 / description`。PNG 可为已裁成 ROI 大小的干净参考，不会自动裁切或变形；来源、语义与是否适用于整个生命周期需 Agent 另核。只允许 root 与显式 evidence-root 内证据。
- tolerance：`space / pixel_delta / max_changed_fraction / max_mae / reason`。space 为 luma 或 rgba。pixel_delta 为 0—255；比例为 0—1；MAE 为 0—255。全部阈值必须显式给出、reason 非空。不把差异率等于零用于有损项目的默认验收。
- continuity：null 或 `max_step_mae / max_pts_gap_seconds / reason`。任一阈值可为 null，其他为正数；只能在真正连续 all_frames 检查相邻运动，times 抽样不作连续性通过。静止不判掉帧；越阈仅疑似。
- semantic_goal 为字符串或 null，只记录目标，不作为自动语义判断。
- technical：`protect / duration_tolerance_seconds`。protect 从 width、height、fps、duration、audio_presence 选择；未选参数仍列出但不自动锁定。duration_tolerance_seconds 必须显式非负。
- 当前 fps 使用 FFprobe avg_frame_rate；原始 r_frame_rate 也保存在 probe 元数据中。平均帧率轻微不同可能来自封装或尾帧时长，需结合实际 PTS 解释，不直接判定掉帧或主观不流畅。
- audio：`mode / start / end`。mode 为 off 或 decoded_exact。start/end 同为 null 表示整轨；否则为 before 视频相对秒半开区间，映射至音频源时钟后裁取。仅支持已对齐、相同采样率和声道；偏移与区间依记录处理，整轨偏移非零时不比较。空采样、区间采样长度不足拒检；采样 PTS 不连续／整轨相对视频起点改变不能以相同哈希放行。只比较第一条音轨，输出不等于听审。

输出包含身份／参数、逐区域逐帧数值、对比 PNG、PTS 与覆盖、音频指纹、问题位置、语义未验证和验收建议。`time_coordinates` 定义轴与原点；`before_pts / after_pts` 为各文件视频相对秒，`*_source_pts` 保留源 ticks／time_base／exact_seconds，`*_decoded_pts` 保留实际滤镜时间；`timing_evidence` 记录索引、数量与端点依据。四种 status 为 verified、suspected_anomaly、unverified、not_comparable；verified 的 result 还需区分 same／different／within_tolerance，不等于验收通过。退出码 0 为声明范围内数值检查符合约束，1 为异常／缺口／无法比较，2 为输入／工具失败；均不代表用户验收状态。

0.1.1 输入字段仍为契约 1.0，但视频秒数的轴已明确。迁移 0.1.0 的非零起点记录时，先确认它原来是源 PTS 还是相对时间，不能盲目重放。零起点旧输入数值不变。跨到仍使用原始 PTS 的其他工具时，显式加回对应源原点；问题主体是 after 也不意味着 requested_window 自动属于 after。ASR 近似时间仍保持近似。

## 精确保护与边界（0.1.2）

stream_exact 每批最多跨 10 秒，使用原有源 PTS 索引与端点规则，再核对 FFmpeg SHA256 记录的源 ticks、数量及 RGBA8 ROI 字节数。每批指纹上限 16 MiB，索引上限与单命令 60 秒限制继续适用。前后数量、时间、像素格式或色彩解释无法对应时列为无法比较。全部批次完成后才给出 whole_requested_interval=true，中断时保留已完成数量及未完成状态。

该通道仅支持列明的 8 位格式与未旋转网格，比较所列解码 ROI。输入色彩字段一致也可能均未标注，不能据此认证实际显示色彩。高位深／HDR、复杂变速和自动颜色匹配需另行处理。frames 保存每帧相对时间、源 PTS 和 SHA256，mismatch_frames 为从 0 开始的本检查序号。精确相同为已验证像素一致，差异为疑似异常，语义与人工验收状态保持原义。

原始修改区间、其他保护区和前后边界分别登记为 checks，不能自动把未定义区域锁定。边界应依据真实帧起点选择，例如目标范围为 [2,4) 且相邻源帧在 1.875、4、4.125 秒，任务明确要求外部不变时，可另列 [1.875,2) 与 [4,4.125) 的同区域保护。示例只说明半开区间，不是通用帧率或默认边界长度。对象在更长范围仍可能有残留时应扩展检查覆盖，超出授权修改范围的问题继续只报告。

指纹检查全帧覆盖与人工查看截图分开。工具保存首末及最多 3 个差异位置的对比材料，不能把少量预览当成全片人工观看。音轨仍由既有 audio 选项独立检查。

## 分段时间轴对齐

同一对文件的改动前后存在不同偏移时，alignment 可使用 piecewise。此模式用 method、segments、tolerance_seconds、evidence，省略全局 offset_seconds。evidence 绑定已有且可核对的工程时间轴或逐段映射记录。同时间线、单一偏移与静态图沿用原契约。

segments 的每项为 source_start、source_end、target_start、target_end、relation。坐标分别相对旧版和新版的第一个可靠视频 PTS，时间区间为半开。可以直接复用同字段的 copy 映射，但先核对对应的是这两个视频的时间线；口播母轨的映射需要已有画面时间线依据。

| relation | 旧版坐标 | 新版坐标 | 检查行为 |
| --- | --- | --- | --- |
| copy | source_start、source_end | target_start、target_end | 前后同速等长，偏移为 target_start 减 source_start。在该区间执行原有帧比较。 |
| inserted | 两项均为 null | target_start、target_end | 标明新版新增，没有旧版像素可比较。 |
| deleted | source_start、source_end | 两项均为 null | 该旧版区间已删除，任何对此区间的比较留为无法比较。 |
| unresolved | 至少一侧提供完整区间 | 无依据的一侧两项均为 null | 保留已知范围，不计算偏移。 |

两侧各自不允许区间重叠。未写入的旧版区间视为映射缺失。每项 checks 继续用旧版的 start、end 表示范围，全部落在同一个 copy 区间才自动对齐。跨段或跨缺口按已有边界拆成同一输入中的多个 checks；不外推、不把部分覆盖算成通过。逐帧精确通道、普通像素比较和离散时点使用同一个局部偏移。分段下要求比较音轨时，显式给出一个同样落在单个保留段的区间。

在分段结果中，alignment.segments 记录声明的对应、增删和不确定区。每个可执行检查的 time_mapping 保存应用的偏移与新版区间。无对应的旧版检查标明映射缺失、已删除或不可靠。结果只证明实际对齐并比较的区域与帧；工程映射本身不证明像素相同。

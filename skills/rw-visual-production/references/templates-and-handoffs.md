# 模板与下游交接

## 使用模板

三个 JSON 模板是可复制的项目记录。`null` 表示尚待项目输入，空数组用于按实际对象增填。Agent 根据用户材料填写，用户可直接阅读结果。模板本身的结构完整不构成制作通过。

| 文件 | 填写内容 |
| --- | --- |
| [design-system.template.json](../assets/design-system.template.json) | 项目目标、风格参考、色彩职责、文字层级、区域、组件、图层和章节变化 |
| [visual-assets.template.json](../assets/visual-assets.template.json) | 资源来源、格式、运行时、主体配置，以及各展示实例的实际绘制路径、布局和观察证据 |
| [shot-plan.template.json](../assets/shot-plan.template.json) | 音源、时间映射、口播事件、镜头、各层关键帧与阅读窗口 |
| [sample-stage-checklist.md](../assets/sample-stage-checklist.md) | 样片确认、设计冻结、阶段继承、局部修复与最终合成记录 |

设计记录的 `general_method` 保存跨项目方法，`game_style` 保存当前游戏视觉来源，`project_configuration` 保存当前项目数值。通用方法描述颜色职责、信息关系与构图判断；颜色名称、色值、字体名和具体坐标进入当前风格或项目配置。填写后的配置版本与样片绑定，复制到新项目时从空模板重新选择风格。

资产的 `mode` 可使用 `native_animation`、`recorded_video`、`layered_animation` 或 `static_image`，另填 `motion_kind` 描述局部动画、整层运动或有意静止。每个实例的 `draw_path` 指向真实工程函数、图层或时间线条目。记录可见模式与选择理由。

布局使用当前设计中的区域／组件 ID。`scale` 为等比缩放，锚点写坐标和语义依据，`optical_balance` 记录脸、躯干、姿态与相邻间距的观察。只有代码参数时，画面判断保持待看。

镜头的事件均使用明确时间基。动画事件保存起止值、时长、缓动及层。`planned_readable` 与 `observed_readable` 分别记录。实际观察缺失时填写 `null`，后续核对时保留方法、范围和来源。

连续叙事需要跨段安排声音时，直接用现有导演方案或工程时间轴记录主导声音、受保护的对白和反应、实际入出点及需要续播的曲内范围。具体剪法见 [连续叙事的声音与衔接](continuous-narrative-sound.md)。这些信息随实际项目按需补充。

封面可在已有素材、参考和设计记录中登记选中的候选、实际输出和可编辑来源。交接局部修改时注明基准、目标图层、须保护的内容，以及要求独立出图或只预览裁切的展示条件。参见 [封面制作](cover-production.md)。

## 最小交接包

每次只整理当前需要的交接，不要求所有审查同时运行。

- **修改任务**交给 `rw-change-brief`，提供本轮用户反馈、基准、参考样片用途、具体实例和完整生命周期。其 `locator.role` 区分 reference、source_asset、artifact_instance。
- **视觉回归**交给 `rw-visual-regression`，提供 before／after 的路径、版本、哈希，原始修改任务、映射、目标与明确保护区域。读取其 `references/input-contract.md` 后生成当前支持的输入。压缩与色彩条件按实际记录。
- **音画审查**交给 `rw-av-semantic-qa`，提供句子证据、角色／组合／图标预期、实际画面观察、入场、首次可读、稳定与退出时点。读取其 `references/event-contract.md`。对每个头像或组合分别建立可核对事件，保留“或”“同时搭配”“替代”等关系。
- **交付审查**交给 `rw-delivery-audit`，提供源工程、渲染、修复、章节、合成、后处理的来源清单，以及用户确认原文和范围。其技术报告与用户确认分别登记。
- **口播问题**交给 `rw-voiceover-audit`，提供当前明确音源、文稿和坐标。原声修改按明确授权与相应工作流执行。

本包模板用于制作记录。下游 JSON 按各 Skill 当前契约转换，既有审查脚本继续核对相应证据。缺少下游 Skill 时保存可转交材料并说明待审范围。

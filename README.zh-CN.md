# RW-Skill

[English](README.md) · [贡献指南](CONTRIBUTING.md#中文) · [安全问题反馈](SECURITY.md) · [MIT 许可证](LICENSE)

RW-Skill 提供 9 个可在 Codex 中使用的视频制作与审查 Skill。可以单独用来写稿、精剪或检查，也可以沿文案、口播、画面制作、审查、归档交接材料。每个包自带工作说明，以及该 Skill 需要的模板、输入契约、本地工具和公开测试。Skill 正文为中文，可以用中文或英文发起任务。

## 9 个 Skill

| Skill | 功能 |
| --- | --- |
| [rw-script-writing](skills/rw-script-writing/SKILL.md) | 核对写稿证据，访谈创作者，整理大纲，撰写口播稿或修改指定段落。 |
| [rw-voiceover-production](skills/rw-voiceover-production/SKILL.md) | 按授权范围精剪真人录音，核对保护区，交付 WAV 和剪辑映射。 |
| [rw-voiceover-audit](skills/rw-voiceover-audit/SKILL.md) | 定位疑似重读、漏读和接缝，整理复听时点或音频片段。 |
| [rw-visual-production](skills/rw-visual-production/SKILL.md) | 设计封面和画面、接入已有动画、规划镜头，并用项目可用的渲染工具制作样片。 |
| [rw-av-semantic-qa](skills/rw-av-semantic-qa/SKILL.md) | 核对口播、字幕与画面动作、角色或图解，检查入场、可读、稳定展示和退出。 |
| [rw-visual-regression](skills/rw-visual-regression/SKILL.md) | 按实际帧时点比较新旧版本，核对保护区、边界、透明度、预览和可选音轨指纹。 |
| [rw-change-brief](skills/rw-change-brief/SKILL.md) | 把反馈整理成带基准版本、修改范围、保护项和验收方法的任务单。 |
| [rw-delivery-audit](skills/rw-delivery-audit/SKILL.md) | 检查交付文件身份、来源链、版本选择和审查或验收证据。 |
| [rw-project-archive](skills/rw-project-archive/SKILL.md) | 归档项目决策、返工和证据，并按授权制定可恢复的清理方案。 |

各包版本见 [发行清单](release.json)。

## 安装到 Codex

在要使用 Skill 的项目目录打开终端。已安装 Node.js 和 npm 时，可以从本发行版的本地目录批量安装。

```sh
npx skills@1.10.0 add /path/to/RW-Skill-OSS --agent codex --skill '*' --copy --yes
```

只装其中一个时，把 `--skill '*'` 换成 `--skill rw-visual-regression`。在 Windows 上，把示例路径换成实际的本地绝对路径并加引号。已有同名 Skill 时，首次体验可使用新项目。

首次运行 `npx` 通常需要从 npm registry 下载安装器。需要完全离线安装时，可按下文手动复制。Linux 已使用 Node.js 24 与 Skills CLI 1.10.0 验证安装。

手动安装时，把完整的 `skills/<name>/` 复制到目标项目的 `.agents/skills/` 下。安装后的入口为 `.agents/skills/<name>/SKILL.md`，同包的脚本和参考文件也要随目录保留。希望跨项目使用时，可安装到 `~/.agents/skills/`。打开项目中的 Codex，输入 `$rw-visual-regression`，也可以在 `/skills` 中查看可用项。 [Codex Skills 官方说明](https://developers.openai.com/codex/skills)

## 使用示例

- “用 `$rw-script-writing` 把 `notes.md` 整理成两分钟视频的大纲，标出还缺证据的说法。”
- “用 `$rw-change-brief` 把这些反馈整理成修改任务。以 `review-v2.mp4` 为基准，只改 00:24 的卡片，音轨保持原样。”
- “用 `$rw-visual-regression` 按 `review.md` 对比 `before.mp4` 和 `after.mp4`，检查标志区域，并输出所检查的首末帧预览。”

[合成画面比较示例](examples/README.md) 可在本地直接运行。命令行工具支持 `--help`，JSON 等结构化输入契约见各包的 `references/`。

## 依赖与测试

| 场景 | 所需工具 |
| --- | --- |
| 在 Codex 使用 Skill | Codex。使用上面的批量安装命令时另需 Node.js 和 npm。 |
| 运行本地分析脚本 | Python 3.12 为已验证版本。画面比较使用 Pillow，涉及视频或音轨解码时需要 PATH 上的 FFmpeg 和 FFprobe。 |
| 运行全部测试 | Python 3.12+、[requirements.txt](requirements.txt) 中的依赖，以及带 FFV1、libx264、PNG 和 PCM S16LE 编码器的 FFmpeg。 |
| 渲染或编辑实际作品 | 能处理当前素材的渲染工具或剪辑软件。视觉制作包提供模板和动效计算。 |
| 可选的本地语音识别 | NumPy 和 `sherpa-onnx` 或 `faster-whisper`，以及有使用权限、已准备在本机的模型。见 [口播剪辑契约](skills/rw-voiceover-production/references/edit-plan.md)。 |

从可信系统包管理器或 [FFmpeg 官网](https://ffmpeg.org/download.html) 安装 FFmpeg 和 FFprobe，分别用 `-version` 核对。媒体工具从绝对 PATH 目录选择可执行文件，读取常见的本地单文件媒体，例如 MP4、MOV、MKV 和 WAV。源文件、证据和输出使用项目实际路径。媒体输入不支持网络协议、播放列表和链接路径。在发行版目录创建虚拟环境并测试。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B scripts/test_all.py
```

Windows PowerShell 将 `.venv/bin/python` 换成 `& .\.venv\Scripts\python.exe`。运行示例时使用同一个解释器。测试按包独立运行，出现跳过会报告为全量验证未完成。自动测试使用合成媒体和记录，GitHub Actions 在 Windows 和 Linux 上运行全量测试。

归档 Skill 的文字流程已在一次性 Windows 合成项目中实操，覆盖授权暂存、恢复、永久删除和操作中断。物理跨卷恢复、真实项目清理、macOS、实际 ASR 模型和第三方编辑器中的真实项目渲染尚未验证。实听、实际观看和创作者确认各自需要证据。 [依赖许可证范围](THIRD_PARTY.md)

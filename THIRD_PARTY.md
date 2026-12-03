# License scope and dependencies / 许可证范围与依赖

The [MIT license](LICENSE) covers the RW-Skill instructions, Python source, project documentation, templates, and original synthetic fixtures and examples shipped in this repository. Tests generate their media locally with geometry, waveforms, or FFmpeg test signals. The source distribution contains no dependency binaries, model weights, fonts, or third-party footage. Use the upstream terms for a dependency or asset you install separately.

本项目的 [MIT 许可证](LICENSE) 覆盖随仓库提供的 RW-Skill 指令、Python 源码、项目文档、模板和原创合成夹具与示例。测试媒体由几何图形、波形或 FFmpeg 测试信号在本地产生。源码发行包未随附依赖二进制、模型权重、字体及第三方影像。自行安装的依赖与素材适用其上游条款。

| Dependency / 依赖 | Use and terms / 用途与条款 |
| --- | --- |
| FFmpeg and FFprobe | Separate executables for decode, probing and test video generation. FFmpeg describes its base license as LGPL-2.1-or-later. Builds enabling optional GPL components such as libx264 have separate GPL terms. Full tests require a build with libx264. [FFmpeg licensing](https://ffmpeg.org/legal.html) |
| Pillow | Image comparison, previews and synthetic fixtures. The tested Pillow wheel reports MIT-CMU. Consult the upstream and wheel notices for included components. [Pillow license](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| NumPy | Optional local speech recognition. NumPy source uses BSD-3-Clause. Binary distributions may carry additional component notices. [NumPy license](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| sherpa-onnx and faster-whisper | Optional speech-recognition engines. sherpa-onnx is Apache-2.0 and faster-whisper is MIT. Model weights and external runtimes have their own terms. [sherpa-onnx license](https://github.com/k2-fsa/sherpa-onnx/blob/master/LICENSE) · [faster-whisper license](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE) |
| Node.js, npm, Skills CLI and Codex | Independently installed tools for the optional install command or skill discovery. Their distributions and notices are maintained upstream. [Node.js license](https://github.com/nodejs/node/blob/main/LICENSE) · [npm license](https://github.com/npm/cli/blob/latest/LICENSE) · [Skills CLI license](https://github.com/vercel-labs/skills/blob/main/LICENSE) · [Codex license](https://github.com/openai/codex/blob/main/LICENSE) |

The project may mention media formats, editors or font families for interoperability. Check redistribution and model-use terms before adding research sources, footage, fonts, models, or demo assets to a fork or release.

工作流程可能以媒体格式、编辑器或字体家族作为兼容性参考。向分支或发行版加入研究素材、视频、字体、模型或示范资产前，需查明其使用及再分发条件。

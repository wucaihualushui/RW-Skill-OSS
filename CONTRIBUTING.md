# Contributing to RW-Skill

For a proposed change, identify the skill, the intended behavior, and a small way to reproduce the issue. Include the Python and FFmpeg versions for media bugs. Keep code, `SKILL.md`, and input contracts consistent. When a script changes, exercise the public entry point, an accepted case, and a rejected case.

Use the repository's GitHub **Issues** tab for installation, documentation and behavior bugs. Follow [private reporting instructions](SECURITY.md) for security issues. The bug template asks for the skill, version, environment and a synthetic example.

Use synthetic fixtures or assets you are authorized to redistribute. Explain where a third-party fixture comes from and what allows redistribution. Keep real project files, review transcripts, personal identifiers, credentials, machine-specific paths, and large generated outputs out of the repository.

Run `python -m pip install -r requirements.txt` and `python -B scripts/test_all.py`. If installation metadata changes, install into a clean project and confirm discovery in Codex. For a focused test, use `python -B -m unittest discover -s skills/<name>/tests -v` when that package has a `tests/` directory.

The maintainers reconcile public contributions with the canonical skill sources and regenerate the release from reviewed source files and public fixtures. Keep public examples generic. A report that requires restricted input can be reduced to a synthetic reproduction before it is shared.

By contributing material, you confirm that you can distribute it under this project's [MIT license](LICENSE).

## 中文

提交问题或改动时，说明涉及哪个 Skill、预期行为，以及最短的复现步骤。媒体问题附上 Python、FFmpeg 版本。改脚本时同步检查 `SKILL.md` 和输入契约，并运行正常入口的正反案例。

安装、文档和普通功能问题可使用 GitHub 仓库的 **Issues**。安全问题请按 [私下反馈说明](SECURITY.md) 处理。问题模板会提示填写 Skill、版本、环境和合成示例。

优先使用合成测试素材。使用第三方素材时注明来源和允许再分发的依据。真实项目文件、审片或聊天原文、个人标识、凭据、本机路径和大量生成物留在各自原处。

先运行 `python -m pip install -r requirements.txt` 和 `python -B scripts/test_all.py`。安装元数据有变化时，在干净项目重新安装并验证 Codex 发现。包内有测试目录时，也可以用 `python -B -m unittest discover -s skills/<name>/tests -v` 做定向复查。

维护者会将公开贡献同步到对应的正式源码，然后用经审查的文件和公开夹具重新生成发行版。提交的材料需可按本项目的 [MIT 许可证](LICENSE) 再分发。

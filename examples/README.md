# Synthetic visual regression example / 合成画面比较示例

This example creates two PNGs with a changed blue-to-orange panel and a protected marker. It compares both regions through the skill's regular CLI and writes an independent report. The example uses shapes drawn by Pillow.

示例生成两张 PNG，模拟信息块由蓝色改为橙色，同时保持右上角标记不变。脚本通过正式命令行比较两处区域，输出报告和对比图。画面由 Pillow 绘制。

Run from the repository root after installing [the Python dependency](../requirements.txt). Use a new output directory for each run.

安装 [Python 依赖](../requirements.txt) 后，在发行版根目录执行。重复运行时更换输出目录。

```sh
python -B examples/make_visual_example.py build/visual-example
python -B skills/rw-visual-regression/scripts/regression.py --root build/visual-example/project --evidence-root build/visual-example/evidence --input build/visual-example/evidence/review.json --output-dir build/visual-example/report
```

Expect exit code `0`. In `build/visual-example/report/report.json`, the panel is `change_observed` and the marker is `within_tolerance`. The PNG artifacts show the two regions before and after.

预期退出码为 `0`。`build/visual-example/report/report.json` 中，信息块的结果为 `change_observed`，保护标记为 `within_tolerance`。同目录的 PNG 可查看两个区域的前后对照。

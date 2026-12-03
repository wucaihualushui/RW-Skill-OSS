"""Write a synthetic still-image revision, task note, and ready-to-run review JSON."""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw


TASK = "Recolor the left panel. Preserve the top-right marker and its background."


def identity(path, version):
    return {"path": str(path), "version": version, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def make_check(name, role, rect, objective):
    return {"id": name, "role": role, "rect": rect, "start": 0, "end": 0,
            "sampling": {"mode": "image", "times": []}, "objective": objective, "reference": None,
            "tolerance": {"space": "rgba", "pixel_delta": 0, "max_changed_fraction": 0, "max_mae": 0,
                          "reason": "This synthetic PNG pair is lossless."},
            "continuity": None, "semantic_goal": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    source, evidence = output / "project", output / "evidence"
    source.mkdir()
    evidence.mkdir()
    before, after = source / "before.png", source / "after.png"
    for path, color in [(before, "#3973AC"), (after, "#DE812B")]:
        image = Image.new("RGB", (96, 64), "#F2F3EE")
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 16, 45, 48), fill=color)
        draw.ellipse((73, 9, 85, 21), fill="#2E7055")
        image.save(path)
    task_path = evidence / "task.txt"
    task_path.write_text(TASK + "\n", encoding="utf-8")
    review = {
        "schema_version": "1.0", "before": identity(before, "synthetic-v1"),
        "after": identity(after, "synthetic-v2"),
        "task": {"path": str(task_path), "sha256": hashlib.sha256(task_path.read_bytes()).hexdigest(),
                 "excerpt": TASK},
        "alignment": {"method": "same_timeline", "offset_seconds": 0, "tolerance_seconds": 0, "evidence": None},
        "checks": [make_check("panel", "target", [10, 14, 38, 37], "changed"),
                   make_check("marker", "protected", [70, 6, 20, 20], "same")],
        "technical": {"protect": ["width", "height"], "duration_tolerance_seconds": 0},
        "audio": {"mode": "off", "start": None, "end": None},
    }
    path = evidence / "review.json"
    path.write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()

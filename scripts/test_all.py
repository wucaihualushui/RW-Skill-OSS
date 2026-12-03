"""Run every public test suite, in separate Python processes per package."""

import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/rw-visual-regression/scripts"))
from media_guard import find_media_tool

COUNT = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


def check_dependencies():
    if sys.version_info < (3, 12):
        raise RuntimeError("Use Python 3.12 or newer for the full test suite.")
    from PIL import Image, __version__ as pillow_version

    tools = {name: find_media_tool(name) for name in ("ffmpeg", "ffprobe")}
    for tool, executable in tools.items():
        if not executable:
            raise RuntimeError(f"{tool} is required on PATH.")
        version = subprocess.check_output([executable, "-version"], text=True, encoding="utf-8",
                                          errors="replace", timeout=15)
        print(version.splitlines()[0], flush=True)
    encoders = subprocess.check_output([tools["ffmpeg"], "-hide_banner", "-encoders"],
                                       text=True, encoding="utf-8", timeout=15)
    for encoder in ("ffv1", "libx264", "png", "pcm_s16le"):
        if not re.search(rf"^\s+[VA][.A-Z]+\s+{encoder}\s", encoders, re.MULTILINE):
            raise RuntimeError(f"The FFmpeg build must include the {encoder} encoder.")
    Image.new("RGB", (1, 1))
    print(f"Python {sys.version.split()[0]} | Pillow {pillow_version}", flush=True)


def run_suite(directory):
    print(f"\n=== {directory.relative_to(ROOT).as_posix()} ===", flush=True)
    command = [sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", str(directory), "-v"]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    print(result.stdout, end="", flush=True)
    count = COUNT.search(result.stdout)
    total = int(count.group(1)) if count else 0
    skipped = re.search(r"\bskipped=(\d+)", result.stdout)
    return total, result.returncode == 0 and not skipped and total > 0


def main():
    check_dependencies()
    manifest = json.loads((ROOT / "release.json").read_text(encoding="utf-8"))
    suites = [ROOT / "tests"]
    for skill in manifest["skills"]:
        directory = ROOT / "skills" / skill / "tests"
        if directory.is_dir():
            suites.append(directory)
        else:
            print(f"{skill}: instructions covered by the distribution checks.")
    results = [run_suite(directory) for directory in suites]
    passed = all(ok for _, ok in results)
    print(f"\n{sum(count for count, _ in results)} tests across {len(results)} suites. "
          f"Full run without failures or skips: {'yes' if passed else 'no'}.", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    # Keep suite output printable on terminals with a limited encoding.
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        raise SystemExit(main())
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc

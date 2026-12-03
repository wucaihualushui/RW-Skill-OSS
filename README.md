# RW-Skill

[简体中文](README.zh-CN.md) · [Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md) · [MIT license](LICENSE)

RW-Skill is a collection of nine Agent Skills for making and reviewing edited videos with Codex. Use one skill for a focused task, or hand evidence from script writing to voiceover, visual production, review, and archiving. Each package contains instructions and any associated templates, input contracts, local tools, and public tests. The skill instructions are written in Chinese. You can give Codex your task in either language.

## Skills

| Skill | Use it for |
| --- | --- |
| [rw-script-writing](skills/rw-script-writing/SKILL.md) | Research claims, interview the creator, outline a video, draft narration, or revise a specified passage. |
| [rw-voiceover-production](skills/rw-voiceover-production/SKILL.md) | Edit recorded narration within approved ranges, verify protected audio, and export WAV files with an edit map. |
| [rw-voiceover-audit](skills/rw-voiceover-audit/SKILL.md) | Locate repeated takes, script discrepancies and edit seams, and produce clips or timing notes for listening review. |
| [rw-visual-production](skills/rw-visual-production/SKILL.md) | Plan covers and visuals, design layouts, integrate existing animation assets, and build reviewable samples with your rendering tools. |
| [rw-av-semantic-qa](skills/rw-av-semantic-qa/SKILL.md) | Compare narration or captions to visible actions and diagrams. Check entry, readability, stable display and exit from available evidence. |
| [rw-visual-regression](skills/rw-visual-regression/SKILL.md) | Compare revisions using actual frame timestamps, protected regions, alpha, previews, and optional decoded-audio checks. |
| [rw-change-brief](skills/rw-change-brief/SKILL.md) | Turn feedback into a revision request with a baseline, clear scope, protected content, and acceptance checks. |
| [rw-delivery-audit](skills/rw-delivery-audit/SKILL.md) | Check output identity, source lineage, version selection, and evidence for review or acceptance. |
| [rw-project-archive](skills/rw-project-archive/SKILL.md) | Capture project decisions and evidence, and plan recoverable cleanup within the user's approved scope. |

The [release catalog](release.json) lists all package versions.

## Install in Codex

Open a terminal in the project where you want to use the skills. With Node.js and npm available, install from a local copy of this repository.

```sh
npx skills@1.10.0 add /path/to/RW-Skill-OSS --agent codex --skill '*' --copy --yes
```

Use `--skill rw-visual-regression` in place of `--skill '*'` to install one. On Windows, substitute a quoted absolute path to the local repository. Use a new project for a first install if you already have a skill with the same name.

The first `npx` invocation normally fetches the installer from the npm registry. For a fully offline install, copy the package directories manually as described below. Linux installation was tested with Node.js 24 and Skills CLI 1.10.0.

For a manual install, copy the full `skills/<name>/` directory into `<your-project>/.agents/skills/`. The result should be `.agents/skills/<name>/SKILL.md` with its sibling resources. To reuse the skill across projects, Codex also supports `~/.agents/skills/`. Open Codex in the project, type `$rw-visual-regression`, or select a skill from `/skills`. [Codex Skills documentation](https://developers.openai.com/codex/skills)

## Try it

- **Plan a video.** “Use `$rw-script-writing` to turn `notes.md` into an outline for a two-minute video. Flag claims that still need a source.”
- **Hand off a revision.** “Use `$rw-change-brief` to turn my feedback into a task. Use `review-v2.mp4` as the baseline. Change the card at 00:24 and preserve the audio.”
- **Check a revision.** “Use `$rw-visual-regression` to compare `before.mp4` and `after.mp4` against `review.md`. Verify the logo region and show me the first and last checked frames.”

For a runnable first comparison, see the [synthetic visual regression example](examples/README.md). Command-line scripts also accept `--help`. The input contracts live in each skill's `references/` directory.

## Dependencies and tests

| Task | Dependencies |
| --- | --- |
| Load skills in Codex | Codex. Node.js and npm are only needed for the installer command above. |
| Run local analysis scripts | Python 3.12 is the tested runtime. Image comparison uses Pillow. Video or audio decoding uses FFmpeg and FFprobe on `PATH`. |
| Run the full test suite | Python 3.12+, [requirements.txt](requirements.txt), and a build of FFmpeg with the FFV1, libx264, PNG and PCM S16LE encoders. |
| Render or edit a real project | A renderer or editor that supports your source assets. The visual production skill includes planning templates and motion calculations. |
| Use optional local speech recognition | NumPy plus either `sherpa-onnx` for Paraformer or `faster-whisper`. Supply local model files you have permission to use. See the [voiceover contract](skills/rw-voiceover-production/references/edit-plan.md). |

Install FFmpeg and FFprobe from a trusted package manager or the [FFmpeg project](https://ffmpeg.org/download.html). Verify both with `-version`. The tools use executables in absolute `PATH` directories and read common self-contained local media such as MP4, MOV, MKV and WAV. Use a physical project path for source files, evidence and outputs. Network protocols, playlists, and linked paths are outside the supported media input boundary. From the repository, create a virtual environment and run the tests.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B scripts/test_all.py
```

On Windows PowerShell, use `& .\.venv\Scripts\python.exe` in place of `.venv/bin/python`. Run the example with the same interpreter. The runner reports any skips as incomplete. Automated tests use synthetic media and records. GitHub Actions runs the full suite on Windows and Linux.

The archive skill's written procedure was exercised on a disposable Windows project, including authorized staging, restoration, permanent deletion, and interrupted operations. Physical cross-volume recovery and cleanup of real projects have yet to be tested. macOS, model-backed ASR, and third-party rendering of a real project also remain unverified. Listening, visual judgment and creator acceptance require their own evidence. [Dependency terms](THIRD_PARTY.md)

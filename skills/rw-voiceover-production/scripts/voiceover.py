"""Render a bounded voiceover edit plan and verify the actual exported WAV."""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from audio_io import AudioError, decode, digest, encode_wav, local_file, probe, unique_json_keys


PCM_FORMATS = {16: "s16le", 24: "s24le", 32: "s32le"}


@dataclass(frozen=True)
class Span:
    start: int
    end: int

    @property
    def frames(self):
        return self.end - self.start

    def contains(self, other):
        return self.start <= other.start and other.end <= self.end

    def overlaps(self, other):
        return self.start < other.end and other.start < self.end

    def as_list(self):
        return [self.start, self.end]


@dataclass(frozen=True)
class Track:
    path: Path
    version: str
    sha256: str
    pcm: Path
    frames: int


@dataclass(frozen=True)
class Clip:
    source: str | None
    start: int = 0


@dataclass(frozen=True)
class Piece:
    frames: int
    first: Clip
    second: Clip | None = None
    keeps_baseline: bool = False


def require(condition, message):
    if not condition:
        raise AudioError(message)


def fields(obj, required, optional=()):
    require(isinstance(obj, dict), "需要 JSON 对象。")
    missing = set(required) - obj.keys()
    unknown = obj.keys() - set(required) - set(optional)
    require(not (missing or unknown), f"字段不匹配，缺少 {sorted(missing)}，未知 {sorted(unknown)}。")


def named(value):
    require(isinstance(value, str) and bool(value.strip()), "需要非空文本。")
    return value


def items(value):
    require(isinstance(value, list), "需要 JSON 数组。")
    return value


def integer(value, label):
    require(type(value) is int and value >= 0, f"{label} 需要非负整数样本帧。")
    return value


def span(value, frames, label):
    pair = items(value)
    require(len(pair) == 2, f"{label} 需要 [start, end]。")
    start, end = (integer(point, label) for point in pair)
    require(start < end <= frames, f"{label} 越界或为空：{pair}。")
    return Span(start, end)


def load_tracks(data, plan_dir, roots, scratch):
    sources = data["sources"]
    require(isinstance(sources, dict) and bool(sources), "需要至少一个可核对的音频源。")
    base = named(data["base"])
    require(base in sources, "剪辑基准未在 sources 中登记。")
    bound = {}
    for source_id, source in sources.items():
        named(source_id)
        fields(source, ("path", "version", "sha256"))
        path = local_file(named(source["path"]), plan_dir)
        require(any(path.is_relative_to(root) for root in roots), f"音源超出授权读取目录：{path}")
        checksum = named(source["sha256"]).lower()
        require(bool(re.fullmatch(r"[0-9a-f]{64}", checksum)), f"{source_id} 需要 SHA-256。")
        require(digest(path) == checksum, f"{source_id} 的实际文件与计划 SHA-256 不符。")
        bound[source_id] = (path, named(source["version"]), checksum, probe(path))
    info = bound[base][3]
    require(info.channels in (1, 2), "首版处理单声道或立体声的独立口播。")
    require(data["sample_rate"] == info.rate and type(data["sample_rate"]) is int,
            f"计划采样率与实际基准不符，基准为 {info.rate} Hz。")
    native_bits = next((bits for bits, fmt in PCM_FORMATS.items() if info.codec == f"pcm_{fmt}"), 24)
    bits = data.get("pcm_bits", native_bits)
    require(type(bits) is int and bits in PCM_FORMATS, "PCM 位深需要为 16、24 或 32。")
    pcm_format = PCM_FORMATS[bits]
    stride = (bits // 8) * info.channels
    tracks = {}
    for index, (source_id, (path, version, checksum, source_info)) in enumerate(bound.items()):
        require((source_info.rate, source_info.channels) == (info.rate, info.channels),
                f"{source_id} 与基准的采样率或声道不一致，先制作并绑定明确的同格式副本。")
        raw = scratch / f"source-{index}.pcm"
        decode(path, pcm_format, raw)
        frames, remainder = divmod(raw.stat().st_size, stride)
        require(frames > 0 and not remainder, f"{source_id} 无有效的完整 PCM 样本帧。")
        tracks[source_id] = Track(path, version, checksum, raw, frames)
    return tracks, info, bits


def compile_edits(data, tracks):
    """Build sample-exact copy and blend pieces. Evidence remains an Agent decision."""
    base = data["base"]
    total = tracks[base].frames
    mode = data["mode"]
    require(mode in ("production", "repair"), "mode 必须是 production 或 repair。")
    allow_retime = data.get("allow_retime", mode == "production")
    require(type(allow_retime) is bool, "allow_retime 必须是布尔值。")
    allowed = [span(value, total, "授权区") for value in items(data.get("allowed", []))]
    protected = [span(value, total, "保护区") for value in items(data.get("protected", []))]
    edits = items(data["edits"])
    require(not edits or protected, "有修改时须标明需保护的字音或已验收区间。")
    require(mode != "repair" or not edits or allowed, "局部返修需要具体授权区间。")

    pieces, changes = [], []
    cursor = 0
    target_cursor = 0
    for edit in edits:
        fields(edit, ("region", "kind", "basis", "note"), ("fade_frames", "donor"))
        region = span(edit["region"], total, "修改区")
        kind = edit["kind"]
        require(kind in ("trim", "replace", "silence"), f"未知处理类型：{kind}")
        require(edit["basis"] in ("human", "source_context"), "修改依据需要人审或已核对的原声上下文。")
        named(edit["note"])
        fade = integer(edit.get("fade_frames", 0), "淡化长度")
        effective = region
        if kind == "trim":
            effective = Span(region.start - fade, region.end + fade)
        require(0 <= effective.start and effective.end <= total, "接缝淡化越出基准音轨。")
        require(cursor <= effective.start, "修改及淡化需要按时间排序且互不相交。")
        require(not allowed or any(window.contains(effective) for window in allowed), "实际修改范围越出授权区。")
        require(not any(window.overlaps(effective) for window in protected), "实际修改范围触及保护区。")

        if cursor < effective.start:
            pieces.append(Piece(effective.start - cursor, Clip(base, cursor), keeps_baseline=True))
            target_cursor += effective.start - cursor
        require((kind == "replace") == ("donor" in edit), "仅 replace 使用并必须提供 donor。")
        if kind == "trim":
            result = [Piece(fade, Clip(base, effective.start), Clip(base, region.end))] if fade else []
        else:
            donor_id, donor_start, length = None, 0, region.frames
            if kind == "replace":
                donor = edit["donor"]
                fields(donor, ("source", "region"))
                donor_id = named(donor["source"])
                require(donor_id in tracks, "替换声源未绑定。")
                donor_span = span(donor["region"], tracks[donor_id].frames, "取用原声")
                donor_start, length = donor_span.start, donor_span.frames
            require(not fade or 2 * fade < min(length, region.frames), "两端淡化侵入内部处理区。")
            result = [Piece(length - 2 * fade, Clip(donor_id, donor_start + fade))]
            if fade:
                result.insert(0, Piece(fade, Clip(base, region.start), Clip(donor_id, donor_start)))
                result.append(Piece(fade, Clip(donor_id, donor_start + length - fade), Clip(base, region.end - fade)))

        produced = sum(piece.frames for piece in result)
        require(allow_retime or produced == effective.frames, "修改会移动时间轴，当前计划未授权。")
        changes.append({
            **edit,
            "effective_input": effective.as_list(),
            "output_region": [target_cursor, target_cursor + produced],
            "delta_frames": produced - effective.frames,
        })
        pieces.extend(result)
        cursor = effective.end
        target_cursor += produced

    if cursor < total:
        pieces.append(Piece(total - cursor, Clip(base, cursor), keeps_baseline=True))
    require(bool(pieces), "口播输出不能为空。")
    return pieces, changes, protected


def pcm_blocks(stream, start, frames, stride):
    stream.seek(start * stride)
    remaining = frames * stride
    while remaining:
        block = stream.read(min(remaining, 1024 * 1024))
        require(bool(block), "PCM 读取不完整。")
        remaining -= len(block)
        yield block


def clip_bytes(clip, frames, stride, tracks):
    if clip.source is None:
        return bytes(frames * stride)
    with tracks[clip.source].pcm.open("rb") as stream:
        return b"".join(pcm_blocks(stream, clip.start, frames, stride))


def blend(piece, channels, width, tracks):
    stride = channels * width
    first = clip_bytes(piece.first, piece.frames, stride, tracks)
    second = clip_bytes(piece.second, piece.frames, stride, tracks)
    output = bytearray()
    for frame in range(piece.frames):
        right_weight = (frame + 1) / (piece.frames + 1)
        for channel in range(channels):
            offset = frame * stride + channel * width
            a = int.from_bytes(first[offset:offset + width], "little", signed=True)
            b = int.from_bytes(second[offset:offset + width], "little", signed=True)
            value = round(a * (1 - right_weight) + b * right_weight)
            output.extend(value.to_bytes(width, "little", signed=True))
    return output


def write_pcm(raw, pieces, tracks, channels, width):
    stride = channels * width
    rendered = []
    cursor = 0
    with raw.open("xb") as target:
        for piece in pieces:
            inputs = [clip for clip in (piece.first, piece.second) if clip is not None]
            if piece.second is not None:
                target.write(blend(piece, channels, width, tracks))
                relation = "crossfade"
            elif piece.first.source is None:
                remaining = piece.frames * stride
                zeros = bytes(min(remaining, 1024 * 1024))
                while remaining:
                    block = zeros[:remaining]
                    target.write(block)
                    remaining -= len(block)
                relation = "silence"
            else:
                with tracks[piece.first.source].pcm.open("rb") as stream:
                    for block in pcm_blocks(stream, piece.first.start, piece.frames, stride):
                        target.write(block)
                relation = "copy"
            rendered.append({
                "relation": relation,
                "keeps_baseline": piece.keeps_baseline,
                "target": [cursor, cursor + piece.frames],
                "inputs": [
                    {"source": clip.source, "region": [clip.start, clip.start + piece.frames]}
                    for clip in inputs if clip.source is not None
                ],
            })
            cursor += piece.frames
    return rendered


def verify_wav(raw, wav, pcm_format, info, scratch):
    encode_wav(raw, wav, pcm_format, info.rate, info.channels)
    verified = scratch / "verify.pcm"
    decode(wav, pcm_format, verified)
    require(digest(raw) == digest(verified), f"导出重新解码与计划 PCM 不一致：{wav.name}")
    verified.unlink()


def chapter_spans(raw_chapters, frames):
    chapters = []
    cursor = 0
    for item in items(raw_chapters):
        fields(item, ("name", "region"))
        region = span(item["region"], frames, "章节")
        require(region.start == cursor, "章节需要在成轨坐标中顺序、连续。")
        cursor = region.end
        chapters.append((named(item["name"]), region))
    require(not chapters or cursor == frames, "分章需要覆盖完整成轨。")
    return chapters


def verify_protected(protected, rendered, raw, baseline, stride):
    copies = [
        (Span(*piece["inputs"][0]["region"]), Span(*piece["target"]))
        for piece in rendered if piece["keeps_baseline"]
    ]
    checks = []
    with baseline.pcm.open("rb") as original_pcm, raw.open("rb") as output_pcm:
        for guard in protected:
            match = next(((original, target) for original, target in copies if original.contains(guard)), None)
            require(match is not None, f"保护区未完整对应到实际复制区：{guard.as_list()}")
            original, target = match
            new_start = target.start + guard.start - original.start
            old_blocks = pcm_blocks(original_pcm, guard.start, guard.frames, stride)
            new_blocks = pcm_blocks(output_pcm, new_start, guard.frames, stride)
            require(all(a == b for a, b in zip(old_blocks, new_blocks, strict=True)),
                    f"保护区内的实际 PCM 发生变化：{guard.as_list()}")
            checks.append({"source": guard.as_list(), "target": [new_start, new_start + guard.frames]})
    return checks, copies


def audit_segments(copies, rate):
    """Unambiguous copies only. Blend and discarded intervals remain unmapped."""
    return [
        {"source_start": a.start / rate, "source_end": a.end / rate,
         "target_start": b.start / rate, "target_end": b.end / rate, "relation": "copy"}
        for a, b in copies
    ]


def render(plan_path, source_roots, output):
    plan_path = plan_path.resolve(strict=True)
    raw_plan = plan_path.read_bytes()
    data = json.loads(raw_plan.decode("utf-8-sig"), object_pairs_hook=unique_json_keys)
    fields(data, ("schema_version", "mode", "base", "sources", "sample_rate", "edits"),
           ("allow_retime", "allowed", "protected", "pcm_bits", "chapters"))
    require(data["schema_version"] == "1.0", "不支持该剪辑计划版本。")
    roots = [path.resolve(strict=True) for path in source_roots] or [plan_path.parent]
    require(all(path.is_dir() for path in roots), "source-root 必须为读取目录。")
    require(not output.is_symlink(), "输出目录不得是符号链接。")
    output = output.resolve()
    require(not output.exists() and output.parent.is_dir(), "输出需要位于已存在目录下的新位置。")
    with tempfile.TemporaryDirectory(prefix=".rw-voiceover-", dir=output.parent) as temporary:
        scratch = Path(temporary)
        export = scratch / "export"
        export.mkdir()
        tracks, info, bits = load_tracks(data, plan_path.parent, roots, scratch)
        pieces, changes, protected = compile_edits(data, tracks)
        frames = sum(piece.frames for piece in pieces)
        chapters = chapter_spans(data.get("chapters", []), frames)
        width = bits // 8
        stride = width * info.channels
        pcm_format = PCM_FORMATS[bits]
        raw = scratch / "master.pcm"
        rendered = write_pcm(raw, pieces, tracks, info.channels, width)
        require(raw.stat().st_size == frames * stride, "输出 PCM 长度与计划不一致。")
        protected_checks, copies = verify_protected(protected, rendered, raw, tracks[data["base"]], stride)
        wav = export / "voiceover.wav"
        verify_wav(raw, wav, pcm_format, info, scratch)

        chapter_outputs = []
        if chapters:
            (export / "chapters").mkdir()
        with raw.open("rb") as source:
            for index, (name, region) in enumerate(chapters, 1):
                part = scratch / "chapter.pcm"
                with part.open("xb") as target:
                    for block in pcm_blocks(source, region.start, region.frames, stride):
                        target.write(block)
                chapter = export / "chapters" / f"{index:02d}.wav"
                verify_wav(part, chapter, pcm_format, info, scratch)
                chapter_outputs.append({"name": name, "path": chapter.relative_to(export).as_posix(),
                                        "region": region.as_list(), "sha256": digest(chapter)})
                part.unlink()

        for source_id, track in tracks.items():
            require(digest(track.path) == track.sha256, f"{source_id} 在制作中发生变化，导出未交付。")
        report = {
            "schema_version": "1.0",
            "plan_sha256": hashlib.sha256(raw_plan).hexdigest(),
            "mode": data["mode"],
            "base": data["base"],
            "sources": {key: {"path": str(track.path), "sha256": track.sha256,
                              "version": track.version, "frames": track.frames}
                        for key, track in tracks.items()},
            "output": {"path": wav.name, "sha256": digest(wav), "frames": frames,
                       "sample_rate": info.rate, "channels": info.channels, "pcm_bits": bits},
            "edits": changes,
            "pieces": rendered,
            "chapters": chapter_outputs,
            "protected": protected_checks,
            "audit_copy_segments": audit_segments(copies, info.rate),
            "technical_verification": "decoded_pcm_matches_plan",
            "auditory_acceptance": "pending",
        }
        report_path = export / "render-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Reserve the destination exclusively. The completion report is moved last.
        output.mkdir()
        moved = []
        entries = [export / "chapters", wav, report_path] if chapters else [wav, report_path]
        try:
            for entry in entries:
                entry.rename(output / entry.name)
                moved.append(entry)
        except OSError:
            for entry in reversed(moved):
                (output / entry.name).rename(entry)
            output.rmdir()
            raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    command = subcommands.add_parser("render", help="按已核对计划生成新 WAV 与样本映射。")
    command.add_argument("--plan", type=Path, required=True)
    command.add_argument("--source-root", type=Path, action="append", default=[])
    command.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = render(args.plan, args.source_root, args.output_dir)
    except (AudioError, OSError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({"output": str(args.output_dir.resolve()), "frames": report["output"]["frames"],
                      "technical_verification": report["technical_verification"],
                      "auditory_acceptance": report["auditory_acceptance"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

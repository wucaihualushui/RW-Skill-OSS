"""Run local ASR for approximate search windows; this tool does not listen."""
import argparse
import os
from contextlib import contextmanager
import json
import math
import sys
import tempfile
from pathlib import Path

from audio_io import AudioError, decode, digest, local_file, local_path


RATE = 16000


def model_files(model, engine):
    names = ("model.int8.onnx", "tokens.txt") if engine == "paraformer" else ("model.bin", "config.json")
    return [local_file(name, model) for name in names]


def load_model(model, files, engine, language):
    if engine == "paraformer":
        import sherpa_onnx

        recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(files[0]), tokens=str(files[1]), num_threads=4, provider="cpu",
        )

        def recognize(signal, start, end):
            stream = recognizer.create_stream()
            stream.accept_waveform(RATE, signal)
            recognizer.decode_stream(stream)
            return [{"start": start, "end": end, "text": stream.result.text}]

        return sherpa_onnx.__version__, recognize

    from faster_whisper import WhisperModel, __version__

    recognizer = WhisperModel(str(model), device="cpu", compute_type="int8", local_files_only=True)

    def recognize(signal, start, end):
        segments, _ = recognizer.transcribe(
            signal, language=language, word_timestamps=True, condition_on_previous_text=False,
        )
        return [
            {"start": min(end, start + segment.start), "end": min(end, start + segment.end),
             "text": segment.text,
             "words": [{"word": word.word, "start": min(end, start + word.start),
                        "end": min(end, start + word.end)} for word in (segment.words or [])]}
            for segment in segments
        ]

    return __version__, recognize


def windows(audio, limit, numpy):
    """Prefer a quiet point near the end of a full model window."""
    cursor = 0
    step = RATE // 100
    limit = round(limit * RATE)
    while len(audio) - cursor > limit:
        start = cursor + int(limit * 0.8)
        blocks = (cursor + limit - start) // step
        tail = audio[start:start + blocks * step].reshape(-1, step)
        cut = start + int(numpy.argmin(numpy.mean(tail * tail, axis=1))) * step + step // 2
        yield cursor, cut
        cursor = cut
    if cursor < len(audio):
        yield cursor, len(audio)


@contextmanager
def model_runtime(directory):
    if directory is None:
        yield
        return
    if os.name != "nt":
        raise AudioError("runtime-dir 用于指定 Windows 本地 ONNX Runtime。")
    import ctypes

    dll = local_file(str(directory / "onnxruntime.dll"), Path.cwd())
    with os.add_dll_directory(str(dll.parent)):
        library = ctypes.WinDLL(str(dll))
        yield library


def transcribe(args):
    import numpy

    if not math.isfinite(args.start) or args.start < 0:
        raise AudioError("起点须为非负有限秒数。")
    if args.end is not None and (not math.isfinite(args.end) or args.end <= args.start):
        raise AudioError("出点须是大于起点的有限秒数。")
    maximum = args.max_window if args.max_window is not None else (6.5 if args.engine == "paraformer" else 21.0)
    if not math.isfinite(maximum) or maximum < 1:
        raise AudioError("转写分窗长度至少 1 秒。")
    source = local_file(str(args.input), Path.cwd())
    checksum = digest(source)
    model = local_path(args.model, Path.cwd())
    if not model.is_dir():
        raise AudioError("需要已存在的本地 ASR 模型目录。")
    files = model_files(model, args.engine)
    version, recognize = load_model(model, files, args.engine, args.language)
    options = ["-ac", "1", "-ar", str(RATE), "-ss", str(args.start)]
    if args.end is not None:
        options.extend(("-t", str(args.end - args.start)))
    with tempfile.TemporaryDirectory(prefix="rw-voiceover-asr-") as temporary:
        raw = Path(temporary) / "speech.pcm"
        decode(source, "f32le", raw, options)
        if not raw.stat().st_size:
            raise AudioError("指定窗口没有可解码的音频。")
        with raw.open("rb") as handle:
            audio = numpy.fromfile(handle, dtype="<f4")
        coverage, segments = [], []
        for start, end in windows(audio, maximum, numpy):
            left, right = args.start + start / RATE, args.start + end / RATE
            coverage.append({"start": left, "end": right})
            segments.extend(recognize(audio[start:end], left, right))
    if digest(source) != checksum:
        raise AudioError("音源在转写中变化，本次结果无法绑定。")
    return {"engine": args.engine, "engine_version": version, "path": str(source),
            "audio_sha256": checksum, "models": {file.name: digest(file) for file in files},
            "precision": "approximate", "coverage": coverage, "segments": segments,
            "genuine_listening": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--engine", choices=("paraformer", "whisper"), required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--language", default="zh")
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--end", type=float)
    parser.add_argument("--max-window", type=float)
    parser.add_argument("--runtime-dir", type=Path, help="Windows 上的本地 ONNX Runtime DLL 目录")
    args = parser.parse_args()
    try:
        if args.runtime_dir is not None and args.engine != "paraformer":
            raise AudioError("runtime-dir 只用于 Paraformer 的本地 ONNX Runtime。")
        with model_runtime(args.runtime_dir):
            output = transcribe(args)
    except (AudioError, OSError, ImportError, RuntimeError, ValueError) as exc:
        print(f"本地转写未完成：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

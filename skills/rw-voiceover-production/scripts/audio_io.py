"""Local PCM I/O shared by audio rendering and optional transcription."""
import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class AudioError(ValueError):
    pass


@dataclass(frozen=True)
class AudioInfo:
    rate: int
    channels: int
    codec: str


def digest(path):
    with path.open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
        return checksum.hexdigest()


def command(name, *args, capture=True):
    executable = shutil.which(name)
    if not executable:
        raise AudioError(f"找不到 {name}，无法完成本项媒体操作。")
    result = subprocess.run(
        [executable, *map(str, args)], check=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise AudioError(f"{name} 失败（{result.returncode}）：{detail}")
    return result.stdout


def probe(path):
    data = json.loads(command(
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=codec_name,sample_rate,channels", "-of", "json", path,
    ))
    streams = data["streams"]
    if len(streams) != 1:
        raise AudioError(f"需要只有一条音轨的明确口播文件：{path}")
    stream = streams[0]
    if not stream.get("sample_rate") or not stream.get("channels"):
        raise AudioError(f"无法读取采样率或声道数：{path}")
    return AudioInfo(int(stream["sample_rate"]), int(stream["channels"]), stream["codec_name"])


def decode(path, pcm_format, target, options=()):
    return command(
        "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-n",
        "-i", path, "-map", "0:a:0", *options, "-c:a", f"pcm_{pcm_format}",
        "-f", pcm_format, target,
    )


def encode_wav(raw, wav, pcm_format, rate, channels):
    command(
        "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-n",
        "-f", pcm_format, "-ar", rate, "-ac", channels, "-i", raw,
        "-map", "0:a:0", "-c:a", f"pcm_{pcm_format}", "-rf64", "auto", wav,
    )


def local_file(raw, relative_to):
    path = Path(raw)
    if not path.is_absolute():
        path = relative_to / path
    path = path.resolve(strict=True)
    if not path.is_file() or str(path).startswith(("\\\\", "//")):
        raise AudioError(f"需要本地普通文件：{path}")
    return path


def unique_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AudioError(f"JSON 字段重复：{key}")
        result[key] = value
    return result

"""Local-only scoped I/O; reused from the RW AV package without changing that package."""
import hashlib
import json
import os
from pathlib import Path


class VoiceError(ValueError):pass


def pairs(items):
    result={}
    for key,value in items:
        if key in result:raise VoiceError("JSON 重复键："+key)
        result[key]=value
    return result


def local_path(raw):
    if str(raw).startswith(("\\\\","//")) or "://" in str(raw):raise VoiceError("只读本地路径，不读取网络地址")
    return Path(os.path.abspath(raw))


def no_links(path):
    for p in (*reversed(path.parents), path):
        if p.is_symlink() or getattr(p,"is_junction",lambda:False)():raise VoiceError("不跟随符号链接或目录联接")


def root_path(raw):
    path=local_path(raw);no_links(path)
    if not path.is_dir():raise VoiceError("根目录不存在或不可读")
    return path.resolve()


def scoped_path(raw,base,roots):
    raw=Path(raw)
    path=local_path(raw if raw.is_absolute() else base/raw)
    if not any(path.is_relative_to(r) for r in roots):raise VoiceError("路径越出允许读取范围")
    no_links(path)
    resolved=path.resolve()
    if not any(resolved.is_relative_to(r) for r in roots):raise VoiceError("解析后的路径越界")
    if not resolved.is_file():raise VoiceError("需要可读取的本地普通文件")
    return resolved


def read_json(path):
    path=local_path(path);no_links(path)
    if not path.is_file():raise VoiceError("JSON 输入须为本地普通文件")
    return json.loads(path.read_text(encoding="utf-8-sig"),object_pairs_hook=pairs,parse_constant=lambda v:(_ for _ in ()).throw(VoiceError("非法 JSON 数值："+v)))


def digest(path):
    before=path.stat();value=hashlib.sha256()
    with path.open('rb') as stream:
        for blob in iter(lambda:stream.read(8*1024*1024),b''):value.update(blob)
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise VoiceError("文件在读取期间变化")
    return value.hexdigest()

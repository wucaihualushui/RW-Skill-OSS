"""Bounded real-frame sampler. Never edits source media, never overwrites outputs."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode=True
from qa_io import QAError,digest,local_path,no_links,root_path,scoped_path
from media_guard import MEDIA_INPUT_OPTIONS, find_media_tool


def run_media(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise QAError('媒体命令超时，采样未完成') from exc


def sample(project_root,input_path,output_dir,basis,times):
    root=root_path(project_root);source=scoped_path(input_path,root,[root])
    output=local_path(output_dir);no_links(output)
    if output.resolve().is_relative_to(root):raise QAError("采样输出必须位于原项目之外")
    if output.exists():raise QAError("输出目录已存在，使用新目录保留旧证据")
    if not source.is_file():raise QAError("源视频不存在")
    if not isinstance(basis,str) or not basis.strip():raise QAError("需要明确版本与时间坐标")
    if not times or len(times)>32 or any(type(t) not in {int,float} or not math.isfinite(t) or t<0 for t in times):raise QAError("每次提供 1—32 个有效秒数")
    ffprobe,ffmpeg=find_media_tool('ffprobe'),find_media_tool('ffmpeg')
    if not ffprobe or not ffmpeg:raise QAError("本机缺少 FFprobe 或 FFmpeg；可改做文本／索引检查")
    probe_command=[ffprobe,'-v','error',*MEDIA_INPUT_OPTIONS,'-show_format','-show_streams','-of','json',str(source)]
    probe=run_media(probe_command)
    if probe.returncode:raise QAError("FFprobe 无法读取源文件："+probe.stderr[:500])
    metadata=json.loads(probe.stdout);video=next((s for s in metadata.get('streams',[]) if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    if video is None:raise QAError("源文件没有视频流")
    duration=float(metadata['format']['duration'])
    if any(t>=duration for t in times):raise QAError("采样时间超过源片长度")
    before=(source.stat().st_size,source.stat().st_mtime_ns)
    source_hash=digest(source);output.mkdir(parents=True,exist_ok=False)
    manifest={'schema_version':'1.0','sampled_at':datetime.now(timezone.utc).isoformat(),'time_basis':basis,'source':{'path':str(source),'sha256':source_hash,'bytes':before[0],'mtime_ns':before[1]},'probe_command':probe_command,'probe':metadata,'audio_listened':False,'frames':[],'limits':'抽帧不等于视觉观察；没有听辨音频；仅覆盖列出的 PTS。'}
    for number,second in enumerate(times,1):
        target=output/f'frame-{number:03d}.png'
        command=[ffmpeg,'-hide_banner','-nostdin','-loglevel','info','-copyts','-ss',str(second),*MEDIA_INPUT_OPTIONS,'-i',str(source),'-map','0:'+str(video['index']),'-an','-vf','scale=1280:-2,showinfo','-frames:v','1','-fps_mode','passthrough','-n',str(target)]
        process=run_media(command)
        matches=re.findall(r'\bn:\s*0\s+pts:\s*-?\d+\s+pts_time:([-+.0-9eE]+)',process.stderr)
        actual=float(matches[0]) if matches else None
        row={'id':f'f{number:03d}','requested_seconds':second,'actual_pts_seconds':actual,'path':str(target),'exit_code':process.returncode,'command':command,'stderr':process.stderr,'sha256':digest(target) if target.is_file() else None,'visual_reviewed_by_sampler':False}
        manifest['frames'].append(row)
        (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if process.returncode or actual is None:raise QAError("帧采样或 PTS 读取失败，已保留现场："+str(target))
    after=(source.stat().st_size,source.stat().st_mtime_ns)
    if after!=before:raise QAError("源文件在采样期间变化，结果不能绑定同一版本")
    manifest['source_metadata_unchanged']=True
    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return manifest


def main():
    parser=argparse.ArgumentParser(description="只读抽取少量真实视频帧")
    parser.add_argument('--root',required=True);parser.add_argument('--input',required=True);parser.add_argument('--output-dir',required=True);parser.add_argument('--basis',required=True);parser.add_argument('--times',required=True)
    args=parser.parse_args()
    try:
        times=[float(v) for v in args.times.split(',')]
        result=sample(args.root,args.input,args.output_dir,args.basis,times)
        print(json.dumps({'manifest':str(local_path(args.output_dir)/'manifest.json'),'source_sha256':result['source']['sha256'],'sampled_frames':len(result['frames']),'audio_listened':False},ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,TypeError,KeyError,StopIteration) as exc:
        print(json.dumps({'status':'sampling_unavailable','error':str(exc)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())

"""Native-grid read-only media measurements. No scene or object understanding."""
from __future__ import annotations
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import subprocess
from PIL import Image, ImageChops, ImageStat, ImageDraw
from visual_io import VisualError, digest
from timing import timeline,origin,rational,seconds,frame_index,snap_epsilon
from media_guard import MEDIA_INPUT_OPTIONS, find_media_tool

MAX_BYTES = 128*1024*1024
IMAGE_SUFFIXES = {'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}


def run(command):
    try:
        result = subprocess.run(command, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise VisualError('媒体命令超时，未完成检查') from exc
    if result.returncode:
        raise VisualError('媒体命令失败：'+result.stderr.decode('utf-8','replace')[-600:])
    return result


def probe(path):
    if path.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(path) as im:
            if getattr(im,'n_frames',1) != 1: raise VisualError('多帧图片请按视频检查')
            return {'kind':'image','width':im.width,'height':im.height,'fps':None,'duration':None,
                    'audio_presence':False,'orientation':im.getexif().get(274,1),'mode':im.mode}
    tool=find_media_tool('ffprobe')
    if not tool: raise VisualError('缺少 FFprobe')
    cmd=[tool,'-v','error',*MEDIA_INPUT_OPTIONS,'-show_format','-show_streams','-of','json',str(path)]
    data=json.loads(run(cmd).stdout);video=next((s for s in data['streams'] if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    if video is None: raise VisualError('文件没有视频画面')
    audios=[s for s in data['streams'] if s.get('codec_type')=='audio']
    try:fps=Fraction(video.get('avg_frame_rate','0/1'))
    except (ValueError,ZeroDivisionError):fps=Fraction(0)
    clock=timeline(video,data.get('format',{}))
    return {'kind':'video','width':video['width'],'height':video['height'],'fps':float(fps) if fps>0 else None,
            'duration':clock['duration'],'time_base':video['time_base'],'timeline':clock,
            'video_index':video['index'],'audio_presence':bool(audios),'audio_streams':audios,
            'rotation':next((s.get('rotation') for s in video.get('side_data_list',[]) if 'rotation' in s),0),
            'probe_command':cmd,'probe':data}


def frame_images(path,meta,rect,start,end,mode,times):
    x,y,w,h=rect
    if x+w>meta['width'] or y+h>meta['height']: raise VisualError('ROI 超出原生画布')
    if meta['kind']=='image':
        if mode!='image': raise VisualError('静态图必须使用 image 模式')
        with Image.open(path) as im: return [{'pts':None,'image':im.convert('RGBA').crop((x,y,x+w,y+h))}],[]
    if mode=='image': raise VisualError('视频不能以单张静态图模式冒充检查')
    source_tb=rational(meta['time_base'])
    if start<0: raise VisualError('检查起点早于源视频起点')
    tool=find_media_tool('ffmpeg')
    if not tool: raise VisualError('缺少 FFmpeg')
    frame_size=w*h*4;cap=min(1000,MAX_BYTES//frame_size)
    if cap<1: raise VisualError('ROI 单帧超过内存上限')
    if mode=='all_frames' and meta['fps'] is not None and (end-start)*meta['fps']*frame_size>MAX_BYTES:
        raise VisualError('连续 ROI 缓冲超过 128 MiB，请将区间分批，不静默缩小覆盖')
    if mode=='times' and len(times)*frame_size>MAX_BYTES: raise VisualError('抽样总量超过内存上限')
    base=origin(meta);result=[];commands=[]
    intervals=[(start,end,False)] if mode=='all_frames' else [(t,end,True) for t in times]
    for left,right,first_only in intervals:
        expected,proof,index_command=frame_index(path,meta,left,right,run,first_only)
        if len(expected)>cap:raise VisualError('实际帧数超过原缓冲上限，请分批')
        trim_start=expected[0]['pts']-source_tb/2;trim_end=expected[-1]['pts']+source_tb/2
        seek=max(base,expected[0]['pts']-1)
        # Select indexed integer clock units, avoiding trim's decimal-duration rounding.
        # settb rescales units only; source-PTS identity and output count are checked below.
        filters=f"settb=expr={source_tb},trim=start_pts={expected[0]['ticks']}:end_pts={expected[-1]['ticks']+1},crop={w}:{h}:{x}:{y}:exact=1,format=rgba,showinfo"
        cmd=[tool,'-hide_banner','-nostdin','-loglevel','info','-copyts']
        format_start=rational(meta.get('probe',{}).get('format',{}).get('start_time',str(min(0,base))))
        fast_seek=base==0 and format_start==0 and seek>=0
        if fast_seek:cmd+=['-ss',seconds(seek)]
        read_origin=seek if fast_seek else format_start
        cmd+=['-t',seconds(trim_end-read_origin+1),'-noautorotate',*MEDIA_INPUT_OPTIONS,'-i',str(path),
             '-map','0:'+str(meta['video_index']),'-an','-vf',filters,'-frames:v',str(len(expected)+1),'-fps_mode','passthrough','-c:v','rawvideo','-pix_fmt','rgba','-f','rawvideo','pipe:1']
        decoded=run(cmd);commands.append(index_command)
        if 'end_index_command' in proof:
            commands.append(proof['end_index_command'])
        commands.append(cmd)
        log=decoded.stderr.decode('utf-8','replace')
        filter_tb=re.findall(r'config in time_base:\s*([0-9]+/[0-9]+)',log)
        if not filter_tb:raise VisualError('没有取得实际滤镜时间基')
        actual_tb=Fraction(filter_tb[-1])
        logged=[(int(index),int(value)) for index,value in re.findall(r'\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:',log)]
        n=len(decoded.stdout)//frame_size
        # FFmpeg may pre-read a B-frame through filters after output -frames:v is met.
        # Raw output contains the first n filter frames; never claim the extra logged frame was output.
        if not n or n!=len(expected) or len(decoded.stdout)%frame_size or len(logged)<n or [i for i,_ in logged[:n]]!=list(range(n)) or n>cap:
            raise VisualError('帧数据、PTS 或缓冲数量不完整')
        precision_bound=(source_tb+actual_tb)/2+snap_epsilon(source_tb)
        for i,source in enumerate(expected):
            decoded_pts=logged[i][1]*actual_tb
            hits=[p for p in proof['indexed_source_ticks'] if abs(p*source_tb-decoded_pts)<=precision_bound]
            if hits!=[source['ticks']]:raise VisualError('源索引与实际解码 PTS 不能唯一对应，拒绝强配帧')
            result.append({'pts':float(source['pts']-base),'source_pts':{'ticks':source['ticks'],'time_base':str(source_tb),'exact_seconds':str(source['pts'])},
               'decoded_pts':{'ticks':logged[i][1],'time_base':str(actual_tb),'exact_seconds':str(decoded_pts)},
               'duration_seconds':float(source['duration']) if source['duration'] is not None else None,
               'image':Image.frombytes('RGBA',(w,h),decoded.stdout[i*frame_size:(i+1)*frame_size])})
        result[-len(expected)]['coverage_evidence']=proof
    return result,commands


def premultiplied(im):
    r,g,b,a=im.convert('RGBA').split()
    return Image.merge('RGBA',(ImageChops.multiply(r,a),ImageChops.multiply(g,a),ImageChops.multiply(b,a),a))


def difference(first,second,tolerance):
    if first.size!=second.size: raise VisualError('比较图像尺寸不同')
    space=tolerance['space']
    a=first.convert('L') if space=='luma' else premultiplied(first)
    b=second.convert('L') if space=='luma' else premultiplied(second)
    diff=ImageChops.difference(a,b);stats=ImageStat.Stat(diff)
    planes=diff.split();largest=planes[0]
    for plane in planes[1:]:largest=ImageChops.lighter(largest,plane)
    hist=largest.histogram();pixels=first.width*first.height
    changed=sum(count for value,count in enumerate(hist) if value>tolerance['pixel_delta'])/pixels
    mae=sum(stats.mean)/len(stats.mean)
    alpha=ImageChops.difference(first.convert('RGBA').getchannel('A'),second.convert('RGBA').getchannel('A')).getextrema()[1]
    return {'mae':mae,'changed_fraction':changed,'max_channel_delta':max(v[1] for v in stats.extrema),'alpha_max_delta':alpha,
            'within_tolerance':mae<=tolerance['max_mae'] and changed<=tolerance['max_changed_fraction']}


def composite_preview(image,background):
    rgba=image.convert('RGBA');bg=Image.new('RGBA',rgba.size,'#eeeeee' if background=='checkerboard' else background)
    if background=='checkerboard':
        draw=ImageDraw.Draw(bg)
        for y in range(0,rgba.height,8):
            for x in range(0,rgba.width,8):
                if (x//8+y//8)%2:draw.rectangle((x,y,x+7,y+7),fill='#cccccc')
    return Image.alpha_composite(bg,rgba).convert('RGB')


def preview_panel(images,path,names):
    width=min(images[0].width,640);height=max(1,round(images[0].height*width/images[0].width))
    panel=Image.new('RGB',(width*3,height+28),'#222222');draw=ImageDraw.Draw(panel)
    for i,(image,name) in enumerate(zip(images,names)):
        panel.paste(image.convert('RGB').resize((width,height)),(i*width,28));draw.text((i*width+4,5),name,fill='white')
    panel.save(path)
    return {'path':str(path),'sha256':digest(path)}


def save_panel(before,after,path,label):
    # Original source files stay untouched. Full-size decoded evidence is separate from all previews.
    path=Path(path);before=before.convert('RGBA');after=after.convert('RGBA')
    evidence={}
    for side,image in [('before',before),('after',after)]:
        p=path.with_name(path.stem+'-'+side+'-decoded-rgba.png');image.save(p)
        evidence[side]={'path':str(p),'sha256':digest(p),'width':image.width,'height':image.height,'mode':'RGBA'}
    a=composite_preview(before,'checkerboard');b=composite_preview(after,'checkerboard')
    result=preview_panel([a,b,ImageChops.difference(a,b)],path,['BEFORE checkerboard','AFTER checkerboard','VISIBLE ABS DIFF (no gain)'])
    result.update(label=label,display_resize_only=False,preview_kind='composited_checkerboard_diagnostic',
                  decoded_roi_evidence=evidence,not_original_file_bytes=True,
                  limits='预览有合成背景／缩略，不是原始像素证据；细边和残留请打开原尺寸解码 RGBA／alpha。')
    transparent=min(before.getchannel('A').getextrema()[0],after.getchannel('A').getextrema()[0])<255
    result['has_transparency']=transparent
    if transparent:
        result['background_previews']={}
        for name in ['black','white']:
            a=composite_preview(before,name);b=composite_preview(after,name);p=path.with_name(path.stem+'-'+name+'.png')
            result['background_previews'][name]=preview_panel([a,b,ImageChops.difference(a,b)],p,['BEFORE '+name,'AFTER '+name,'VISIBLE ABS DIFF (no gain)'])
        aa,ab=before.getchannel('A'),after.getchannel('A');ad=ImageChops.difference(aa,ab);result['alpha_evidence']={}
        for name,image in [('before',aa),('after',ab),('difference',ad)]:
            p=path.with_name(path.stem+'-alpha-'+name+'.png');image.save(p);result['alpha_evidence'][name]={'path':str(p),'sha256':digest(p),'mode':'L','gain':1}
        p=path.with_name(path.stem+'-alpha-panel.png');result['alpha_preview']=preview_panel([aa,ab,ad],p,['ALPHA BEFORE','ALPHA AFTER','ALPHA ABS DIFF (no gain)'])
        box=ad.getbbox()
        if box:
            box=(max(0,box[0]-4),max(0,box[1]-4),min(before.width,box[2]+4),min(before.height,box[3]+4))
            p=path.with_name(path.stem+'-alpha-zoom.png');crops=[im.crop(box).resize(((box[2]-box[0])*4,(box[3]-box[1])*4),Image.Resampling.NEAREST) for im in [aa,ab,ad]]
            result['alpha_zoom']={**preview_panel(crops,p,['ALPHA BEFORE x4','ALPHA AFTER x4','ALPHA DIFF x4, no gain']),'crop_box':list(box),'spatial_zoom':4,'gain':1}
    return result


def audio_hash(path,meta,start=None,end=None):
    stream=meta['audio_streams'][0];tool=find_media_tool('ffmpeg')
    if not tool: raise VisualError('缺少 FFmpeg')
    base=origin(meta);filters=[]
    if start is not None:filters.append('atrim=start='+seconds(base+rational(start))+':end='+seconds(base+rational(end)))
    filters+=['aformat=sample_fmts=flt','ashowinfo']
    command=[tool,'-hide_banner','-v','info','-nostdin','-copyts',*MEDIA_INPUT_OPTIONS,'-i',str(path),'-map','0:'+str(stream['index']),'-vn','-af',','.join(filters),'-c:a','pcm_f32le','-f','hash','-hash','sha256','pipe:1']
    response=run(command);text=response.stdout.decode('utf-8','replace');match=re.search(r'SHA256=([a-fA-F0-9]{64})',text)
    if not match:raise VisualError('没有取得音频解码指纹')
    entries=[(float(t),int(n)) for t,n in re.findall(r'\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([-+.0-9eE]+).*?nb_samples:(\d+)',response.stderr.decode('utf-8','replace'))]
    count=sum(n for _,n in entries);rate=int(stream['sample_rate'])
    if not count:raise VisualError('音频区间没有实际采样，不能以空哈希放行')
    if start is not None and abs(count-float((rational(end)-rational(start))*rate))>1:
        raise VisualError('实际音频采样长度不足／超出请求区间，无法确认时间保护')
    continuous=all(abs(t2-(t1+n/rate))<=1/rate+1e-6 for (t1,n),(t2,_) in zip(entries,entries[1:]))
    return {'sha256':match.group(1).lower(),'command':command,'sample_rate':stream['sample_rate'],'channels':stream['channels'],
            'start_time':stream.get('start_time'),'codec':stream['codec_name'],'range':[start,end],
            'video_relative_start_time':entries[0][0]-float(base),'decoded_sample_frames':count,'timeline_continuous':continuous,
            'source_video_origin_exact_seconds':str(base),'coordinate_axis':'seconds_from_first_video_pts',
            'limits':'第一条音轨的原生 float32 解码样本指纹；未听审，不认证原始编码包或其他轨道'}

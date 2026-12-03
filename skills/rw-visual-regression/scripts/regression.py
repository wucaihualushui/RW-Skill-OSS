"""Read-only bounded visual regression; declared constraints, no semantic certification."""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode=True
from visual_io import VisualError,digest,read_json,root_path,scoped_path,local_path,no_links
from timing import rational
try:
    from media_compare import probe,frame_images,difference,save_panel,audio_hash
    from protected_scan import scan_protected
    DEPENDENCY_ERROR=None
except ImportError as exc:
    DEPENDENCY_ERROR=str(exc)

HASH=re.compile(r'[a-f0-9]{64}')


def shape(obj,required,optional=()):
    if not isinstance(obj,dict) or not set(required)<=obj.keys() or set(obj)-set(required)-set(optional):raise VisualError('字段缺失或包含未知字段')


def text(v):
    if not isinstance(v,str) or not v.strip():raise VisualError('需要非空文字')


def number(v,lower=0,upper=None):
    if type(v) not in (int,float) or not math.isfinite(v) or v<lower or (upper is not None and v>upper):raise VisualError('数值越界或不是有限数字')


def evidence_shape(v):
    shape(v,{'path','sha256','excerpt'});text(v['path']);text(v['excerpt'])
    if not HASH.fullmatch(str(v['sha256'])):raise VisualError('证据哈希不合法')


def validate_segments(segments):
    if not isinstance(segments, list) or not segments:
        raise VisualError('分段对齐至少需要一条明确的映射或区间声明')
    bounds = {'source': [], 'target': []}
    for segment in segments:
        shape(segment, {'source_start', 'source_end', 'target_start', 'target_end', 'relation'})
        relation = segment['relation']
        if relation not in ('copy', 'inserted', 'deleted', 'unresolved'):
            raise VisualError('未知的区间关系')
        spans = {}
        for side in bounds:
            start, end = (segment[f'{side}_{edge}'] for edge in ('start', 'end'))
            if start is None and end is None:
                continue
            number(start)
            number(end)
            if end <= start:
                raise VisualError('映射区间必须有正时长')
            spans[side] = (start, end)
            bounds[side].append((start, end))
        if relation == 'copy':
            if len(spans) != 2:
                raise VisualError('保留区间需有前后两侧坐标')
            amounts = [rational(end) - rational(start) for start, end in spans.values()]
            if abs(amounts[0] - amounts[1]) > rational(1e-9):
                raise VisualError('保留区间需等长，仅支持固定偏移')
        elif relation == 'inserted' and set(spans) != {'target'}:
            raise VisualError('新增区间只能有新版坐标')
        elif relation == 'deleted' and set(spans) != {'source'}:
            raise VisualError('删除区间只能有旧版坐标')
        elif relation == 'unresolved' and not spans:
            raise VisualError('映射不可靠的区间至少需要一侧范围')
    for side, ranges in bounds.items():
        ordered = sorted(ranges)
        if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
            raise VisualError(f'{side} 区间重叠，无法唯一对齐')


def validate_alignment(alignment):
    if isinstance(alignment, dict) and alignment.get('method') == 'piecewise':
        shape(alignment, {'method', 'segments', 'tolerance_seconds', 'evidence'})
        if alignment['evidence'] is None:
            raise VisualError('分段对齐需要实际工程映射证据')
        validate_segments(alignment['segments'])
    else:
        shape(alignment, {'method', 'offset_seconds', 'tolerance_seconds', 'evidence'})
        if alignment['method'] not in {'same_timeline', 'fixed_offset', 'unresolved'}:
            raise VisualError('不支持的对齐方法')
        number(alignment['offset_seconds'], -86400, 86400)
        if alignment['method'] == 'same_timeline' and alignment['offset_seconds'] != 0:
            raise VisualError('同时间线不能有非零偏移')
        if alignment['method'] == 'fixed_offset' and alignment['evidence'] is None:
            raise VisualError('固定偏移需要实际证据')
    number(alignment['tolerance_seconds'], 0, 1)
    if alignment['evidence'] is not None:
        evidence_shape(alignment['evidence'])


def resolve_segment(segments, start, end):
    matches = [row for row in segments if row['source_start'] is not None
               and row['source_start'] < end and start < row['source_end']]
    if not matches:
        return {'status': 'unmapped', 'reason': '检查区间缺少旧版对应映射，不猜测新版位置'}
    if len(matches) != 1 or not matches[0]['source_start'] <= start < end <= matches[0]['source_end']:
        return {'status': 'crosses_boundaries', 'relations': [row['relation'] for row in matches],
                'reason': '检查区间跨越多段或映射缺口，请按已有工程边界分开比较'}
    row = matches[0]
    if row['relation'] == 'deleted':
        return {'status': 'deleted', 'reason': '旧版区间已删除，没有对应新版画面'}
    if row['relation'] == 'unresolved':
        return {'status': 'unresolved', 'reason': '该区间映射不可靠，保留待核'}
    offset = rational(row['target_start']) - rational(row['source_start'])
    return {'status': 'mapped', 'offset_seconds': float(offset),
            'after_range': [float(rational(start) + offset), float(rational(end) + offset)]}


def validate(data):
    shape(data,{'schema_version','before','after','task','alignment','checks','technical','audio'})
    if data['schema_version']!='1.0':raise VisualError('未知契约版本')
    for side in ('before','after'):
        row=data[side];shape(row,{'path','version','sha256'});text(row['path']);text(row['version'])
        if row['sha256'] is not None and not HASH.fullmatch(str(row['sha256'])):raise VisualError('源哈希不合法')
    evidence_shape(data['task'])
    validate_alignment(data['alignment'])
    if not isinstance(data['checks'],list) or not data['checks']:raise VisualError('至少有一个明确检查区域')
    ids=set()
    for row in data['checks']:
        shape(row,{'id','role','rect','start','end','sampling','objective','reference','tolerance','continuity','semantic_goal'})
        text(row['id'])
        if not re.fullmatch(r'[a-z0-9-]+',row['id']) or row['id'] in ids:raise VisualError('检查 ID 重复或不合法')
        ids.add(row['id'])
        if row['role'] not in {'target','protected','undefined'} or row['objective'] not in {'changed','same','reference_match','observe'}:raise VisualError('区域角色或目标不合法')
        if row['role']=='protected' and row['objective']!='same':raise VisualError('保护区域只能检查 same')
        if row['role']=='undefined' and row['objective']!='observe':raise VisualError('未定义区不自动锁定为保护区')
        rect=row['rect']
        if not isinstance(rect,list) or len(rect)!=4 or any(type(v) is not int for v in rect) or min(rect[:2])<0 or min(rect[2:])<=0:raise VisualError('ROI 需为 x,y,width,height 整数')
        number(row['start']);number(row['end'])
        sampling=row['sampling'];shape(sampling,{'mode','times'})
        if sampling['mode'] not in {'all_frames','times','image','stream_exact'} or not isinstance(sampling['times'],list):raise VisualError('采样方式不合法')
        if sampling['mode']=='image':
            if row['start']!=0 or row['end']!=0 or sampling['times']:raise VisualError('静态图坐标必须为零')
            if data['alignment']['method']=='piecewise':raise VisualError('静态图不使用分段时间轴')
        else:
            if row['end']<=row['start']:raise VisualError('视频区间为空')
            if sampling['mode']=='times':
                if not 1<=len(sampling['times'])<=100:raise VisualError('需 1—100 个明确时点')
                previous=-1
                for t in sampling['times']:
                    number(t)
                    if not row['start']<=t<row['end'] or t<=previous:raise VisualError('时点需位于区间内且递增')
                    previous=t
            elif sampling['times']:raise VisualError('连续模式不混用抽样时点')
        tol=row['tolerance'];shape(tol,{'space','pixel_delta','max_changed_fraction','max_mae','reason'})
        if tol['space'] not in {'luma','rgba'}:raise VisualError('不支持的颜色比较空间')
        number(tol['pixel_delta'],0,255);number(tol['max_changed_fraction'],0,1);number(tol['max_mae'],0,255);text(tol['reason'])
        if sampling['mode']=='stream_exact':
            if row['role']!='protected' or tol['space']!='rgba' or any(tol[k]!=0 for k in ('pixel_delta','max_changed_fraction','max_mae')):
                raise VisualError('逐帧精确通道仅用于明确保护区和显式 RGBA 零容差，不能替换有损门限')
            if row['reference'] is not None or row['continuity'] is not None:
                raise VisualError('逐帧精确通道只检查保护像素，目标参考及主观连续性使用原有检查')
        if row['reference'] is not None:
            ref=row['reference'];shape(ref,{'path','sha256','description'});text(ref['path']);text(ref['description'])
            if not HASH.fullmatch(str(ref['sha256'])):raise VisualError('参考哈希不合法')
        if row['objective']=='reference_match' and row['reference'] is None:raise VisualError('参考匹配需要真实参考图')
        if row['semantic_goal'] is not None:text(row['semantic_goal'])
        if row['continuity'] is not None:
            c=row['continuity'];shape(c,{'max_step_mae','max_pts_gap_seconds','reason'});text(c['reason'])
            for k in ('max_step_mae','max_pts_gap_seconds'):
                if c[k] is not None:
                    number(c[k])
                    if c[k]==0:raise VisualError('连续性阈值需大于零')
    technical=data['technical'];shape(technical,{'protect','duration_tolerance_seconds'})
    if not isinstance(technical['protect'],list) or len(set(technical['protect']))!=len(technical['protect']) or not set(technical['protect'])<={'width','height','fps','duration','audio_presence'}:raise VisualError('技术保护项不合法')
    number(technical['duration_tolerance_seconds'])
    audio=data['audio'];shape(audio,{'mode','start','end'})
    if audio['mode'] not in {'off','decoded_exact'}:raise VisualError('音频比较模式不合法')
    if audio['start'] is not None or audio['end'] is not None:
        number(audio['start']);number(audio['end'])
        if audio['end']<=audio['start']:raise VisualError('音频区间为空')


def compare(data,project_root,evidence_roots,output_dir):
    if DEPENDENCY_ERROR is not None:raise VisualError('图像依赖不可用：'+DEPENDENCY_ERROR)
    validate(data);root=root_path(project_root);roots=[root,*[root_path(p) for p in evidence_roots]]
    output=local_path(output_dir);no_links(output)
    if output.resolve().is_relative_to(root) or output.exists():raise VisualError('输出必须在原项目之外的新目录')
    output.mkdir(parents=True,exist_ok=False)
    report={'schema_version':'1.0','files':{},'task':{},'technical':[],'checks':[],'audio':{},'limits':['不是全片或人工审美验收','像素改变／相同均不证明对象语义','阈值属于本次任务，不是通用标准','仅所列区间与 ROI；未定义区域未自动锁定'],'user_acceptance':'not_assigned_by_this_tool','whole_work_reviewed':False}
    identities={};metadata={};paths={};before_stats={}
    for side in ('before','after'):
        source=data[side];record={'path':source['path'],'version':source['version'],'verified':False}
        try:
            p=scoped_path(source['path'],root,[root]);value=digest(p)
            if source['sha256'] is not None and source['sha256']!=value:raise VisualError('源内容与指定哈希不一致')
            meta=probe(p);paths[side]=p;metadata[side]=meta;before_stats[side]=(p.stat().st_size,p.stat().st_mtime_ns,value)
            record.update(path=str(p),sha256=value,verified=True,parameters=meta)
        except (OSError,ValueError,KeyError,StopIteration) as exc:record['error']=str(exc)
        identities[side]=record
    report['files']=identities
    report['time_coordinates']={'axis':'seconds_from_first_video_pts','interval':'[start,end), frame membership by presentation start',
       'alignment':'after_relative = before_relative + offset_seconds',
       'origins':{s:m.get('timeline') for s,m in metadata.items()},
       'limits':'原始 PTS 与视频相对秒并列；ASR、文案与作者估计仍不因换算成为精确时间。'}
    def read_evidence(row):
        p=scoped_path(row['path'],root,roots);value=digest(p)
        if value!=row['sha256']:raise VisualError('证据哈希不一致')
        if p.stat().st_size>8_000_000:raise VisualError('文本证据超过上限')
        content=p.read_text(encoding='utf-8-sig')
        if row['excerpt'].replace('\r\n','\n') not in content:raise VisualError('证据摘录不存在')
        return {'path':str(p),'sha256':value,'excerpt':row['excerpt'],'valid':True}
    try:report['task']=read_evidence(data['task'])
    except (OSError,ValueError) as exc:report['task']={'valid':False,'error':str(exc)}
    aligned=all(v['verified'] for v in identities.values()) and report['task']['valid'] and data['alignment']['method']!='unresolved'
    alignment=dict(data['alignment'])
    piecewise=alignment['method']=='piecewise'
    alignment['verified_basis']='declared_segments_plus_decoded_pts_only' if piecewise else 'declared_timeline_plus_decoded_pts_only'
    if piecewise:
        report['time_coordinates']['alignment']='after_relative = before_relative + offset_seconds within each declared copy segment'
    if alignment['evidence'] is not None:
        try:alignment['evidence_check']=read_evidence(alignment['evidence'])
        except (OSError,ValueError) as exc:aligned=False;alignment['evidence_check']={'valid':False,'error':str(exc)}
    if aligned and metadata['before']['kind']!=metadata['after']['kind']:aligned=False
    if aligned and any(metadata['before'][k]!=metadata['after'][k] for k in ('width','height')):aligned=False
    alignment['usable_for_pixel_comparison']=aligned and (
        not piecewise or any(row['relation']=='copy' for row in alignment['segments']))
    report['alignment']=alignment
    if len(metadata)==2:
        for key in data['technical']['protect']:
            a,b=metadata['before'][key],metadata['after'][key]
            allowed=data['technical']['duration_tolerance_seconds'] if key=='duration' else 1e-6 if key=='fps' else 0
            equal=a==b if type(a) not in (int,float) or type(b) not in (int,float) else abs(a-b)<=allowed
            unknown=a is None or b is None or (key=='duration' and any(metadata[s].get('timeline',{}).get('duration_is_bound_only') for s in ['before','after']))
            report['technical'].append({'parameter':key,'before':a,'after':b,'status':'unverified' if unknown else 'verified' if equal else 'suspected_anomaly','result':'not_proven' if unknown else 'same' if equal else 'different','tolerance':allowed})
    global_offset=alignment.get('offset_seconds')
    for check in data['checks']:
        record={'id':check['id'],'role':check['role'],'rect':check['rect'],'range':[check['start'],check['end']], 'sampling':check['sampling'],
                'objective':check['objective'],'tolerance':check['tolerance'],'semantic_goal':check['semantic_goal'],
                'semantic_status':'unverified_requires_agent_review','status':'not_comparable','result':None,'frames':[],'artifacts':[],'continuity':[]}
        report['checks'].append(record)
        if not aligned:
            record['reason']='身份、任务证据、原生网格或时间对齐未解决；不猜测对应帧';continue
        offset=global_offset
        check_alignment=alignment
        if piecewise:
            mapping=resolve_segment(alignment['segments'],check['start'],check['end'])
            record['time_mapping']=mapping
            if mapping['status']!='mapped':
                record['reason']=mapping['reason']
                continue
            offset=mapping['offset_seconds']
            after_start,after_end=mapping['after_range']
            check_alignment={**alignment,'offset_seconds':offset}
        else:
            after_start,after_end=check['start']+offset,check['end']+offset
        try:
            mode=check['sampling']['mode'];times=check['sampling']['times']
            if mode=='stream_exact':
                scan_protected(paths,metadata,check,check_alignment,output,record)
                continue
            old,cmd1=frame_images(paths['before'],metadata['before'],check['rect'],check['start'],check['end'],mode,times)
            new,cmd2=frame_images(paths['after'],metadata['after'],check['rect'],after_start,after_end,mode,[t+offset for t in times])
            record['commands']={'before':cmd1,'after':cmd2}
            record['timing_evidence']={'before':old[0].get('coverage_evidence'),'after':new[0].get('coverage_evidence')}
            if len(old)!=len(new):raise VisualError('前后实际帧数量不同，不能逐帧强配')
            if any(a['pts'] is not None and abs(b['pts']-a['pts']-offset)>alignment['tolerance_seconds']+1e-7 for a,b in zip(old,new)):
                raise VisualError('实际 PTS 超出对齐容差')
            reference=None
            if check['reference'] is not None:
                from PIL import Image
                p=scoped_path(check['reference']['path'],root,roots)
                if digest(p)!=check['reference']['sha256']:raise VisualError('干净参考身份失配')
                with Image.open(p) as im:reference=im.convert('RGBA')
                if reference.size!=tuple(check['rect'][2:]):raise VisualError('参考图大小不匹配，不自动缩放')
            mismatch=[]
            for i,(a,b) in enumerate(zip(old,new)):
                measured=difference(a['image'],b['image'],check['tolerance']);ref=difference(reference,b['image'],check['tolerance']) if reference is not None else None
                record['frames'].append({'index':i,'before_pts':a['pts'],'after_pts':b['pts'],
                    'before_source_pts':a.get('source_pts'),'after_source_pts':b.get('source_pts'),
                    'before_decoded_pts':a.get('decoded_pts'),'after_decoded_pts':b.get('decoded_pts'),
                    'difference':measured,'reference_difference':ref})
                if (ref if check['objective']=='reference_match' else measured)['within_tolerance'] is False:mismatch.append(i)
            objective=check['objective']
            if objective=='changed':
                good=bool(mismatch);record.update(status='verified' if good else 'unverified',result='change_observed' if good else 'change_not_observed_with_this_tolerance')
            elif objective=='observe':record.update(status='verified',result='observed_difference' if mismatch else 'within_tolerance_no_prohibition_assumed')
            else:record.update(status='suspected_anomaly' if mismatch else 'verified',result='reference_deviation' if mismatch and objective=='reference_match' else 'protected_difference' if mismatch else 'within_tolerance')
            record['mismatch_frames']=mismatch
            record['coverage']={'decoded_pairs':len(old),'mode':mode,'whole_requested_interval':mode in {'all_frames','image'},'whole_work':False,
                                'first_actual_pts':old[0]['pts'],'last_actual_pts':old[-1]['pts'],
                                'coordinate_axis':'seconds_from_first_video_pts','membership':'presentation starts in [start,end); no interpolation or fabricated frames'}
            continuity=check['continuity']
            if continuity is not None:
                if mode!='all_frames':
                    record['continuity'].append({'status':'unverified','reason':'不是连续帧采样，不推断连续性'})
                    record['status']='unverified'
                else:
                    for previous,current in zip(new,new[1:]):
                        gap=current['pts']-previous['pts'];delta=difference(previous['image'],current['image'],check['tolerance'])['mae']
                        if (continuity['max_step_mae'] is not None and delta>continuity['max_step_mae']) or (continuity['max_pts_gap_seconds'] is not None and gap>continuity['max_pts_gap_seconds']+1e-7):
                            record['continuity'].append({'status':'suspected_anomaly','time':[previous['pts'],current['pts']],'step_mae':delta,'pts_gap_seconds':gap,'reason':'可能是正常切镜或快速运动；需任务语境与实际观看，不由 fps 或配置判定'})
                    if any(v['status']=='suspected_anomaly' for v in record['continuity']):record['status']='suspected_anomaly'
                    if not record['continuity']:record['continuity'].append({'status':'verified','result':'no_threshold_exceedance_in_this_roi','not_proven':'不证明主观丝滑；静止不判掉帧'})
            saved=sorted({0,len(old)//2,len(old)-1,*mismatch[:3]})
            for i in saved:
                p=output/(check['id']+'-'+str(i).zfill(4)+'.png');artifact=save_panel(old[i]['image'],new[i]['image'],p,check['id'])
                artifact.update(before_pts=old[i]['pts'],after_pts=new[i]['pts'],before_source_pts=old[i].get('source_pts'),after_source_pts=new[i].get('source_pts'));record['artifacts'].append(artifact)
        except (OSError,ValueError,KeyError) as exc:record.update(status='not_comparable',reason=str(exc))
    audio=data['audio'];record={'status':'unverified','mode':audio['mode'],'genuine_listening':False,'reason':'未要求或未完成音频保护检查'};report['audio']=record
    if audio['mode']=='decoded_exact':
        try:
            if not aligned or any(metadata[s]['kind']!='video' or not metadata[s]['audio_presence'] for s in ('before','after')):raise VisualError('对齐未解决或至少一侧无音轨')
            a,b=[metadata[s]['audio_streams'][0] for s in ('before','after')]
            if any(a[k]!=b[k] for k in ('sample_rate','channels')):raise VisualError('音轨采样率／声道不同，不隐式重采样')
            offset=global_offset
            before_start,before_end=audio['start'],audio['end']
            if piecewise:
                if before_start is None:
                    raise VisualError('分段对齐的音频比较需要明确在同一个保留段内的区间')
                mapping=resolve_segment(alignment['segments'],before_start,before_end)
                record['time_mapping']=mapping
                if mapping['status']!='mapped':
                    raise VisualError(mapping['reason'])
                after_start,after_end=mapping['after_range']
            elif before_start is None:
                if offset!=0:
                    raise VisualError('整轨非零偏移无法直接比较，需明确对应区间')
                after_start,after_end=None,None
            else:
                after_start,after_end=before_start+offset,before_end+offset
            if before_start is not None and (before_end>metadata['before']['duration'] or after_end>metadata['after']['duration'] or after_start<0):
                raise VisualError('音频区间越界')
            before=audio_hash(paths['before'],metadata['before'],before_start,before_end)
            after=audio_hash(paths['after'],metadata['after'],after_start,after_end)
            same=before['sha256']==after['sha256'];record.update(status='verified' if same else 'suspected_anomaly',result='same_decoded_samples' if same else 'different_decoded_samples',before=before,after=after,reason='不同解码样本可能来自重编码或内容修改，不能仅据此评价听感')
            if not before['timeline_continuous'] or not after['timeline_continuous']:
                record.update(status='suspected_anomaly',reason='音频采样 PTS 存在间断，样本哈希相同也不证明时间轴原样')
            if audio['start'] is None and abs(before['video_relative_start_time']-after['video_relative_start_time'])>1/int(before['sample_rate'])+1e-6:
                record.update(status='suspected_anomaly',reason='音频相对视频起点不同，即使采样相同也不能宣布时间轴原样')
        except (OSError,ValueError,KeyError) as exc:record.update(status='not_comparable',reason=str(exc))
    changed=[]
    for side,p in paths.items():
        if (p.stat().st_size,p.stat().st_mtime_ns,digest(p))!=before_stats[side]:changed.append(side)
    report['source_files_changed']=changed
    statuses=[v['status'] for v in report['checks']+report['technical']]+([record['status']] if audio['mode']!='off' else [])
    report['numeric_constraints_satisfied']=all(s=='verified' for s in statuses) and not changed and report['task']['valid']
    report['recommendation']='仅所列数值约束符合；目标语义和主观观看仍需复核，用户验收未赋值' if report['numeric_constraints_satisfied'] else '先复核列明异常／对齐／证据缺口；保留原工程，不自动修改'
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return report


def main():
    p=argparse.ArgumentParser(description='只读画面回归、明确 ROI 与音轨保护')
    p.add_argument('--root',required=True);p.add_argument('--evidence-root',action='append',default=[]);p.add_argument('--input',required=True);p.add_argument('--output-dir',required=True)
    args=p.parse_args()
    try:
        result=compare(read_json(args.input),args.root,args.evidence_root,args.output_dir)
        print(json.dumps({'report':str(local_path(args.output_dir)/'report.json'),'numeric_constraints_satisfied':result['numeric_constraints_satisfied'],'whole_work_reviewed':False},ensure_ascii=False,indent=2))
        return 0 if result['numeric_constraints_satisfied'] else 1
    except (OSError,ValueError,KeyError,TypeError,ImportError) as exc:
        print(json.dumps({'status':'invalid_or_unavailable','error':str(exc)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())

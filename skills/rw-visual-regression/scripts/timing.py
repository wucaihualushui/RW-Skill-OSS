"""Exact source-PTS indexing and conservative half-open frame-start boundaries."""
from fractions import Fraction
import json
from media_guard import MEDIA_INPUT_OPTIONS, find_media_tool
from visual_io import VisualError


def rational(value):
    try:
        result=Fraction(str(value))
    except (ValueError,ZeroDivisionError):raise VisualError('无可靠有理数时间')
    return result


def seconds(value):return format(float(value),'.12f')


def timeline(stream,format_info):
    tb=rational(stream['time_base'])
    if tb<=0:raise VisualError('源时间基无效')
    raw=stream.get('start_pts')
    if raw is None:
        if stream.get('start_time') is None:raise VisualError('视频起点未知，不从容器／音频起点猜视频坐标')
        ticks=rational(stream['start_time'])/tb
        if ticks.denominator!=1:raise VisualError('视频起点不能可靠还原为源时钟单位')
        raw=int(ticks);source='stream.start_time_exact_tick'
    else:raw=int(raw);source='stream.start_pts'
    origin=raw*tb
    if stream.get('start_time') is not None and abs(rational(stream['start_time'])-origin)>tb/2+Fraction(1,1000000):
        raise VisualError('视频起点元数据冲突')
    duration=None;duration_source=None
    if stream.get('duration_ts') is not None:
        duration=int(stream['duration_ts'])*tb;duration_source='stream.duration_ts'
    elif stream.get('duration') is not None:
        duration=rational(stream['duration']);duration_source='stream.duration'
    else:
        tag=stream.get('tags',{}).get('DURATION')
        if tag:
            h,m,s=tag.split(':');end=int(h)*3600+int(m)*60+rational(s)
            duration=end-origin;duration_source='track_end_tag'
        elif format_info.get('duration') is not None:
            duration=rational(format_info['duration'])-max(origin,0);duration_source='container_bound_only'
    if duration is None or duration<=0:raise VisualError('无法可靠界定视频读取范围')
    return {'axis':'seconds_from_first_video_pts','source_origin_ticks':raw,'source_time_base':str(tb),
            'source_origin_exact_seconds':str(origin),'source_origin_seconds':float(origin),'origin_source':source,
            'duration':float(duration),'duration_source':duration_source,'duration_is_bound_only':duration_source=='container_bound_only',
            'interval':'[start,end), membership by presentation start; times selects first start at or after request'}


def origin(meta):
    if 'timeline' not in meta:raise VisualError('没有明确的视频坐标起点')
    return rational(meta['timeline']['source_origin_exact_seconds'])


def snap_epsilon(tb):return min(Fraction(1,1000000000),tb/1000)


def belongs(point,start,end,epsilon):
    # Only float-expression roundoff, much smaller than a source tick. Never ASR tolerance.
    left=point>=start or abs(point-start)<=epsilon
    right=point<end and abs(point-end)>epsilon
    return left and right


def endpoint_bound(tb,rows):
    duration=rows[-1]['duration']
    if duration is None or duration<=0:raise VisualError('没有末帧持续时间，无法证明退出端点')
    intervals=[b['pts']-a['pts'] for a,b in zip(rows,rows[1:]) if b['pts']>a['pts']]
    limits=[tb,duration/2]+([min(intervals)/2] if intervals else [])
    # PTS and duration may each be quantized. The cap cannot hide a complete short frame.
    return min(limits)+snap_epsilon(tb)


def validate_index(rows):
    if not rows or any(b['pts'] <= a['pts'] for a, b in zip(rows, rows[1:])):
        raise VisualError('源帧 PTS 为空、重复或非递增')


def prove_endpoint(rows, right, tb):
    lookahead = next((row for row in rows if row['pts'] >= right - snap_epsilon(tb)), None)
    if lookahead is not None:
        return {'end_proof': 'next_source_pts', 'next_pts_exact': str(lookahead['pts']),
                'endpoint_quantization_bound_seconds': 0}

    bound = endpoint_bound(tb, rows)
    actual_end = rows[-1]['pts'] + rows[-1]['duration']
    if actual_end + bound < right:
        raise VisualError('末帧持续时间不足以覆盖结束边界；不能放行缺末帧')
    return {'end_proof': 'last_source_pts_plus_duration', 'last_end_exact': str(actual_end),
            'endpoint_shortfall_seconds': float(max(0, right - actual_end)),
            'endpoint_quantization_bound_seconds': float(bound)}


def select_index(rows,start,end,tb,source_origin,first_only=False):
    validate_index(rows)
    epsilon=snap_epsilon(tb);left=source_origin+rational(start);right=source_origin+rational(end)
    if rows[0]['pts']>left+epsilon:raise VisualError('索引没有覆盖开始边界，不能推断首帧不存在')
    chosen=[r for r in rows if belongs(r['pts'],left,right,epsilon)]
    if not chosen:raise VisualError('半开区间内没有可确认的帧起点')
    if first_only:return chosen[:1],{'selection':'first_frame_start_at_or_after_request','float_snap_seconds':float(epsilon)}
    proof = prove_endpoint(rows, right, tb)
    proof.update(selection='all_source_frame_starts_in_half_open_interval',float_snap_seconds=float(epsilon),expected_frame_count=len(chosen))
    return chosen,proof


def read_index_rows(path, meta, seek, stop, tb, run):
    interval=('' if seek<0 else seconds(seek))+'%'+seconds(stop)
    tool=find_media_tool('ffprobe')
    if not tool:raise VisualError('缺少 FFprobe 时间索引能力')
    command=[tool,'-v','error',*MEDIA_INPUT_OPTIONS,'-select_streams',str(meta['video_index']),'-read_intervals',interval,'-show_frames',
             '-show_entries','frame=pts,best_effort_timestamp,duration,pkt_duration','-of','json',str(path)]
    response=run(command)
    if len(response.stdout)>16*1024*1024:raise VisualError('时间索引超过上限，请分批检查')
    data=json.loads(response.stdout);frames=data.get('frames',[])
    if len(frames)>10000:raise VisualError('时间索引帧数过多，请分批检查')
    rows=[]
    for f in frames:
        if f.get('pts') is None:raise VisualError('只有推算时间，缺少源 PTS，拒绝精确定位')
        duration=f.get('duration',f.get('pkt_duration'))
        rows.append({'ticks':int(f['pts']),'pts':int(f['pts'])*tb,'duration_ticks':int(duration) if duration is not None else None,
                     'duration':int(duration)*tb if duration is not None else None})
    return rows, command


def frame_index(path,meta,start,end,run,first_only=False):
    base=origin(meta);tb=rational(meta['time_base']);left=base+rational(start);right=base+rational(end)
    seek=max(base,left-1);stop=min(right,left+1)+1 if first_only else right+1
    rows, command = read_index_rows(path, meta, seek, stop, tb, run)
    chosen,proof=select_index(rows,start,end,tb,base,first_only)
    if first_only:
        # A sparse sample can be far from the end of the request. Probe the end separately
        # when the sample's bounded index provides no frame at or beyond it.
        end_rows = rows
        if stop < right + 1 and rows[-1]['pts'] < right - snap_epsilon(tb):
            end_rows, end_command = read_index_rows(path, meta, max(base, right - 1), right + 1, tb, run)
            validate_index(end_rows)
            proof['end_index_command'] = end_command
        proof.update(prove_endpoint(end_rows, right, tb))
    proof.update(source_time_base=str(tb),source_origin_exact=str(base),requested_relative=[start,end],index_command=command,
                 expected_source_ticks=[r['ticks'] for r in chosen],expected_duration_ticks=[r['duration_ticks'] for r in chosen],
                 indexed_source_ticks=[r['ticks'] for r in rows])
    return chosen,proof,command

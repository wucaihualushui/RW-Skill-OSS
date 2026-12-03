"""Bounded, all-frame decoded ROI fingerprints. Differences require interpretation."""
from fractions import Fraction
import hashlib
import re

from media_compare import frame_images, run, save_panel
from media_guard import MEDIA_INPUT_OPTIONS, find_media_tool
from timing import frame_index, origin, rational, seconds
from visual_io import VisualError

CHUNK_SECONDS = 10
PIXEL_FORMATS = {'yuv420p', 'yuv422p', 'yuv444p', 'yuvj420p', 'yuvj422p', 'yuvj444p',
                 'nv12', 'rgb24', 'bgr24', 'rgba', 'bgra', 'rgb0', 'bgr0', 'gbrp', 'gray',
                 'yuva420p', 'yuva422p', 'yuva444p'}
COLOR_FIELDS = ('pix_fmt', 'color_range', 'color_space', 'color_transfer', 'color_primaries', 'chroma_location')


def profile(meta):
    if meta['kind'] != 'video' or meta.get('rotation', 0):
        raise VisualError('逐帧指纹需要未旋转的原生视频网格')
    stream = next(s for s in meta['probe']['streams'] if s['index'] == meta['video_index'])
    result = {key: stream.get(key) for key in COLOR_FIELDS}
    if result['pix_fmt'] not in PIXEL_FORMATS or result['color_transfer'] in {'smpte2084', 'arib-std-b67'}:
        raise VisualError('逐帧指纹当前仅支持列明的 8 位像素格式，高位深／HDR 需另行核查')
    return result


def decode_hashes(path, meta, rect, start, end):
    expected, proof, index_command = frame_index(path, meta, start, end, run)
    x, y, width, height = rect
    base, time_base = origin(meta), rational(meta['time_base'])
    seek = max(base, expected[0]['pts'] - 1)
    format_start = rational(meta.get('probe', {}).get('format', {}).get('start_time', str(min(0, base))))
    tool = find_media_tool('ffmpeg')
    if not tool:
        raise VisualError('缺少 FFmpeg')
    command = [tool, '-hide_banner', '-nostdin', '-loglevel', 'error', '-copyts']
    fast_seek = base == 0 and format_start == 0 and seek >= 0
    if fast_seek:
        command += ['-ss', seconds(seek)]
    read_origin = seek if fast_seek else format_start
    filters = (f'settb=expr={time_base},trim=start_pts={expected[0]["ticks"]}:end_pts={expected[-1]["ticks"] + 1},'
               f'crop={width}:{height}:{x}:{y}:exact=1,format=rgba')
    command += ['-t', seconds(expected[-1]['pts'] + time_base / 2 - read_origin + 1),
                '-noautorotate', *MEDIA_INPUT_OPTIONS, '-i', str(path), '-map', '0:' + str(meta['video_index']), '-an',
                '-vf', filters, '-frames:v', str(len(expected) + 1), '-fps_mode', 'passthrough',
                '-enc_time_base:v', str(time_base), '-c:v', 'rawvideo', '-pix_fmt', 'rgba',
                '-f', 'framehash', '-hash', 'sha256', 'pipe:1']
    response = run(command)
    text = response.stdout.decode('utf-8', 'strict')
    if len(response.stdout) > 16 * 1024 * 1024:
        raise VisualError('分批指纹输出超过上限，不能证明完整覆盖')
    clock = re.search(r'^#tb 0:\s*(\d+/\d+)\s*$', text, re.MULTILINE)
    if clock is None or rational(clock.group(1)) != time_base:
        raise VisualError('逐帧指纹没有保留源时间基')
    entries = []
    for line in text.splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        fields = [part.strip() for part in line.split(',')]
        if len(fields) != 6 or fields[0] != '0' or not re.fullmatch('[a-fA-F0-9]{64}', fields[5]):
            raise VisualError('逐帧指纹记录不完整')
        entries.append({'ticks': int(fields[2]), 'size': int(fields[4]), 'sha256': fields[5].lower()})
    if len(entries) != len(expected):
        raise VisualError('实际指纹数量与源 PTS 索引不同，不能放行缺帧或截断输出')
    result = []
    for source, entry in zip(expected, entries):
        if entry['ticks'] != source['ticks'] or entry['size'] != width * height * 4:
            raise VisualError('实际指纹 PTS／ROI 大小与源索引不同')
        result.append({'pts': float(source['pts'] - base), 'source_pts': {
            'ticks': source['ticks'], 'time_base': str(time_base), 'exact_seconds': str(source['pts'])},
            'sha256': entry['sha256'], 'size': entry['size']})
    return result, proof, [index_command, command]


def scan_protected(paths, metadata, check, alignment, output, record):
    profiles = {side: profile(metadata[side]) for side in ('before', 'after')}
    if profiles['before'] != profiles['after']:
        raise VisualError('像素格式或色彩解释不同，不启用精确保护通道，也不自动放宽门限')
    for meta in metadata.values():
        x, y, width, height = check['rect']
        if x + width > meta['width'] or y + height > meta['height']:
            raise VisualError('ROI 超出原生画布')
    offset = rational(alignment['offset_seconds'])
    left, end = rational(check['start']), rational(check['end'])
    record['coverage'] = {'mode': 'stream_exact', 'decoded_pairs': 0, 'whole_requested_interval': False,
                          'whole_work': False, 'coordinate_axis': 'seconds_from_first_video_pts',
                          'membership': 'all presentation starts in [start,end); no FPS interpolation',
                          'chunk_seconds': CHUNK_SECONDS}
    record['fingerprint_basis'] = {'format': 'RGBA8 decoded ROI, SHA256', 'profiles': profiles,
                                   'limits': '相同仅证明所列解码像素一致，差异可能来自压缩，不自动认定视觉错误'}
    record['commands'] = {'before': [], 'after': []}
    record['timing_evidence'] = {'chunks': []}
    record['mismatch_frames'] = []
    while left < end:
        right = min(end, left + rational(CHUNK_SECONDS))
        old, old_proof, old_commands = decode_hashes(paths['before'], metadata['before'], check['rect'], float(left), float(right))
        new, new_proof, new_commands = decode_hashes(paths['after'], metadata['after'], check['rect'], float(left + offset), float(right + offset))
        if len(old) != len(new):
            raise VisualError('前后逐帧数量不同，拒绝按序强配')
        for before, after in zip(old, new):
            delta = rational(after['source_pts']['exact_seconds']) - origin(metadata['after']) - (
                rational(before['source_pts']['exact_seconds']) - origin(metadata['before'])) - offset
            if abs(delta) > rational(alignment['tolerance_seconds']) + Fraction(1, 10_000_000):
                raise VisualError('逐帧 PTS 超出对齐容差')
            index = len(record['frames'])
            same = before['sha256'] == after['sha256']
            record['frames'].append({'index': index, 'before_pts': before['pts'], 'after_pts': after['pts'],
                                     'before_source_pts': before['source_pts'], 'after_source_pts': after['source_pts'],
                                     'before_sha256': before['sha256'], 'after_sha256': after['sha256'],
                                     'decoded_roi_bytes': before['size'], 'exact_equal': same})
            if not same:
                record['mismatch_frames'].append(index)
        record['commands']['before'].extend(old_commands)
        record['commands']['after'].extend(new_commands)
        record['timing_evidence']['chunks'].append({'before': old_proof, 'after': new_proof})
        record['coverage']['decoded_pairs'] = len(record['frames'])
        left = right
    frames = record['frames']
    record['coverage'].update(whole_requested_interval=True, first_actual_pts=frames[0]['before_pts'], last_actual_pts=frames[-1]['before_pts'])
    mismatch = record['mismatch_frames']
    record.update(status='suspected_anomaly' if mismatch else 'verified',
                  result='protected_difference' if mismatch else 'same_decoded_roi_pixels')
    for index in sorted({0, len(frames) - 1, *mismatch[:3]}):
        frame = frames[index]
        pair = []
        for side in ('before', 'after'):
            point = frame[side + '_pts']
            stop = float(rational(check['end']) + (offset if side == 'after' else 0))
            images, _ = frame_images(paths[side], metadata[side], check['rect'], point, stop, 'times', [point])
            image = images[0]['image']
            if hashlib.sha256(image.tobytes()).hexdigest() != frame[side + '_sha256']:
                raise VisualError('预览抽帧与逐帧指纹不一致，需重新核查来源')
            pair.append(image)
        artifact = save_panel(pair[0], pair[1], output / (check['id'] + '-' + str(index).zfill(6) + '.png'), check['id'])
        artifact.update(before_pts=frame['before_pts'], after_pts=frame['after_pts'])
        record['artifacts'].append(artifact)

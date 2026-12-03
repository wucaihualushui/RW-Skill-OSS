"""Read-only bounded audio measurements and independent audition copies, no editing."""
from __future__ import annotations
import argparse
from array import array
from collections import defaultdict
from dataclasses import asdict, dataclass
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from audit_voiceover import check_evidence, direct_mappings, interval, keyed, map_interval, shape, text, validate_timing
from media_guard import MEDIA_INPUT_OPTIONS, find_media_tool
from voice_io import VoiceError, digest, local_path, no_links, read_json, root_path, scoped_path


def capabilities():
    return {'ffmpeg': find_media_tool('ffmpeg'), 'ffprobe': find_media_tool('ffprobe'),
            'local_asr_modules': {name: importlib.util.find_spec(name) is not None
                                  for name in ('whisper', 'faster_whisper', 'vosk')},
            'fresh_asr_performed': False, 'genuine_audio_listening_by_script': False,
            'human_audition_route': '本地 WAV 可交给人工播放器；实际播放和听辨仍需记录',
            'limit': '模块存在不证明模型可用；不探测密钥、不下载模型、不调用云端'}


def number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise VoiceError(name + ' 需要有限数字')


def probe(source):
    tool = find_media_tool('ffprobe')
    if not tool:
        raise VoiceError('本机缺少 FFprobe')
    command = [tool, '-v', 'error', *MEDIA_INPUT_OPTIONS, '-show_format', '-show_streams', '-of', 'json', str(source)]
    result = subprocess.run(command, capture_output=True, timeout=60)
    if result.returncode:
        raise VoiceError('无法读取音频：' + result.stderr.decode('utf-8', 'replace')[:500])
    data = json.loads(result.stdout)
    stream = next((s for s in data['streams'] if s.get('codec_type') == 'audio'), None)
    if stream is None:
        raise VoiceError('文件没有可读取音轨')
    return data, stream, command


def measure(samples, rate, channels, start, silence_db=-40, silence_min=.25, seam_at=None):
    """Native-rate per-channel PCM measurements, silence requires every channel low."""
    frames = len(samples) // channels
    if not frames or len(samples) % channels:
        raise VoiceError('采样数据为空或声道不完整')
    if not all(math.isfinite(v) for v in samples):
        raise VoiceError('采样中存在非有限数')
    peak = max(abs(v) for v in samples)
    rms = math.sqrt(sum(v*v for v in samples) / len(samples))
    jump = max((abs(samples[i]-samples[i-channels]) for i in range(channels, len(samples))), default=0)
    step = max(1, round(rate * .01)); threshold = 10 ** (silence_db/20)
    intervals = []; first = None
    for offset in range(0, frames, step):
        end = min(frames, offset + step)
        levels = [math.sqrt(sum(samples[f*channels+c]**2 for f in range(offset, end)) / (end-offset))
                  for c in range(channels)]
        low = all(v <= threshold for v in levels)
        if low and first is None:
            first = offset
        if not low and first is not None:
            if (offset-first)/rate >= silence_min:
                intervals.append([start+first/rate, start+offset/rate])
            first = None
    if first is not None and (frames-first)/rate >= silence_min:
        intervals.append([start+first/rate, start+frames/rate])
    seam_jump = None
    if seam_at is not None:
        index = round((seam_at-start)*rate)
        if not 0 < index < frames:
            raise VoiceError('接缝必须在检查窗口内部')
        seam_jump = max(abs(samples[index*channels+c]-samples[(index-1)*channels+c]) for c in range(channels))
    return {'decoded_frames': frames, 'decoded_duration_seconds': frames/rate,
            'peak_linear': peak, 'rms_dbfs': 20*math.log10(rms) if rms else None,
            'max_adjacent_sample_delta': jump, 'seam_at_seconds': seam_at, 'seam_sample_delta': seam_jump,
            'silence_dbfs': silence_db, 'silence_min_seconds': silence_min,
            'low_energy_intervals_seconds': intervals, 'window_quantization_seconds': step/rate,
            'interpretation': '仅技术现象：低能量可能是正常停顿／轻声；跳变可能是自然辅音，均非必须删除证据'}


def window_parameters(start, end, silence_db, silence_min, seam_at):
    for value, name in ((start, 'start'), (end, 'end'), (silence_db, 'silence_db'), (silence_min, 'silence_min')):
        number(value, name)
    if not 0 <= start < end or end-start > 120 or not -120 <= silence_db <= 0 or silence_min <= 0:
        raise VoiceError('窗口需为 0—120 秒且阈值合法')
    if seam_at is not None:
        number(seam_at, 'seam_at')
        if not start < seam_at < end:
            raise VoiceError('接缝不在窗口内部')


def fresh_output(root, output_dir):
    output = local_path(output_dir)
    no_links(output)
    if output.resolve().is_relative_to(root) or output.exists():
        raise VoiceError('输出必须在原项目之外的全新目录')
    return output


def publish(stage, root, output, filename, record):
    fresh_output(root, output)
    output.mkdir()
    for entry in sorted(stage.rglob('*')):
        destination = output / entry.relative_to(stage)
        if entry.is_dir():
            destination.mkdir()
        else:
            with entry.open('rb') as source, destination.open('xb') as target:
                shutil.copyfileobj(source, target)
    with (output / filename).open('x', encoding='utf-8') as report:
        report.write(json.dumps(record, ensure_ascii=False, indent=2) + '\n')


def source_state(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


@dataclass
class Counters:
    source_hash_passes: int = 0
    source_hash_bytes: int = 0
    source_probes: int = 0
    source_decode_calls: int = 0
    preview_probes: int = 0

    def source_hash(self, path, size):
        self.source_hash_passes += 1
        value = digest(path)
        self.source_hash_bytes += size
        return value


@dataclass
class BoundAudio:
    path: Path
    original_state: tuple
    sha256: str
    metadata: dict
    stream: dict
    probe_command: list
    rate: int
    channels: int
    duration: float

    def identity(self):
        return {'path': str(self.path), 'sha256': self.sha256,
                'bytes': self.original_state[0], 'mtime_ns': self.original_state[1]}

    def assert_unchanged(self, counters):
        if source_state(self.path) != self.original_state \
                or counters.source_hash(self.path, self.original_state[0]) != self.sha256:
            raise VoiceError('源文件在检查期间变化，不能绑定结果')

    def covers(self, end):
        return end <= self.duration + 1 / self.rate


def bind_audio(path, counters, expected_hash=None):
    if not path.is_file():
        raise VoiceError('音频文件不存在')
    before = source_state(path)
    actual = counters.source_hash(path, before[0])
    if expected_hash is not None and actual != expected_hash:
        raise VoiceError('录音内容与指定哈希不一致')
    counters.source_probes += 1
    metadata, stream, command = probe(path)
    rate, channels = int(stream['sample_rate']), int(stream['channels'])
    duration = float(stream.get('duration') or metadata['format']['duration'])
    if rate <= 0 or channels <= 0 or not math.isfinite(duration) or duration <= 0:
        raise VoiceError('音轨缺少可用的采样率、声道或时长')
    return BoundAudio(path, before, actual, metadata, stream, command, rate, channels, duration)


def sample_window(bound, tool, counters, start, end, *, target=None, preview_pcm='pcm_s16le',
                  silence_db=-40, silence_min=.25, seam_at=None):
    window_parameters(start, end, silence_db, silence_min, seam_at)
    rate, channels = bound.rate, bound.channels
    if not bound.covers(end) or rate*channels*4*(end-start) > 96_000_000:
        raise VoiceError('超出音轨时长或本次解码内存上限')
    selection = ['-ss', str(start), '-t', str(end-start), '-map', '0:'+str(bound.stream['index']), '-vn']
    command = [tool, '-v', 'error', '-nostdin', '-n', *MEDIA_INPUT_OPTIONS, '-i', str(bound.path), *selection,
               '-c:a', 'pcm_f32le', '-f', 'f32le', 'pipe:1']
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        command.extend([*selection, '-c:a', preview_pcm, str(target)])
    counters.source_decode_calls += 1
    result = subprocess.run(command, capture_output=True, timeout=60)
    if result.returncode:
        raise VoiceError('窗口解码失败：' + result.stderr.decode('utf-8', 'replace')[:500])
    samples = array('f'); samples.frombytes(result.stdout)
    if sys.byteorder != 'little':
        samples.byteswap()
    measured = measure(samples, rate, channels, start, silence_db, silence_min, seam_at)
    if abs(measured['decoded_duration_seconds']-(end-start)) > max(2/rate, .002):
        raise VoiceError('实际解码长度不足，不能绑定完整请求窗口')
    record = {'window': {'start': start, 'end': end}, 'decode_command': command, 'measurements': measured,
              'decoded_f32le_sha256': hashlib.sha256(result.stdout).hexdigest(), 'preview': None}
    if target is not None:
        counters.preview_probes += 1
        _, preview_stream, _ = probe(target)
        preview_duration = float(preview_stream['duration'])
        if (abs(preview_duration-measured['decoded_duration_seconds']) > 2/rate
                or int(preview_stream['sample_rate']) != rate
                or int(preview_stream['channels']) != channels
                or preview_stream.get('codec_name') != preview_pcm):
            raise VoiceError('试听副本规格或时长与请求不一致')
        pcm_label = preview_pcm.removeprefix('pcm_')
        record['preview'] = {'path': str(target), 'sha256': digest(target), 'local_zero_maps_to_source_seconds': start,
                             'duration_seconds': preview_duration, 'sample_rate': rate, 'channels': channels,
                             'processing': f'PCM {pcm_label} 试听副本，保持采样率／声道；无增益、降噪、变速、淡化或合成；量化格式可能与源不同'}
    return record


def inspection_tool():
    tool = find_media_tool('ffmpeg')
    if not tool:
        raise VoiceError('本机缺少 FFmpeg')
    return tool


def inspect(project_root, input_path, version, basis, start, end, output_dir,
            preview=False, silence_db=-40, silence_min=.25, seam_at=None):
    root = root_path(project_root)
    path = scoped_path(input_path, root, [root])
    output = fresh_output(root, output_dir)
    text(version)
    text(basis)
    window_parameters(start, end, silence_db, silence_min, seam_at)
    tool = inspection_tool()
    counters = Counters()
    bound = bind_audio(path, counters)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.voice-audition-', dir=output.parent) as scratch:
        stage = Path(scratch) / 'inspection'
        stage.mkdir()
        result = sample_window(bound, tool, counters, start, end, target=stage/'audition.wav' if preview else None,
                               silence_db=silence_db, silence_min=silence_min, seam_at=seam_at)
        if preview:
            result['preview']['path'] = str(output/'audition.wav')
        bound.assert_unchanged(counters)
        record = {'schema_version': '1.0', 'source': {**bound.identity(), 'version': version}, 'basis': basis,
                  'probe': bound.metadata, 'probe_command': bound.probe_command, **result,
                  'source_hash_and_metadata_unchanged': True,
                  'genuine_audio_listening_by_script': False, 'fresh_asr_performed': False}
        publish(stage, root, output, 'inspection.json', record)
    return record


def validate_batch(data):
    shape(data, {'schema_version', 'sources'}, {'evidence', 'mappings', 'windows', 'pairs', 'followups', 'preview_pcm'})
    if data['schema_version'] != '1.0' or data.get('preview_pcm', 'pcm_s16le') not in ('pcm_s16le', 'pcm_s24le'):
        raise VoiceError('未知批量格式版本或试听 PCM 格式')
    sources, evidence = validate_timing(data['sources'], data.get('evidence', []), data.get('mappings', []))
    fields = {'windows': {'preview', 'silence_db', 'silence_min', 'seam_at'},
              'pairs': {'target_window'}, 'followups': {'precision', 'target_window'}}
    for name, extra in fields.items():
        rows = keyed(data.get(name, []))
        for row in rows.values():
            required = {'id', 'source_id', 'start', 'end'}
            optional = {'basis', *extra}
            if name != 'windows':
                required.add('target_id')
                optional.add('target_basis')
                if row.get('target_id') not in sources or row.get('target_id') == row['source_id']:
                    raise VoiceError('对照或迁移需要两个有效且明确的版本')
            shape(row, required, optional)
            if row['source_id'] not in sources:
                raise VoiceError('窗口引用了未声明录音')
            for field in ('basis', 'target_basis'):
                if field in row:
                    text(row[field])
            if name != 'followups' or row['start'] is not None or row['end'] is not None:
                interval(row['start'], row['end'])
            if name == 'followups' and row.get('precision', 'approximate') not in ('approximate', 'documented'):
                raise VoiceError('历史复听坐标精度不合法')
            if name == 'windows' and type(row.get('preview', False)) is not bool:
                raise VoiceError('preview 需要布尔值')
            if 'target_window' in row:
                target = row['target_window']
                shape(target, {'start', 'end', 'evidence_id'})
                interval(target['start'], target['end'])
                if target['evidence_id'] not in evidence:
                    raise VoiceError('显式 A/B 窗口引用了未声明的证据')
    if not any(data.get(name) for name in fields):
        raise VoiceError('批量任务需要至少一个测量、A/B 或历史复听请求')
    return sources, evidence


def bind_batch(sources, root, counters):
    identities, audio = {}, {}
    paths = defaultdict(list)
    for key, row in sources.items():
        record = {'id': key, 'path': row['path'], 'version': row['version'], 'basis': row['basis'],
                  'specified_sha256': row['sha256'], 'verified': False}
        identities[key] = record
        try:
            path = scoped_path(row['path'], root, [root])
            paths[path].append(key)
        except (OSError, ValueError) as exc:
            record.update(status='source_unavailable', error=str(exc))
    for path, keys in paths.items():
        declarations = {tuple(sources[key][name] for name in ('version', 'basis', 'sha256')) for key in keys}
        if len(declarations) > 1:
            for key in keys:
                identities[key].update(status='version_conflict', error='同一路径的版本、坐标或哈希声明冲突')
            continue
        try:
            bound = bind_audio(path, counters, sources[keys[0]]['sha256'])
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            for key in keys:
                identities[key].update(status='source_unverified', error=str(exc))
            continue
        for key in keys:
            audio[key] = bound
            identities[key].update(bound.identity(), status='bound', verified=True,
                                   sample_rate=bound.rate, channels=bound.channels, duration_seconds=bound.duration,
                                   audio_stream_index=bound.stream['index'], probe_command=bound.probe_command)
    return identities, audio


def copy_window(projection):
    pieces = projection['pieces']
    if projection['status'] != 'mapped':
        return projection['status'], None
    if any(piece['precision'] != 'copy_mapping' for piece in pieces):
        return 'ambiguous_crossfade', None
    for left, right in zip(pieces, pieces[1:]):
        if any(abs(left[axis][1] - right[axis][0]) > 1e-7 for axis in ('from', 'to')):
            return 'discontinuous_mapping', None
    return 'copy_mapping', [pieces[0]['to'][0], pieces[-1]['to'][1]]


def agrees_with_copy_anchors(pieces, source_window, target, tolerance):
    return all(abs(piece['to'][edge] - target[edge]) <= tolerance
               for piece in pieces if piece['precision'] == 'copy_mapping'
               for edge in (0, 1) if abs(piece['from'][edge] - source_window[edge]) <= 1e-7)


def resolve_request(row, sources, audio, checked, mappings):
    source_id, target_id = row['source_id'], row['target_id']
    source, target = sources[source_id], sources[target_id]
    start, end = row['start'], row['end']
    basis, target_basis = row.get('basis', source['basis']), row.get('target_basis', target['basis'])
    resolved = {'id': row['id'], 'origin': {'source_id': source_id, 'version': source['version'],
                'basis': basis, 'time_window': None if start is None else [start, end]},
                'source_id': target_id, 'version': target['version'], 'basis': target_basis,
                'time_window': None, 'mapped_intervals': []}
    direct = direct_mappings(mappings, source_id, target_id)
    resolved['mapping_ids'] = [item['id'] for item in direct]
    if source_id not in audio or target_id not in audio:
        return dict(resolved, mapping_status='source_unverified')
    if basis != source['basis'] or target_basis != target['basis']:
        return dict(resolved, mapping_status='basis_conflict')
    if start is None:
        return dict(resolved, mapping_status='unknown_source_time')
    old, new = audio[source_id], audio[target_id]
    if not old.covers(end):
        return dict(resolved, mapping_status='outside_source_audio')
    if len(direct) > 1:
        return dict(resolved, mapping_status='conflicting_mappings')
    status, window = 'missing_direct_mapping', None
    if direct:
        mapping = direct[0]
        evidence = checked[mapping['evidence_id']]
        if not evidence['valid'] or evidence['kind'] != 'edit_record':
            return dict(resolved, mapping_status='unverified_mapping')
        reverse = mapping['to_id'] == source_id
        a, b = ('target_end', 'source_end') if reverse else ('source_end', 'target_end')
        last = mapping['segments'][-1]
        if not old.covers(last[a]) or not new.covers(last[b]):
            return dict(resolved, mapping_status='mapping_outside_audio')
        projection = map_interval(mapping, start, end, reverse)
        resolved['mapped_intervals'] = projection['pieces']
        status, window = copy_window(projection)
    if 'target_window' in row:
        specified = row['target_window']
        evidence = checked[specified['evidence_id']]
        resolved['paired_evidence_id'] = evidence['id']
        if not evidence['valid'] or evidence['kind'] != 'edit_record':
            return dict(resolved, mapping_status='unverified_paired_window')
        window = [specified['start'], specified['end']]
        tolerance = max(1 / old.rate, 1 / new.rate) + 1e-7
        if not agrees_with_copy_anchors(resolved['mapped_intervals'], [start, end], window, tolerance):
            return dict(resolved, mapping_status='paired_window_conflict')
        status = 'explicit_paired_windows'
    if window is not None and (window[0] < 0 or not new.covers(window[1])):
        return dict(resolved, mapping_status='outside_target_audio')
    return dict(resolved, mapping_status=status, time_window=window)


def batch(project_root, data, output_dir, evidence_roots=()):
    sources, declared = validate_batch(data)
    root = root_path(project_root)
    roots = [root, *[root_path(value) for value in evidence_roots]]
    output = fresh_output(root, output_dir)
    counters = Counters()
    identities, audio = bind_batch(sources, root, counters)
    checked, _ = check_evidence(declared, identities, root, roots)
    mappings = data.get('mappings', [])
    preview_pcm = data.get('preview_pcm', 'pcm_s16le')
    tool = None
    report = {'schema_version': '1.0', 'source_identity': identities, 'evidence': list(checked.values()),
              'windows': [], 'pairs': [], 'followups': [], 'genuine_audio_listening_by_script': False,
              'fresh_asr_performed': False}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.voice-audition-', dir=output.parent) as scratch:
        stage = Path(scratch) / 'batch'
        stage.mkdir()

        def collect(source_id, start, end, name=None, **options):
            nonlocal tool
            if tool is None:
                tool = inspection_tool()
            target = stage / name if name else None
            recorded = sample_window(audio[source_id], tool, counters, start, end, target=target,
                                     preview_pcm=preview_pcm, **options)
            if target is not None:
                recorded['preview']['path'] = str(output / name)
            return recorded

        for index, row in enumerate(data.get('windows', []), 1):
            source_id = row['source_id']
            basis = row.get('basis', sources[source_id]['basis'])
            request = {'id': row['id'], 'source_id': source_id, 'basis': basis,
                       'window': {'start': row['start'], 'end': row['end']}, 'status': 'pending'}
            name = f'windows/{index:03d}.wav' if row.get('preview') else None
            if source_id not in audio:
                request['reason'] = 'source_unverified'
            elif basis != sources[source_id]['basis']:
                request['reason'] = 'basis_conflict'
            else:
                try:
                    options = {key: row[key] for key in ('silence_db', 'silence_min', 'seam_at') if key in row}
                    request.update(collect(source_id, row['start'], row['end'], name, **options), status='measured')
                except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
                    request.update(reason='window_unavailable', error=str(exc))
                    if name is not None:
                        (stage / name).unlink(missing_ok=True)
            report['windows'].append(request)
        for index, row in enumerate(data.get('pairs', []), 1):
            request = resolve_request(row, sources, audio, checked, mappings)
            request['status'] = 'pending'
            if request['time_window'] is not None:
                before, after = (f'pairs/{index:03d}-{side}.wav' for side in ('A', 'B'))
                try:
                    a = collect(row['source_id'], row['start'], row['end'], before)
                    b = collect(row['target_id'], *request['time_window'], after)
                    same_format = all(a['preview'][key] == b['preview'][key] for key in ('sample_rate', 'channels'))
                    same_samples = a['decoded_f32le_sha256'] == b['decoded_f32le_sha256']
                    request.update(A=a, B=b, status='exported',
                                   same_decoded_f32le=same_samples if same_format else None)
                except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
                    request.update(reason='window_unavailable', error=str(exc))
                    for name in (before, after):
                        (stage / name).unlink(missing_ok=True)
            report['pairs'].append(request)
        for row in data.get('followups', []):
            request = resolve_request(row, sources, audio, checked, mappings)
            request.update(status='pending', human_relisten_required=True,
                           location_status='located' if request['time_window'] is not None else 'pending',
                           precision=row.get('precision', 'approximate'))
            report['followups'].append(request)
        for bound in {item.path: item for item in audio.values()}.values():
            bound.assert_unchanged(counters)
        needs_confirmation = (any(not row['verified'] for row in identities.values())
                              or any(row['status'] == 'pending' for row in report['windows'] + report['pairs'])
                              or any(row['location_status'] == 'pending' for row in report['followups']))
        report.update(status='review_required' if needs_confirmation else 'completed', read_counts=asdict(counters),
                      verified_sources_unchanged=True, result_path=str(output/'batch.json'))
        publish(stage, root, output, 'batch.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description='只读音频窗口测量与人工试听副本')
    sub = parser.add_subparsers(dest='command', required=True); sub.add_parser('capabilities')
    p = sub.add_parser('inspect')
    for name in ('root', 'input', 'version', 'basis', 'output-dir'):
        p.add_argument('--'+name, required=True)
    p.add_argument('--start', type=float, required=True); p.add_argument('--end', type=float, required=True)
    p.add_argument('--preview', action='store_true'); p.add_argument('--seam-at', type=float)
    p.add_argument('--silence-db', type=float, default=-40); p.add_argument('--silence-min', type=float, default=.25)
    p = sub.add_parser('batch')
    for name in ('root', 'input', 'output-dir'):
        p.add_argument('--'+name, required=True)
    p.add_argument('--evidence-root', action='append', default=[])
    args = parser.parse_args()
    try:
        if args.command == 'batch':
            result = batch(args.root, read_json(args.input), args.output_dir, args.evidence_root)
            print(json.dumps({'status': result['status'], 'result_path': result['result_path'],
                              'read_counts': result['read_counts']}, ensure_ascii=False, indent=2))
            return int(result['status'] == 'review_required')
        result = (capabilities() if args.command == 'capabilities' else
                  inspect(args.root, args.input, args.version, args.basis, args.start, args.end, args.output_dir,
                          args.preview, args.silence_db, args.silence_min, args.seam_at))
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({'status': 'unavailable', 'error': str(exc)}, ensure_ascii=False)); return 2


if __name__ == '__main__':
    raise SystemExit(main())

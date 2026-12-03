"""Evidence-bound transcript assistance. No ASR, listening, or audio editing."""
from __future__ import annotations
import argparse
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from voice_io import VoiceError, digest, read_json, root_path, scoped_path

HASH = re.compile(r'[a-f0-9]{64}')
TYPES = {'repetition', 'misread', 'omission', 'seam', 'truncation', 'pause', 'number_conflict', 'text_conflict'}


def shape(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys() or set(obj)-set(required)-set(optional):
        raise VoiceError('对象字段缺失或包含未知字段')


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise VoiceError('需要非空文本')


def num(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise VoiceError('时间需要非负有限数字')


def interval(start, end):
    num(start); num(end)
    if start >= end:
        raise VoiceError('区间必须起点小于终点')


def keyed(items):
    if not isinstance(items, list):
        raise VoiceError('需要数组')
    result = {}
    for row in items:
        if not isinstance(row, dict):
            raise VoiceError('数组元素需要对象')
        text(row.get('id'))
        if row['id'] in result:
            raise VoiceError('重复 ID')
        result[row['id']] = row
    return result


def normalized(value):
    return re.sub(r'[^\w%]+', '', value, flags=re.UNICODE).casefold()


def validate_timing(source_rows, evidence_rows, mappings):
    sources, evidence = keyed(source_rows), keyed(evidence_rows)
    keyed(mappings)
    if not sources:
        raise VoiceError('没有声明录音来源')
    for row in sources.values():
        shape(row, {'id', 'path', 'version', 'basis', 'sha256'})
        for field in ('path', 'version', 'basis'): text(row[field])
        if not HASH.fullmatch(str(row['sha256'])): raise VoiceError('录音哈希不合法')
    for row in evidence.values():
        shape(row, {'id', 'kind', 'path', 'sha256'}, {'excerpt', 'source_id', 'source_sha256'})
        if row['kind'] not in {'human_note', 'asr', 'script', 'edit_record', 'technical', 'review_record'}:
            raise VoiceError('未知证据类型')
        text(row['path'])
        if not HASH.fullmatch(str(row['sha256'])): raise VoiceError('证据哈希不合法')
        if 'excerpt' in row: text(row['excerpt'])
        if ('source_id' in row) != ('source_sha256' in row): raise VoiceError('来源绑定不完整')
        if 'source_id' in row and (row['source_id'] not in sources or not HASH.fullmatch(str(row['source_sha256']))):
            raise VoiceError('证据引用了无效录音')
    for mapping in mappings:
        shape(mapping, {'id', 'from_id', 'to_id', 'evidence_id', 'segments'})
        if mapping['from_id'] not in sources or mapping['to_id'] not in sources or mapping['evidence_id'] not in evidence:
            raise VoiceError('映射来源未声明')
        if mapping['from_id'] == mapping['to_id'] or not isinstance(mapping['segments'], list) or not mapping['segments']:
            raise VoiceError('映射方向或片段不合法')
        source_end = target_end = -1
        for segment in mapping['segments']:
            shape(segment, {'source_start', 'source_end', 'target_start', 'target_end', 'relation'})
            interval(segment['source_start'], segment['source_end']); interval(segment['target_start'], segment['target_end'])
            if segment['relation'] not in {'copy', 'crossfade'} or abs((segment['source_end']-segment['source_start'])-(segment['target_end']-segment['target_start'])) > 1e-6:
                raise VoiceError('映射不支持变速或未知混合关系')
            if segment['source_start'] < source_end-1e-8 or segment['target_start'] < target_end-1e-8:
                raise VoiceError('映射重叠或重排，不能给出唯一时码')
            source_end, target_end = segment['source_end'], segment['target_end']
    return sources, evidence


def validate(data):
    shape(data, {'schema_version', 'selected_id', 'sources', 'evidence', 'script', 'transcripts', 'observations', 'mappings'})
    if data['schema_version'] != '1.0':
        raise VoiceError('未知格式版本')
    sources, evidence = validate_timing(data['sources'], data['evidence'], data['mappings'])
    keyed(data['transcripts'])
    observations = keyed(data['observations'])
    if data['selected_id'] is not None and data['selected_id'] not in sources:
        raise VoiceError('选中了未声明版本')
    script = data['script']
    if script is not None:
        shape(script, {'evidence_id', 'text', 'same_version'}); text(script['text'])
        if script['evidence_id'] not in evidence or type(script['same_version']) is not bool:
            raise VoiceError('文案来源或版本关系不合法')
    for tr in data['transcripts']:
        shape(tr, {'id', 'evidence_id', 'source_id', 'basis', 'method', 'segments'})
        if tr['source_id'] not in sources or tr['evidence_id'] not in evidence or tr['method'] not in {'asr', 'human_transcript'}:
            raise VoiceError('转写来源不合法')
        text(tr['basis'])
        if not isinstance(tr['segments'], list): raise VoiceError('转写片段需要数组')
        for s in tr['segments']:
            shape(s, {'start', 'end', 'text'}); interval(s['start'], s['end']); text(s['text'])
    for row in data['observations']:
        shape(row, {'id', 'type', 'source_id', 'basis', 'start', 'end', 'precision', 'expected_text', 'reported_text', 'confirmed_content', 'confirmation', 'intent', 'evidence_ids'}, {'resolves'})
        if row['source_id'] not in sources or row['type'] not in TYPES: raise VoiceError('观察来源或类型不合法')
        if row['start'] is not None or row['end'] is not None:
            interval(row['start'], row['end'])
        text(row['basis'])
        if row['precision'] not in {'approximate', 'documented'} or row['confirmation'] not in {'none', 'historical_human', 'current_human'} or row['intent'] not in {'unknown', 'unwanted', 'intentional', 'correct'}:
            raise VoiceError('观察状态不合法')
        for k in ('expected_text', 'reported_text', 'confirmed_content'):
            if row[k] is not None: text(row[k])
        if not isinstance(row['evidence_ids'], list) or len(set(row['evidence_ids'])) != len(row['evidence_ids']) or not set(row['evidence_ids']) <= evidence.keys():
            raise VoiceError('观察证据不合法')
        resolves = row.get('resolves', [])
        if not isinstance(resolves, list) or any(not isinstance(key, str) for key in resolves) or len(set(resolves)) != len(resolves) or not set(resolves) <= observations.keys():
            raise VoiceError('修复确认引用的历史问题不合法')
        if resolves and (row['source_id'] != data['selected_id'] or row['intent'] not in {'correct', 'intentional'}):
            raise VoiceError('修复确认需要当前版本的正确或保留观察')
        if any(observations[key].get('source_id') == row['source_id'] for key in resolves):
            raise VoiceError('resolves 仅关联其他版本的历史问题')
    return sources, evidence


def map_interval(mapping, start, end, reverse=False):
    interval(start, end); pieces = []; covered = 0
    a, b, c, d = ('target_start', 'target_end', 'source_start', 'source_end') if reverse else ('source_start', 'source_end', 'target_start', 'target_end')
    for segment in mapping['segments']:
        left, right = max(start, segment[a]), min(end, segment[b])
        if left >= right: continue
        covered += right-left
        pieces.append({'from': [left, right], 'to': [segment[c]+left-segment[a], segment[c]+right-segment[a]],
                       'precision': 'copy_mapping' if segment['relation'] == 'copy' else 'ambiguous_crossfade'})
    status = 'not_present' if not pieces else 'partial_or_deleted' if covered < end-start-1e-7 else 'mapped'
    return {'status': status, 'pieces': pieces, 'unmapped_duration_seconds': max(0, end-start-covered)}


def direct_mappings(mappings, source, target):
    return [row for row in mappings if {row['from_id'], row['to_id']} == {source, target}]


def check_evidence(declared, identities, root, roots):
    checked, contents = {}, {}
    for key, row in declared.items():
        result = {'id': key, 'kind': row['kind'], 'valid': False, 'source_bound': False}
        try:
            path = scoped_path(row['path'], root, roots)
            if path.stat().st_size > 12_000_000:
                raise VoiceError('证据过大，请给可定位片段')
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != row['sha256']:
                raise VoiceError('证据哈希不一致')
            content = blob.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
            excerpt = row.get('excerpt', '').replace('\r\n', '\n').replace('\r', '\n')
            if excerpt and excerpt not in content:
                raise VoiceError('摘录不存在')
            identity = identities.get(row.get('source_id'), {})
            bound = identity.get('verified', False) and row.get('source_sha256') == identity.get('sha256')
            if 'source_id' in row and not bound:
                raise VoiceError('证据没有绑定正确录音内容')
            result.update(valid=True, source_bound=bound, path=str(path))
            contents[key] = content
        except (OSError, ValueError) as exc:
            result['error'] = str(exc)
        checked[key] = result
    return checked, contents


def parse_srt(content):
    """Import SRT as text timing, never as proof of what was actually spoken."""
    def seconds(v):
        h, m, s = v.replace(',', '.').split(':'); return int(h)*3600+int(m)*60+float(s)
    result = []
    for block in re.split(r'\n\s*\n', content.replace('\r\n', '\n').strip()):
        lines = block.splitlines(); n = next((i for i, s in enumerate(lines) if '-->' in s), None)
        if n is None: raise VoiceError('SRT 缺少时间行')
        left, right = lines[n].split('-->'); start = seconds(left.strip()); end = seconds(right.strip().split()[0])
        value = '\n'.join(lines[n+1:]); interval(start, end); text(value)
        result.append({'start': start, 'end': end, 'text': value})
    return result


def audit(data, project_root, evidence_roots=()):
    sources, declared = validate(data); root = root_path(project_root)
    roots = [root, *[root_path(v) for v in evidence_roots]]
    base = {'schema_version': '1.0', 'genuine_audio_listening_by_script': False, 'fresh_asr_performed': False,
            'selected_id': data['selected_id'], 'source_identity': {}, 'evidence': [], 'findings': [], 'coverage': [], 'mapping_checks': [], 'historical_followups': [],
            'limits': ['只读报告，不执行任何音频删改', '转写和文稿差异不是已听到的内容', '没有候选也不代表全片听审通过', '声明的人工记录仍需核对其真实语境']}
    if data['selected_id'] is None:
        base.update(status='blocked_version', audition_table=[])
        base['coverage'].append('多版本未选择，不能按名称、修改时间或顺序猜测'); return base
    identities = {}
    for key, source in sources.items():
        record = {'id': key, 'version': source['version'], 'basis': source['basis'], 'verified': False}
        try:
            p = scoped_path(source['path'], root, [root]); value = digest(p)
            if value != source['sha256']: raise VoiceError('录音内容与指定哈希不一致')
            record.update(path=str(p), sha256=value, verified=True)
        except (OSError, ValueError) as exc: record['error'] = str(exc)
        identities[key] = record
    base['source_identity'] = identities
    checked, contents = check_evidence(declared, identities, root, roots)
    base['evidence'] = list(checked.values()); selected = data['selected_id']; source = sources[selected]
    if not identities[selected]['verified']:
        base['coverage'].append('指定录音不可读或身份失配，无法验证内容')
    findings = base['findings']
    def add(key, kind, status, start, end, basis, expected=None, reported=None, confirmed=None, ids=(), note=''):
        findings.append({'id': key, 'type': kind, 'status': status, 'source_id': selected, 'basis': basis,
                         'time_window': [start, end] if start is not None else None,
                         'time_precision': 'approximate_search_window', 'expected_text': expected,
                         'transcript_or_reported_text': reported, 'confirmed_recording_content': confirmed,
                         'evidence_ids': list(ids), 'confidence': 'high_for_reported_fact' if status in {'historically_confirmed', 'human_confirmed', 'preserve'} else 'limited',
                         'human_relisten_required': status != 'preserve', 'allowed_action': 'report_only',
                         'recommendation': '保留原声；如需修改，另行授权并复听完整上下文、字头字尾与气口', 'note': note})
    valid_obs = []
    for obs in data['observations']:
        if obs['source_id'] != selected: continue
        refs = [k for k in obs['evidence_ids'] if checked[k]['valid']]
        same_basis = obs['basis'] == source['basis']
        humans = [k for k in refs if checked[k]['kind'] == 'human_note' and checked[k]['source_bound'] and declared[k].get('source_id') == selected and declared[k].get('excerpt')]
        reliable = bool(humans) and same_basis and identities[selected]['verified'] and obs['confirmation'] != 'none'
        if reliable and obs['confirmed_content'] is not None and not any(normalized(obs['confirmed_content']) in normalized(declared[k]['excerpt']) for k in humans):
            reliable = False
        status = 'preserve' if reliable and obs['intent'] in {'intentional', 'correct'} else 'historically_confirmed' if reliable and obs['confirmation'] == 'historical_human' else 'human_confirmed' if reliable else 'suspected' if refs and same_basis and identities[selected]['verified'] else 'not_verifiable'
        add(obs['id'], obs['type'], status, obs['start'], obs['end'], obs['basis'], obs['expected_text'], obs['reported_text'],
            obs['confirmed_content'] if reliable else None, refs,
            '引用人类确认，不是本脚本听辨；documented 也不等于精确词音边界' if reliable else '证据不足以确认真人错误；跨坐标时不要把窗口应用于当前版本')
        if reliable: valid_obs.append(obs)
    transcripts = []
    for tr in data['transcripts']:
        if tr['source_id'] != selected: continue
        ref = checked[tr['evidence_id']]; row = declared[tr['evidence_id']]
        expected_kind = 'asr' if tr['method'] == 'asr' else 'human_note'
        good = (identities[selected]['verified'] and ref['valid'] and ref['source_bound'] and row.get('source_id') == selected and ref['kind'] == expected_kind and tr['basis'] == source['basis'])
        good = good and all(s['text'].replace('\r\n', '\n').replace('\r', '\n') in contents.get(tr['evidence_id'], '') for s in tr['segments'])
        if not good:
            base['coverage'].append('转写 '+tr['id']+' 缺少有效的同版证据绑定，不用于定位'); continue
        transcripts.append(tr)
        for i, s in enumerate(tr['segments']):
            norm = normalized(s['text']); match = re.search(r'(.{2,40}?)\1', norm)
            duplicate = i > 0 and len(norm) >= 4 and norm == normalized(tr['segments'][i-1]['text'])
            if match or duplicate:
                start = min(s['start'], tr['segments'][i-1]['start']) if duplicate else s['start']
                add('AUTO-REPEAT-'+tr['id']+'-'+str(i), 'repetition', 'suspected', start, s['end'], tr['basis'], reported=s['text'], ids=[tr['evidence_id']], note='重复文本候选，可能为强调、ASR 幻觉或失败尝试；不确定词音边界')
        if any(b['start'] < a['end'] for a, b in zip(tr['segments'], tr['segments'][1:])):
            base['coverage'].append('转写 '+tr['id']+' 有重叠／逆序时间，不能把重复片段当成重复录制或精确时间')
    script = data['script']; script_ok = False
    if script is not None:
        ref = checked[script['evidence_id']]
        script_ok = ref['valid'] and ref['kind'] == 'script' and script['same_version'] and script['text'].replace('\r\n', '\n').replace('\r', '\n') in contents.get(script['evidence_id'], '')
    if not script_ok: base['coverage'].append('缺少已确认同版文案，不能完成逐句漏读／错读对照')
    if not transcripts: base['coverage'].append('没有有效转写，自动重复与文案差异检查未覆盖')
    if script_ok:
        expected = normalized(script['text'])
        for tr in transcripts:
            joined = ''.join(normalized(s['text']) for s in tr['segments'])
            if not joined: continue
            positions = []; n = 0
            for s in tr['segments']:
                length = len(normalized(s['text'])); positions.append((n, n+length, s)); n += length
            for i, (tag, a, b, c, d) in enumerate(SequenceMatcher(None, expected, joined, autojunk=False).get_opcodes()):
                if tag == 'equal': continue
                touching = [s for x, y, s in positions if x <= d and y >= c]
                start = min((s['start'] for s in touching), default=None); end = max((s['end'] for s in touching), default=None)
                add('AUTO-DIFF-'+tr['id']+'-'+str(i), 'omission' if tag == 'delete' else 'text_conflict', 'suspected', start, end, tr['basis'],
                    expected[a:b] or None, joined[c:d] or None, ids=[script['evidence_id'], tr['evidence_id']],
                    note='仅字符差异；ASR 错字、漏识别与正常口语改述均可能，不能证明真人漏读或口误')
    for f in findings:
        if not f['id'].startswith('AUTO-') or f['time_window'] is None: continue
        start, end = f['time_window']
        related = [o for o in valid_obs if o['basis'] == f['basis'] and o['start'] is not None and o['start'] < end and o['end'] > start]
        def covers_difference(obs):
            # A confirmation covers its content, not every word in the same ASR segment.
            expected_part = normalized(f['expected_text'] or '')
            reported_part = normalized(f['transcript_or_reported_text'] or '')
            confirmed = normalized(obs['confirmed_content'] or '')
            reported = normalized(obs['reported_text'] or '')
            if f['type'] == 'repetition' and obs['intent'] == 'intentional':
                return bool(reported_part and confirmed and (confirmed in reported_part or reported_part in confirmed))
            if obs['intent'] == 'correct':
                return bool(confirmed and (expected_part or reported_part)
                            and (not expected_part or expected_part in confirmed)
                            and (not reported_part or reported_part in reported))
            return False
        safe = [o for o in related if o['intent'] in {'intentional', 'correct'} and covers_difference(o)]
        opposed = [o for o in related if o['intent'] == 'unwanted']
        if safe and not opposed:
            f.update(status='preserve', human_relisten_required=False, note=f['note']+'；相交范围已有人工确认应保留，机器差异不推翻原声')
        elif safe and opposed:
            f.update(status='not_verifiable', note='人工记录存在冲突，保留原声并复核，不自行挑选有利结论')
    for mapping in data['mappings']:
        valid = checked[mapping['evidence_id']]['valid'] and checked[mapping['evidence_id']]['kind'] == 'edit_record' and all(identities[k]['verified'] for k in (mapping['from_id'], mapping['to_id']))
        checks = []
        if valid:
            for obs in data['observations']:
                if obs['start'] is not None and obs['source_id'] in (mapping['from_id'], mapping['to_id']) and obs['basis'] == sources[obs['source_id']]['basis']:
                    checks.append({'observation_id': obs['id'], 'reverse': obs['source_id'] == mapping['to_id'],
                                   **map_interval(mapping, obs['start'], obs['end'], obs['source_id'] == mapping['to_id'])})
        base['mapping_checks'].append({'id': mapping['id'], 'valid_evidence_and_identities': valid, 'mapped_observations': checks,
                                      'limits': '核对声明的分段坐标，不证明原工程配置、样本或接缝听感相符'})
    mapping_validity = {row['id']: row['valid_evidence_and_identities'] for row in base['mapping_checks']}
    for previous in data['observations']:
        if previous['source_id'] == selected or previous['intent'] in {'correct', 'intentional'}:
            continue
        origin = {'observation_id': previous['id'], 'source_id': previous['source_id'], 'basis': previous['basis'],
                  'time_window': [previous['start'], previous['end']] if previous['start'] is not None else None,
                  'confirmation': previous['confirmation'], 'evidence_ids': previous['evidence_ids']}
        direct = direct_mappings(data['mappings'], previous['source_id'], selected)
        followup = {'observation_id': previous['id'], 'origin': origin, 'source_id': selected,
                    'basis': source['basis'], 'mapping_ids': [mapping['id'] for mapping in direct],
                    'mapping_status': 'missing_direct_mapping', 'mapped_intervals': [],
                    'status': 'pending', 'resolved_by': []}
        if len(direct) > 1:
            followup['mapping_status'] = 'conflicting_mappings'
        elif direct:
            mapping = direct[0]
            if not mapping_validity[mapping['id']]:
                followup['mapping_status'] = 'unverified_mapping'
            elif previous['basis'] != sources[previous['source_id']]['basis']:
                followup['mapping_status'] = 'source_basis_conflict'
            elif previous['start'] is None:
                followup['mapping_status'] = 'unknown_source_time'
            else:
                mapped = map_interval(mapping, previous['start'], previous['end'], mapping['to_id'] == previous['source_id'])
                followup.update(mapping_status=mapped['status'], mapped_intervals=mapped['pieces'])
        pieces = followup['mapped_intervals']
        for current in valid_obs:
            if previous['id'] not in current.get('resolves', []):
                continue
            if pieces and (current['start'] is None or any(
                    current['start'] > piece['to'][0] or current['end'] < piece['to'][1] for piece in pieces)):
                continue
            conflicting = [obs for obs in valid_obs if obs['intent'] == 'unwanted' and obs['type'] == previous['type']
                           and (obs['start'] is None or current['start'] is None
                                or (obs['start'] < current['end'] and obs['end'] > current['start']))]
            if not conflicting:
                followup['resolved_by'].append(current['id'])
        if followup['resolved_by']:
            followup['status'] = 'resolved'
        else:
            reliable_window = (followup['mapping_status'] == 'mapped' and len(pieces) == 1
                               and pieces[0]['precision'] == 'copy_mapping'
                               and any(checked[key]['valid'] for key in previous['evidence_ids']))
            window = pieces[0]['to'] if reliable_window else [None, None]
            refs = list(dict.fromkeys(previous['evidence_ids'] + [mapping['evidence_id'] for mapping in direct]))
            finding_id = previous['id']
            while any(row['id'] == finding_id for row in findings):
                finding_id = 'HISTORY-' + finding_id
            followup['finding_id'] = finding_id
            add(finding_id, previous['type'], 'suspected' if reliable_window else 'not_verifiable',
                window[0], window[1], source['basis'], previous['expected_text'], previous['reported_text'],
                ids=refs, note='历史问题尚无当前版本的明确修复确认；需要复听，映射状态：'+followup['mapping_status'])
            findings[-1].update(origin=origin, mapped_intervals=pieces, mapping_status=followup['mapping_status'])
        base['historical_followups'].append(followup)
    base['coverage'].append('本脚本未真实听辨；普通口误、单字重读、远距离重读、轻声漏词与接缝自然度可能漏检')
    base['status'] = 'review_required' if any(f['human_relisten_required'] for f in findings) or not script_ok or not transcripts or not identities[selected]['verified'] else 'limited_checks_no_pending_candidates'
    base['audition_table'] = [{k: f[k] for k in ('id', 'source_id', 'basis', 'time_window', 'type', 'status', 'human_relisten_required', 'evidence_ids')} for f in findings]
    for finding, row in zip(findings, base['audition_table']):
        if 'origin' in finding:
            row.update(origin=finding['origin'], mapped_intervals=finding['mapped_intervals'], mapping_status=finding['mapping_status'])
    return base


def main():
    p = argparse.ArgumentParser(description='只读转写与人审证据辅助审查')
    p.add_argument('--root', required=True); p.add_argument('--evidence-root', action='append', default=[]); p.add_argument('--input', required=True)
    args = p.parse_args()
    try:
        result = audit(read_json(args.input), args.root, args.evidence_root)
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0 if result['status'] == 'limited_checks_no_pending_candidates' else 1
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({'status': 'invalid_or_unavailable', 'error': str(exc)}, ensure_ascii=False)); return 2


if __name__ == '__main__': raise SystemExit(main())

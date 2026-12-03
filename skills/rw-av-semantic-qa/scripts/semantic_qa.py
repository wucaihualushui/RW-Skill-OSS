"""Evidence-bounded comparison of declared AV semantic observations, not a vision model."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import math
import os
from pathlib import Path
import re
import sys
import json

sys.dont_write_bytecode=True
from qa_io import QAError,digest,read_json,root_path,scoped_path
from phase_timing import check_phases

KINDS={"frame","timeline","transcript","subtitle","user_report","mechanism_reference","controlled_test","index"}
HASH=re.compile(r'^[0-9a-f]{64}$')


def shape(value,required,optional=(),name="对象"):
    if not isinstance(value,dict) or set(required)-set(value):raise QAError(name+" 缺少字段或不是对象")
    if set(value)-set(required)-set(optional):raise QAError(name+" 包含未知字段")


def text(value,name):
    if not isinstance(value,str) or not value.strip():raise QAError(name+" 必须为非空文本")


def numeric(value,name):
    if type(value) not in {int,float} or not math.isfinite(value) or value<0:raise QAError(name+" 必须是非负有限数值")


def identifiers(value,name):
    if not isinstance(value,list):raise QAError(name+" 必须为数组")
    for v in value:text(v,name)
    if len(set(value))!=len(value):raise QAError(name+" 有重复引用")


def rows(value,name):
    if not isinstance(value,list):raise QAError(name+" 必须为数组")
    mapped={}
    for row in value:
        if not isinstance(row,dict):raise QAError(name+" 元素必须为对象")
        text(row.get('id'),name+'.id')
        if row['id'] in mapped:raise QAError(name+" ID 重复")
        mapped[row['id']]=row
    return mapped


def anchor(value):
    if value is None:return
    shape(value,{'lower','upper','basis','quality','method','evidence_ids'},name='anchor')
    numeric(value['lower'],'lower');numeric(value['upper'],'upper')
    if value['lower']>value['upper']:raise QAError("时间上下界相反")
    text(value['basis'],'basis');identifiers(value['evidence_ids'],'anchor.evidence_ids')
    if value['quality'] not in {'verified','approximate','unstable'} or value['method'] not in {'human_annotation','asr','subtitle','timeline','decoded_frame'}:raise QAError("未知时间质量或方法")


def validate(data):
    shape(data,{'schema_version','review','evidence','events'},{'dataset'},'根')
    if data['schema_version']!='1.0':raise QAError("未知 schema_version")
    review=data['review'];shape(review,{'id','file','version','time_basis','source_sha256','audio_listened'},name='review')
    for key in ('id','file','version','time_basis'):text(review[key],key)
    if review['source_sha256'] is not None and not HASH.fullmatch(str(review['source_sha256'])):raise QAError("来源哈希不合法")
    if type(review['audio_listened']) is not bool:raise QAError("audio_listened 必须是布尔值")
    evidence=rows(data['evidence'],'evidence');events=rows(data['events'],'events')
    if not events:raise QAError("至少有一个明确事件")
    for row in evidence.values():
        shape(row,{'id','kind','path'},{'sha256','excerpt','manifest_path','frame_id'},'evidence')
        if row['kind'] not in KINDS:raise QAError("未知证据类型")
        text(row['path'],'evidence.path')
        if row.get('sha256') is not None and not HASH.fullmatch(str(row['sha256'])):raise QAError("证据哈希不合法")
        if 'excerpt' in row:text(row['excerpt'],'excerpt')
        if row['kind']=='frame':
            text(row.get('manifest_path'),'manifest_path');text(row.get('frame_id'),'frame_id')
    def refs(values):
        identifiers(values,'evidence_ids')
        if not set(values).issubset(evidence):raise QAError("引用未声明证据")
    for row in events.values():
        shape(row,{'id','speech','expected','visual','check_dimensions','timing_rules','mechanism_evidence_ids','controlled_evidence_ids'},{'note','timing_policy_evidence_ids'},'event')
        speech=row['speech'];shape(speech,{'text','content_quality','evidence_ids','cue','end'},name='speech')
        text(speech['text'],'speech.text');refs(speech['evidence_ids'])
        if speech['content_quality'] not in {'confirmed','uncertain'}:raise QAError("未知内容可信度")
        expected=row['expected'];shape(expected,{'actor','action','concept','claim'},name='expected')
        if expected['claim'] not in {'visible','mechanism','hidden_condition'}:raise QAError("未知命题类型")
        visual=row['visual'];shape(visual,{'availability','evidence_ids','actor','action','concept','certainty','description','start','readable','exit','readability_basis','supports'}, {'stable_start','stable_end','exit_start','stable_evidence_ids'},name='visual')
        if visual['availability'] not in {'observed','index_only','missing','unavailable'} or visual['certainty'] not in {'clear','uncertain'}:raise QAError("未知画面能力／确定性")
        if visual['readability_basis'] not in {'frame_review','recorded_frame_measurement','timeline_rule','unknown'}:raise QAError("未知可读依据")
        text(visual['description'],'visual.description');refs(visual['evidence_ids'])
        for obj in (expected,visual):
            for dimension in ('actor','action','concept'):
                if obj[dimension] is not None:text(obj[dimension],dimension)
        identifiers(visual['supports'],'supports')
        if not set(visual['supports']).issubset({'visible_action','visible_state','controlled_condition'}):raise QAError("未知证明范围")
        identifiers(row['check_dimensions'],'check_dimensions')
        if not row['check_dimensions'] or not set(row['check_dimensions']).issubset({'actor','action','concept','timing','proof'}):raise QAError("未知检查维度")
        shape(row['timing_rules'],{'readable_lead_s','readable_lag_s','exit_lag_s'}, {'entry_lead_s','exit_early_s','min_stable_s'},name='timing_rules')
        for value in row['timing_rules'].values():
            if value is not None:numeric(value,'timing_rule')
        refs(row['mechanism_evidence_ids']);refs(row['controlled_evidence_ids'])
        refs(row.get('timing_policy_evidence_ids', []));refs(visual.get('stable_evidence_ids', []))
        for value in (speech['cue'],speech['end'],visual['start'],visual['readable'],visual['exit'],visual.get('stable_start'),visual.get('stable_end'),visual.get('exit_start')):
            anchor(value)
            if value:refs(value['evidence_ids'])
    return evidence,events


def audit(data,project_root,evidence_roots=()):
    declared,events=validate(data)
    root=root_path(project_root);roots=[root,*[root_path(p) for p in evidence_roots]]
    review=data['review'];source={'declared_file':review['file'],'declared_version':review['version'],'verified':False};source_issues=[]
    try:
        path=scoped_path(review['file'],root,[root])
        if not path.is_file():raise QAError("审查源文件缺失")
        actual=digest(path)
        if review['source_sha256'] and actual!=review['source_sha256']:raise QAError("审查源文件与指定内容哈希不符")
        source.update(path=str(path),sha256=actual,verified=True,bytes=path.stat().st_size,mtime_ns=path.stat().st_mtime_ns)
    except (OSError,QAError) as exc:source_issues.append(str(exc))
    checked={}
    for key,item in declared.items():
        result={'id':key,'kind':item['kind'],'valid':False,'error':None}
        try:
            path=scoped_path(item['path'],root,roots)
            if path.stat().st_size>4_000_000:raise QAError("证据超过读取上限，请提供可定位的合法片段")
            blob=path.read_bytes();value=hashlib.sha256(blob).hexdigest()
            if item.get('sha256') and item['sha256']!=value:raise QAError("证据哈希不符")
            if item['kind']=='frame':
                if len(blob)<24 or not blob.startswith(b'\x89PNG\r\n\x1a\n') or blob[12:16]!=b'IHDR':raise QAError("帧证据不是支持的 PNG 头；像素语义仍需实际查看")
                manifest_path=scoped_path(item['manifest_path'],root,roots)
                if manifest_path.stat().st_size>4_000_000:raise QAError("采样清单过大")
                manifest=read_json(manifest_path)
                if manifest.get('source_metadata_unchanged') is not True:raise QAError("采样未完成源文件保护检查，不能作为绑定帧证据")
                matches=[f for f in manifest['frames'] if f['id']==item['frame_id']]
                if len(matches)!=1:raise QAError("采样清单中的帧不是唯一对应")
                frame=matches[0]
                if not source['verified'] or manifest['source']['sha256']!=source['sha256'] or manifest['time_basis']!=review['time_basis']:raise QAError("帧与当前审查版本／时间基准未绑定")
                if os.path.normcase(os.path.abspath(frame['path']))!=os.path.normcase(str(path)) or frame['sha256']!=value:raise QAError("帧路径／哈希与采样清单不符")
                if frame.get('exit_code')!=0 or frame.get('actual_pts_seconds') is None:raise QAError("帧采样或实际 PTS 未确认")
                numeric(frame['actual_pts_seconds'],'actual_pts_seconds')
                result.update(actual_pts_seconds=frame['actual_pts_seconds'],source_bound=True)
            else:
                content=blob.decode('utf-8-sig')
                if item.get('excerpt') and item['excerpt'] not in content:raise QAError("摘录未出现在证据文件中")
            result.update(valid=True,path=str(path),sha256=value)
        except (OSError,ValueError,KeyError,TypeError) as exc:result['error']=str(exc)
        checked[key]=result

    def valid_ids(ids,kind=None):return [key for key in ids if checked[key]['valid'] and (kind is None or checked[key]['kind']==kind)]
    output=[]
    for event in events.values():
        speech,visual=event['speech'],event['visual'];findings=[];dimensions=event['check_dimensions']
        def add(code,status,message,advice):findings.append({'code':code,'status':status,'message':message,'recommendation':advice})
        speech_text_ids=[key for key in valid_ids(speech['evidence_ids']) if checked[key]['kind'] in {'user_report','transcript','subtitle'}]
        speech_ok=bool(speech_text_ids)
        frame_ids=valid_ids(visual['evidence_ids'],'frame')
        pixel_observed=visual['availability']=='observed' and bool(frame_ids) and source['verified']
        strong=pixel_observed and visual['certainty']=='clear' and speech['content_quality']=='confirmed' and speech_ok
        missing=visual['availability'] in {'missing','unavailable'}
        if missing:add('VISUAL_UNAVAILABLE','not_checkable','所需画面缺失或不可检查','提供对应版本和区间的媒体或可定位帧；不以其他素材代替')
        if not speech_ok:add('SPEECH_EVIDENCE_MISSING','insufficient_evidence','讲述内容缺少有效证据','补充已确认文本、字幕、转录或人类反馈，说明是否真实听辨')
        if speech['content_quality']!='confirmed':add('SPEECH_CONTENT_UNCERTAIN','insufficient_evidence','讲述内容仍可能是识别错误，不能当确认语义','核对原句或人类确认；不把 ASR 同音错误归给创作者')
        if visual['certainty']!='clear' and not missing:add('VISUAL_IDENTIFICATION_UNCERTAIN','insufficient_evidence','实际展示内容未能清楚辨识，不把标签相符当确认','查看相邻帧或补充可靠映射，保留未知')
        if visual['availability']=='observed' and not frame_ids:add('FRAME_EVIDENCE_UNBOUND','insufficient_evidence','声明观察画面，但没有有效的当前版本帧证据','先核对采样来源和实际帧，再给语义结论')
        index_matches=True
        for dim in ('actor','action','concept'):
            if dim not in dimensions:continue
            expected,actual=event['expected'][dim],visual[dim]
            if expected is None:continue
            if actual is None:
                if not missing:add(dim.upper()+'_UNKNOWN','insufficient_evidence','当前无法确定实际 '+dim,'查看相邻帧／可靠素材映射，不凭文件名推断')
            elif expected.strip().casefold()!=actual.strip().casefold():
                index_matches=False
                if not missing:add(dim.upper()+'_MISMATCH','confirmed_error' if strong else 'suspected_issue',f'预期 {dim}={expected}，观察／索引声明为 {actual}','核对该句及真正对应的角色、动作或图解；缺原片则保留缺口，不自动改片')
        if visual['availability']=='index_only' and not missing:
            add('INDEX_ONLY_SCOPE','insufficient_evidence','当前只检查文本／索引，未核实实际成片像素','补真实帧；索引相符不升级为视频已通过')
        elif not missing and not valid_ids(visual['evidence_ids']):add('VISUAL_EVIDENCE_MISSING','not_checkable','没有有效画面或索引证据','提供可读取且可定位的材料')
        time_notes=[]
        def effective(value):
            if value is None:return None
            result=dict(value)
            if value['method'] in {'asr','subtitle'} and result['quality']=='verified':result['quality']='approximate'
            if value['method']=='timeline' and result['quality']=='verified':result['quality']='approximate'
            if not valid_ids(value['evidence_ids']):
                result['quality']='unstable';time_notes.append('时间锚点缺少有效证据')
            if value['basis']!=review['time_basis']:
                result['quality']='unstable';time_notes.append('时间基准与当前文件不对应')
            if value['method']=='decoded_frame':
                evidence_frames=[checked[k]['actual_pts_seconds'] for k in valid_ids(value['evidence_ids'],'frame')]
                if not any(value['lower']-1e-6<=t<=value['upper']+1e-6 for t in evidence_frames):
                    result['quality']='unstable';time_notes.append('所称精确帧时点没有匹配的实际 PTS')
            return result
        cue,end,start,readable,exit_time=[effective(v) for v in (speech['cue'],speech['end'],visual['start'],visual['readable'],visual['exit'])]
        phase_report = None
        offsets=[]
        if 'timing' in dimensions and not missing:
            rules=event['timing_rules']
            if all(v is None for v in rules.values()):add('TIMING_POLICY_UNSPECIFIED','insufficient_evidence','未提供有依据的提前／延迟／滞留要求，不编造统一阈值','结合具体讲解与设计意图确定检查标准')
            if start and readable and start['lower']>readable['upper']:add('READABILITY_ORDER_CONFLICT','insufficient_evidence','资料称可读早于入场，记录相互矛盾','复查真实出场和可读帧，不能挑有利记录')
            def compare(reference,observed,limit,direction,code):
                if limit is None:return
                if reference is None or observed is None:
                    add(code+'_TIME_MISSING','insufficient_evidence','缺少语义锚点或可读／退出时点，不能用入场起点顶替','提供该句及实际可读／退出的位置，保留缺口');return
                if reference['basis']!=observed['basis'] or reference['basis']!=review['time_basis']:
                    add('TIME_BASIS_CONFLICT','insufficient_evidence','不同版本／原片／章节坐标不能直接相减','先建立可靠时间映射');return
                low,high=observed['lower']-reference['upper'],observed['upper']-reference['lower']
                trustworthy=reference['quality']==observed['quality']=='verified'
                if observed is readable and visual['readability_basis'] in {'timeline_rule','unknown'}:trustworthy=False
                if not pixel_observed:trustworthy=False
                definite=high < -limit if direction=='early' else low > limit
                possible=low < -limit if direction=='early' else high > limit
                precise=round(low,9) if trustworthy and abs(high-low)<1e-9 else None
                offsets.append({'check':code,'offset_range_seconds':[round(low,9),round(high,9)] if trustworthy else None,'precise_offset_seconds':precise,'precision':'bounded_evidence' if trustworthy else 'unknown_error_no_exact_delta'})
                if possible:
                    status='confirmed_error' if definite and trustworthy else 'suspected_issue'
                    label = {'ENTRY_EARLY': '入场', 'EXIT_EARLY': '退出'}.get(code, '可读／退出')
                    add(code,status,label+'相对语义锚点存在'+('提前' if direction=='early' else '迟到／滞留')+'；'+('可靠范围支持' if trustworthy else '仅近似定位，不给精确提前量'),'复查该句前后和实际可读／退出帧；不要统一平移所有图层')
                elif not trustworthy:add('TIMING_UNCERTAIN','insufficient_evidence','名义时点没有显示越界，但误差未定，不能宣布精确同步','必要时人工听辨或复核定位；不据此强报画面错误')
            compare(cue,readable,rules['readable_lead_s'],'early','CARD_EARLY')
            compare(cue,readable,rules['readable_lag_s'],'late','CARD_LATE')
            compare(end,exit_time,rules['exit_lag_s'],'late','CARD_STALE')
            new_rules = ('entry_lead_s', 'exit_early_s', 'min_stable_s')
            phase_requested = any(key in visual for key in ('stable_start', 'stable_end', 'exit_start', 'stable_evidence_ids')) or any(key in rules for key in new_rules)
            if phase_requested:
                policy_ids = [key for key in valid_ids(event.get('timing_policy_evidence_ids', []))
                              if checked[key]['kind'] in {'user_report', 'controlled_test'} and declared[key].get('sha256')]
                stable_ids = [key for key in valid_ids(visual.get('stable_evidence_ids', []))
                              if checked[key]['kind'] in {'user_report', 'timeline', 'controlled_test'} and declared[key].get('sha256')]
                times = {'entry_start': start, 'readable': readable,
                         'stable_start': effective(visual.get('stable_start')),
                         'stable_end': effective(visual.get('stable_end')),
                         'exit_start': effective(visual.get('exit_start')), 'exit_complete': exit_time}
                phase_report, phase_findings = check_phases(times, review['time_basis'], pixel_observed,
                    visual['readability_basis'], bool(stable_ids), rules.get('min_stable_s'), bool(policy_ids))
                phase_report.update(policy_evidence_ids=policy_ids, stable_evidence_ids=stable_ids)
                findings.extend(phase_findings)
                if policy_ids:
                    compare(cue, start, rules.get('entry_lead_s'), 'early', 'ENTRY_EARLY')
                    compare(end, exit_time, rules.get('exit_early_s'), 'early', 'EXIT_EARLY')
                elif any(rules.get(key) is not None for key in ('entry_lead_s', 'exit_early_s')):
                    add('ENTRY_EXIT_POLICY_UNVERIFIED','insufficient_evidence','入场或提前退出要求缺少有效任务依据','核对是否允许预告、正常退场或跨图过渡，再设置本次边界')
                timing_findings = [row for row in findings if row['code'].startswith(('CARD_', 'ENTRY_', 'EXIT_', 'TIMING_', 'PHASE_', 'STABLE_'))]
                phase_report['status'] = next((status for status in ('confirmed_error', 'suspected_issue', 'insufficient_evidence')
                                               if any(row['status'] == status for row in timing_findings)), 'consistent')
        if time_notes and 'timing' in dimensions and not missing:add('TIMING_EVIDENCE_GAP','insufficient_evidence','；'.join(sorted(set(time_notes))),'补全同一坐标的有效时点证据')
        claim=event['expected']['claim']
        if claim!='visible' or 'proof' in dimensions:
            mechanisms=valid_ids(event['mechanism_evidence_ids'],'mechanism_reference')
            controlled=valid_ids(event['controlled_evidence_ids'],'controlled_test')
            if claim=='visible' and not set(visual['supports']) & {'visible_action','visible_state'}:add('VISIBLE_CLAIM_NOT_PROVEN','insufficient_evidence','未声明可见操作或状态证据，不能仅凭图标／标签推成演示已证明','限定画面能支持的可见内容并实际核对')
            if claim in {'mechanism','hidden_condition'} and not mechanisms:add('MECHANISM_KNOWLEDGE_MISSING','insufficient_evidence','缺少可核对版本的机制依据，不能猜机制真假','提供可靠机制资料及适用版本')
            if claim=='hidden_condition' and (not controlled or 'controlled_condition' not in visual['supports']):add('HIDDEN_CONDITION_NOT_PROVEN','insufficient_evidence','画面仅有可见操作／状态，未证明隐藏条件或特殊触发','提供对应受控过程、HUD／输入与对照证据；未证明不等于机制错误')
        priority=['confirmed_error','suspected_issue','insufficient_evidence','not_checkable']
        verdict=next((v for v in priority if any(r['status']==v for r in findings)), 'consistent')
        if missing:verdict='not_checkable'
        phase_values = list(phase_report['times'].values()) if phase_report else []
        locations=[value for value in (cue,end,start,readable,exit_time,*phase_values) if value and value['basis']==review['time_basis']]
        frame_times=[checked[key]['actual_pts_seconds'] for key in frame_ids]
        points=[t for value in locations for t in (value['lower'],value['upper'])]+frame_times
        window={'lower':min(points),'upper':max(points),'basis':review['time_basis'],'precision':'approximate_search_window' if any(v['quality']!='verified' for v in locations) else 'evidence_window'} if points else None
        output.append({'id':event['id'],'speech_text':speech['text'],'speech_text_evidence_ids':speech_text_ids,'speech_audio_verified_by_this_script':False,'verdict':verdict,'scope':'observed_sampled_frames' if pixel_observed else 'text_index_only' if visual['availability']=='index_only' else 'unverified_visual_scope','checked_dimensions':dimensions,'expected':event['expected'],'actual':{k:visual[k] for k in ('actor','action','concept','description','supports')},'speech_cue':cue,'speech_end':end,'visual_start':start,'visual_readable':readable,'visual_exit':exit_time,'review_window_seconds':window,'readability_basis':visual['readability_basis'],'timing_offsets':offsets,'frame_evidence_ids':frame_ids,'index_semantics_match':index_matches if visual['availability']=='index_only' else None,'findings':findings,'note':event.get('note','')})
        if phase_report is not None:output[-1]['phase_timing'] = phase_report
    return {'schema_version':'1.0','checked_at':datetime.now(timezone.utc).isoformat(),'review':review,'source_identity':source,'source_issues':source_issues,'evidence':list(checked.values()),'events':output,'all_checked_events_consistent':all(r['verdict']=='consistent' for r in output) and not source_issues,'limits':['Only declared events and supplied evidence were checked; no whole-video approval.','Semantic labels and content confidence require actual agent/human review; this is not an automatic video-understanding model.','Audio listening is a declared capability, not established by detecting an audio track or reading ASR.','Sampled frames do not prove unobserved continuous actions or hidden mechanism conditions.']}


def main():
    parser=argparse.ArgumentParser(description='只读音画语义事件与证据核查')
    parser.add_argument('--root',required=True);parser.add_argument('--evidence-root',action='append',default=[]);parser.add_argument('--input',required=True)
    args=parser.parse_args()
    try:
        result=audit(read_json(args.input),args.root,args.evidence_root)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['all_checked_events_consistent'] else 1
    except (OSError,ValueError,TypeError,KeyError) as exc:
        print(json.dumps({'status':'invalid_or_unavailable','error':str(exc)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())

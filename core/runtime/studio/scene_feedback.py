"""沿既有任務產物帳本保存回饋修訂；不改正文或正式 canon。"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path

from runtime.studio.generation_preflight import COPY_CONTRACT_KIND, read_object, read_state_object, registered_copy_task, state_support
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError, TaskStateLedger, confined, sha256_file

ACTIVE_DECISIONS = ('approved', 'dynamic')
DECISION_STATUSES = (*ACTIVE_DECISIONS, 'pending', 'candidate', 'rejected', 'withdrawn')
# Copy tasks bind a spoiler boundary and select no scene research, so semantic re-selection does not apply (SPEC §3.8).
COPY_FEEDBACK_REFUSAL = ('文案任務不支援回饋語義重選；請依回饋修正劇透邊界（spoiler-boundary.json）或生成請求，'
                         '以新的修訂號重新登錄後再執行 prepare-generation')


def fail(message):
    raise StudioCoreError(message, code='FEEDBACK_BLOCKED')


def refuse_copy_feedback(ledger, state=None, request=None):
    """Refuse a copy task, or a request whose story_path names a spoiler boundary, before any feedback write."""
    if registered_copy_task(ledger, state):
        fail(COPY_FEEDBACK_REFUSAL)
    story_path = request.get('story_path') if isinstance(request, dict) else None
    if isinstance(story_path, str):
        artifacts = (state if state is not None else ledger.load(create=False)).get('artifacts', {})
        container = artifacts.get(story_path) if isinstance(artifacts, dict) else None
        record = container.get('current') if isinstance(container, dict) else None
        if isinstance(record, dict) and record.get('kind') == COPY_CONTRACT_KIND:
            fail(COPY_FEEDBACK_REFUSAL)


def load_registered(ledger, relative, kind='tool-report'):
    state=ledger.load(create=False)
    path=confined(ledger.project_root,relative)
    item=state['artifacts'].get(relative,{}).get('current',{})
    if item.get('kind')!=kind or not path.is_file() or sha256_file(path)!=item.get('sha256'):
        fail('回饋引用未登錄或已漂移')
    return read_object(path),item


def check_feedback_lineage(ledger, request, request_hash):
    history=request.get('feedback_history',[])
    if not isinstance(history,list) or not all(text(x) for x in history) or len(history)!=len(set(history)):
        fail('回饋歷史格式錯誤')
    previous=None
    previous_successor=None
    for relative in history:
        event,_=load_registered(ledger,relative)
        if event.get('kind')!='scene-feedback-receipt' or event.get('parent_feedback')!=previous:
            fail('回饋歷史鏈斷裂')
        if previous_successor is not None and event.get('before_request_sha256') != previous_successor:
            fail('回饋前後版本雜湊鏈不符')
        _, before = load_registered(ledger, event.get('before_request_path', ''))
        if before['sha256'] != event.get('before_request_sha256'):
            fail('回饋原始請求已被改寫')
        previous=relative
        previous_successor=event.get('successor_request_sha256')
    if history and event.get('successor_request_sha256')!=request_hash:
        fail('回饋後的請求與收據不符')
    # The registered receipt is the commit point: old requests cannot silently bypass feedback.
    for relative,record in ledger.load(create=False)['artifacts'].items():
        if record['current']['kind']=='tool-report' and Path(relative).name.startswith('feedback-event-'):
            event,_=load_registered(ledger,relative)
            if event.get('kind')=='scene-feedback-receipt' and event.get('before_request_sha256')==request_hash:
                fail('此場景請求已有回饋後繼版，請使用 successor_request_path')


def validate_feedback(feedback):
    required={'feedback_id','expected_request_sha256','user_reference','reason','scope','decisions','preferences','state_refs'}
    if not isinstance(feedback,dict) or not required <= set(feedback) or not set(feedback) <= required | {'native_selection', 'semantic_assessment', 'execution_measurement', 'memory_refs', 'research_application', 'manual_research_application'}:
        fail('回饋欄位錯誤')
    if not all(text(feedback[k]) for k in ('feedback_id','expected_request_sha256','user_reference','reason')):
        fail('回饋缺少版本、使用者定位或理由')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', feedback['feedback_id']):
        fail('feedback_id 只能含字母、數字、連字號、底線')
    if feedback['scope'] not in ('current','current-and-following'):
        fail('回饋須明示目前或目前及後續場景')
    if not isinstance(feedback['decisions'],list) or not isinstance(feedback['preferences'],dict):
        fail('回饋決策／偏好格式錯誤')
    keys=set()
    for decision in feedback['decisions']:
        if not isinstance(decision,dict) or set(decision)!={'key','value','status'} or not text(decision['key']) or decision['status'] not in DECISION_STATUSES or decision['key'] in keys:
            fail('決策鍵、狀態或重複項錯誤')
        if decision['status'] in ACTIVE_DECISIONS and decision['value'] is None:
            fail('核准或動態設定須有目前值')
        keys.add(decision['key'])
    for rid,preference in feedback['preferences'].items():
        if not text(rid) or not isinstance(preference,dict) or set(preference)!={'action','guidance'} or preference['action'] not in ('disable','replace','clear') or not isinstance(preference['guidance'],str) or (preference['action']=='replace' and not text(preference['guidance'])):
            fail('偏好必須為 disable/replace/clear 與 guidance')
    if 'native_selection' in feedback and not isinstance(feedback['native_selection'], dict):
        fail('native_selection 須為選用判斷物件')
    for key in ('semantic_assessment', 'execution_measurement', 'research_application', 'manual_research_application'):
        if key in feedback and not isinstance(feedback[key], dict):
            fail(key + ' 須為物件')
    if 'memory_refs' in feedback and (not isinstance(feedback['memory_refs'], list) or not all(text(r) for r in feedback['memory_refs'])):
        fail('memory_refs 須為明示案例定位清單')
    refs=feedback['state_refs']
    if refs is not None and (not isinstance(refs,list) or any(not isinstance(x,dict) or set(x)!={'domain','key'} or not all(text(v) for v in x.values()) for x in refs)):
        fail('state_refs 須為 domain/key 清單或 null（沿用本場選擇）')


def merge_feedback(request, feedback):
    decisions={d['key']:d for d in request['decisions']}
    for change in feedback['decisions']:
        decisions[change['key']]={**deepcopy(change),'approval_ref':feedback['user_reference'] if change['status'] in ACTIVE_DECISIONS else ''}
    request['decisions']=list(decisions.values())
    for rid,preference in feedback['preferences'].items():
        if preference['action']=='clear':request['preferences'].pop(rid,None)
        else:request['preferences'][rid]={'action':preference['action'],'guidance':preference['guidance'],'reason':feedback['reason']}
    if feedback['preferences']:request['preference_approval_ref']=feedback['user_reference']
    if 'native_selection' in request:
        selection = request['native_selection']
        for rid, preference in feedback['preferences'].items():
            selection['disabled_rule_ids'] = [x for x in selection['disabled_rule_ids'] if x != rid]
            for item in selection['selections']:
                if item['rule_id'] == rid:
                    item['preference_override'] = None



def refresh_snapshot(ledger, request, refs):
    old,_=load_registered(ledger,request['canon_path'],'canon-snapshot')
    root=ledger.project_root
    config=read_object(root/'novel.project.json')
    state_path=confined(root,config['paths']['stateLedger'])
    state=read_state_object(state_path)
    if state_support()['validate_ledger'](state):fail('目前長篇帳本無效')
    selected=refs if refs is not None else [{k:f[k] for k in ('domain','key')} for f in old['facts']]
    facts=[];seen=set()
    for ref in selected:
        identity=(ref['domain'],ref['key'])
        if identity in seen:fail('重複狀態引用')
        seen.add(identity)
        domain=state['snapshots'][-1]['state'].get(ref['domain'],{})
        if ref['key'] not in domain:fail('引用的目前事件／人物狀態不存在')
        facts.append({**ref,'value':deepcopy(domain[ref['key']])})
    return {'state_sha256':sha256_file(state_path),'state_version':state['version'],'facts':facts}


def apply_feedback(project, task, task_revision, request_path, feedback, *, inherited_from=None):
    validate_feedback(feedback)
    ledger=TaskStateLedger(project,task,'drafting',task_revision)
    state=ledger.load(create=False)
    refuse_copy_feedback(ledger,state)
    if state['status']!='ACTIVE' or not ledger.verify_artifact_ledger(state)['ok']:fail('任務非 ACTIVE 或產物漂移')
    prefix=f'.studio-work/{task}/'
    if not request_path.startswith(prefix):fail('請求不屬於目前任務')
    event_path=prefix+'feedback-event-'+feedback['feedback_id']+'.json'
    successor_path=prefix+'generation-request-'+feedback['feedback_id']+'.json'
    snapshot_path=prefix+'canon-snapshot-'+feedback['feedback_id']+'.json'
    if event_path in state['artifacts']:
        event,_=load_registered(ledger,event_path)
        if event.get('feedback')!=feedback or event.get('inherited_from')!=inherited_from:fail('回饋 ID 已用於不同內容')
        return {'idempotent':True,**event}
    request,record=load_registered(ledger,request_path)
    refuse_copy_feedback(ledger,state,request)
    if feedback['expected_request_sha256']!=record['sha256']:fail('回饋基準已過期')
    check_feedback_lineage(ledger,request,record['sha256'])
    updated=deepcopy(request)
    # Research applicability cannot silently survive feedback, even with the same rule IDs.
    updated.pop('research_application', None)
    updated.pop('manual_research_application', None)
    # Context-bound decisions/counts cannot silently survive user feedback.
    if 'execution' in updated:
        updated['execution'].pop('measurement', None)
    merge_feedback(updated,feedback)
    snapshot=refresh_snapshot(ledger,updated,feedback['state_refs'])
    updated['canon_path']=snapshot_path
    updated['feedback_history']=[*request.get('feedback_history',[]),event_path]
    if 'memory_refs' in feedback:
        from runtime.studio.narrative_memory import brief as memory_brief
        memory_brief(ledger.project_root, feedback['memory_refs'])
        updated['memory_refs'] = deepcopy(feedback['memory_refs'])
    if 'semantic_assessment' in updated or 'semantic_assessment' in feedback:
        story,_=load_registered(ledger,updated['story_path'],'story-contract')
        updated['semantic_assessment'] = {'context_sha256': digest({'story_contract':story,'current_state':{f['domain']+'/'+f['key']:f['value'] for f in snapshot['facts']},'planning_decisions':[d for d in updated['decisions'] if d['status'] in ACTIVE_DECISIONS]}), 'judgments': []}
    if 'native_selection' in updated:
        # User preference is applied in preflight; all prior semantic judgements become unknown.
        for selection in updated['native_selection']['selections']:
            for key in ('preconditions','failure_conditions'):
                selection[key]=[{'status':'unknown','reason':'使用者回饋後須重新判斷'} for _ in selection[key]]
            selection['skip_when']={'status':'unknown','reason':'使用者回饋後須重新判斷'}
        story,_=load_registered(ledger,updated['story_path'],'story-contract')
        updated['native_selection']['context_sha256']=digest({'story_contract':story,'current_state':{f['domain']+'/'+f['key']:f['value'] for f in snapshot['facts']},'planning_decisions':[d for d in updated['decisions'] if d['status'] in ACTIVE_DECISIONS]})
    if 'semantic_assessment' in feedback:
        if 'semantic_assessment' not in updated or feedback['semantic_assessment'].get('context_sha256') != updated['semantic_assessment']['context_sha256']:
            fail('語義重選未綁定修正後場景')
        updated['semantic_assessment'] = deepcopy(feedback['semantic_assessment'])
    if 'execution_measurement' in feedback:
        if 'execution' not in updated:
            fail('計量須對應既有 execution 能力及預算')
        updated['execution']['measurement'] = deepcopy(feedback['execution_measurement'])
    if 'native_selection' in feedback:
        from runtime.studio.stage34_rules import select_stage34
        if 'native_selection' not in updated or feedback['native_selection'].get('context_sha256') != updated['native_selection']['context_sha256']:
            fail('重新選用的語義判斷未綁定修正後場景／狀態')
        catalog,_=load_registered(ledger,updated['rules_path'],'research-brief')
        select_stage34(catalog, feedback['native_selection'])
        updated['native_selection']=deepcopy(feedback['native_selection'])
    if 'research_application' in feedback:
        from runtime.studio.research_application import writer_support
        story,_=load_registered(ledger,updated['story_path'],'story-contract')
        brief = ledger._validated_task_brief(state)
        config = read_object(ledger.project_root / 'novel.project.json')
        context = {'story_contract': story, 'current_state': {f['domain']+'/'+f['key']:f['value'] for f in snapshot['facts']},
                   'planning_decisions': [d for d in updated['decisions'] if d['status'] in ACTIVE_DECISIONS],
                   'task_constraints': brief['constraints'], 'project_writing_contract': config.get('writingContract', {})}
        writer_support(feedback['research_application'], context, max_chars=updated['rule_max_chars'])
        updated['research_application'] = deepcopy(feedback['research_application'])
    if 'manual_research_application' in feedback:
        from runtime.studio.manual_research import writer_support as manual_support
        story,_=load_registered(ledger,updated['story_path'],'story-contract')
        brief = ledger._validated_task_brief(state)
        config = read_object(ledger.project_root / 'novel.project.json')
        context = {'story_contract': story, 'current_state': {f['domain']+'/'+f['key']:f['value'] for f in snapshot['facts']},
                   'planning_decisions': [d for d in updated['decisions'] if d['status'] in ACTIVE_DECISIONS],
                   'task_constraints': brief['constraints'], 'project_writing_contract': config.get('writingContract', {})}
        manual_support(ledger, feedback['manual_research_application'], context, max_chars=updated['rule_max_chars'])
        updated['manual_research_application'] = deepcopy(feedback['manual_research_application'])
    def encoded(value):return (json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode()
    successor_bytes=encoded(updated)
    event={'schema_version':1,'kind':'scene-feedback-receipt','feedback':deepcopy(feedback),
           'before_request_path':request_path,'before_request_sha256':record['sha256'],
           'successor_request_path':successor_path,'successor_request_sha256':hashlib.sha256(successor_bytes).hexdigest(),
           'parent_feedback':request.get('feedback_history',[])[-1] if request.get('feedback_history') else None,
           'inherited_from':inherited_from,'canon_mutation':False,'prose_mutation':False}
    writes=[(snapshot_path,encoded(snapshot),'canon-snapshot','canon-steward'),
            (successor_path,successor_bytes,'tool-report','director'),(event_path,encoded(event),'tool-report','director')]
    # Immutable paths: interrupted unregistered files can only be reused with identical bytes.
    for relative,data,_,_ in writes:
        path=confined(ledger.project_root,relative)
        if path.exists() and path.read_bytes()!=data:fail('已存在不同內容的回饋產物；保留並阻擋')
    for relative,data,kind,role in writes:
        path=confined(ledger.project_root,relative)
        if not path.exists():
            with path.open('xb') as out:out.write(data)
        ledger.record_artifact(relative,kind=kind,role=role,revision=feedback['feedback_id'])
    return {'idempotent':False,**event}


def inherit_feedback(project, source_task, source_revision, source_request, task, task_revision, request_path, feedback_id, user_reference):
    source=TaskStateLedger(project,source_task,'drafting',source_revision)
    refuse_copy_feedback(source)
    if not source.verify_artifact_ledger()['ok']:fail('來源任務產物已漂移')
    request,record=load_registered(source,source_request)
    refuse_copy_feedback(source,request=request)
    check_feedback_lineage(source,request,record['sha256'])
    target=TaskStateLedger(project,task,'drafting',task_revision)
    refuse_copy_feedback(target)
    target_request,target_record=load_registered(target,request_path)
    refuse_copy_feedback(target,request=target_request)
    decisions={};preferences={};refs=[]
    for relative in request.get('feedback_history',[]):
        event,_=load_registered(source,relative);feedback=event['feedback']
        if feedback['scope']=='current-and-following':
            decisions.update({d['key']:deepcopy(d) for d in feedback['decisions']})
            preferences.update(deepcopy(feedback['preferences']))
            refs.append({'path':relative,'sha256':sha256_file(confined(source.project_root,relative)),'user_reference':feedback['user_reference']})
    if not refs:fail('來源沒有明示適用後續場景的回饋')
    feedback={'feedback_id':feedback_id,'expected_request_sha256':target_record['sha256'],'user_reference':user_reference,
              'reason':'明示承接前一任務的後續場景回饋','scope':'current-and-following','decisions':list(decisions.values()),'preferences':preferences,'state_refs':None}
    return apply_feedback(project,task,task_revision,request_path,feedback,inherited_from={'task':source_task,'request_sha256':record['sha256'],'events':refs})

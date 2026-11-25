"""Evidence-bound experience events in the existing task artifact ledger, never canon."""
from __future__ import annotations
import json
import re
from pathlib import Path
from runtime.studio.generation_preflight import read_object
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError, TaskStateLedger, confined, sha256_file, build_workspace_manifest


def fail(message):
    raise StudioCoreError(message, code='EXPERIENCE_BLOCKED')


def ledger_for(project, relative):
    parts = Path(relative).parts
    if len(parts) != 3 or parts[0] != '.studio-work':
        fail('案例必須明示同專案任務產物定位')
    brief = read_object(confined(project, str(Path(*parts[:2]) / 'task-brief.json')))
    return TaskStateLedger(project, parts[1], brief['primary_mode'], brief['contract_revisions']['task'])


def registered(ledger, relative, kinds):
    path = confined(ledger.project_root, relative)
    entry = ledger.load(create=False)['artifacts'].get(relative, {}).get('current', {})
    if entry.get('kind') not in kinds or not path.is_file() or entry.get('sha256') != sha256_file(path):
        fail('案例引用未登錄或位元組已漂移')
    return path, entry


def read_event(project, relative):
    ledger = ledger_for(project, relative)
    path, _ = registered(ledger, relative, {'tool-report'})
    event = read_object(path)
    if event.get('kind') != 'narrative-experience' or event.get('schema_version') != 1:
        fail('不是有效案例事件')
    source, entry = registered(ledger, event['source']['path'], {'draft', 'accepted-prose'})
    if entry['sha256'] != event['source']['sha256']:
        fail('案例正文修訂已漂移；保留原檔後才可接續')
    return event


def history(project, refs):
    if not isinstance(refs, list) or len(refs) > 20 or not all(text(r) for r in refs):
        fail('案例 head refs 須為最多 20 筆定位')
    events = {}; visiting = set()
    def visit(relative):
        if relative in visiting:
            fail('案例歷史循環')
        if relative in events:
            return
        if len(events) + len(visiting) >= 100:
            fail('案例切片超過 100 事件；請縮小範圍')
        visiting.add(relative)
        event = read_event(project, relative)
        previous = event['previous']
        if previous:
            if Path(previous).parent != Path(relative).parent:
                fail('案例歷史不可跳至其他任務')
            visit(previous)
            if digest(events[previous]) != event['previous_sha256']:
                fail('案例前版雜湊不符')
        visiting.remove(relative); events[relative] = event
    for relative in refs:
        visit(relative)
    return events


def record(project, task, revision, payload):
    ledger = TaskStateLedger(project, task, 'drafting', revision)
    state = ledger.load(create=False)
    if state['status'] != 'ACTIVE' or not ledger.verify_artifact_ledger(state)['ok']:
        fail('案例寫入要求有效 ACTIVE 任務')
    fields = {'event_id', 'previous', 'supersedes', 'origin', 'outcome', 'user_ref', 'reason', 'source', 'annotations', 'model_version', 'workflow_version', 'revision_result'}
    if not isinstance(payload, dict) or set(payload) != fields or not isinstance(payload['event_id'], str) or not re.fullmatch('[A-Za-z0-9_-]+', payload['event_id']):
        fail('案例欄位／識別錯誤')
    if payload['origin'] not in ('human-recorded', 'engineering-fixture', 'model-review') or payload['outcome'] not in ('accepted', 'rejected', 'withdrawn'):
        fail('案例來源／結果錯誤')
    if not all(text(payload[k]) for k in ('user_ref', 'reason', 'model_version', 'workflow_version', 'revision_result')):
        fail('案例須保留回饋定位、理由、修訂結果與版本')
    relative = f'.studio-work/{task}/experience-{payload["event_id"]}.json'
    if relative in state['artifacts']:
        existing = read_event(project, relative)
        if existing['input_sha256'] != digest(payload):
            fail('案例 ID 已用於不同內容')
        return {'path': relative, 'idempotent': True, 'event': existing}
    if any(payload[k] is not None and not text(payload[k]) for k in ('previous', 'supersedes')):
        fail('前版／取代定位須為非空字串或 null')
    heads = [r for r, entry in state['artifacts'].items() if Path(r).name.startswith('experience-') and entry['current']['kind'] == 'tool-report']
    previous_values = {read_event(project, r)['previous'] for r in heads}
    current_heads = set(heads) - previous_values
    if current_heads != ({payload['previous']} if payload['previous'] else set()):
        fail('案例 head 已變更；請明示目前前版，不能分叉覆寫')
    prior = history(project, [payload['previous']]) if payload['previous'] else {}
    if payload['supersedes'] is not None and payload['supersedes'] not in prior:
        fail('取代／撤回須引用已有案例')
    if payload['supersedes'] is not None and prior[payload['supersedes']]['origin'] == 'human-recorded' and payload['origin'] != 'human-recorded':
        fail('模型或 fixture 不能取代真人案例')
    if payload['outcome'] == 'withdrawn' and payload['supersedes'] is None:
        fail('撤回須指向原案例')
    if any(payload[k] is not None and not isinstance(payload[k], str) for k in ('previous', 'supersedes')):
        fail('前版／取代定位須為字串或 null')
    source = payload['source']
    if not isinstance(source, dict) or set(source) != {'path', 'sha256'} or not isinstance(source['path'], str) or not source['path'].startswith(f'.studio-work/{task}/'):
        fail('案例正文須屬本任務，並綁定 SHA-256')
    path, entry = registered(ledger, source['path'], {'draft', 'accepted-prose'})
    if source['sha256'] != entry['sha256'] or path.stat().st_size > 2_000_000:
        fail('案例正文版本不符或超出切片上限')
    lines = path.read_text(encoding='utf-8').splitlines()
    if not isinstance(payload['annotations'], list) or len(payload['annotations']) > 100:
        fail('記憶註記須為最多 100 項')
    for note in payload['annotations']:
        if not isinstance(note, dict) or set(note) != {'key', 'kind', 'actor', 'audience', 'note', 'line_start', 'line_end'} or note['kind'] not in ('voice', 'attitude', 'conflict-resolution', 'ending', 'purpose', 'choice', 'consequence'):
            fail('聲音／敘事註記欄位錯誤')
        if not all(text(note[k]) for k in ('key', 'actor', 'audience', 'note')) or type(note['line_start']) is not int or type(note['line_end']) is not int or not 1 <= note['line_start'] <= note['line_end'] <= len(lines):
            fail('每項觀察須有正文行定位及人物／對象，不接受空證據')
    if len({n['key'] for n in payload['annotations']}) != len(payload['annotations']):
        fail('記憶鍵不可重複')
    if payload['outcome'] != 'accepted' and payload['annotations']:
        fail('未接受正文不得提交聲音／敘事記憶')
    recovery = build_workspace_manifest(project, task)
    event = {'schema_version': 1, 'kind': 'narrative-experience', **payload,
             'input_sha256': digest(payload), 'previous_sha256': digest(prior[payload['previous']]) if prior else None,
             'recovery_before': recovery, 'authority': 'advisory-external-memory',
             'acceptance_evidence': 'caller-recorded-human-reference; not-independent-reader-attestation', 'canon_mutation': False}
    target = confined(project, relative)
    encoded = (json.dumps(event, ensure_ascii=False, indent=2) + '\n').encode()
    if target.exists() and target.read_bytes() != encoded:
        fail('保留中斷的案例檔案；禁止覆寫不同位元組')
    if not target.exists():
        with target.open('xb') as out:
            out.write(encoded)
    ledger.record_artifact(relative, kind='tool-report', role='director', revision=payload['event_id'])
    return {'path': relative, 'idempotent': False, 'event': event}


def brief(project, refs, *, model_version=None, workflow_version=None):
    events = history(project, refs)
    for ref in refs:
        ledger = ledger_for(project, ref)
        for path, artifact in ledger.load(create=False)['artifacts'].items():
            if Path(path).name.startswith('experience-') and artifact['current']['kind'] == 'tool-report' and read_event(project, path)['previous'] == ref:
                fail('記憶 head 已有新版；請用最新版或明示新增恢復事件')
    withdrawn = {e['supersedes'] for e in events.values() if e['supersedes']}
    memory = {}; cases = []
    for relative, event in events.items():
        if event['origin'] != 'human-recorded':
            continue  # Synthetic and model reviews never inflate human case counts.
        case = {k: event[k] for k in ('outcome', 'user_ref', 'reason', 'source', 'model_version', 'workflow_version', 'revision_result')}
        cases.append({'path': relative, **case, 'superseded': relative in withdrawn})
        if event['outcome'] == 'accepted' and relative not in withdrawn:
            for note in event['annotations']:
                previous_note = memory.get(note['key'])
                if previous_note and Path(previous_note['event_path']).parent != Path(relative).parent:
                    fail('跨任務同名記憶鍵有歧義；請明示縮小切片或記錄整合決策')
                memory[note['key']] = {**note, 'source': event['source'], 'event_path': relative, 'authority': 'advisory-not-canon'}
    changed = model_version is not None and workflow_version is not None
    review = [c for c in cases if not c['superseded'] and changed and (c['model_version'] != model_version or c['workflow_version'] != workflow_version)]
    return {'status': 'available' if cases else 'no-human-cases', 'human_case_count': len(cases), 'cases': cases,
            'memory': list(memory.values()), 'review_candidates': review,
            'review_trigger': 'version-change-only' if changed else 'not-requested',
            'weights_trained': False, 'quality_verified': False}

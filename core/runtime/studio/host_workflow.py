"""Host-side authoring helpers. Never expose human acceptance capture as a model tool."""
from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
import re
from runtime.studio.generation_preflight import prepare, read_object, registered_copy_task
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import TaskStateLedger, StudioCoreError, confined, sha256_file
from runtime.studio.task_lock import task_write_lock
from runtime.studio.narrative_memory import registered, read_event, brief as memory_brief

# Copy tasks (書名簡介、投稿摘要、宣傳文案) bind a spoiler boundary, not a scene contract (SPEC §3.8).
COPY_TASK_REFUSAL = '文案任務沒有場景契約，不使用 assist-scene／scene_prepare；請直接 prepare-generation'


def fail(message):
    raise StudioCoreError(message, code='HOST_WORKFLOW_BLOCKED')


def _copy_task(project, task, revision):
    """Read-only copy-task check that runs before any write; problems are left to the regular checks."""
    try:
        return registered_copy_task(TaskStateLedger(project, task, 'drafting', revision))
    except StudioCoreError:
        return False


def save_usage(project, task, revision, run_id, payload):
    if not re.fullmatch('[A-Za-z0-9_-]+', run_id):
        fail('用量識別錯誤')
    with task_write_lock(project, task):
        ledger = TaskStateLedger(project, task, 'drafting', revision)
        state = ledger.load(create=False)
        if state['status'] != 'ACTIVE' or not ledger.verify_artifact_ledger(state)['ok']:
            fail('用量保存要求有效任務')
        data = {'schema_version': 1, 'kind': 'host-usage-receipt', 'run_id': run_id, **payload}
        relative = f'.studio-work/{task}/usage-{run_id}.json'
        encoded = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
        path = confined(ledger.project_root, relative)
        if path.exists() and path.read_bytes() != encoded:
            fail('已有不同內容的用量收據，禁止覆寫')
        if not path.exists():
            with path.open('xb') as out: out.write(encoded)
        ledger.record_artifact(relative, kind='tool-report', role='director', revision=digest(data))
        return relative


def prepare_scene(project, task, revision, request_path, notes, *, legacy_unassessed=False):
    """Assistant supplies reasoning/source scopes; compute hashes and latest memory heads here.

    Copy tasks are refused before any write (CLI assist-scene, workbench scene_prepare, OpenAI run_director notes).
    """
    from runtime.studio.scene_feedback import apply_feedback, load_registered
    if _copy_task(project, task, revision):
        fail(COPY_TASK_REFUSAL)
    base = {'judgments', 'memory_tasks', 'user_ref', 'reason'}
    expected = base if legacy_unassessed else base | {'research'}
    if (not isinstance(notes, dict) or not expected <= set(notes) or not set(notes) <= expected | ({'manual_research'} if not legacy_unassessed else set())
            or not all(text(notes[k]) for k in ('user_ref', 'reason'))):
        fail('新版 assist-scene 需有 research 問題與適用性判斷，以及 judgments、memory_tasks、user_ref、reason；舊版須明示 legacy_unassessed')
    if not isinstance(notes['memory_tasks'], list) or len(notes['memory_tasks']) > 20 or not all(text(t) for t in notes['memory_tasks']):
        fail('記憶範圍須明列同專案任務')
    with task_write_lock(project, task):
        ledger = TaskStateLedger(project, task, 'drafting', revision)
        request, record = load_registered(ledger, request_path)
        current = prepare(project, task, revision, Path(request_path))['prompt']
        if 'story_contract' not in current:  # the brief was re-registered as a copy task after the check above
            fail(COPY_TASK_REFUSAL)
        heads = []
        for source_task in dict.fromkeys(notes['memory_tasks']):
            if not re.fullmatch('[A-Za-z0-9_-]+', source_task): fail('任務定位錯誤')
            from runtime.studio.narrative_memory import ledger_for
            source = ledger_for(ledger.project_root, f'.studio-work/{source_task}/unused.json')
            paths = [p for p, item in source.load(create=False)['artifacts'].items() if item['current']['kind'] == 'tool-report' and Path(p).name.startswith('experience-')]
            previous = {read_event(ledger.project_root, p)['previous'] for p in paths}
            candidates = sorted(set(paths) - previous)
            if len(candidates) > 1: fail('記憶歷史分叉，先處理衝突')
            if candidates and memory_brief(ledger.project_root, candidates)['memory']:
                heads.extend(candidates)
        bound = {k: current[k] for k in ('story_contract', 'current_state', 'planning_decisions')}
        assessment = {'context_sha256': digest(bound), 'judgments': notes['judgments']}
        feedback = {'feedback_id': 'HOST-' + digest({'base': record['sha256'], 'notes': notes, 'heads': heads})[:20],
                    'expected_request_sha256': record['sha256'], 'user_reference': notes['user_ref'], 'reason': notes['reason'],
                    'scope': 'current', 'decisions': [], 'preferences': {}, 'state_refs': None, 'memory_refs': heads}
        if not legacy_unassessed:
            from runtime.studio.research_application import bind_assessment, application_context
            feedback['research_application'] = bind_assessment(notes['research'], application_context(current))
        if 'manual_research' in notes:
            from runtime.studio.manual_research import bind_assessment as bind_manual
            feedback['manual_research_application'] = bind_manual(ledger, notes['manual_research'], application_context(current))
        if notes['judgments']:
            from runtime.studio.execution_policy import semantic_rules
            if request['rules_path'] is None: fail('沒有已登錄研究候選，不能創造規則')
            catalog, _ = load_registered(ledger, request['rules_path'], 'research-brief')
            # Existing generation validation remains authoritative after the successor is written.
            if not isinstance(catalog.get('rules'), list): fail('原生候選請沿既有 native_selection，不轉成通用規則')
            conditions = ['fact:' + key + '=' + json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) for key, value in current['current_state'].items()]
            query = {'scene': current['story_contract']['scene']['function'], 'conditions': conditions, 'preferences': request['preferences'],
                     'recent_rule_ids': request['recent_rule_ids'], 'limit': request['rule_limit'], 'max_chars': request['rule_max_chars']}
            selected = semantic_rules(catalog, query, assessment, bound)
            feedback['semantic_assessment'] = assessment
        # This helper changes no scene decisions or state. Project the exact changed
        # inputs before the feedback commit, using the same budget gate as prepare.
        from runtime.studio.research_application import writer_support, application_context, store_handoff
        from runtime.studio.generation_preflight import validate_prompt_budget
        projected = deepcopy(current)
        projected['research_application'] = writer_support(feedback.get('research_application'),
            application_context(projected), max_chars=request['rule_max_chars'])
        projected.pop('manual_research_application', None)
        if 'manual_research_application' in feedback:
            from runtime.studio.manual_research import writer_support as manual_support
            projected['manual_research_application'] = manual_support(ledger, feedback['manual_research_application'],
                application_context(projected), max_chars=request['rule_max_chars'])
        memory = memory_brief(ledger.project_root, heads)
        projected['narrative_memory'], projected['narrative_memory_status'] = memory['memory'], memory['status']
        if notes['judgments']:
            projected['research_rules'] = selected['selected']
        elif 'semantic_assessment' in request or 'native_selection' in request:
            projected['research_rules'] = []
        projected_request = deepcopy(request)
        if 'execution' in projected_request:
            projected_request['execution'].pop('measurement', None)
        validate_prompt_budget(projected, projected_request)
        result = apply_feedback(project, task, revision, request_path, feedback)
        try:
            prepared = prepare(project, task, revision, Path(result['successor_request_path']))
            frozen = store_handoff(ledger, result['successor_request_path'], prepared)
        except (StudioCoreError, OSError) as exc:
            return {'ok': False, 'status': 'PREPARATION_BLOCKED_AFTER_FEEDBACK',
                    'successor_request_path': result['successor_request_path'],
                    'blocker': {'code': getattr(exc, 'code', 'HANDOFF_STORAGE_FAILED'), 'reason': str(exc)}, 'writer_handoff': None,
                    'recovery': '保留後繼版；依既有回饋介面重新評估或縮小可選支援，不改原稿或繞回舊請求。'}
        if prepared['writer_handoff'] is not None:
            prepared['writer_handoff']['artifact_path'] = frozen
        output = {'successor_request_path': result['successor_request_path'], 'memory_heads': heads,
                'human_acceptance_created': False, 'semantic_decisions': len(notes['judgments']),
                'research_use': prepared['receipt']['research_use'], 'writer_handoff': prepared['writer_handoff']}
        if 'manual_research_use' in prepared['receipt']:
            output['manual_research_use'] = prepared['receipt']['manual_research_use']
        return output


def record_experience(project, task, revision, *, draft_path, feedback_path, annotations, model_version, workflow_version, previous=None):
    """Existing host human-message record is mandatory; model annotations cannot grant acceptance."""
    from runtime.studio.narrative_memory import record
    with task_write_lock(project, task):
        ledger = TaskStateLedger(project, task, 'drafting', revision)
        source, _ = registered(ledger, draft_path, {'draft', 'accepted-prose'})
        receipt_path, receipt_record = registered(ledger, feedback_path, {'tool-report'})
        receipt = read_object(receipt_path)
        fields = {'kind', 'origin', 'source_ref', 'verbatim', 'outcome', 'draft_path', 'draft_sha256', 'reason', 'revision_result'}
        if set(receipt) != fields or receipt['kind'] != 'human-feedback' or receipt['origin'] != 'human' or receipt['outcome'] not in ('accepted', 'rejected'):
            fail('缺少宿主保存的真人接受／退回記錄；模型評語不能代替')
        if not all(text(receipt[k]) for k in ('source_ref', 'verbatim', 'reason', 'revision_result')) or receipt['draft_path'] != draft_path or receipt['draft_sha256'] != sha256_file(source):
            fail('真人記錄沒有綁定這份正文版本或缺少原始回饋定位')
        # Resolve the current head for the assistant; replaying the same human record is idempotent.
        events = {p: read_event(ledger.project_root, p) for p, item in ledger.load(create=False)['artifacts'].items()
                  if item['current']['kind'] == 'tool-report' and Path(p).name.startswith('experience-')}
        for existing_path, event in events.items():
            if event['user_ref'] == feedback_path + '#' + receipt['source_ref'] and event['annotations'] == annotations and event['model_version'] == model_version and event['workflow_version'] == workflow_version:
                return {'path': existing_path, 'idempotent': True, 'event': event}
        if previous is None and events:
            heads = set(events) - {e['previous'] for e in events.values()}
            if len(heads) != 1: fail('案例 head 分叉，不能推測前版')
            previous = next(iter(heads))
        payload = {'event_id': 'HUMAN-' + digest({'receipt': receipt_record['sha256'], 'annotations': annotations, 'previous': previous})[:20],
                   'previous': previous, 'supersedes': None, 'origin': 'human-recorded', 'outcome': receipt['outcome'],
                   'user_ref': feedback_path + '#' + receipt['source_ref'], 'reason': receipt['reason'],
                   'source': {'path': draft_path, 'sha256': sha256_file(source)}, 'annotations': annotations,
                   'model_version': model_version, 'workflow_version': workflow_version, 'revision_result': receipt['revision_result']}
        return record(project, task, revision, payload)


def capture_feedback(project, task, revision, *, draft_path, source_ref, verbatim, outcome, reason, revision_result, origin):
    """Host-only Python bridge from an actual user message; never part of an agent tool catalog.

    The host determines origin/outcome from the actual conversation. A local receipt is a
    provenance record, not independent identity authentication or reader release approval.
    """
    if origin != 'human' or outcome not in ('accepted', 'rejected') or not all(text(v) for v in (source_ref, verbatim, reason, revision_result)):
        fail('沒有真人訊息不能建立接受收據')
    with task_write_lock(project, task):
        ledger = TaskStateLedger(project, task, 'drafting', revision)
        source, _ = registered(ledger, draft_path, {'draft', 'accepted-prose'})
        receipt = {'kind': 'human-feedback', 'origin': origin, 'source_ref': source_ref, 'verbatim': verbatim, 'outcome': outcome,
                   'draft_path': draft_path, 'draft_sha256': sha256_file(source), 'reason': reason, 'revision_result': revision_result}
        relative = f'.studio-work/{task}/human-feedback-{digest(receipt)}.json'
        path = confined(ledger.project_root, relative)
        encoded = (json.dumps(receipt, ensure_ascii=False, indent=2) + '\n').encode()
        if path.exists() and path.read_bytes() != encoded: fail('既有真人記錄漂移')
        if not path.exists():
            with path.open('xb') as out: out.write(encoded)
        ledger.record_artifact(relative, kind='tool-report', role='director', revision=digest(receipt))
        return relative

"""依已登錄編輯證據建立最小修訂候選；原稿及正式設定不變。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

from runtime.studio import author_reserved
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import (
    StudioCoreError,
    TaskStateLedger,
    atomic_write_json,
    decode_contract_payload,
    read_contract_bytes,
    sha256_file,
    validate_editorial_report,
)
from runtime.studio.task_lock import task_write_lock, regular_project_path, publish_new_directory


RESERVED_STYLE_REFUSAL = '文風契約仍有作者保留欄位，不能套用語言／對白修訂；請先由作者決定'
MALFORMED_STYLE_REFUSAL = '文風契約的作者決定紀錄或作者保留標記格式不正確，不能套用語言／對白修訂：'
UNVERIFIABLE_STYLE_REFUSAL = '文風契約的作者保留紀錄無法核對，不能套用語言／對白修訂：'


def fail(message):
    raise StudioCoreError(message, code='REVISION_CANDIDATE_REFUSED')


def refuse_reserved_style(ledger):
    """A prose / dialogue / language patch could settle a style field the author reserved (SPEC §3.7e, INT-04).

    Refused while writingContract still holds 「作者保留」 fields, and fail closed while its reservation record is
    incomplete (an adoption-reserved field changed without writingContract.authorResolutions, malformed markers,
    an unreadable adoption receipt or an excluded decision source). Vetoes stay possible: they change no prose.
    The same refusal guards every other way an editor's draft enters a task (RESERVED-04): workbench stage_artifact
    of a draft by the editor, and TaskStateLedger.record_artifact of a draft by the editor in any task mode
    (CLI／MCP record-artifact, the workbench record_artifact tool, file exchange); identical replays stay possible.
    Malformed markers or decision records are named first (RSV3-07, the COMPAT-10 order): a decision recorded under a
    wrong field path is the cause, so the author is not asked first to record decisions that already exist. A record
    that cannot be checked at all (for example an unreadable adoption receipt) is named as such, not as missing
    decisions (N6).
    """
    try:
        config = ledger._project_config()
    except StudioCoreError:
        config = None  # writing_contract_reservations reads it again and reports the error
    report = ledger.writing_contract_reservations(config)
    if report['reserved']:
        fail(RESERVED_STYLE_REFUSAL + '：' + '、'.join(report['reserved'][:12]))
    if report['blocking']:
        errors = [f"{item['message']}（{item['code']}）" for item in report['errors'][:2]]
        unrecorded = report['unrecorded_adoption_fields'][:12]
        if report['marker_errors']:
            writing = config.get('writingContract') if isinstance(config, dict) else None
            # ADST-05: ordinary text (for example a hardRules copyright notice) that contains the four characters gets
            # only the writingContract rewording hint (N5).
            after = ['接入時保留、尚無有效作者決定紀錄的欄位：' + '、'.join(unrecorded)] if unrecorded else []
            fail(MALFORMED_STYLE_REFUSAL
                 + '；'.join(author_reserved.writing_rephrase_messages(report['marker_errors'][:4], writing) + after + errors))
        if errors and not unrecorded:
            fail(UNVERIFIABLE_STYLE_REFUSAL + '；'.join(errors))
        fail('文風契約的作者保留紀錄不完整，不能套用語言／對白修訂；請先由作者決定並在 writingContract.authorResolutions 記錄：'
             + '；'.join(unrecorded + errors))


def assert_candidate_active(root, relative, *, task_id=None, candidate_sha256=None):
    path = regular_project_path(root, relative)
    # Match regular_project_path's canonical spelling, including Windows 8.3 aliases.
    root = Path(root).resolve()
    # Task IDs may have nested segments. Locate the actual task ledger instead
    # of assuming that .studio-work/<task> has a fixed number of path parts.
    if task_id is not None:
        workspace = regular_project_path(root, f'.studio-work/{task_id}')
    else:
        workspace = next((p for p in path.parents if p != root and (p / 'task-state.json').is_file()), None)
    if workspace is None:
        return
    if not path.is_relative_to(workspace):
        fail('候選不屬於目前任務')
    exact = regular_project_path(root, (path.parent / 'veto.json').relative_to(root).as_posix())
    if exact.exists():
        fail('此修訂候選已被否決')
    candidate_sha256 = candidate_sha256 or (sha256_file(path) if path.is_file() else None)
    markers = list((workspace / 'revisions').rglob('veto.json')) if (workspace / 'revisions').exists() else []
    if len(markers) > 1000:
        fail('否決紀錄超過有界審查上限')
    for marker in markers:
        marker = regular_project_path(root, marker.relative_to(root).as_posix())
        if marker.stat().st_size > 100000:
            fail('否決紀錄過大')
        value = json.loads(marker.read_text(encoding='utf-8'))
        if candidate_sha256 and value.get('candidate_sha256') == candidate_sha256:
            fail('相同正文已在本任務被否決；另需新授權任務，不可只換修訂 ID')


def stage(project: Path, task: str, task_revision: str, request: dict):
    required = {'schema_version', 'revision', 'source', 'report_path', 'action', 'reason', 'patches'}
    if not isinstance(request, dict) or set(request) != required or request['schema_version'] != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', str(request['revision'])) or request['action'] not in ('stage', 'veto') or not text(request['reason']):
        fail('修訂請求欄位錯誤')
    with task_write_lock(project, task) as root:
        # Read the recorded mode first; callers cannot turn review-only into editing.
        state_file = regular_project_path(root, f'.studio-work/{task}/task-state.json')
        state = json.loads(state_file.read_text(encoding='utf-8'))
        ledger = TaskStateLedger(root, task, state['primary_mode'], task_revision)
        state = ledger.load(create=False)
        brief = ledger._validated_task_brief(state)
        if state['status'] != 'ACTIVE' or not ledger.verify_artifact_ledger(state)['ok']:
            fail('任務非 ACTIVE 或產物漂移')
        if ledger.mode != 'line-copy-edit' or not brief['permissions']['modify_prose']:
            fail('只審不改或缺少正文修訂授權')
        source_ref = request['source']
        if not isinstance(source_ref, dict) or set(source_ref) != {'path', 'revision', 'sha256'}:
            fail('修訂來源須綁定路徑、版本與 hash')

        def registered(relative, kind):
            if not isinstance(relative, str) or not relative.startswith(f'.studio-work/{task}/'):
                fail('修訂來源須在目前任務')
            path = regular_project_path(root, relative)
            current = state['artifacts'].get(relative, {}).get('current', {})
            if current.get('kind') != kind or not path.is_file() or sha256_file(path) != current.get('sha256'):
                fail('修訂來源尚未登錄或已漂移')
            return path, current

        source, current = registered(source_ref['path'], 'draft')
        if any(source_ref[k] != current.get(k) for k in ('revision', 'sha256')):
            fail('修訂基線已過期')
        assert_candidate_active(root, source_ref['path'], task_id=task)
        report_file, report_record = registered(request['report_path'], 'editorial-report')
        # Decode exactly as registration did (size cap, UTF-8 with an optional BOM), so a report the ledger
        # accepted is also readable here, and a bad one is refused with the reason instead of a generic error.
        report, issue = decode_contract_payload('editorial-report', read_contract_bytes(report_file))
        if issue is not None:
            fail('編輯報告無法讀取：' + '；'.join(issue['errors']))
        if not validate_editorial_report(report).ok or report['task_id'] != task or report['candidate'] != source_ref or report['mode'] != 'line-copy-edit' or not report['authorized_rewrite']:
            fail('編輯報告不符目前已授權候選')
        if request['action'] == 'veto':
            if request['patches']:
                fail('否決不得夾帶補丁')
            relative = f'.studio-work/{task}/revisions/{request["revision"]}/veto.json'
            marker = regular_project_path(root, relative)
            candidate_path = regular_project_path(root, str(Path(relative).parent / 'draft.md'))
            veto = {'kind': 'revision-veto', 'request_sha256': digest(request), 'source': source_ref,
                    'report_sha256': report_record['sha256'], 'reason': request['reason'],
                    'candidate_sha256': sha256_file(candidate_path) if candidate_path.is_file() else None,
                    'task_revision': task_revision}
            replay = marker.exists()
            if replay and json.loads(marker.read_text(encoding='utf-8')) != veto:
                fail('同候選已有不同否決紀錄')
            if not replay:
                atomic_write_json(marker, veto)
            ledger.record_artifact(relative, kind='tool-report', role='editor', revision='veto-' + request['revision'])
            return {'status': 'VETOED', 'idempotent': replay, 'veto_path': relative, 'reason': request['reason'], 'source_sha256': current['sha256'], 'prose_mutated': False}
        refuse_reserved_style(ledger)
        raw = source.read_bytes()
        if len(raw) > 16 * 1024 * 1024:
            fail('局部修訂來源超過容量')
        lines = raw.decode('utf-8').splitlines(keepends=True)
        patches = request['patches']
        if not isinstance(patches, list) or not 1 <= len(patches) <= 256:
            fail('修訂須有有界補丁')
        findings = {f['finding_id']: f for f in report['findings']}
        used = set()
        for patch in patches:
            if not isinstance(patch, dict) or set(patch) != {'finding_id', 'line_start', 'line_end', 'replacement'} or not isinstance(patch['replacement'], str):
                fail('補丁欄位錯誤')
            start, end = patch['line_start'], patch['line_end']
            if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines) or used.intersection(range(start, end + 1)):
                fail('補丁行範圍錯誤或重疊')
            finding = findings.get(patch['finding_id'], {})
            if finding.get('category') not in ('prose', 'dialogue', 'language'):
                fail('結構、人物與事件修復需另走總導演授權路由')
            allowed = []
            for ref in finding.get('evidence_refs', []):
                match = re.fullmatch(re.escape(source_ref['path']) + r':L(\d+)-L(\d+)', ref)
                if match:
                    allowed.append(tuple(map(int, match.groups())))
            if not any(a <= start <= end <= b for a, b in allowed):
                fail('補丁超出已定位缺陷範圍')
            if end < len(lines) and not patch['replacement'].endswith(('\n', '\r')):
                fail('非末段補丁須保留行界，避免波及下一行')
            used.update(range(start, end + 1))
        for patch in sorted(patches, key=lambda p: p['line_start'], reverse=True):
            lines[patch['line_start'] - 1:patch['line_end']] = [patch['replacement']]
        candidate = ''.join(lines).encode('utf-8')
        if len(candidate) > 16 * 1024 * 1024:
            fail('修訂結果超過容量')
        relative = f'.studio-work/{task}/revisions/{request["revision"]}'
        directory = regular_project_path(root, relative)
        import hashlib
        assert_candidate_active(root, relative + '/draft.md', task_id=task, candidate_sha256=hashlib.sha256(candidate).hexdigest())
        receipt = {'request_sha256': digest(request), 'source': source_ref, 'report_sha256': report_record['sha256'],
                   'acceptance_status': 'NOT_RUN', 'authority': 'candidate-only', 'reason': request['reason']}
        receipt_bytes = (json.dumps(receipt, ensure_ascii=False, sort_keys=True) + '\n').encode()
        replay = directory.exists()
        if replay:
            if {p.name for p in directory.iterdir()} != {'draft.md', 'receipt.json'} or regular_project_path(root, relative + '/draft.md').read_bytes() != candidate or regular_project_path(root, relative + '/receipt.json').read_bytes() != receipt_bytes:
                fail('同修訂版已有不同內容')
        else:
            directory.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.revision-stage-', dir=directory.parent) as temporary:
                pending = Path(temporary) / 'candidate'
                pending.mkdir()
                (pending / 'draft.md').write_bytes(candidate)
                (pending / 'receipt.json').write_bytes(receipt_bytes)
                if sha256_file(source) != current['sha256']:
                    fail('修訂期間原稿漂移')
                publish_new_directory(pending, directory)
        # One atomic artifact-ledger write; interrupted unregistered candidates are replayable.
        ledger.record_artifact(relative + '/draft.md', kind='draft', role='editor', revision=request['revision'], context_id=report['editor_context_id'])
        return {'status': 'PASS', 'candidate_path': relative + '/draft.md', 'idempotent': replay,
                'acceptance_status': 'NOT_RUN', 'prose_mutated': False, 'canon_mutated': False,
                'source_sha256': current['sha256'], 'candidate_sha256': sha256_file(directory / 'draft.md')}

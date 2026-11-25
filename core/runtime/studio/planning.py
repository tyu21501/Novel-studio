"""Zero-prose planning on existing recipe tasks and immutable registered artifacts."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import tempfile
from runtime.studio import author_reserved, work_recipes
from runtime.studio.generation_preflight import read_object
from runtime.studio.research_rules import digest, text
from runtime.studio.scene_feedback import DECISION_STATUSES, ACTIVE_DECISIONS
from runtime.studio.studio_core import TaskStateLedger, StudioCoreError, atomic_write_json, confined, sha256_file, validate_story_contract
from runtime.studio.task_lock import task_write_lock, regular_project_path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / '.agents/skills/novel-studio/references/planning-checklist.json'
FIRST_SCENE_REQUIRED = ('viewpoint', 'style', 'boundaries', 'near_goal')
# planning.start keeps an existing PLAN brief built by an earlier skill version (D-20) when these agree.
PLAN_IDENTITY_FIELDS = ('task_id', 'primary_mode', 'contract_revisions', 'input_refs')
EARLIER_PLAN_WARNING = '此企劃任務由較早的技能版本建立；企劃查詢、保存與首場交接照常，簡報保留原版不可覆寫'
# planning-start --prior-contract (MCP prior_contract): a re-plan cites the old task's planning contract so the new PLAN
# brief's input_refs seed its 「作者保留」 memory (SPEC §2.2). The citation is fixed when the PLAN task starts.
PRIOR_CONTRACT_BLANK = '舊任務契約（--prior-contract／prior_contract）不可空白；不引用舊契約時請省略此參數'
PRIOR_CONTRACT_NEEDS_PROJECT = '引用舊任務契約（--prior-contract／prior_contract）只能在既有專案中重新規劃；此目錄還沒有 novel.project.json'
PRIOR_CONTRACT_FIXED = ('此企劃任務開始時{stored}；舊任務契約（prior-contract）在任務開始時就固定，不能改成 {requested}。'
                        '要引用其他舊契約，請以新的任務代號重新規劃：planning-start --task <新任務> --prior-contract {requested}')
PRIOR_CONTRACT_STORED = '已引用舊任務契約 {reference}'
PRIOR_CONTRACT_NONE = '沒有引用舊任務契約'
REPLACE_REQUIRED = '此鍵已有不同的值；確認取代請加 --replace（MCP replace=true），舊值保留在先前版本'
RESERVED_NOT_DECIDED = '作者保留表示尚未決定，請用 pending 或 candidate'
FILL_RESERVED_NEEDS_SOURCE = '此鍵目前為作者保留（或以其他寫法提及作者保留）；填入作者決定時須附上作者決定的定位（source_ref）'
# DOCREG-02: stored decisions that planning-scene and prepare-generation refuse (generation_preflight.check_decision_markers)
# are readiness blockers, so planning-status never says 可開寫 while the first-scene handoff would refuse.
DECISION_MARKER_MALFORMED = ('企劃決策的值或授權定位以不正確的寫法提及作者保留：{keys}；值只能寫「作者保留」或「作者保留：說明」，'
                             '授權定位不可提及作者保留。一般文字請改寫措辭後以 planning-set 保存（值不同時加 --replace；'
                             '取代曾提及作者保留的值須附作者決定定位 --source-ref）')
DECISION_MARKER_UNDECIDED = ('核准／動態企劃決策的值是作者保留（作者尚未決定）：{keys}；請改用 pending 或 candidate，'
                             '或由作者決定後以實際授權定位保存')
# D-03: a hand-written config whose stateLedger is not a Studio ledger (for example the author's own state file).
LEDGER_NOT_STUDIO = ('狀態帳本不是 Studio 格式：{path}。作者自有的狀態檔（例如 project/PROJECT_STATE.json）不能當 Studio 帳本；'
                     '既有資料夾請用 `novel_agents.py adopt` 接入，由系統另建 .studio/PROJECT_STATE.json')
LEDGER_MISSING = ('找不到狀態帳本：{path}。專案設定的 paths.stateLedger 必須指向系統建立的 Studio 帳本；'
                  '既有資料夾請用 `novel_agents.py adopt` 接入，由系統另建 .studio/PROJECT_STATE.json')
LEDGER_HAS_HISTORY = '狀態帳本已有歷史（版本 {version}、最新章 {chapter}）：此交接只處理真正零作品；已有作品使用既有場景及狀態流程'
CHAPTERS_MISSING = '章回資料夾不存在：{path}。請先建立空的章回資料夾（既有資料夾可用 `novel_agents.py adopt` 接入）後再交接'
CHAPTERS_NOT_EMPTY = '章回資料夾不是空的（{path}）：此交接只處理真正零作品；已有作品使用既有場景及狀態流程'
# D-09: planning status, saves and the first-scene handoff need an ACTIVE PLAN; the message names the actual lifecycle
# instead of always calling the PLAN paused (a completed PLAN can never be resumed).
LIFECYCLE_NOT_ACTIVE = {
    'PAUSED': '企劃已暫停（PAUSED），須先以 resume-task 恢復為 ACTIVE',
    'BLOCKED': '企劃有未解決的阻塞（BLOCKED），不處於 ACTIVE：請處理阻塞項後記錄新的交接，讓任務回到 ACTIVE',
    'READY_TO_COMPLETE': ('企劃已記錄結案交接（READY_TO_COMPLETE），不處於 ACTIVE：請以 complete-task 結案；'
                          '要繼續修改企劃，先記錄一筆 status 為 ready 的新交接讓任務回到 ACTIVE'),
    'COMPLETED': ('企劃任務已完成（COMPLETED），不處於 ACTIVE，不能再修改或交接首場；'
                  '要繼續規劃請以新的任務代號重新規劃（planning-start --task <新任務>）'),
}
LIFECYCLE_OTHER = '企劃未處於 ACTIVE（目前 {status}），須先恢復'
# planning-finalize (D-09): the project-planning deliverables built from the current plan version.
FINALIZE_SOURCE_REQUIRED = '產生企劃結案交付須保留實際使用者指示的定位（--source-ref／source_ref）'
FINALIZE_NOT_READY = '企劃尚未就緒，不產生結案交付（就緒判定與 planning-status 相同）：{blockers}'
FINALIZE_BRIEF_INVALID = ('任務簡報未通過目前技能版本的驗證，不能產生企劃結案交付；企劃查詢、保存與首場交接照常'
                          '（較早技能版本建立的企劃任務也是如此）：{details}')
FINALIZE_DELIVERABLES = ('任務簡報的必要交付不是 project-planning 配方的 canon-snapshot、planning-contract 與企劃報告（other）'
                         '三項，planning-finalize 無法產生：{found}')
FINALIZE_UNREGISTERED_FILE = ('交付路徑已有未登錄的檔案，不覆寫：{path}；請核對內容後移走或改名再重跑'
                              '（中斷遺留、內容與本次相同的檔案會直接登錄）')
FINALIZE_CARRY_IMPOSSIBLE = ('先前登錄的企劃契約（含 prior-contract 引用的舊契約）有作者保留欄位無法由企劃決策延續：{fields}；'
                             'planning-finalize 不代作者決定或刪除這些欄位。請由作者決定後在企劃契約的 author_resolutions 記錄，'
                             '以 record-artifact 登錄新修訂，或不引用舊契約重新規劃')
FINALIZE_REGISTRATION_REFUSED = ('依企劃版本整理的交付不能登錄：{details}；planning-finalize 只照企劃紀錄整理，'
                                 '請依原因修正企劃（作者決定以 planning-set 附 --source-ref 記錄）或專案設定後重跑')
FINALIZE_BAD_KEY = '企劃決策鍵無法寫成企劃契約的候選編號：{key}'
FINALIZE_FILE_UNAVAILABLE = '交付檔無法讀寫：{path}（{error}）；請核對專案資料夾的權限與磁碟空間後重跑'
FINALIZE_NEXT_STEPS = (
    '三項交付已依企劃版本登錄；企劃任務可以繼續保持 ACTIVE，修改企劃或交接首場後可再執行 planning-finalize 登錄新修訂。',
    '要結案：由總導演（director）記錄 status 為 completed、to_role 為 null 的交接（record-handoff；MCP register_handoff），'
    '再執行 complete-task；結案後企劃不能再修改，也不能交接首場。',
)
FINALIZE_AUTHOR_SOURCES_NOTE = ('專案已宣告作者來源（authorSources）：企劃契約的 candidates 只收設定主檔條目並與主檔狀態核對，'
                                '企劃決策不列為主檔候選；決策與狀態見企劃報告')


def fail(message):
    raise StudioCoreError(message, code='PLANNING_BLOCKED')


def _ledger_path(root, config):
    paths = config.get('paths') if isinstance(config, dict) else None
    value = paths.get('stateLedger') if isinstance(paths, dict) else None
    if not isinstance(value, str) or not value.strip():
        fail(LEDGER_MISSING.format(path='paths.stateLedger'))
    return value, confined(root, value)


def studio_ledger(root, config):
    """The configured state ledger, validated in-process with the read-only engine validator (D-03)."""
    from runtime.studio.generation_preflight import read_state_object, state_support
    relative, path = _ledger_path(root, config)
    if not path.is_file():
        fail(LEDGER_MISSING.format(path=relative))
    try:
        ledger = read_state_object(path)
        problems = state_support()['validate_ledger'](ledger)
    except StudioCoreError:
        fail(LEDGER_NOT_STUDIO.format(path=relative))
    except Exception:  # the engine validator met a shape it cannot read: still not a Studio ledger
        fail(LEDGER_NOT_STUDIO.format(path=relative))
    if problems:
        fail(LEDGER_NOT_STUDIO.format(path=relative))
    return path, ledger


def _require_studio_ledger(project):
    """planning.start on an existing config: the ledger must be a Studio ledger; directories are not required."""
    from runtime.studio.studio_core import validate_external_project_root
    root = validate_external_project_root(project)
    studio_ledger(root, read_object(root / 'novel.project.json'))


def catalog():
    return read_object(CATALOG)


def ledger_for(project, task):
    ledger = TaskStateLedger(project, task, 'setting-room', 'planning-1')
    try:
        state = ledger.load(create=False)
    except StudioCoreError as exc:
        if exc.code != 'TASK_STATE_NOT_FOUND':
            raise
        # 通用訊息請操作者執行 start-task；企劃任務由 planning-start 建立，以 start-task 開始的同名任務無法再作為企劃任務。
        raise StudioCoreError(
            f'企劃任務尚未開始：找不到 .studio-work/{ledger.task_id}/task-state.json。'
            '請先執行 planning-start 建立企劃任務（企劃任務不經 start-task 開始）。',
            code='TASK_STATE_NOT_FOUND',
        ) from exc
    if not ledger.verify_artifact_ledger(state)['ok']:
        fail('企劃產物已漂移，先恢復或明確處理衝突')
    brief = read_object(confined(ledger.project_root, f'.studio-work/{task}/task-brief.json'))
    if brief.get('recipe', {}).get('recipe_id') != 'project-planning':
        fail('此入口只接既有 project-planning 配方')
    return ledger, state


def versions_of(ledger, state):
    """Every registered plan version of the task, oldest first, after checking the version chain."""
    prefix = f'.studio-work/{ledger.task_id}/planning-'
    paths = [p for p in state['artifacts'] if p.startswith(prefix) and p.endswith('.json') and Path(p).stem[9:].isdigit()]
    versions = [read_object(confined(ledger.project_root, p)) for p in sorted(paths)]
    previous = None
    for i, version in enumerate(versions, 1):
        if version['version'] != i or version['previous'] != previous:
            fail('企劃版本鏈不連續')
        previous = digest(version)
    return versions


def current(ledger, state):
    versions = versions_of(ledger, state)
    return versions[-1] if versions else None


def lifecycle_blocker(status):
    """Why a PLAN that is not ACTIVE cannot be changed, named after its actual lifecycle (D-09)."""
    return LIFECYCLE_NOT_ACTIVE.get(status, LIFECYCLE_OTHER.format(status=status))


def save(ledger, data):
    path = f'.studio-work/{ledger.task_id}/planning-{data["version"]:06d}.json'
    target = regular_project_path(ledger.project_root, path)
    if target.exists():
        fail('既有版本不覆寫；未登錄檔案須先恢復')
    atomic_write_json(target, data)
    ledger.record_artifact(path, kind='tool-report', role='director', revision=digest(data))
    return path


def _same_plan_identity(project, task, brief):
    """An existing PLAN brief from an earlier skill version that differs only in recipe-derived fields."""
    try:
        existing = read_object(confined(Path(project).resolve(), f'.studio-work/{task}/task-brief.json'))
    except StudioCoreError:
        return False
    recipe = existing.get('recipe')
    return (all(existing.get(field) == brief.get(field) for field in PLAN_IDENTITY_FIELDS)
            and isinstance(recipe, dict) and recipe.get('recipe_id') == brief['recipe']['recipe_id'])


def _plan_brief(task, source_ref, prior_contract):
    input_refs = {'user-instruction': source_ref}
    if prior_contract is not None:
        input_refs[work_recipes.PRIOR_CONTRACT_INPUT] = prior_contract
    return work_recipes.build_task_brief('project-planning', task_id=task, task_revision='planning-1',
        input_refs=input_refs, project_revision=None, style_revision=None)


def _stored_brief(project, task):
    """The task's existing task brief as an object, or None when it is absent or unreadable."""
    try:
        path = confined(Path(project).resolve(), f'.studio-work/{task}/task-brief.json')
        if not path.is_file():
            return None
        return read_object(path)
    except (StudioCoreError, OSError):
        return None


def start(project, *, task='PLAN', title='未命名企劃', language='zh-Hant-TW', source_ref, prior_contract=None):
    """Start (or replay) a PLAN task. prior_contract cites an old task's planning contract on a re-plan.

    A replay with the same prior_contract is idempotent, and a replay without it keeps the citation stored when the
    PLAN started; a different citation is a TASK_BRIEF_CONFLICT (use a new task id).
    """
    if not text(source_ref): fail('須保留真實啟動指示定位')
    if prior_contract is not None and not text(prior_contract): fail(PRIOR_CONTRACT_BLANK)
    # Validate identifiers and input references before creating any project files.
    brief = _plan_brief(task, source_ref, prior_contract)
    if not (project / 'novel.project.json').exists():
        if prior_contract is not None:
            fail(PRIOR_CONTRACT_NEEDS_PROJECT)
        entry = runpy.run_path(str(ROOT / '.agents/skills/novel-studio/scripts/novel_agents.py'), run_name='_planning_init')
        try:
            entry['initialize_project'](str(project), title, language)
        except entry['CommandFailure'] as exc:
            fail(str(exc))
    else:
        _require_studio_ledger(project)
    warnings = []
    with task_write_lock(project, task):
        stored = _stored_brief(project, task)
        stored_prior = work_recipes.prior_contract_reference(stored) if stored is not None else None
        if prior_contract is None and stored_prior:
            # A replay that omits the citation keeps the one fixed when this PLAN started (the stored brief).
            brief = _plan_brief(task, source_ref, stored_prior)
        try:
            work_recipes.write_task_brief(project, brief)
        except StudioCoreError as exc:
            # A PLAN started by an earlier skill version keeps its brief (briefs are never overwritten); planning
            # status, saves and the first-scene handoff keep working, only completing this PLAN needs a re-plan.
            if exc.code != 'TASK_BRIEF_CONFLICT':
                raise
            if not _same_plan_identity(project, task, brief):
                if stored is not None and prior_contract is not None and stored_prior != prior_contract:
                    held = PRIOR_CONTRACT_STORED.format(reference=stored_prior) if stored_prior else PRIOR_CONTRACT_NONE
                    raise StudioCoreError(PRIOR_CONTRACT_FIXED.format(stored=held, requested=prior_contract),
                                          code='TASK_BRIEF_CONFLICT') from exc
                raise
            warnings.append(EARLIER_PLAN_WARNING)
        ledger = TaskStateLedger(project, task, 'setting-room', 'planning-1')
        if not ledger.state_path.exists():
            ledger.start_task(f'.studio-work/{task}/task-brief.json')
        ledger, state = ledger_for(project, task)
        if current(ledger, state) is None:
            save(ledger, {'schema_version': 1, 'version': 1, 'previous': None,
                'decisions': [], 'decision_notes': {}, 'required_decisions': [], 'requirements_source_ref': '',
                'source_ref': source_ref, 'reason': '建立空白企劃；未授權正文生成'})
    result = status(project, task)
    if warnings:
        result['warnings'] = warnings
    return result


def status(project, task='PLAN'):
    ledger, state = ledger_for(project, task)
    plan = current(ledger, state)
    if plan is None: fail('尚未建立企劃版本')
    decisions = {d['key']: d for d in plan['decisions']}
    missing = [k for k in plan['required_decisions'] if k not in decisions or decisions[k]['status'] not in ACTIVE_DECISIONS]
    topics = catalog()['items']
    unconfirmed = [k for k in FIRST_SCENE_REQUIRED if k not in plan['required_decisions']]
    confirmed = bool(plan['required_decisions'] and plan['requirements_source_ref'])
    blockers = []
    if not confirmed: blockers.append('尚未確認本場必要清單及其使用者來源')
    labels = {item['key']: item['label'] for item in topics}
    blockers += ['尚未列入本場必要清單：' + labels[k] for k in unconfirmed]
    blockers += ['必要設定尚待批准或動態授權：' + labels[k] for k in missing]
    from runtime.studio.generation_preflight import decision_marker_problems
    _invalid, malformed, undecided = decision_marker_problems(plan['decisions'])
    shown = lambda keys: '、'.join(f'{labels[k]}（{k}）' if k in labels else k for k in keys)  # noqa: E731
    if malformed: blockers.append(DECISION_MARKER_MALFORMED.format(keys=shown(malformed)))
    if undecided: blockers.append(DECISION_MARKER_UNDECIDED.format(keys=shown(undecided)))
    if state['status'] != 'ACTIVE': blockers.append(lifecycle_blocker(state['status']))
    deferred = [k for k, d in decisions.items() if d['status'] == 'pending' and k not in missing]
    ready = not blockers
    verdict = '需確認' if not ready else '部分可開寫' if deferred else '可開寫'
    if ready:
        verdict += '（僅規劃就緒；仍須正文授權及有效場景契約）'
    priority = set(missing + unconfirmed)
    questions = [item for item in topics if item['key'] in priority]
    questions += [item for item in topics if item['key'] not in priority and (item['key'] not in decisions or decisions[item['key']]['status'] == 'candidate')]
    return {'task': task, 'task_revision': 'planning-1', 'lifecycle': state['status'], 'version': plan['version'],
        'plan_path': f'.studio-work/{task}/planning-{plan["version"]:06d}.json', 'decisions': plan['decisions'],
        'required_decisions': plan['required_decisions'], 'unresolved_required': missing,
        'decision_notes': plan.get('decision_notes', {}), 'deferred_topics': deferred,
        'requirements_confirmed': confirmed,
        'unconfirmed_first_scene_requirements': unconfirmed,
        'ready_for_scene_planning': ready,
        'readiness_report': {'verdict': verdict, 'blockers': blockers,
            'scope': '僅目前必要清單涵蓋的場景；仍須實際正文授權及有效場景契約',
            'deferred': [dict(key=k, reason=plan.get('decision_notes', {}).get(k, '')) for k in deferred],
            'limitations': '規劃就緒不是正文授權或語義驗收；修訂影響與延後依賴須人工回訪'},
        'next_questions': questions[:3], 'remaining_topics': len(questions),
        'prose_authorized': False, 'evidence': 'recorded-source-references; not-independent-human-verification'}


def _check_source_ref(project_root, source_ref, use='planning.update source_ref'):
    """Excluded-source check (SPEC §2.4) on a given source_ref; a no-op without authorSources."""
    if not text(source_ref):
        return
    if author_reserved.mentions(source_ref):
        raise StudioCoreError('作者保留只可用於待作者決定的內容欄位：source_ref', code=author_reserved.FORBIDDEN_FIELD)
    from runtime.studio import author_sources
    author_sources.check_reference(project_root, read_object(project_root / 'novel.project.json'), source_ref, use=use)


def update(project, task, *, base_version, key=None, value=None, decision_status='candidate', source_ref='', reason='',
           required=None, replace=False):
    """Save a new plan version. A different value for a key that already has one needs replace=True (D-02).

    「作者保留」 values (SPEC §3.7d): only the exact forms 「作者保留」／「作者保留：說明」 are accepted, never as an
    approved or dynamic decision; filling a reserved key (or replacing a stored value that mentions the marker in another
    spelling, saved before the marker rules) requires the author's decision locator in source_ref and is reported as
    filled_reserved. Locators are caller-recorded, not independent human verification.
    """
    if not text(reason): fail('保存須說明原因／取捨或延後條件')
    if type(replace) is not bool: fail('replace 必須是布林值')
    allowed = {item['key'] for item in catalog()['items']}
    if key is not None and (key not in allowed or decision_status not in DECISION_STATUSES or not isinstance(value, str) or len(value) > 8000):
        fail('設定鍵、狀態或有界文字值不合法')
    if key is not None and author_reserved.is_malformed(value):
        raise StudioCoreError(f'作者保留標記格式不正確：只能寫「作者保留」或「作者保留：說明」：{key}；'
                              + author_reserved.MALFORMED_REPHRASE_HINT, code=author_reserved.MALFORMED_MARKER)
    if key is not None and decision_status in ACTIVE_DECISIONS and author_reserved.is_canonical(value):
        fail(RESERVED_NOT_DECIDED)
    if key is not None and decision_status in ACTIVE_DECISIONS and (not text(source_ref) or not text(value)):
        fail('核准／動態設定須有目前值及實際使用者授權定位')
    if required is not None and (not required or len(set(required)) != len(required) or not set(required) <= allowed or not text(source_ref)):
        fail('必要決策須為不重複的已知鍵，並有使用者確認定位')
    if key is None and required is None: fail('沒有設定變更')
    changed = None
    filled_reserved = False
    with task_write_lock(project, task):
        ledger, state = ledger_for(project, task)
        if state['status'] != 'ACTIVE': fail(lifecycle_blocker(state['status']))
        previous = current(ledger, state)
        if previous is None or type(base_version) is not int or base_version != previous['version']:
            fail('討論版本已更新，先讀取最新企劃再合併')
        _check_source_ref(ledger.project_root, source_ref)
        data = json.loads(json.dumps(previous))
        data.update(version=base_version + 1, previous=digest(previous), source_ref=source_ref, reason=reason)
        if key is not None:
            prior = next((d for d in previous['decisions'] if isinstance(d, dict) and d.get('key') == key), None)
            prior_value = prior.get('value') if prior is not None else None
            replaced = prior is not None and prior_value != value
            if replaced and not replace:
                fail(REPLACE_REQUIRED)
            # A previous value that mentions 「作者保留」 in any spelling (a legacy near-miss included, RSV3-06) may be
            # the author's reservation, so replacing it by a decided value needs the author's decision locator.
            filled_reserved = (prior is not None and any(author_reserved.marker_flags(prior_value))
                               and not author_reserved.is_canonical(value))
            if filled_reserved and not text(source_ref):
                fail(FILL_RESERVED_NEEDS_SOURCE)
            changed = {'key': key, 'previous_status': prior.get('status') if prior is not None else None,
                       'previous_value_sha256': digest(prior_value) if prior is not None else None,
                       'replaced': replaced}
            data.setdefault('decision_notes', {})[key] = reason
            data['decisions'] = [d for d in data['decisions'] if d['key'] != key] + [
                {'key': key, 'value': value, 'status': decision_status, 'approval_ref': source_ref if decision_status in ACTIVE_DECISIONS else ''}]
        if required is not None:
            data.update(required_decisions=required, requirements_source_ref=source_ref)
        save(ledger, data)
    result = status(project, task)
    if key is not None:
        result['changed'] = changed
        result['filled_reserved'] = filled_reserved
    return result


def prepare_first_scene(project, task, *, scene_task, notes):
    """Assistant authors the contract; user approves it. No prose or canon mutation."""
    from runtime.studio.generation_preflight import prepare
    if not isinstance(notes, dict) or set(notes) != {'planning_version', 'source_ref', 'story_contract'} or not text(notes['source_ref']):
        fail('首場需目前企劃版本、實際創作授權定位及已確認場景契約')
    # Validate all content before creating the target task. Keep source locked through handoff.
    if scene_task == task: fail('首場必須使用新任務')
    with task_write_lock(project, task):
        overview = status(project, task)
        # Stored decision values are checked like prepare-generation does (GENERATION_BLOCKED, naming the keys), before
        # the readiness gate that lists the same problems for planning-status (DOCREG-02).
        from runtime.studio.generation_preflight import check_decision_markers
        check_decision_markers(overview['decisions'])
        if not overview['ready_for_scene_planning'] or notes['planning_version'] != overview['version']:
            fail('；'.join(overview['readiness_report']['blockers']) or '討論版本已漂移')
        story = notes['story_contract']
        if not isinstance(story, dict) or not validate_story_contract(story).ok or story['task_id'] != scene_task or story['continuity_refs']:
            fail('首場契約無效；零作品不可捏造既有正文／狀態引用')
        root = Path(project).resolve(); config = read_object(root / 'novel.project.json')
        # D-03: four separate reasons instead of one message (and no uncaught FileNotFoundError).
        state_path, book_state = studio_ledger(root, config)
        if book_state.get('version') != 0 or book_state.get('latest_chapter') != 0:
            fail(LEDGER_HAS_HISTORY.format(version=book_state.get('version'), chapter=book_state.get('latest_chapter')))
        chapters_value = config['paths'].get('chapters') if isinstance(config.get('paths'), dict) else None
        if not isinstance(chapters_value, str) or not chapters_value.strip():
            fail(CHAPTERS_MISSING.format(path='paths.chapters'))
        chapters = confined(root, chapters_value)
        if not chapters.is_dir():
            fail(CHAPTERS_MISSING.format(path=chapters_value))
        if any(chapters.iterdir()):
            fail(CHAPTERS_NOT_EMPTY.format(path=chapters_value))
        state_hash = sha256_file(state_path)
        prefix = f'.studio-work/{scene_task}/'
        brief = work_recipes.build_task_brief('scene-drafting', task_id=scene_task, task_revision='scene-1',
            input_refs={'user-instruction': notes['source_ref'], 'canon-snapshot': 'project:' + prefix + 'canon-snapshot.json',
                        'approved-outline': 'project:' + overview['plan_path'], 'style-contract': 'project:' + overview['plan_path']},
            project_revision=None, style_revision='planning-' + str(overview['version']), canon_revision='initial-0', story_revision=story['revision'])
        request = {'schema_version': 1, 'required_decisions': overview['required_decisions'], 'decisions': overview['decisions'], 'conflicts': [],
            'planning_source': {'task': task, 'version': overview['version'], 'path': overview['plan_path'], 'sha256': sha256_file(confined(root, overview['plan_path']))},
            'story_path': prefix + 'story-contract.json', 'canon_path': prefix + 'canon-snapshot.json', 'rules_path': None,
            'preferences': {}, 'preference_approval_ref': '', 'recent_rule_ids': [], 'rule_limit': 2, 'rule_max_chars': 5000, 'context_max_chars': 50000}
        # 「作者保留」 and excluded-source checks of the contract, the decisions and the config run BEFORE the scene task
        # exists (SPEC §3.7b), so a refusal never leaves an orphan task that can never be prepared.
        from runtime.studio.generation_preflight import first_scene_checks
        plan_ledger, plan_state = ledger_for(root, task)
        first_scene_checks(plan_ledger, plan_state, story=story, decisions=request['decisions'],
                           input_refs=[item['reference'] for item in brief['input_refs']], config=config)
        with task_write_lock(root, scene_task):
            destination = regular_project_path(root, prefix.rstrip('/'))
            if destination.exists(): fail('目標任務已存在；不得覆寫，請恢復原任務')
            work_recipes.write_task_brief(root, brief)
            ledger = TaskStateLedger(root, scene_task, 'drafting', 'scene-1')
            ledger.start_task(prefix + 'task-brief.json')
            for name, payload, kind, role, revision in (
                ('story-contract.json', story, 'story-contract', 'story-architect', story['revision']),
                ('canon-snapshot.json', {'state_sha256': state_hash, 'state_version': 0, 'facts': []}, 'canon-snapshot', 'canon-steward', 'initial-0'),
                ('generation-request.json', request, 'tool-report', 'director', 'initial-1'),
                ('planning-handoff.json', {'source_plan': overview['plan_path'], 'source_sha256': sha256_file(confined(root, overview['plan_path'])), 'source_ref': notes['source_ref'], 'kind': 'planning-only-not-prose-acceptance'}, 'tool-report', 'director', 'initial-1')):
                atomic_write_json(confined(root, prefix + name), payload)
                ledger.record_artifact(prefix + name, kind=kind, role=role, revision=revision)
            checked = prepare(root, scene_task, 'scene-1', Path(prefix + 'generation-request.json'))
        return {'generation_request': {'project': str(root), 'task': scene_task, 'task_revision': 'scene-1', 'request': prefix + 'generation-request.json'},
                'preflight': checked['receipt'], 'prose_generated': False, 'research_selected': False,
                'handoff_policy': 'version-bound; planning changes block generation until a fresh handoff'}


def validate_source(project, binding):
    if not isinstance(binding, dict) or set(binding) != {'task', 'version', 'path', 'sha256'}:
        fail('企劃交接綁定無效')
    overview = status(project, binding['task'])
    if not overview['ready_for_scene_planning'] or overview['version'] != binding['version'] or overview['plan_path'] != binding['path'] or sha256_file(confined(project, binding['path'])) != binding['sha256']:
        blockers = overview['readiness_report']['blockers']
        fail('企劃已更新或不再就緒；請重建明確核准的場景交接' + ('：' + '；'.join(blockers) if blockers else ''))


# ---------------------------------------------------------------------------
# planning-finalize (D-09). The zero-project PLAN is bound to project-planning, whose required deliverables are a canon
# snapshot (canon-steward), a planning contract and a planning report (story-architect, kind other). They are built only
# from what the current plan version records: contract fields the plan does not decide are 「作者保留」, never filled by
# the AI, and candidates keep their recorded statuses. No handoff is recorded and the PLAN is not completed here.

PLANNING_KIND = author_reserved.PLANNING_CONTRACT
MARKER = author_reserved.MARKER
FINALIZE_KINDS = ('canon-snapshot', 'planning-contract', 'other')
UNDECIDED_STATUSES = ('pending', 'candidate')
# candidates[].status_seen has no pending or rejected: pending is unresolved and rejected is withdrawn (the report keeps
# the recorded status).
STATUS_SEEN = {'approved': 'approved', 'dynamic': 'dynamic', 'candidate': 'candidate', 'pending': 'unresolved',
               'withdrawn': 'withdrawn', 'rejected': 'withdrawn'}
STATUS_SECTIONS = (('approved', '已確認'), ('dynamic', '試用中'), ('candidate', '候選'), ('pending', '延後／未決'),
                   ('withdrawn', '已撤回'), ('rejected', '已退回'))
CANDIDATE_ID = re.compile(r'[0-9A-Za-z][0-9A-Za-z-]{0,31}')
# Contract fields that no planning-checklist key answers: 「作者保留」 until the author decides them.
UNANSWERED_FIELDS = ('operating_engine', 'variable_state', 'follow_up_obligations')
REQUIRED_ROLE_SUFFIX = '（本場必要決策）'
_RECORD_PATH = re.compile(r'(pending_decisions|candidates)\[(topic|id)=((?:\\[\\\]]|[^\\\]])+)\]\.([a-z_]+)')
_PATH_ESCAPE = re.compile(r'\\([\\\]])')
FINALIZE_KEPT_WARNING = ('先前登錄的企劃契約（含引用的舊契約）中保留的欄位，企劃沒有記錄作者決定的定位，照舊寫「作者保留」：'
                         '{fields}；作者決定後以 planning-set 附 --source-ref 保存，再重跑 planning-finalize')
REPORT_RESERVED_NOTE = ('企劃問題清單沒有對應項目的契約欄位（運作引擎、可變狀態、後續義務），以及尚未批准或動態授權的範圍，'
                        '一律寫「作者保留」，由作者決定後才填入。企劃契約的保留欄位只在場景明示引用該契約時阻擋生成，'
                        '不阻擋本企劃任務結案。')
REPORT_KEPT_NOTE = '下列欄位在先前登錄的企劃契約（含引用的舊契約）中是作者保留，企劃沒有記錄作者決定的定位，照舊保留：'


def _label(labels, key):
    return labels.get(key, key)


def _topic(labels, key):
    return f'{_label(labels, key)}（{key}）'


def _candidate_id(key):
    value = key.replace('_', '-')
    if not CANDIDATE_ID.fullmatch(value):
        fail(FINALIZE_BAD_KEY.format(key=key))
    return value


def _notes(version):
    notes = version.get('decision_notes')
    return notes if isinstance(notes, dict) else {}


def _decision_in(version, key):
    return next((item for item in version.get('decisions', []) if isinstance(item, dict) and item.get('key') == key), None)


def _ordered_decisions(plan, catalog_keys):
    """The plan's decisions in checklist order (keys outside the checklist after them, sorted)."""
    by_key = {item['key']: item for item in plan.get('decisions', []) if isinstance(item, dict) and isinstance(item.get('key'), str)}
    order = [key for key in catalog_keys if key in by_key] + sorted(key for key in by_key if key not in catalog_keys)
    return [by_key[key] for key in order]


def _author_locator(versions, key):
    """The author's decision locator of a key's current decision: its approval_ref when approved／dynamic, otherwise the
    source_ref of the latest save of the key while it held its current value and status (None when none was recorded)."""
    decision = _decision_in(versions[-1], key)
    if decision is None:
        return None
    if decision.get('status') in ACTIVE_DECISIONS:
        return decision['approval_ref'] if text(decision.get('approval_ref')) else None
    for index in range(len(versions) - 1, 0, -1):
        version, before = versions[index], versions[index - 1]
        if _decision_in(version, key) != decision:
            break
        saved = _decision_in(before, key) != decision or _notes(version).get(key) != _notes(before).get(key)
        if saved and text(version.get('source_ref')):
            return version['source_ref']
    return None


def _reserved_target(path):
    """(group, identifier, field) of a remembered planning-contract path that finalize can keep or resolve, else None."""
    if path in ('scope.summary', 'scope.range') or path in UNANSWERED_FIELDS:
        return 'field', None, path
    match = _RECORD_PATH.fullmatch(path)
    if match is None:
        return None
    collection, id_key, value, field = match.groups()
    identifier = _PATH_ESCAPE.sub(r'\1', value)
    if (collection, id_key) == ('pending_decisions', 'topic') and field in ('options', 'blocks'):
        return 'pending', identifier, field
    if (collection, id_key, field) == ('candidates', 'id', 'role_in_scope'):
        return 'candidate', identifier, field
    return None


def _keep_reserved(contract, group, identifier, field):
    """Write 「作者保留」 back at a remembered path (re-creating its pending decision); False when it cannot be carried."""
    if group == 'field':
        if field.startswith('scope.'):
            contract['scope'][field[len('scope.'):]] = MARKER
        else:
            contract[field] = MARKER if field == 'operating_engine' else [MARKER]
        return True
    if group == 'pending':
        entry = next((item for item in contract['pending_decisions'] if item['topic'] == identifier), None)
        if entry is None:
            entry = {'topic': identifier, 'options': [], 'blocks': [], 'owner': 'author'}
            contract['pending_decisions'].append(entry)
        entry[field] = [MARKER]
        return True
    entry = next((item for item in contract['candidates'] if item['id'] == identifier), None)
    if entry is None:
        return False
    entry['role_in_scope'] = MARKER
    return True


def _carry_reservations(contract, versions, labels, decisions, memory):
    """Remembered 「作者保留」 fields (earlier records of this task and of the contracts its brief cites) that the
    plan-derived contract does not reserve: an author decision (author_resolutions) when the plan records the author's
    locator, otherwise kept 「作者保留」. Fields finalize cannot carry (outline units, unknown candidates) fail closed."""
    reserved_now = set(author_reserved.reserved_fields(PLANNING_KIND, contract))
    by_key = {item['key']: item for item in decisions}
    keys_by_topic = {_topic(labels, key): key for key in (*labels, *by_key)}
    resolutions, kept, impossible = [], [], []
    for path in sorted(memory.reserved):
        if path in reserved_now:
            continue
        target = _reserved_target(path)
        if target is None:
            impossible.append(path)
            continue
        group, identifier, field = target
        locator = None
        if path == 'scope.summary':
            locator = _author_locator(versions, 'scope')
        elif group == 'pending':
            key = keys_by_topic.get(identifier)
            decision = by_key.get(key) if key is not None else None
            # The plan never records what an undecided item blocks, so a reserved .blocks stays reserved until the
            # item itself is decided, withdrawn or rejected.
            if decision is not None and (decision['status'] not in UNDECIDED_STATUSES or field == 'options'):
                locator = _author_locator(versions, key)
        if locator is not None:
            resolutions.append({'field': path, 'source_ref': locator})
        elif _keep_reserved(contract, group, identifier, field):
            kept.append(path)
        else:
            impossible.append(path)
    if impossible:
        fail(FINALIZE_CARRY_IMPOSSIBLE.format(fields='、'.join(impossible[:12])))
    return kept, resolutions


def _contract_refs(versions, decisions, source_ref, plan_path):
    plan = versions[-1]
    refs = [source_ref, 'project:' + plan_path, versions[0].get('source_ref'), plan.get('requirements_source_ref'),
            *(item.get('approval_ref') for item in decisions if item.get('status') in ACTIVE_DECISIONS)]
    return list(dict.fromkeys(ref for ref in refs if text(ref)))


def _planning_contract(task, versions, labels, catalog_keys, *, source_ref, plan_path, list_candidates, memory):
    plan = versions[-1]
    decisions = _ordered_decisions(plan, catalog_keys)
    required = set(plan['required_decisions'])
    scope = next((item for item in decisions if item['key'] == 'scope'), None)
    decided_scope = scope is not None and (scope['status'] in ACTIVE_DECISIONS or author_reserved.is_canonical(scope['value']))
    candidates = [{'id': _candidate_id(item['key']),
                   'role_in_scope': _label(labels, item['key']) + (REQUIRED_ROLE_SUFFIX if item['key'] in required else ''),
                   'status_seen': STATUS_SEEN.get(item['status'], 'unresolved')} for item in decisions]
    contract = {
        'schema_version': 1,
        'task_id': task,
        'revision': f'planning-v{plan["version"]}',
        'scope': {'kind': 'project', 'summary': scope['value'] if decided_scope else MARKER},
        'candidates': candidates if list_candidates else [],
        'affected_tabs': [],
        'pending_decisions': [{'topic': _topic(labels, item['key']), 'options': [item['value']] if text(item['value']) else [],
                               'blocks': [], 'owner': 'author'} for item in decisions if item['status'] in UNDECIDED_STATUSES],
        'operating_engine': MARKER,
        'variable_state': [MARKER],
        'follow_up_obligations': [MARKER],
        'source_refs': _contract_refs(versions, decisions, source_ref, plan_path),
    }
    kept, resolutions = _carry_reservations(contract, versions, labels, decisions, memory)
    if resolutions:
        contract['author_resolutions'] = resolutions
    return contract, decisions, kept


def _md(value):
    if not text(value):
        return '（空白）'
    return value.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\n    ')


def _planning_report(task, versions, labels, topics, decisions, contract, kept, *, source_ref, plan_path, plan_sha256,
                     list_candidates):
    plan = versions[-1]
    notes = _notes(plan)
    lines = [f'# 企劃報告：{task}（企劃版本 {plan["version"]}）', '',
             f'- 任務：`{task}`（配方 project-planning，任務修訂 planning-1）',
             f'- 企劃版本：{plan["version"]}（`{plan_path}`，SHA-256 `{plan_sha256}`）',
             f'- 產生交付的指示定位：{_md(source_ref)}',
             '- 規劃就緒：產生本報告時已通過 planning-status 的就緒判定（僅規劃就緒；仍須正文授權及有效場景契約）',
             '- 本報告依企劃版本機械整理：值照企劃紀錄抄寫，沒有由 AI 補寫、改寫或升格；不是正文授權、正式設定（canon）提交或語義驗收。',
             '', '## 本場必要決策', '', f'- 確認定位：{_md(plan.get("requirements_source_ref"))}']
    lines += [f'- {_label(labels, key)}（`{key}`）' for key in plan['required_decisions']]
    for decision_status, title in STATUS_SECTIONS:
        group = [item for item in decisions if item['status'] == decision_status]
        lines += ['', f'## {title}（{decision_status}）', '']
        if not group:
            lines.append('（無）')
        for item in group:
            lines.append(f'- **{_label(labels, item["key"])}**（`{item["key"]}`）：{_md(item["value"])}')
            if text(item.get('approval_ref')):
                lines.append(f'  - 授權定位：{_md(item["approval_ref"])}')
            if text(notes.get(item['key'])):
                lines.append(f'  - 理由／延後條件：{_md(notes[item["key"]])}')
    recorded = {item['key'] for item in decisions}
    lines += ['', '## 尚未記錄的設定問題', '']
    lines += [f'- {item["label"]}（`{item["key"]}`）' for item in topics if item['key'] not in recorded] or ['（無）']
    lines += ['', '## 企劃契約中的作者保留欄位', '']
    lines += [f'- `{path}`' for path in author_reserved.reserved_fields(PLANNING_KIND, contract)] or ['（無）']
    lines += ['', REPORT_RESERVED_NOTE]
    if kept:
        lines += ['', REPORT_KEPT_NOTE, ''] + [f'- `{path}`' for path in kept]
    if contract.get('author_resolutions'):
        lines += ['', '## 作者決定紀錄（author_resolutions）', '']
        lines += [f'- `{item["field"]}`：{_md(item["source_ref"])}' for item in contract['author_resolutions']]
    if not list_candidates:
        lines += ['', FINALIZE_AUTHOR_SOURCES_NOTE + '。']
    lines += ['', '## 限制', '', '- 來源與授權定位是呼叫端記錄，不是獨立的人工驗證。',
              '- canon-snapshot.json 只綁定產生交付時的狀態帳本（facts 為空）：企劃決策不是正式設定，本命令不提交 canon、不產生正文。']
    return '\n'.join(lines) + '\n'


def _json_bytes(payload):
    return (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def _write_bytes(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.stage-', suffix='.tmp')
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _finalize_targets(task, brief):
    """(path, owner role) of each project-planning deliverable kind, from the validated brief and the recipe."""
    recipe = work_recipes.get_recipe(brief['recipe']['recipe_id'])
    owners = {(item['path_template'].replace('{task_id}', task), item['kind']): item['owner_role']
              for item in recipe['deliverables'] if item['required']}
    targets = {}
    for item in brief['deliverables']:
        path = Path(item['path'].replace('\\', '/')).as_posix()
        targets[item['kind']] = (path, owners.get((path, item['kind'])))
    if (len(brief['deliverables']) != len(FINALIZE_KINDS) or set(targets) != set(FINALIZE_KINDS)
            or any(owner is None for _path, owner in targets.values())):
        fail(FINALIZE_DELIVERABLES.format(found='、'.join(f'{item["kind"]}：{item["path"]}' for item in brief['deliverables'])))
    return targets


def _registered_as(state, item):
    container = state.get('artifacts', {}).get(item['path'])
    record = container.get('current') if isinstance(container, dict) else None
    return isinstance(record, dict) and all(record.get(key) == item[key] for key in ('kind', 'role', 'revision', 'sha256'))


def _same_bytes(target, item):
    """The deliverable file already holds exactly these bytes (False when it is absent or not a regular file)."""
    try:
        return target.is_file() and target.read_bytes() == item['raw']
    except OSError as exc:
        fail(FINALIZE_FILE_UNAVAILABLE.format(path=item['path'], error=type(exc).__name__))


def _check_target_file(root, state, item):
    """A deliverable path holding a file the ledger does not know is never overwritten (unless it has the same bytes)."""
    target = regular_project_path(root, item['path'])
    if not target.exists():
        return
    if item['path'] in state.get('artifacts', {}) and target.is_file():
        return  # registered and verified against the ledger by ledger_for: a new revision replaces it
    if not _same_bytes(target, item):
        fail(FINALIZE_UNREGISTERED_FILE.format(path=item['path']))


def finalize(project, task='PLAN', *, source_ref):
    """planning-finalize (D-09): build and register the project-planning deliverables from the current plan version.

    Readiness is planning.status's (a confirmed requirement list whose keys are approved／dynamic, an ACTIVE PLAN). The
    canon snapshot only binds the state ledger (facts stay empty: plan decisions are not canon); the planning contract
    and the report copy what the plan records. The same plan version and source_ref replay idempotently; a newer plan
    version (or another source_ref) registers new revisions. No handoff is recorded and the PLAN is not completed.
    """
    if not text(source_ref):
        fail(FINALIZE_SOURCE_REQUIRED)
    with task_write_lock(project, task):
        ledger, state = ledger_for(project, task)
        root = ledger.project_root
        _check_source_ref(root, source_ref, use='planning.finalize source_ref')
        try:
            brief = ledger._validated_task_brief(state)
        except StudioCoreError as exc:
            raise StudioCoreError(FINALIZE_BRIEF_INVALID.format(details=exc), code=exc.code) from exc
        targets = _finalize_targets(task, brief)
        overview = status(project, task)
        versions = versions_of(ledger, state)
        config = read_object(root / 'novel.project.json')
        state_path, book_state = studio_ledger(root, config)
        if type(book_state.get('version')) is not int or book_state['version'] < 0:
            fail(LEDGER_NOT_STUDIO.format(path=config['paths']['stateLedger']))
        topics = catalog()['items']
        labels = {item['key']: item['label'] for item in topics}
        list_candidates = 'authorSources' not in config
        plan_path = overview['plan_path']
        contract, decisions, kept = _planning_contract(
            task, versions, labels, [item['key'] for item in topics], source_ref=source_ref, plan_path=plan_path,
            list_candidates=list_candidates, memory=ledger.reservation_memory(state, PLANNING_KIND))
        report = _planning_report(task, versions, labels, topics, decisions, contract, kept, source_ref=source_ref,
                                  plan_path=plan_path, plan_sha256=sha256_file(confined(root, plan_path)),
                                  list_candidates=list_candidates)
        payloads = {'canon-snapshot': _json_bytes({'state_sha256': sha256_file(state_path),
                                                   'state_version': book_state['version'], 'facts': []}),
                    'planning-contract': _json_bytes(contract), 'other': report.encode('utf-8')}
        items = []
        for kind in FINALIZE_KINDS:
            path, role = targets[kind]
            raw = payloads[kind]
            sha = hashlib.sha256(raw).hexdigest()
            items.append({'path': path, 'kind': kind, 'role': role, 'revision': f'planning-v{versions[-1]["version"]}-{sha[:12]}',
                          'sha256': sha, 'raw': raw})
        idempotent = all(_registered_as(state, item) for item in items)
        if idempotent:
            for item in items:
                item['registered'] = 'idempotent'
        else:
            if not overview['ready_for_scene_planning']:
                fail(FINALIZE_NOT_READY.format(blockers='；'.join(overview['readiness_report']['blockers'])))
            # Every rule record-artifact applies (owners, contract content, 「作者保留」 memory, excluded sources) runs on
            # all three payloads before anything is written.
            for item in items:
                _check_target_file(root, state, item)
                try:
                    ledger.check_contract_candidate(item['path'], kind=item['kind'], role=item['role'],
                                                    revision=item['revision'], raw=item['raw'])
                except StudioCoreError as exc:
                    raise StudioCoreError(FINALIZE_REGISTRATION_REFUSED.format(details=exc), code=exc.code) from exc
            for item in items:
                target = regular_project_path(root, item['path'])
                if not _same_bytes(target, item):
                    try:
                        _write_bytes(target, item['raw'])
                    except OSError as exc:
                        fail(FINALIZE_FILE_UNAVAILABLE.format(path=item['path'], error=type(exc).__name__))
                try:
                    recorded = ledger.record_artifact(item['path'], kind=item['kind'], role=item['role'],
                                                      revision=item['revision'])
                except StudioCoreError as exc:
                    raise StudioCoreError(FINALIZE_REGISTRATION_REFUSED.format(details=exc), code=exc.code) from exc
                item['registered'] = 'idempotent' if recorded['idempotent'] else 'new'
        lifecycle = ledger.load(create=False)['status']
    warnings = []
    if kept:
        warnings.append(FINALIZE_KEPT_WARNING.format(fields='、'.join(kept[:12])))
    if not list_candidates:
        warnings.append(FINALIZE_AUTHOR_SOURCES_NOTE)
    return {
        'task': task, 'task_revision': 'planning-1', 'version': versions[-1]['version'], 'plan_path': plan_path,
        'idempotent': idempotent,
        'deliverables': [{key: item[key] for key in ('path', 'kind', 'role', 'revision', 'sha256', 'registered')} for item in items],
        'author_reserved': {'fields': author_reserved.reserved_fields(PLANNING_KIND, contract),
                            'kept_from_earlier_records': kept,
                            'resolved': [dict(item) for item in contract.get('author_resolutions', [])],
                            'evidence': 'caller-recorded-not-independent-human-verification'},
        'candidates_from_decisions': list_candidates,
        'lifecycle': lifecycle,
        'next_steps': list(FINALIZE_NEXT_STEPS) if lifecycle == 'ACTIVE' else [lifecycle_blocker(lifecycle)],
        'handoff_recorded': False, 'task_completed': False, 'prose_authorized': False, 'canon_changed': False,
        'warnings': warnings,
        'evidence': 'recorded-source-references; not-independent-human-verification',
    }

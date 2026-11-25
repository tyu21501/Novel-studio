"""正式正文呼叫前的企劃／目前狀態檢查；無模型與外部 I/O。

場景任務以 story-contract.json 為場景契約。文案任務（書名簡介、投稿摘要、宣傳文案：任務簡報的交付含
spoiler-boundary 而沒有 story-contract）以 spoiler-boundary.json 為劇透邊界：生成請求的 story_path 沿用原鍵名
指向已登錄的劇透邊界，不使用場景研究規則、語義選用、敘事切片或回饋（SPEC §3.8）。

兩種任務都在準備前核對「作者保留」（SPEC §3.7a）：使用中的契約、本任務的保留記憶、文風契約與接入收據、
企劃決策值、明示引用的企劃契約，以及作者排除的來源（§2.4）。作者決定與來源定位都是呼叫端記錄
（caller-recorded-not-independent-human-verification），不是獨立的人工驗證。
"""
from __future__ import annotations

import hashlib
import json
import re
import runpy
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from runtime.studio import author_reserved
from runtime.studio.research_rules import digest, select_rules, strings, text
from runtime.studio.studio_core import (
    StudioCoreError, TaskStateLedger, artifact_kind_owners, confined, lenient_workspace_citation, sha256_file,
    validate_spoiler_boundary, validate_story_contract, validate_task_brief, workspace_citation,
)

# Full versioned state is larger than a scene request. Match the per-file
# checkpoint budget; this never increases the model context or drops facts.
STATE_LEDGER_MAX_BYTES = 32 * 1024 * 1024

BRIEF_NOT_READY = '必要正文生成權限或任務契約未就緒'
SCENE_CONTRACT_KIND = 'story-contract'
COPY_CONTRACT_KIND = 'spoiler-boundary'
PLANNING_CONTRACT_KIND = 'planning-contract'
# Request keys that bind scene research, semantic selection, narrative slices or feedback to a scene contract; a copy
# task has none, so it may not carry them (narrative_context and rules_path only when non-null).
COPY_REFUSED_KEYS = ('narrative_context', 'native_selection', 'semantic_assessment', 'research_application',
                     'manual_research_application', 'feedback_history', 'rules_path')
COPY_NULLABLE_KEYS = frozenset({'narrative_context', 'rules_path'})
COPY_REFUSAL = '文案任務不使用場景研究規則、語義選用、敘事切片或回饋：請移除 {key}'
COPY_STORY_PATH = ('文案任務的 story_path 必須指向本任務已登錄的 spoiler-boundary.json（劇透邊界；請求鍵名沿用 story_path），'
                   '不可指向 story-contract.json 或其他產物')
COPY_RULE_STATUS = 'not-applicable-copy-task'
RESERVED_FIELDS_BLOCK = '作者保留欄位尚未由作者決定，不能生成正文：{fields}'
RESERVED_FIELDS_NEXT = '請由作者決定後填入，並在 author_resolutions 記錄作者決定（field 與 source_ref），以新的修訂號重新登錄'
MALFORMED_MARKER_HINT = '只能寫「作者保留」或「作者保留：說明」；' + author_reserved.MALFORMED_REPHRASE_HINT
# ADST-05: ordinary writingContract text (for example a hardRules copyright notice) that contains the four characters.
WRITING_REPHRASE_HINT = author_reserved.WRITING_REPHRASE_HINT
_SHOW_LIMIT = 200


@lru_cache(maxsize=1)
def state_support():
    # Execute only the repository's fixed read-only support module, never input paths.
    path = Path(__file__).resolve().parents[2] / 'engine/verified-core/scripts/project_state.py'
    return runpy.run_path(str(path), run_name='_novel_state_support')


def fail(message: str) -> None:
    raise StudioCoreError(message, code='GENERATION_BLOCKED')


def read_object_snapshot(path: Path, *, max_bytes=2_000_000):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > max_bytes:
        fail('缺少有界的 JSON 輸入檔')
    try:
        with path.open('rb') as stream:
            raw = stream.read(max_bytes + 1)
        if len(raw) > max_bytes:
            fail('JSON 輸入在讀取期間超過容量')
        value = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError, RecursionError) as exc:
        raise StudioCoreError('生成輸入 JSON 無法讀取', code='GENERATION_BLOCKED') from exc
    if not isinstance(value, dict):
        fail('生成輸入必須是 JSON 物件')
    return value, hashlib.sha256(raw).hexdigest()


def read_object(path: Path, *, max_bytes=2_000_000) -> dict[str, Any]:
    return read_object_snapshot(path, max_bytes=max_bytes)[0]


def read_state_object(path: Path) -> dict[str, Any]:
    return read_object(path, max_bytes=STATE_LEDGER_MAX_BYTES)


def read_state_snapshot(path: Path):
    return read_object_snapshot(path, max_bytes=STATE_LEDGER_MAX_BYTES)


def validate_prompt_budget(prompt, request):
    """完整序列化與 token 預算共用檢查；宿主須在提交回饋前呼叫。"""
    budget_plan = None
    if 'execution' in request:
        from runtime.studio.execution_policy import plan_context
        budget_plan = plan_context(prompt, request['execution'])
        if budget_plan['status'] == 'blocked':
            fail('token 預算阻擋：' + ', '.join(budget_plan['blockers']))
    encoded = json.dumps(prompt, ensure_ascii=False, sort_keys=True)
    if len(encoded) > request['context_max_chars']:
        fail('必要場景／狀態超出 context_max_chars；請縮小場景切片，不能靜默截斷必要設定')
    return encoded, budget_plan


# ---------------------------------------------------------------------------
# 文案任務


def is_copy_brief(brief: Any) -> bool:
    """文案任務：任務簡報的交付含 spoiler-boundary 而沒有 story-contract（不論是否綁定配方）。"""
    deliverables = brief.get('deliverables') if isinstance(brief, dict) else None
    if not isinstance(deliverables, list):
        return False
    kinds = {item.get('kind') for item in deliverables if isinstance(item, dict)}
    return COPY_CONTRACT_KIND in kinds and SCENE_CONTRACT_KIND not in kinds


def registered_copy_task(ledger: TaskStateLedger, state: dict[str, Any] | None = None) -> bool:
    """唯讀：目前任務已登錄（位元組與帳本相符）的任務簡報是否宣告文案任務。

    讀不到帳本或簡報時回傳 False，由呼叫端原本的檢查以各自的訊息拒絕；本函式不寫入任何檔案。
    """
    try:
        if state is None:
            state = ledger.load(create=False)
        relative = f'.studio-work/{ledger.task_id}/task-brief.json'
        artifacts = state.get('artifacts') if isinstance(state, dict) else None
        container = artifacts.get(relative) if isinstance(artifacts, dict) else None
        record = container.get('current') if isinstance(container, dict) else None
        if not isinstance(record, dict) or record.get('kind') != 'task-brief':
            return False
        brief, actual = read_object_snapshot(confined(ledger.project_root, relative))
    except (StudioCoreError, OSError):
        return False
    return actual == record.get('sha256') and is_copy_brief(brief)


def refuse_copy_request_keys(request: dict[str, Any]) -> None:
    """文案任務在讀取任何契約前拒絕場景專用的請求鍵（SPEC §3.8）。"""
    for key in COPY_REFUSED_KEYS:
        if key in request and (key not in COPY_NULLABLE_KEYS or request[key] is not None):
            fail(COPY_REFUSAL.format(key=key))


def _shown_revision(bound: Any) -> tuple[str, bool]:
    relabel = isinstance(bound, str) and bool(bound.strip())
    if bound is None:
        shown = '空值'
    elif isinstance(bound, str):
        shown = f'「{bound}」' if relabel else '空字串'
    else:
        shown = '非字串值 ' + json.dumps(bound, ensure_ascii=False)
    return shown, relabel


def _scene_revision_message(bound: Any, revision: str) -> str:
    shown, relabel = _shown_revision(bound)
    message = ('場景契約修訂未綁定目前任務：task-brief.json 的 contract_revisions.story 是' + shown
               + f'，story-contract.json 的 revision 是「{revision}」；已寫入的簡報不能覆寫，'
               + f'請用新的任務 ID 重建簡報，以 --story-revision（MCP 為 story_revision）帶入「{revision}」，'
               + '再於新任務工作區重建並登錄 story-contract.json（task_id 改為新任務 ID）、canon-snapshot.json '
               + '與 generation-request.json（其中 story_path、canon_path 與非 null 的 rules_path 都要指向新任務工作區，'
               + 'rules_path 指到的研究檔也要在新任務重新登錄）')
    if relabel:
        message += (f'。若 story-contract.json 的內容正是本任務規劃時的版本、只是 revision 標錯，'
                    f'也可以把 revision 改回「{bound}」，以新的登錄修訂版重新登錄')
    return message


def _copy_revision_message(bound: Any, revision: str) -> str:
    shown, relabel = _shown_revision(bound)
    message = ('劇透邊界修訂未綁定目前任務：文案任務以 task-brief.json 的 contract_revisions.story 綁定 spoiler-boundary.json，'
               + '目前 contract_revisions.story 是' + shown
               + f'，spoiler-boundary.json 的 revision 是「{revision}」；已寫入的簡報不能覆寫，'
               + f'請用新的任務 ID 重建簡報，以 --story-revision（MCP 為 story_revision）帶入「{revision}」，'
               + '再於新任務工作區重建並登錄 spoiler-boundary.json（task_id 改為新任務 ID）、canon-snapshot.json '
               + '與 generation-request.json（其中 story_path 指向新任務的 spoiler-boundary.json，canon_path 也要指向新任務工作區）')
    if relabel:
        message += (f'。若 spoiler-boundary.json 的內容正是本任務規劃時的版本、只是 revision 標錯，'
                    f'也可以把 revision 改回「{bound}」，以新的登錄修訂版重新登錄')
    return message


def contract_owner_roles(brief: dict[str, Any], kind: str) -> set[str]:
    """契約的登錄角色：綁定配方時取配方交付的 owner_role，未綁定時用種類的負責角色（劇透邊界為 story-architect）。"""
    owners = artifact_kind_owners(kind)
    roles: set[str] = set()
    recipe = brief.get('recipe')
    if isinstance(recipe, dict):
        from runtime.studio.work_recipes import get_recipe
        try:
            definition = get_recipe(recipe.get('recipe_id'))
        except StudioCoreError:
            definition = None
        if definition is not None:
            roles = {item['owner_role'] for item in definition['deliverables'] if item['kind'] == kind}
    if not roles:
        roles = set(owners) if owners else {'story-architect'}
    elif owners is not None:
        roles &= set(owners)
    return roles


# ---------------------------------------------------------------------------
# 「作者保留」（SPEC §3.7a）


def _short(value: Any) -> str:
    if not isinstance(value, str):
        return f'<{type(value).__name__}>'
    return value if len(value) <= _SHOW_LIMIT else value[:_SHOW_LIMIT] + '…'


def _marker_flags(value: Any) -> tuple[bool, bool]:
    """(canonical, malformed)：value 內任一字串是否為標準／不正確的作者保留寫法；鍵名提及或過深都算不正確。"""
    return author_reserved.marker_flags(value)


def decision_marker_problems(decisions: Iterable[Any]) -> tuple[bool, list[str], list[str]]:
    """(invalid, malformed, undecided)：是否有決策缺少 key/value/status/approval_ref；值或授權定位以不正確寫法提及
    作者保留的決策鍵；值是作者保留、狀態卻是核准／動態的決策鍵。生成前檢查與 planning-status 共用，所以
    「可開寫」不會和 planning-scene 的拒絕不一致（DOCREG-02）。
    """
    from runtime.studio.scene_feedback import ACTIVE_DECISIONS
    invalid = False
    malformed: list[str] = []
    undecided: list[str] = []
    for decision in decisions:
        if not isinstance(decision, dict) or not {'key', 'value', 'status', 'approval_ref'} <= set(decision):
            invalid = True
            continue
        canonical, wrong = _marker_flags(decision['value'])
        if wrong or author_reserved.mentions(decision['approval_ref']):
            malformed.append(_short(decision['key']))
        elif canonical and isinstance(decision['status'], str) and decision['status'] in ACTIVE_DECISIONS:
            undecided.append(_short(decision['key']))
    return invalid, malformed, undecided


def check_decision_markers(decisions: Iterable[dict[str, Any]]) -> None:
    """核准／動態決策的值不可是作者保留；任何決策值或授權定位都不可用不正確的寫法提及作者保留。"""
    invalid, malformed, undecided = decision_marker_problems(decisions)
    if invalid:
        fail('企劃決策須含 key/value/status/approval_ref')
    if malformed:
        fail(f'企劃決策的作者保留標記格式不正確（{MALFORMED_MARKER_HINT}；授權定位不可寫作者保留）：' + '、'.join(malformed))
    if undecided:
        fail('核准／動態企劃決策的值是作者保留，表示作者尚未決定，不能生成正文：' + '、'.join(undecided)
             + '；請改用 pending 或 candidate，或由作者決定後以實際授權定位保存')


def check_contract_markers(kind: str, contract: dict[str, Any], label: str) -> None:
    """使用中的契約不可有作者保留欄位，也不可在任何位置以不正確的寫法提及作者保留（縱深防護）。"""
    try:
        fields = author_reserved.reserved_fields(kind, contract)
    except StudioCoreError as exc:
        fail(f'{label} 無法完成作者保留檢查：{exc}')
    if fields:
        fail(RESERVED_FIELDS_BLOCK.format(fields='、'.join(fields)) + f'（{label}）；' + RESERVED_FIELDS_NEXT)
    if author_reserved.contains_malformed_marker(contract):
        fail(f'{label} 含格式不正確的作者保留標記（{MALFORMED_MARKER_HINT}）')


def check_reservation_memory(ledger: TaskStateLedger, state: dict[str, Any], kind: str, contract: dict[str, Any],
                             label: str) -> None:
    """使用中的契約須滿足本任務（含輸入引用的舊契約）的保留記憶：曾保留的欄位必須仍保留或有作者決定。

    例如先在另一路徑登錄已填寫的契約、再登錄保留版本時，生成請求不能改指已填寫的那份（INT-01）。
    """
    try:
        memory = ledger.reservation_memory(state, kind)
        issues = author_reserved.check_transition(kind, contract, memory.reserved, memory.resolved)
    except StudioCoreError as exc:
        fail(f'無法核對本任務的作者保留紀錄（{exc.code}）：{exc}')
    blocking = [message for code, message in issues if code != author_reserved.NOTHING_TO_RESOLVE]
    if blocking:
        fail(f'{label} 不符合本任務的作者保留紀錄（本任務其他登錄或輸入引用的舊契約曾標記作者保留）：' + '；'.join(blocking))


def check_writing_contract(ledger: TaskStateLedger, config: dict[str, Any]) -> None:
    """文風契約（writingContract）不可有作者保留欄位；接入時保留的欄位改成其他值時必須有作者決定紀錄。

    作者決定紀錄本身格式不正確（例如 field 沒有以 writingContract. 開頭）時先回報該錯誤，
    否則使用者只會看到「沒有作者決定紀錄」而找不到原因（COMPAT-10）。一般文字提及作者保留（例如 hardRules 的
    「版權聲明：作者保留所有權利」）時，訊息只提示文風契約專用的改寫措辭（ADST-05；不再另接通用提示，N5）。
    """
    report = ledger.writing_contract_reservations(config)
    writing = config.get('writingContract')
    mentioned = author_reserved.contains_malformed_marker(writing)
    if report['reserved']:
        fail('文風契約（novel.project.json 的 writingContract）仍有作者保留欄位，不能生成正文：'
             + '、'.join(report['reserved'][:12])
             + '；請由作者決定後修改設定，並在 writingContract.authorResolutions 記錄作者決定（field 與 source_ref）')
    if report['marker_errors']:
        fail('文風契約的作者保留標記或作者決定紀錄不正確：'
             + '；'.join(author_reserved.writing_rephrase_messages(report['marker_errors'][:4], writing)))
    if report['unrecorded_adoption_fields']:
        fail('接入時保留的文風欄位已不再是作者保留，但 writingContract.authorResolutions 沒有作者決定紀錄：'
             + '、'.join(report['unrecorded_adoption_fields'][:12])
             + '；請記錄作者決定（field 與 source_ref）後再生成')
    if report['errors']:
        fail('無法核對文風契約的作者保留紀錄：' + '；'.join(f"{item['message']}（{item['code']}）" for item in report['errors'][:2]))
    if mentioned:
        fail('文風契約含格式不正確的作者保留標記（只能寫「作者保留」或「作者保留：說明」）；' + WRITING_REPHRASE_HINT)


def check_excluded_references(root: Path, config: dict[str, Any], groups: Iterable[tuple[str, Iterable[Any]]]) -> None:
    """作者排除的來源不能作為生成依據（SPEC §2.4）；沒有 authorSources 時不檢查，沒有引用時不讀主檔。"""
    from runtime.studio import author_sources
    for use, refs in groups:
        values = [ref for ref in refs if isinstance(ref, str) and ref.strip()]
        if not values:
            continue
        try:
            author_sources.check_references(root, config, values, use=use)
        except StudioCoreError as exc:
            fail(f'{use}：{exc}（{exc.code}）')


def _workspace_reference(root: Path, reference: Any) -> tuple[str, str, str | None, str | None] | None:
    """A citation of a file under `.studio-work/<task>/` in any accepted spelling → (專案相對路徑, 任務, fragment, pin)；
    其他引用回傳 None（共用 studio_core.workspace_citation，與作者保留紀錄的沿用規則一致）。"""
    return workspace_citation(root, reference)


def _ledger_entry_exists(container: Any) -> bool:
    """帳本中這個路徑有登錄紀錄（目前紀錄或歷史）；沒有時才嘗試寬鬆讀法。"""
    return isinstance(container, dict) and (isinstance(container.get('current'), dict) or bool(container.get('history')))


def _ever_planning_contract(container: Any) -> bool:
    """這個路徑目前或曾經以 planning-contract 登錄；歷史格式不正確時無法判斷，視同曾是（由後續檢查以格式錯誤阻擋）。"""
    if not isinstance(container, dict):
        return False
    record = container.get('current')
    if isinstance(record, dict) and record.get('kind') == PLANNING_CONTRACT_KIND:
        return True
    history = container.get('history', [])
    if not isinstance(history, list):
        return True
    return any(isinstance(item, dict) and item.get('kind') == PLANNING_CONTRACT_KIND for item in history)


def check_cited_planning_contracts(ledger: TaskStateLedger, state: dict[str, Any], references: Iterable[Any]) -> None:
    """明示引用的企劃契約（SPEC D3）：引用大綱單元（#unit_id）時看該單元，引用整份時看全部欄位；
    有作者保留欄位、未登錄、已漂移或找不到唯一單元都阻擋。沒有引用的企劃契約不影響生成。

    企劃契約的保留記憶以任務為單位（SPEC §2.2）：被引用的契約也要符合所屬任務的保留記憶，記憶由該任務自己的
    帳本規則建立（TaskStateLedger.reservation_memory，含該任務簡報輸入引用的舊契約）。所以同一任務另一份契約
    把欄位標記為作者保留、被引用的較早版本卻已填寫且沒有作者決定時，也會阻擋（RESERVED-01）。
    曾以 planning-contract 登錄、之後改登錄為其他種類的檔案也阻擋（RSV3-01）；未登錄的檔名只要含 planning-contract
    （例如 `planning-contract.json@v2`、`planning-contract.json?unit=U2` 這類寫錯的引用）也阻擋（RSV3-04）。
    寫錯的引用（非雜湊的 `@…`、`?…` 查詢、結尾句點、`%23U2` 這類百分比編碼的 `#`）先以
    studio_core.lenient_workspace_citation 寬鬆讀一次：原路徑沒有登錄紀錄、讀出的路徑在所屬任務的帳本中目前或曾經是
    企劃契約時，就依讀出的引用核對（釘選、單元、契約本身的作者保留欄位與所屬任務的保留記憶），不論檔名（N1）；
    其他未登錄的引用維持原規則。同一次檢查中，每個所屬任務的帳本與保留記憶只讀取、計算一次。
    """
    root = ledger.project_root
    owners: dict[str, Any] = {ledger.task_id: state}
    memories: dict[str, Any] = {}

    def entry(task_id: str, path: str, reference: str) -> Any:
        if task_id not in owners:
            try:
                owners[task_id] = ledger._other_task_state(task_id)
            except StudioCoreError as exc:
                fail(f'引用的企劃契約所屬任務帳本無法讀取：{_short(reference)}：{exc}')
        artifacts = owners[task_id].get('artifacts') if isinstance(owners[task_id], dict) else None
        return artifacts.get(path) if isinstance(artifacts, dict) else None

    for reference in dict.fromkeys(ref for ref in references if isinstance(ref, str)):
        target = _workspace_reference(root, reference)
        if target is None:
            continue
        normalized, task_id, fragment, pin = target
        container = entry(task_id, normalized, reference)
        shown = _short(reference)
        if not _ledger_entry_exists(container):
            lenient = lenient_workspace_citation(root, reference)
            if lenient is not None:
                alternative = entry(lenient[1], lenient[0], reference)
                if _ever_planning_contract(alternative):
                    normalized, task_id, fragment, pin = lenient
                    container = alternative
                    read_as = normalized + (f'@{pin}' if pin else '') + (f'#{fragment}' if fragment is not None else '')
                    shown += f'（寫法不標準，依 {_short(read_as)} 核對）'
        owner_state = owners[task_id]
        record = container.get('current') if isinstance(container, dict) else None
        if not isinstance(record, dict) or record.get('kind') != PLANNING_CONTRACT_KIND:
            history = container.get('history', []) if isinstance(container, dict) else []
            if not isinstance(history, list):
                fail(f'引用的檔案的帳本紀錄格式不正確（history 不是陣列），無法核對作者保留欄位：{shown}')
            if any(isinstance(item, dict) and item.get('kind') == PLANNING_CONTRACT_KIND for item in history):
                current_kind = record.get('kind') if isinstance(record, dict) else None
                fail(f'引用的檔案曾以 planning-contract 登錄、目前登錄為 {_short(str(current_kind))}，無法核對作者保留欄位；'
                     f'請引用目前登錄的企劃契約：{shown}')
            name = PurePosixPath(normalized).name.casefold()
            if (name.startswith(PLANNING_CONTRACT_KIND) and name.endswith('.json')) or (
                    record is None and PLANNING_CONTRACT_KIND in name):
                fail(f'引用的企劃契約未以 planning-contract 登錄，無法核對作者保留欄位：{shown}')
            continue
        payload = ledger._registered_contract_payload(record, PLANNING_CONTRACT_KIND)
        recorded = record.get('sha256')
        if payload is None or (pin is not None and not (isinstance(recorded, str) and recorded.casefold().startswith(pin))):
            fail(f'引用的企劃契約與登錄雜湊不符（已漂移或引用了其他版本）：{shown}')
        try:
            if fragment is None:
                fields = author_reserved.reserved_fields(PLANNING_CONTRACT_KIND, payload)
            else:
                fields = author_reserved.unit_reserved_fields(payload, fragment)
        except StudioCoreError as exc:
            fail(f'引用的企劃契約無法完成作者保留檢查：{shown}：{exc}')
        if fields is None:
            fail(f'引用的企劃契約沒有唯一的大綱單元「{_short(fragment)}」：{shown}；'
                 '請以 #<unit_id> 指明單元，或不加 # 引用整份契約')
        if fields:
            fail(RESERVED_FIELDS_BLOCK.format(fields='、'.join(fields)) + f'（引用的企劃契約 {shown}）；'
                 + '請由作者決定後在企劃契約的 author_resolutions 記錄並重新登錄，或只引用已決定的大綱單元')
        check_cited_contract_memory(ledger, task_id, owner_state, payload, fragment, shown, memories=memories)


def check_cited_contract_memory(ledger: TaskStateLedger, task_id: str, owner_state: dict[str, Any],
                                payload: dict[str, Any], fragment: str | None, shown: str, *,
                                memories: dict[str, Any] | None = None) -> None:
    """被引用的企劃契約須符合所屬任務的保留記憶（RESERVED-01）；引用大綱單元時只看該單元底下記住的欄位。

    記憶沿用所屬任務的 TaskStateLedger.reservation_memory（含該任務簡報輸入引用的舊契約），比對沿用登錄規則
    author_reserved.check_transition；「沒有可記錄的決定」只與登錄有關，不阻擋生成（同 check_reservation_memory）。
    `memories` 是同一次檢查的記憶快取（任務代號 → 記憶），同一大綱的多個 #unit 引用只走一次引用鏈。
    `shown` 是訊息中顯示的引用（已截短；寬鬆讀法另附讀出的引用）。
    """
    try:
        memory = memories.get(task_id) if memories is not None else None
        if memory is None:
            memory = ledger.task_reservation_memory(task_id, owner_state, PLANNING_CONTRACT_KIND)
            if memories is not None:
                memories[task_id] = memory
        remembered: Iterable[str] = memory.reserved
        if fragment is not None:
            prefix = author_reserved.unit_prefix(fragment) + '.'
            remembered = [path for path in memory.reserved if path.startswith(prefix)]
        issues = author_reserved.check_transition(PLANNING_CONTRACT_KIND, payload, remembered, memory.resolved)
    except StudioCoreError as exc:
        fail(f'引用的企劃契約所屬任務的作者保留紀錄無法核對：{shown}：{exc}（{exc.code}）')
    blocking = [message for code, message in issues if code != author_reserved.NOTHING_TO_RESOLVE]
    if blocking:
        fail(f'引用的企劃契約 {shown} 不符合所屬任務 {_short(task_id)} 的作者保留紀錄：'
             '該任務的其他企劃契約（或其輸入引用的舊契約）把下列欄位標記為作者保留，這份契約卻沒有對應的作者決定，'
             '不能生成正文：' + '；'.join(blocking)
             + '；請改為引用已在 author_resolutions 記錄作者決定（field 與 source_ref）的企劃契約版本，或只引用已決定的大綱單元')


def _contract_resolution_refs(contract: dict[str, Any]) -> list[Any]:
    entries = contract.get(author_reserved.RESOLUTIONS_KEY)
    return [entry.get('source_ref') for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _input_references(brief: dict[str, Any]) -> list[str]:
    refs = brief.get('input_refs')
    if not isinstance(refs, list):
        return []
    return [item['reference'] for item in refs if isinstance(item, dict) and isinstance(item.get('reference'), str)]


def first_scene_checks(plan_ledger: TaskStateLedger, plan_state: dict[str, Any], *, story: dict[str, Any],
                       decisions: list[dict[str, Any]], input_refs: list[str], config: dict[str, Any]) -> None:
    """planning-scene 建立場景任務前的作者保留與排除來源檢查（SPEC §3.7b），避免留下無法生成的孤兒任務。

    與 prepare 用同一組規則。新任務本身還沒有紀錄，它的保留記憶只來自即將寫入的簡報輸入引用（input_refs，例如
    notes.source_ref 引用另一任務的故事契約）：先以 TaskStateLedger.task_reservation_memory 的同一套帶入規則算出
    這份記憶，再套用登錄規則第 1–3 條，所以登錄時才會出現的拒絕在任務建立前就出現（RSV3-05）。作者來源設定
    有問題時比照契約登錄一律拒絕（AUTHOR_SOURCES_INVALID）。
    """
    from runtime.studio import author_sources
    try:
        author_sources.require_author_sources(plan_ledger.project_root, config)
    except StudioCoreError as exc:
        fail(f'作者來源設定有問題，無法核對排除來源：{exc}（{exc.code}）')
    check_decision_markers(decisions)
    check_contract_markers(SCENE_CONTRACT_KIND, story, 'story-contract.json')
    try:
        memory = plan_ledger.task_reservation_memory(str(story.get('task_id')), {'artifacts': {}}, SCENE_CONTRACT_KIND,
                                                     references=list(input_refs))
    except StudioCoreError as exc:
        fail(f'無法核對簡報輸入引用的舊契約的作者保留紀錄（{exc.code}）：{exc}')
    issues = author_reserved.check_transition(SCENE_CONTRACT_KIND, story, memory.reserved, memory.resolved)
    if issues:
        fail('首場契約的作者決定紀錄無法登錄：' + '；'.join(message for _code, message in issues))
    check_cited_planning_contracts(plan_ledger, plan_state, [*story.get('research_refs', []), *input_refs])
    check_writing_contract(plan_ledger, config)
    check_excluded_references(plan_ledger.project_root, config, (
        ('企劃決策授權定位（approval_ref）', [decision['approval_ref'] for decision in decisions]),
        ('故事契約研究引用（research_refs）', story.get('research_refs', [])),
        ('故事契約作者決定定位（author_resolutions source_ref）', _contract_resolution_refs(story)),
        ('任務簡報輸入引用（input_refs）', input_refs),
    ))


# ---------------------------------------------------------------------------


def prepare(project: Path, task: str, task_revision: str, request_path: Path, task_input: str = '') -> dict[str, Any]:
    ledger = TaskStateLedger(project, task, 'drafting', task_revision)
    state = ledger.load(create=False)
    if state['status'] != 'ACTIVE' or not ledger.verify_artifact_ledger(state)['ok']:
        fail('任務不是 ACTIVE 或登錄產物已漂移')
    root = ledger.project_root
    prefix = f'.studio-work/{task}/'

    def registered(relative: str, kind: str) -> tuple[dict[str, Any], str]:
        if not isinstance(relative, str) or not relative.startswith(prefix):
            fail('生成輸入必須在目前任務工作區')
        path = confined(root, relative)
        record = state['artifacts'].get(relative, {}).get('current', {})
        if record.get('kind') != kind or not path.is_file():
            fail('輸入未依正確種類及目前位元組登錄')
        value, actual_hash = read_object_snapshot(path)
        if actual_hash != record.get('sha256'):
            fail('輸入位元組與登錄 hash 不符')
        return value, actual_hash

    brief, brief_hash = registered(prefix + 'task-brief.json', 'task-brief')
    brief_check = validate_task_brief(brief)
    if not brief_check.ok:
        # The reason (role-card drift, recipe update guidance, …) reaches CLI, MCP, workbench and assist-scene users.
        fail(BRIEF_NOT_READY + '：' + '；'.join(brief_check.errors[:8]))
    if brief['permissions'].get('create_prose') is not True:
        fail(BRIEF_NOT_READY + '：任務簡報未授權正文生成（permissions.create_prose 不是 true）')
    copy = is_copy_brief(brief)
    contract_kind = COPY_CONTRACT_KIND if copy else SCENE_CONTRACT_KIND
    request_relative = request_path.as_posix() if not request_path.is_absolute() else str(request_path.relative_to(root)) if request_path.is_relative_to(root) else ''
    request, request_hash = registered(request_relative, 'tool-report')
    expected = {'schema_version', 'required_decisions', 'decisions', 'conflicts', 'story_path', 'canon_path', 'rules_path', 'preferences', 'preference_approval_ref', 'recent_rule_ids', 'rule_limit', 'rule_max_chars', 'context_max_chars'}
    if not expected <= set(request) or not set(request) <= expected | {'native_selection', 'feedback_history', 'execution', 'memory_refs', 'semantic_assessment', 'revision_strategy', 'planning_source', 'narrative_context', 'research_application', 'manual_research_application'} or type(request['schema_version']) is not int or request['schema_version'] != 1:
        fail('生成請求欄位或版本錯誤')
    if copy:
        refuse_copy_request_keys(request)
    if 'research_application' in request and not isinstance(request['research_application'], dict):
        fail('新版研究適用性不能用 null 或空標記冒充已評估')
    if 'manual_research_application' in request and not isinstance(request['manual_research_application'], dict):
        fail('手動研究適用性不能用 null 或空標記冒充已評估')
    if 'planning_source' in request:
        from runtime.studio.planning import validate_source
        validate_source(root, request['planning_source'])
    if not strings(request['required_decisions']) or not request['required_decisions'] or not isinstance(request['decisions'], list):
        fail('須明列目前場景的必要企劃決策')
    if not isinstance(request['conflicts'], list) or request['conflicts']:
        fail('尚有未解設定衝突')
    if type(request['context_max_chars']) is not int or not 1 <= request['context_max_chars'] <= (2_000_000 if 'execution' in request else 50000):
        fail('context_max_chars 超出安全上限；提高 50000 限制須搭配 execution token 預算')
    from runtime.studio.scene_feedback import ACTIVE_DECISIONS, DECISION_STATUSES, check_feedback_lineage
    check_feedback_lineage(ledger, request, request_hash)
    decisions = {}
    for decision in request['decisions']:
        if not isinstance(decision, dict) or set(decision) != {'key', 'value', 'status', 'approval_ref'} or not text(decision['key']) or not isinstance(decision['approval_ref'], str):
            fail('企劃決策須含 key/value/status/approval_ref')
        key = decision['key']
        if key in decisions:
            fail('同一設定鍵有重複／互相矛盾決策')
        if decision['status'] not in DECISION_STATUSES:
            fail('未知企劃決策狀態')
        if decision['status'] in ACTIVE_DECISIONS and (not text(decision['approval_ref']) or decision['value'] is None):
            fail('核准／動態軟設定須有明示授權定位及目前值')
        decisions[key] = decision
    check_decision_markers(decisions.values())
    for key in request['required_decisions']:
        if key not in decisions or decisions[key]['status'] not in ACTIVE_DECISIONS:
            fail('必要企劃仍未完成／待核准：' + key)

    if copy:
        story_path = request['story_path']
        container = state['artifacts'].get(story_path) if isinstance(story_path, str) else None
        story_record = container.get('current') if isinstance(container, dict) else None
        if not isinstance(story_record, dict):
            story_record = {}
        if not isinstance(story_path, str) or not story_path.startswith(prefix) or story_record.get('kind') != COPY_CONTRACT_KIND:
            fail(COPY_STORY_PATH)
        story, story_hash = registered(story_path, COPY_CONTRACT_KIND)
        contract_check = validate_spoiler_boundary(story)
        if not contract_check.ok or story['task_id'] != task:
            fail('劇透邊界無效或不屬於目前任務' + ('：' + '；'.join(contract_check.errors[:6]) if not contract_check.ok else ''))
        owners = contract_owner_roles(brief, COPY_CONTRACT_KIND)
        if story_record.get('role') not in owners:
            fail(f'劇透邊界須由 {"、".join(sorted(owners))} 登錄，目前登錄角色是 {_short(story_record.get("role"))}；'
                 '請由故事設計師（story-architect）以新的修訂號重新登錄 spoiler-boundary.json')
        bound_story = brief['contract_revisions'].get('story')
        if bound_story != story['revision']:
            fail(_copy_revision_message(bound_story, story['revision']))
        contract_label = 'spoiler-boundary.json'
        contract_refs = ('劇透邊界來源引用（source_refs）', story['source_refs'])
    else:
        story, story_hash = registered(request['story_path'], SCENE_CONTRACT_KIND)
        contract_check = validate_story_contract(story)
        if not contract_check.ok or story['task_id'] != task:
            fail('場景契約無效或不屬於目前任務' + ('：' + '；'.join(contract_check.errors[:6]) if not contract_check.ok else ''))
        bound_story = brief['contract_revisions'].get('story')
        if bound_story != story['revision']:
            fail(_scene_revision_message(bound_story, story['revision']))
        contract_label = 'story-contract.json'
        contract_refs = ('故事契約研究引用（research_refs）', story['research_refs'])
    check_contract_markers(contract_kind, story, contract_label)
    check_reservation_memory(ledger, state, contract_kind, story, contract_label)
    input_refs = _input_references(brief)
    check_cited_planning_contracts(ledger, state, [*contract_refs[1], *input_refs])
    snapshot, snapshot_hash = registered(request['canon_path'], 'canon-snapshot')
    if set(snapshot) != {'state_sha256', 'state_version', 'facts'} or not isinstance(snapshot['facts'], list):
        fail('設定切片缺少目前狀態綁定／facts')
    config = read_object(root / 'novel.project.json')
    state_path = confined(root, config['paths']['stateLedger'])
    project_state, project_state_hash = read_state_snapshot(state_path)
    if state_support()['validate_ledger'](project_state):
        fail('長篇狀態未通過既有唯讀核心驗證器')
    if snapshot['state_sha256'] != project_state_hash or snapshot['state_version'] != project_state.get('version'):
        fail('長篇狀態已漂移；必須重新擷取設定切片')
    snapshots = project_state.get('snapshots')
    if not isinstance(snapshots, list) or not snapshots or snapshots[-1].get('version') != project_state.get('version') or not isinstance(snapshots[-1].get('state'), dict):
        fail('長篇狀態帳本缺少目前快照')
    current = snapshots[-1]['state']
    from runtime.studio.narrative_state import validate_history
    validate_history(root, project_state)
    from runtime.studio.narrative_state import check_generation_slice
    if not copy and request.get('narrative_context') is not None and (not isinstance(request['narrative_context'], dict) or request['narrative_context'].get('actor') != story['viewpoint']['character']):
        fail('敘事切片人物必須符合目前場景視角')
    check_generation_slice(project_state, request.get('narrative_context'), snapshot['facts'])
    # 「作者保留」 in the writing contract and excluded sources are re-checked at use: the config may have changed.
    check_writing_contract(ledger, config)
    check_excluded_references(root, config, (
        ('企劃決策授權定位（approval_ref）', [decision['approval_ref'] for decision in decisions.values()]),
        contract_refs,
        (f'{contract_label} 作者決定定位（author_resolutions source_ref）', _contract_resolution_refs(story)),
        ('任務簡報輸入引用（input_refs）', input_refs),
        # The authorization of preference overrides whose guidance text enters the prompt (empty groups are skipped).
        ('偏好覆寫授權定位（preference_approval_ref）', [request['preference_approval_ref']] if request['preferences'] else []),
    ))
    facts, conditions = {}, []
    for fact in snapshot['facts']:
        if not isinstance(fact, dict) or set(fact) != {'domain', 'key', 'value'} or not text(fact['domain']) or not text(fact['key']):
            fail('狀態切片 fact 格式錯誤')
        key = fact['domain'] + '/' + fact['key']
        domain = current.get(fact['domain'], {})
        typed = fact['key'].startswith('narrative/')
        if key in facts or not typed and (not isinstance(domain, dict) or fact['key'] not in domain or domain[fact['key']] != fact['value']):
            fail('狀態切片重複、矛盾或不符合目前帳本')
        if key in decisions and decisions[key]['status'] in ACTIVE_DECISIONS and decisions[key]['value'] != fact['value']:
            fail('企劃設定與目前正式狀態衝突：' + key)
        facts[key] = fact['value']
        conditions.append('fact:' + key + '=' + json.dumps(fact['value'], ensure_ascii=False, sort_keys=True, separators=(',', ':')))
    for key, decision in decisions.items():
        if decision['status'] not in ACTIVE_DECISIONS or '/' not in key:
            continue
        domain, fact_key = key.split('/', 1)
        if domain in current and fact_key in current[domain] and current[domain][fact_key] != decision['value']:
            fail('企劃與正式狀態矛盾，不能藉省略切片繞過：' + key)
        if not copy and domain == 'scene' and fact_key in story['scene'] and story['scene'][fact_key] != decision['value']:
            fail('企劃與場景契約矛盾：' + key)
    if not copy:
        for reference in story['continuity_refs']:
            path, separator, key = reference.partition('#')
            if not separator or path not in (request['canon_path'], Path(request['canon_path']).name, 'canon-snapshot.json') or key not in facts:
                fail('場景 continuity_refs 未解析到本次狀態切片')
    if not facts and not (project_state['version'] == 0 and project_state['latest_chapter'] == 0):
        fail('已有長篇狀態時至少需一筆相關人物／事件狀態；新專案只允許真實空的初始帳本')
    if request['preferences'] and not text(request['preference_approval_ref']):
        fail('偏好覆寫缺少使用者授權定位')
    if copy:
        # Copy tasks select no scene research rules (rules_path is refused above), so no query is built.
        catalog_hash = None
        rules = {'selected': [], 'status': COPY_RULE_STATUS}
    else:
        query = {'scene': story['scene']['function'], 'conditions': conditions, 'preferences': request['preferences'],
                 'recent_rule_ids': request['recent_rule_ids'], 'limit': request['rule_limit'], 'max_chars': request['rule_max_chars']}
        catalog, catalog_hash = ({'schema_version': 1, 'rules': []}, None) if request['rules_path'] is None else registered(request['rules_path'], 'research-brief')
    if not copy and catalog.get('usage') == 'research-only' and isinstance(catalog.get('rules'), dict):
        from runtime.studio.stage34_rules import select_stage34
        selection = request.get('native_selection')
        bound_context = {'story_contract': story, 'current_state': facts,
                         'planning_decisions': [d for d in decisions.values() if d['status'] in ACTIVE_DECISIONS]}
        if not isinstance(selection, dict) or selection.get('context_sha256') != digest(bound_context):
            fail('Stage34 語義選用判斷未綁定目前場景、決策與人物／事件狀態')
        if selection.get('limit') != request['rule_limit'] or selection.get('max_chars') != request['rule_max_chars']:
            fail('Stage34 選用預算與生成請求不一致')
        from copy import deepcopy
        selection = deepcopy(selection)
        if not isinstance(request['preferences'], dict):
            fail('偏好格式錯誤')
        for rid, preference in request['preferences'].items():
            if rid not in catalog['rules'] or not isinstance(preference, dict) or set(preference) != {'action', 'guidance', 'reason'} or preference['action'] not in ('disable', 'replace'):
                fail('原生操作偏好引用或格式錯誤')
            if preference['action'] == 'disable':
                if rid not in selection['disabled_rule_ids']:
                    selection['disabled_rule_ids'].append(rid)
            else:
                selection['disabled_rule_ids'] = [x for x in selection['disabled_rule_ids'] if x != rid]
                for item in selection['selections']:
                    if item['rule_id'] == rid:
                        item['preference_override'] = {'guidance': preference['guidance'], 'reason': preference['reason'], 'approval_ref': request['preference_approval_ref']}

        rules = select_stage34(catalog, selection)
    elif not copy:
        if 'semantic_assessment' in request:
            from runtime.studio.execution_policy import semantic_rules
            bound = {'story_contract': story, 'current_state': facts, 'planning_decisions': [d for d in decisions.values() if d['status'] in ACTIVE_DECISIONS]}
            rules = semantic_rules(catalog, query, request['semantic_assessment'], bound)
        else:
            rules = select_rules(catalog, query)  # fixtures always excluded in generation
    selected_decisions = [d for d in decisions.values() if d['status'] in ACTIVE_DECISIONS]
    prompt = {'task': task_input}
    if copy:
        prompt.update({'contract_kind': COPY_CONTRACT_KIND, 'spoiler_boundary': story})
    else:
        prompt['story_contract'] = story
    prompt.update({'planning_decisions': selected_decisions, 'current_state': facts, 'research_rules': rules['selected'],
                   'planning_constraints': {'hard': [d for d in selected_decisions if d['status'] == 'approved'], 'adaptive': [d for d in selected_decisions if d['status'] == 'dynamic']},
                   'task_constraints': brief['constraints'], 'project_writing_contract': config.get('writingContract', {}),
                   'authority': 'user-and-project-contract-first; research-candidate-only', 'release_gate_claim': 'NOT_RUN'})
    if 'memory_refs' in request:
        from runtime.studio.narrative_memory import brief as memory_brief
        memory = memory_brief(root, request['memory_refs'])
        prompt['narrative_memory'] = memory['memory']
        prompt['narrative_memory_status'] = memory['status']
    if 'revision_strategy' in request:
        from runtime.studio.execution_policy import revision_plan
        strategy = revision_plan(request['revision_strategy'])
        if strategy['status'] != 'ready' or not strategy['model_needed']:
            fail('此任務應使用確定性工具或先定位修訂缺陷，不呼叫模型')
        prompt['revision_strategy'] = strategy
    from runtime.studio.research_application import application_context, writer_support
    if copy:
        # A copy task has no scene context to assess research against (research_application is refused above).
        prompt['research_application'] = writer_support(None, {}, max_chars=request['rule_max_chars'])
    else:
        prompt['research_application'] = writer_support(request.get('research_application'), application_context(prompt),
                                                        max_chars=request['rule_max_chars'])
    if not copy and 'manual_research_application' in request:
        from runtime.studio.manual_research import writer_support as manual_support
        prompt['manual_research_application'] = manual_support(ledger, request['manual_research_application'],
            application_context(prompt), max_chars=request['rule_max_chars'])
    encoded, budget_plan = validate_prompt_budget(prompt, request)
    receipt = {'schema_version': 1, 'kind': 'generation-preflight', 'task_id': task, 'task_revision': task_revision,
               'request_sha256': request_hash, 'task_brief_sha256': brief_hash, 'story_sha256': story_hash,
               'canon_snapshot_sha256': snapshot_hash, 'project_state_sha256': project_state_hash, 'catalog_sha256': catalog_hash,
               'context_sha256': digest(prompt), 'context_chars': len(encoded), 'context_max_chars': request['context_max_chars'],
               'rule_selection': {k: v for k,v in rules.items() if k != 'selected'},
               'selected_rules': [{'rule_id': r['rule_id'], 'revision': r['revision'], 'rule_sha256': r['rule_sha256']} for r in rules['selected']],
               'approval_evidence': 'caller-recorded-user-references-not-independent-attestation',
               'generation_executed': False, 'release_credit_granted': False}
    if copy:
        # story_sha256 is the spoiler boundary's hash for a copy task.
        receipt['contract_kind'] = COPY_CONTRACT_KIND
    receipt['research_use'] = {k: prompt['research_application'][k] for k in
                               ('status', 'writer_input_prepared', 'model_execution', 'text_effect', 'human_acceptance')}
    receipt['workflow'] = 'research-supported-v2' if 'research_application' in request else 'legacy-unassessed'
    if 'manual_research_application' in prompt:
        receipt['manual_research_use'] = {k: prompt['manual_research_application'][k] for k in
            ('status', 'writer_input_prepared', 'source_authenticity', 'model_execution', 'human_acceptance')}
    if budget_plan is not None:
        receipt['execution_plan'] = budget_plan
    handoff = None if not ({'research_application', 'manual_research_application'} & set(request)) else {
        'recipient': 'scene-writer', 'input': encoded, 'context_sha256': digest(prompt), 'dispatch_status': 'NOT_SENT'}
    return {'prompt': prompt, 'receipt': receipt, 'writer_handoff': handoff}

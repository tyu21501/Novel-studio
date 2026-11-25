"""既有 project_state 的型別化候選介面；不另建 canon，也不自行核准或寫入。"""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re

from runtime.studio.generation_preflight import state_support
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError, sha256_file, validate_external_project_root
from runtime.studio.task_lock import regular_project_path

PREFIX = 'narrative/'
FIELDS = {
    'world_fact': ('canon', {'subject', 'predicate', 'value'}),
    'desire': ('canon', {'actor', 'goal', 'stakes'}),
    'scene': ('canon', {'actor', 'desire_id', 'choice', 'cost', 'cause_ids'}),
    'knowledge': ('knowledge', {'actor', 'fact_id'}),
    'belief': ('knowledge', {'actor', 'proposition', 'value', 'confidence'}),
    'utterance': ('knowledge', {'actor', 'audience', 'proposition', 'value'}),
    'pending': ('knowledge', {'proposition', 'reason'}),
    'reader_info': ('knowledge', {'fact_id'}),
    'timeline': ('deadlines', {'scene_id'}),
    'promise': ('promises', {'commitment', 'due_chapter', 'status', 'payoff_scene_id'}),
    'foreshadowing': ('foreshadowing', {'plant_scene_id', 'promise_id', 'status', 'payoff_scene_id'}),
}
COMMON = {'kind', 'id', 'at_chapter', 'story_time', 'evidence'}


def fail(message):
    raise StudioCoreError(message, code='NARRATIVE_STATE_CONFLICT')


def natural(value):
    return type(value) is int and value >= 0


EVIDENCE_MAX_BYTES = 16 * 1024 * 1024
_EXCLUSION_GUARDS = {}
_MAX_CACHED_VERSIONS = 64


class _ExclusionGuard:
    """authorSources view for evidence refs, keyed by the config file's identity (SPEC §2.4 narrative evidence).

    The block is validated once per setting-master version (§2.3: any problem fails closed), and the excluded
    spans of each evidence file version are computed once per (path, sha256) from its verified bytes.
    """

    def __init__(self, config):
        self.config = config
        self.active = isinstance(config, dict) and 'authorSources' in config
        self.protected = {}
        self.checked = set()
        self.spans = {}
        self.validation = None

    def require_valid(self, root):
        from runtime.studio import author_sources
        identity = _master_identity(root, self.config)
        if self.validation is None or self.validation[0] != identity:
            try:
                author_sources.require_author_sources(root, self.config)
                outcome = None
            except StudioCoreError as exc:
                outcome = (str(exc), exc.code)
            self.validation = (identity, outcome)
        if self.validation[1] is not None:
            message, code = self.validation[1]
            raise StudioCoreError(message, code=code)


def _master_identity(root, config):
    """The setting master's file identity, so a guard re-validates the block when the master changes on disk."""
    block = config.get('authorSources') if isinstance(config, dict) else None
    master = block.get('settingMaster') if isinstance(block, dict) else None
    if not isinstance(master, str) or not master.strip():
        return None
    try:
        info = os.stat(Path(root) / master, follow_symlinks=False)
    except (OSError, ValueError):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


_NO_GUARD = _ExclusionGuard(None)


def _exclusion_guard(root):
    if root is None:
        # Structural validation without a project (query/validate_history(None, ...)) reads no file at all; the
        # exclusions are enforced wherever a project root is given (preflight, journal, recording).
        return _NO_GUARD
    if not isinstance(root, (str, os.PathLike)):
        fail('專案路徑格式錯誤，無法核對作者排除的來源')
    path = Path(root) / 'novel.project.json'
    try:
        info = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return _NO_GUARD  # no project config, so nothing can be excluded (project roots are validated upstream)
    except OSError:
        fail('專案設定無法讀取，無法核對作者排除的來源')
    key = (str(root), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    guard = _EXCLUSION_GUARDS.get(key)
    if guard is None:
        from runtime.studio.studio_core import read_project_config
        guard = _ExclusionGuard(read_project_config(Path(root)))
        if len(_EXCLUSION_GUARDS) >= 16:
            _EXCLUSION_GUARDS.clear()
        _EXCLUSION_GUARDS[key] = guard
    return guard


def _excluded_evidence(root, ref, guard):
    """Refuse evidence in an excluded whole file, or in the setting master's excluded tab lines (same verified bytes).

    EXC3-06: a path that is not itself protected but names the same file as the master or an excluded file (a hard
    link, or a symbolic link, which the verified read then refuses) is checked as that file; the file identity is looked
    up on every call, so a link created later is still seen.
    """
    from runtime.studio import author_sources
    # SPEC §2.3: an authorSources block with any problem fails closed (AUTHOR_SOURCES_INVALID), whatever the path.
    guard.require_valid(root)
    protected = guard.protected.get(ref['path'])
    if protected is None:
        protected = author_sources.is_protected_path(root, guard.config, ref['path'])
        guard.protected[ref['path']] = protected
    identity = None
    if not protected:
        identity = author_sources.protected_identity(root, guard.config, ref['path'])
        if identity is None:
            return
    key = (ref['path'], ref['sha256'], ref['line_start'], ref['line_end'], identity)
    if key in guard.checked:
        return
    version = (ref['path'], ref['sha256'], identity)
    spans = guard.spans.get(version)
    if spans is None:
        import hashlib
        path = regular_project_path(root, ref['path'])
        try:
            with path.open('rb') as stream:
                raw = stream.read(EVIDENCE_MAX_BYTES + 1)
        except OSError:
            fail('敘事證據須為有效的 UTF-8 一般檔案')
        if len(raw) > EVIDENCE_MAX_BYTES or hashlib.sha256(raw).hexdigest() != ref['sha256']:
            fail('敘事證據過大或位元組已漂移')
        # Read, verified and resolved once per file version; each line range only checks the cached spans.
        spans = author_sources.evidence_spans(root, guard.config, ref['path'], raw, identity=identity)
        if len(guard.spans) >= _MAX_CACHED_VERSIONS:
            guard.spans.clear()
        guard.spans[version] = spans
    author_sources.check_evidence_span(spans, ref['path'], ref['line_start'], ref['line_end'])
    guard.checked.add(key)


def evidence(root, refs, chapter, *, verify=True, cache=None):
    if not isinstance(refs, list) or not refs:
        fail('敘事狀態必須有實際檔案、hash 與行定位')
    guard = None
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {'path', 'sha256', 'line_start', 'line_end', 'chapter'}:
            fail('證據欄位不符契約')
        if not natural(ref['chapter']) or ref['chapter'] > chapter:
            fail('不能引用尚未發生章節的證據')
        if not isinstance(ref['path'], str) or not isinstance(ref['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', ref['sha256']):
            fail('證據路徑／hash 格式錯誤')
        if not (type(ref['line_start']) is int and type(ref['line_end']) is int and 1 <= ref['line_start'] <= ref['line_end']):
            fail('敘事證據行定位無效')
        if guard is None:
            guard = _exclusion_guard(root)
        if guard.active:
            # Checked even when verify is False: a protected path always gets its own verified read.
            _excluded_evidence(root, ref, guard)
        if not verify:
            continue
        identity = (ref['path'], ref['sha256'])
        if cache is not None and identity in cache:
            count = cache[identity]
        else:
            path = regular_project_path(root, ref['path'])
            import hashlib
            try:
                with path.open('rb') as stream:
                    raw = stream.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != ref['sha256']:
                    fail('敘事證據過大或位元組已漂移')
                count = len(raw.decode('utf-8-sig').splitlines())
            except (OSError, UnicodeError):
                fail('敘事證據須為有效的 UTF-8 一般檔案')
            if cache is not None:
                cache[identity] = count
        if ref['line_end'] > count:
            fail('敘事證據行定位無效')


def records(state):
    result = {}
    for domain, bucket in state.items():
        for key, value in bucket.items():
            if not key.startswith(PREFIX):
                continue
            if not isinstance(value, dict) or value.get('kind') not in FIELDS:
                fail('未知的型別化狀態')
            kind = value['kind']
            if domain != FIELDS[kind][0] or key != PREFIX + kind + '/' + str(value.get('id')):
                fail('敘事型別與既有帳本 domain/key 不符')
            identity = (kind, value['id'])
            if identity in result:
                fail('重複敘事識別')
            result[identity] = value
    return result


def validate_state(root: Path, state: dict, *, verify_evidence=True, evidence_cache=None):
    """只驗結構、定位與可判定矛盾；語義真實性仍由設定管理員判斷。"""
    entries = records(state)
    return validate_entries(root, entries, verify_evidence=verify_evidence, evidence_cache=evidence_cache)


def validate_entries(root, entries, *, selected=None, identities=None, verify_evidence=True, evidence_cache=None):
    """共享完整／增量驗證規則；增量呼叫端須提供已驗證且不可外改的 entries/index。"""
    facts, beliefs = ({}, {}) if identities is None else identities
    checked = entries if selected is None else selected
    for (kind, rid), row in checked.items():
        if set(row) != COMMON | FIELDS[kind][1] or not isinstance(rid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', rid):
            fail('敘事紀錄欄位／識別錯誤')
        if not natural(row['at_chapter']) or not natural(row['story_time']):
            fail('章序與故事時間須為非負邏輯時鐘')
        evidence(root, row['evidence'], row['at_chapter'], verify=verify_evidence, cache=evidence_cache)
        # Every semantic scalar is explicit. No automatic guessing of motives or facts.
        for field in FIELDS[kind][1] - {'cause_ids', 'due_chapter', 'payoff_scene_id'}:
            if not text(row[field]):
                fail('敘事欄位不可空白：' + field)
        if kind == 'world_fact':
            identity = (row['subject'], row['predicate'], row['story_time'])
            if identity in facts and facts[identity] != rid:
                fail('同時點同一世界事實有互相覆蓋的紀錄')
            facts[identity] = rid
        if kind == 'belief' and row['confidence'] not in ('certain', 'uncertain', 'doubted'):
            fail('信念信心列舉錯誤')
        if kind == 'belief':
            identity = (row['actor'], row['proposition'], row['story_time'])
            if identity in beliefs and beliefs[identity] != rid:
                fail('同人物同主張同時點的信念不能歧義')
            beliefs[identity] = rid

    def resolve(kind, rid):
        target = entries.get((kind, rid))
        if target is None:
            fail('敘事參照不存在：' + kind + '/' + str(rid))
        return target

    for (kind, _), row in checked.items():
        if kind in ('knowledge', 'reader_info'):
            fact = resolve('world_fact', row['fact_id'])
            if fact['story_time'] > row['story_time']:
                fail('人物／讀者資訊不能早於所指事實的生效時間')
        if kind == 'scene':
            desire = resolve('desire', row['desire_id'])
            if desire['actor'] != row['actor'] or desire['story_time'] > row['story_time']:
                fail('選擇須綁定同人物當時已存在的欲望')
            causes = row['cause_ids']
            if not isinstance(causes, list) or not all(text(x) for x in causes) or len(set(causes)) != len(causes):
                fail('場景因果須為不重複的 scene ID 陣列')
            for cause in causes:
                if resolve('scene', cause)['story_time'] >= row['story_time']:
                    fail('場景因果循環或因果時間倒置')
        if kind == 'timeline' and resolve('scene', row['scene_id'])['story_time'] != row['story_time']:
            fail('時間索引與所指場景不符')
        if kind in ('promise', 'foreshadowing'):
            if row['status'] not in ('open', 'resolved', 'cancelled'):
                fail('承諾／伏筆狀態錯誤')
            if kind == 'promise' and (not natural(row['due_chapter']) or row['due_chapter'] < row['at_chapter'] and row['status'] == 'open'):
                fail('未解承諾期限錯誤；到期後須明示延期或處理')
            if kind == 'foreshadowing':
                plant = resolve('scene', row['plant_scene_id'])
                promise = resolve('promise', row['promise_id'])
                if plant['story_time'] > row['story_time'] or row['status'] == 'resolved' and promise['status'] != 'resolved':
                    fail('伏筆種植時間或回收承諾不符')
            payoff = row['payoff_scene_id']
            if row['status'] == 'resolved':
                scene = resolve('scene', payoff)
                if scene['story_time'] > row['story_time'] or scene['at_chapter'] > row['at_chapter']:
                    fail('回收場景尚未發生或尚未有章節證據')
                if kind == 'foreshadowing' and scene['story_time'] < plant['story_time']:
                    fail('回收場景在種植之前')
                if kind == 'foreshadowing' and promise['payoff_scene_id'] != payoff:
                    fail('伏筆與承諾回收場景不符')
            elif payoff is not None:
                fail('未回收項目不能填寫回收場景')
    return entries


def validate_history(root, ledger, *, verify_evidence=True):
    """驗證所有歷史切片，包含明示回退；ID 不因刪除而變成可重用。"""
    if state_support()['validate_ledger'](ledger):
        fail('既有核心帳本無效')
    first, live, cache = {}, {}, {}
    for snapshot in ledger['snapshots']:
        for change in snapshot['changes']:
            key = (change['domain'], change['key'])
            if not change['key'].startswith(PREFIX):
                continue
            restore = change.get('evidence')
            restoring = isinstance(restore, dict) and set(restore) == {'restore_version'}
            if restoring:
                version = restore['restore_version']
                if type(version) is not int or not 0 <= version < snapshot['version']:
                    fail('回退必須指向既有較早版本')
                target = ledger['snapshots'][version]['state'][change['domain']]
                if change['operation'] == 'delete' and change['key'] in target or change['operation'] == 'set' and target.get(change['key']) != change.get('value'):
                    fail('回退內容與指定歷史版本不符')
            if change['operation'] == 'delete':
                if not restoring:
                    fail('型別化事件刪除只允許精確版本回退')
                live.pop(key, None)
                continue
            row = change['value']
            if not isinstance(row, dict) or row.get('kind') not in FIELDS:
                fail('歷史敘事事件型別無效')
            if not restoring and row.get('at_chapter') != snapshot['chapter_number']:
                fail('歷史事件章序與所屬快照不符')
            old, original = live.get(key), first.get(key)
            if original is not None:
                if old is None and not restoring:
                    fail('歷史 ID 不得在刪除後重用')
                if row['kind'] not in ('promise', 'foreshadowing') and row != original:
                    fail('不可改寫既有事件 ID 的歷史內容')
                immutable = ('commitment',) if row['kind'] == 'promise' else ('plant_scene_id', 'promise_id') if row['kind'] == 'foreshadowing' else ()
                if any(row.get(k) != original.get(k) for k in immutable):
                    fail('承諾／伏筆身份不可改綁')
                if old is not None and not restoring and row.get('story_time', -1) < old['story_time']:
                    fail('承諾／伏筆狀態時間不可倒退')
            first.setdefault(key, row)
            live[key] = row
        validate_state(root, snapshot['state'], verify_evidence=verify_evidence, evidence_cache=cache)
        for change in snapshot['changes']:
            row = change.get('value')
            if change['key'].startswith(PREFIX) and isinstance(row, dict) and row.get('kind') == 'promise' and row.get('status') == 'resolved':
                original = first[(change['domain'], change['key'])]
                payoff = snapshot['state']['canon'][PREFIX + 'scene/' + row['payoff_scene_id']]
                if payoff['story_time'] < original['story_time']:
                    fail('歷史回收場景早於承諾建立')
    if verify_evidence:
        import hashlib
        # Duplicate references share one bounded read. Recheck every unique source
        # at the operation boundary rather than resolving it once per old snapshot.
        for relative, checksum in cache:
            path = regular_project_path(root, relative)
            with path.open('rb') as stream:
                raw = stream.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != checksum:
                fail('歷史證據於驗證期間漂移')
    return first


def plan(project: Path, ledger: dict, transaction: dict):
    """回傳既有核心可接受的 changes；既有核准路由負責正式寫入。"""
    root = validate_external_project_root(project)
    required = {'schema_version', 'base_version', 'base_sha256', 'chapter', 'reason', 'upserts'}
    if not isinstance(transaction, dict) or set(transaction) != required or type(transaction['schema_version']) is not int or transaction['schema_version'] != 1:
        fail('敘事候選交易欄位錯誤')
    support = state_support()
    historical = validate_history(root, ledger)
    if type(transaction['base_version']) is not int or transaction['base_version'] != ledger['version'] or transaction['base_sha256'] != digest(ledger):
        fail('敘事候選使用過期版本／hash')
    if not natural(transaction['chapter']) or transaction['chapter'] <= ledger['latest_chapter'] or not text(transaction['reason']):
        fail('後繼章序及變更理由不可省略')
    rows = transaction['upserts']
    if not isinstance(rows, list) or not rows or len(rows) > 1000:
        fail('每次候選需有 1–1000 筆變更')
    previous = ledger['snapshots'][-1]['state']
    changes, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or row.get('kind') not in FIELDS or not isinstance(row.get('id'), str):
            fail('敘事候選紀錄缺少型別／識別')
        domain = FIELDS[row['kind']][0]
        key = PREFIX + row['kind'] + '/' + row['id']
        if key in seen or row.get('at_chapter') != transaction['chapter']:
            fail('重複更新或紀錄未綁定本次章序')
        seen.add(key)
        old = previous[domain].get(key)
        if old is None and (domain, key) in historical:
            fail('歷史 ID 不得在回退刪除後重用')
        if old:
            if row['kind'] not in ('promise', 'foreshadowing'):
                fail('事實／認知／欲望／場景為事件；變更須新增 ID，不能改寫歷史')
            if not natural(row.get('story_time')) or row['story_time'] < old['story_time']:
                fail('承諾／伏筆狀態更新時間不可倒退')
        changes.append({'domain': domain, 'key': key, 'operation': 'set', 'value': deepcopy(row), 'evidence': deepcopy(row.get('evidence')), 'reason': transaction['reason']})
    updated = support['append_snapshot'](ledger, transaction['chapter'], ledger['version'], changes, transaction['reason'])
    validate_history(root, updated)
    for change in changes:
        row = change['value']
        if row['kind'] == 'promise' and row['status'] == 'resolved':
            first = next((s['state']['promises'][change['key']] for s in ledger['snapshots'] if change['key'] in s['state']['promises']), row)
            payoff = updated['snapshots'][-1]['state']['canon'][PREFIX + 'scene/' + row['payoff_scene_id']]
            if payoff['story_time'] < first['story_time']:
                fail('回收場景早於承諾建立時間')
    return {'status': 'CANDIDATE_ONLY', 'authority': 'requires-existing-canon-steward-approval',
            'base_version': ledger['version'], 'base_sha256': digest(ledger),
            'changes': changes, 'candidate_ledger': updated, 'candidate_sha256': digest(updated)}


def restore_plan(project: Path, ledger: dict, *, version: int, chapter: int, reason: str):
    """將選定版本的 typed keys 還原為新快照；保留完整歷史，不截斷帳本。"""
    root = validate_external_project_root(project)
    support = state_support()
    if support['validate_ledger'](ledger) or type(version) is not int or not 0 <= version < ledger['version'] or not natural(chapter) or chapter <= ledger['latest_chapter'] or not text(reason):
        fail('回退版本、後繼章序、帳本或理由無效')
    old = ledger['snapshots'][version]['state']
    current = ledger['snapshots'][-1]['state']
    changes = []
    for domain in support['DOMAINS']:
        for key in sorted(set(old[domain]) | set(current[domain])):
            if not key.startswith(PREFIX) or old[domain].get(key) == current[domain].get(key):
                continue
            change = {'domain': domain, 'key': key, 'operation': 'set' if key in old[domain] else 'delete', 'reason': reason, 'evidence': {'restore_version': version}}
            if key in old[domain]:
                change['value'] = deepcopy(old[domain][key])
            changes.append(change)
    if not changes:
        fail('選定版本沒有可回退差異')
    updated = support['append_snapshot'](ledger, chapter, ledger['version'], changes, reason)
    validate_history(root, updated)
    return {'status': 'CANDIDATE_ONLY', 'restored_version': version, 'base_sha256': digest(ledger), 'changes': changes, 'candidate_ledger': updated}


def query(ledger: dict, *, chapter: int, story_time: int, actor: str | None = None):
    """雙時間切片；倒敘依事件生效時間選歷史值，不把未知補成 false。"""
    if not natural(chapter) or not natural(story_time):
        fail('查詢帳本或時間無效')
    validate_history(None, ledger, verify_evidence=False)
    return _query_validated(ledger, chapter=chapter, story_time=story_time, actor=actor)


def _query_validated(ledger, *, chapter, story_time, actor=None):
    if not natural(chapter) or not natural(story_time):
        fail('查詢時間無效')
    selected = {}
    for snapshot in ledger['snapshots']:
        if snapshot['chapter_number'] > chapter:
            break
        for change in snapshot['changes']:
            key = (change['domain'], change['key'])
            if not change['key'].startswith(PREFIX):
                continue
            if change['operation'] == 'delete':
                selected.pop(key, None)
            elif change['value']['story_time'] <= story_time:
                selected[key] = deepcopy(change['value'])
    truth, beliefs = {}, {}
    for row in selected.values():
        if row['kind'] == 'world_fact':
            key = (row['subject'], row['predicate'])
            if key not in truth or row['story_time'] > truth[key]['story_time']:
                truth[key] = row
        if row['kind'] == 'belief':
            key = (row['actor'], row['proposition'])
            if key not in beliefs or row['story_time'] > beliefs[key]['story_time']:
                beliefs[key] = row
    rows = [row for row in selected.values() if (actor is None or row.get('actor') == actor or row['kind'] == 'utterance' and row['audience'] == actor)
            and (row['kind'] != 'world_fact' or row in truth.values())
            and (row['kind'] != 'belief' or row in beliefs.values())]
    return {'status': 'PASS', 'chapter': chapter, 'story_time': story_time, 'records': rows,
            'missing_means': 'unknown-not-false', 'semantic_truth_verified': False}


def check_generation_slice(ledger, context, facts):
    if not isinstance(facts, list) or any(not isinstance(f, dict) or set(f) != {'domain', 'key', 'value'} or not text(f['domain']) or not text(f['key']) for f in facts):
        fail('狀態切片 fact 格式錯誤')
    typed = [f for f in facts if f['key'].startswith(PREFIX)]
    if not typed and context is None:
        return
    if not isinstance(context, dict) or set(context) != {'chapter', 'story_time', 'actor'} or not text(context['actor']):
        fail('使用型別化狀態須明示章序、故事時間及視角人物 ID')
    allowed = query(ledger, chapter=context['chapter'], story_time=context['story_time'])['records']
    for fact in typed:
        row = fact['value']
        if row not in allowed or fact['domain'] != FIELDS[row['kind']][0] or fact['key'] != PREFIX + row['kind'] + '/' + row['id']:
            fail('型別化切片與歷史定位不符')
        if row['kind'] in ('knowledge', 'belief', 'desire') and row['actor'] != context['actor'] or row['kind'] == 'utterance' and context['actor'] not in (row['actor'], row['audience']) or row['kind'] == 'reader_info':
            fail('生成切片包含未來、他人私有認知或讀者專屬資訊')


def impact(ledger, changed_ids):
    """回傳必須重審的跨章依賴，不自動改寫後續正文或宣告語義已修復。"""
    if not isinstance(changed_ids, list) or not all(text(x) for x in changed_ids):
        fail('影響追蹤輸入無效')
    validate_history(None, ledger, verify_evidence=False)
    return _impact_validated(ledger, changed_ids)


def _impact_validated(ledger, changed_ids):
    if not isinstance(changed_ids, list) or not all(text(x) for x in changed_ids):
        fail('影響追蹤輸入無效')
    nodes, reverse = {}, {}
    for snapshot in ledger['snapshots']:
        for change in snapshot['changes']:
            if not change['key'].startswith(PREFIX) or change['operation'] != 'set':
                continue
            row = change['value']
            key = row['kind'] + '/' + row['id']
            nodes.setdefault(key, {'chapters': set(), 'evidence_paths': set()})
            nodes[key]['chapters'].add(row['at_chapter'])
            nodes[key]['evidence_paths'].update(ref['path'] for ref in row['evidence'])
            refs = []
            if row['kind'] in ('knowledge', 'reader_info'):
                refs.append('world_fact/' + row['fact_id'])
            if row['kind'] == 'scene':
                refs.append('desire/' + row['desire_id'])
                refs.extend('scene/' + value for value in row['cause_ids'])
            if row['kind'] == 'foreshadowing':
                refs.extend(('scene/' + row['plant_scene_id'], 'promise/' + row['promise_id']))
            if row.get('payoff_scene_id'):
                refs.append('scene/' + row['payoff_scene_id'])
            if row['kind'] == 'timeline':
                refs.append('scene/' + row['scene_id'])
            for ref in refs:
                reverse.setdefault(ref, set()).add(key)
    pending, affected = list(changed_ids), set()
    while pending:
        key = pending.pop()
        if key in affected:
            continue
        affected.add(key)
        pending.extend(reverse.get(key, set()) - affected)
    return {'status': 'PASS', 'review_required': [{'id': key, 'chapters': sorted(nodes[key]['chapters']), 'evidence_paths': sorted(nodes[key]['evidence_paths'])} for key in sorted(affected) if key in nodes],
            'unknown_ids': sorted(set(changed_ids) - set(nodes)), 'prose_mutated': False, 'old_acceptance_reusable': False}

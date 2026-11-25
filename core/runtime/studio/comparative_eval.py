"""預先登錄的跨章成對驗收；工程 fixture 永不變成真人品質證據。"""
from __future__ import annotations

from copy import deepcopy
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import random
import re
import statistics

from runtime.studio.generation_preflight import state_support
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError, sha256_file, validate_external_project_root
from runtime.studio.task_lock import regular_project_path

VARIANTS = ('baseline', 'candidate', 'human_reference')
PAIRS = (('baseline', 'candidate'), ('baseline', 'human_reference'), ('candidate', 'human_reference'))
DIMENSIONS = ('causality', 'continuity', 'character', 'voice', 'payoff')
COVERAGE = {'causal-choice-cost': 'scene', 'knowledge-belief-reader': 'belief', 'timeline': 'timeline', 'promise-payoff': 'foreshadowing'}
ANCHORS = {
    '1': '有具體閱讀功能損失；指出章序、行號與原因。',
    '3': '功能可成立，但有可定位的疑慮或取捨。',
    '5': '在本弧證據範圍內清楚且有效；仍須說明位置。',
}


def fail(message):
    raise StudioCoreError(message, code='COMPARISON_REFUSED')


def validate_usage(usage):
    if not isinstance(usage, dict) or not set(usage) <= {'input_tokens', 'output_tokens', 'total_tokens'} or any(v is not None and (type(v) is not int or v < 0) for v in usage.values()):
        fail('用量計數格式錯誤')
    total, before, after = (usage.get(k) for k in ('total_tokens', 'input_tokens', 'output_tokens'))
    if total is not None and (total < sum(v for v in (before, after) if v is not None) or before is not None and after is not None and total != before + after):
        fail('token 總數與已知 input/output 計數矛盾')


def measured_revision(before: bytes, after: bytes, *, origin: str, elapsed_seconds=None, elapsed_kind='unavailable', usage=None, rollback_count=None, evidence_ref=None, usage_kind='unavailable'):
    """修改量是 Unicode code point 的增刪量，非人類按鍵數或 token。"""
    if origin not in ('human', 'model', 'engineering-fixture') or usage_kind not in ('observed', 'estimated', 'unavailable'):
        fail('量測來源錯誤')
    for value in (elapsed_seconds, rollback_count):
        if value is not None and (type(value) not in (int, float) or not 0 <= value < float('inf')):
            fail('耗時／回退計數須為非負有限值或 null')
    if rollback_count is not None and type(rollback_count) is not int:
        fail('回退計數須為整數')
    if usage is not None and (not isinstance(usage, dict) or not set(usage) <= {'input_tokens', 'output_tokens', 'total_tokens'} or any(v is not None and (type(v) is not int or v < 0) for v in usage.values())):
        fail('用量須保留未知計數為 null')
    if usage is not None:
        validate_usage(usage)
    if (usage_kind == 'unavailable') != (usage is None) or usage_kind != 'unavailable' and not text(evidence_ref):
        fail('實際／估算用量須有證據定位；缺用量不能補零')
    if elapsed_kind not in ('observed', 'estimated', 'unavailable') or (elapsed_kind == 'unavailable') != (elapsed_seconds is None) or elapsed_kind != 'unavailable' and not text(evidence_ref):
        fail('耗時須區分實際／估算／未知，並提供證據定位')
    a, b = before.decode('utf-8'), after.decode('utf-8')
    if len(before) + len(after) > 400000:
        fail('精確修改量請按章分批，每對來源總計限 400 KB')
    changed = sum((j - i) + (l - k) for tag, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag != 'equal')
    return {'origin': origin, 'before_sha256': hashlib.sha256(before).hexdigest(), 'after_sha256': hashlib.sha256(after).hexdigest(),
            'changed_codepoints': changed, 'human_edit_codepoints': changed if origin == 'human' else None,
            'elapsed_seconds': elapsed_seconds, 'elapsed_kind': elapsed_kind, 'usage': usage, 'usage_kind': usage_kind,
            'rollback_count': rollback_count, 'evidence_ref': evidence_ref, 'monetary_cost': None}


def _read_bytes(root, ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        fail('比較來源須綁定檔案與 hash')
    path = regular_project_path(root, ref['path'])
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        fail('比較來源不存在、過大或已漂移；舊驗收失效')
    try:
        with path.open('rb') as stream:
            raw = stream.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != ref['sha256']:
            fail('比較來源的實際讀取位元組不符 hash')
        return raw
    except OSError:
        fail('比較來源無法讀取')


def _read(root, ref):
    try:
        return _read_bytes(root, ref).decode('utf-8-sig')
    except UnicodeError:
        fail('比較來源必須是 UTF-8')


def _blind_state(value):
    # Provenance remains in the private manifest. Remove known source/condition metadata.
    if isinstance(value, dict):
        return {k: _blind_state(v) for k, v in value.items() if k not in {'evidence', 'recorded_at', 'reason', 'project', 'path', 'sha256'}}
    if isinstance(value, list):
        return [_blind_state(v) for v in value]
    return value


def build(project: Path, spec: dict):
    root = validate_external_project_root(project)
    required = {'schema_version', 'study_id', 'baseline', 'candidate', 'hypothesis', 'thresholds', 'seed', 'origin', 'judges', 'cases'}
    if not isinstance(spec, dict) or set(spec) != required or type(spec['schema_version']) is not int or spec['schema_version'] != 1 or spec['origin'] not in ('human-study', 'engineering-fixture'):
        fail('比較預先登錄欄位錯誤')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', str(spec['study_id'])) or not text(spec['seed']) or not text(spec['hypothesis']):
        fail('比較識別、亂序種子及假設不可省略')
    baseline = spec['baseline']
    if not isinstance(baseline, dict) or set(baseline) != {'commit', 'config'} or not re.fullmatch('[0-9a-f]{40}', baseline['commit']):
        fail('須凍結實際基線 commit 與配置檔')
    _read(root, baseline['config'])
    project_identity = json.loads((root / 'novel.project.json').read_text(encoding='utf-8'))['projectId']
    if not isinstance(spec['candidate'], dict) or set(spec['candidate']) != {'change_id', 'description'} or not all(text(v) for v in spec['candidate'].values()):
        fail('每次只能登錄一個有說明的候選改動')
    judges = spec['judges']
    if not isinstance(judges, list) or len(judges) < 2 or len(judges) > 100 or not all(text(j) for j in judges) or len(set(judges)) != len(judges):
        fail('比較需至少兩個不重複評審代號；不據此宣稱獨立身分')
    thresholds = spec['thresholds']
    if thresholds is not None:
        keys = {'min_complete_arcs', 'min_judges', 'min_candidate_preference', 'max_disagreement', 'max_total_tokens', 'max_elapsed_seconds', 'max_cases'}
        if not isinstance(thresholds, dict) or set(thresholds) != keys:
            fail('門檻需同時明示樣本、主要偏好、分歧及成本停止條件')
        for key in ('min_complete_arcs', 'min_judges', 'max_total_tokens', 'max_elapsed_seconds', 'max_cases'):
            if type(thresholds[key]) is not int or thresholds[key] < 1:
                fail('數量／成本門檻須為正整數')
        if thresholds['min_judges'] < 2 or any(type(thresholds[k]) not in (int, float) or not 0 <= thresholds[k] <= 1 for k in ('min_candidate_preference', 'max_disagreement')) or thresholds['min_complete_arcs'] > thresholds['max_cases']:
            fail('偏好／分歧／樣本門檻無效')
    cases = spec['cases']
    if not isinstance(cases, list) or not cases or len(cases) > 100:
        fail('比較案例須為 1–100 個有界完整故事弧')
    if thresholds and len(cases) > thresholds['max_cases']:
        fail('停止條件：案例數超額')
    corpus, seen, corpus_bytes = {}, set(), 0
    for case in cases:
        fields = {'case_id', 'source_draft', 'complete_arc', 'coverage', 'variants', 'human_reference_source'}
        if not isinstance(case, dict) or set(case) != fields or not text(case['case_id']) or case['case_id'] in seen or case['complete_arc'] is not True :
            fail('案例須為不重複完整弧，並綁定同一原稿')
        seen.add(case['case_id'])
        _read(root, case['source_draft'])
        if not text(case['human_reference_source']) or set(case['variants']) != set(VARIANTS) or set(case['coverage']) != set(COVERAGE):
            fail('案例缺少人工參照、三版本或跨章四軸案例')
        variants = {}
        chapters = None
        for variant in VARIANTS:
            rows = case['variants'][variant]
            if not isinstance(rows, list) or not 3 <= len(rows) <= 2000:
                fail('每個版本須提供至少三章的完整弧正文及逐章狀態')
            numbers = [r.get('chapter') for r in rows if isinstance(r, dict)]
            if len(numbers) != len(rows) or any(type(n) is not int or n < 1 for n in numbers) or numbers != list(range(numbers[0], numbers[0] + len(rows))) or chapters is not None and numbers != chapters:
                fail('三版本必須對齊連續章序')
            chapters = numbers
            presented, previous_state = [], None
            for row in rows:
                if set(row) != {'chapter', 'prose', 'state'}:
                    fail('章節比較欄位錯誤')
                prose = _read(root, row['prose'])
                state = json.loads(_read(root, row['state']))
                if not prose.strip() or state_support()['validate_ledger'](state) or state['latest_chapter'] != row['chapter']:
                    fail('比較需要實際正文與同章有效狀態')
                from runtime.studio.narrative_state import validate_history
                validate_history(root, state)
                if state['project']['id'] != project_identity or previous_state is not None and (state['project'] != previous_state['project'] or state['snapshots'][:len(previous_state['snapshots'])] != previous_state['snapshots']):
                    fail('章節狀態不屬於同一專案／連續歷史前綴')
                previous_state = state
                presented.append({'chapter': row['chapter'], 'prose': prose, 'state': _blind_state(state['snapshots'][-1]['state'])})
                corpus_bytes += len(json.dumps(presented[-1], ensure_ascii=False).encode('utf-8'))
                if corpus_bytes * len(judges) * 2 > 48 * 1024 * 1024:
                    fail('匿名比較包超過容量，請縮小完整故事弧批次')
            # Coverage is a verifiable location, not a free-form claim that an arc was tested.
            final = presented[-1]['state']
            from runtime.studio.narrative_state import validate_state
            entries = validate_state(root, state['snapshots'][-1]['state'])
            if not {'world_fact', 'desire', 'scene', 'knowledge', 'belief', 'reader_info', 'timeline', 'promise', 'foreshadowing'} <= {k[0] for k in entries}:
                fail('完整弧需包含人物認知、讀者揭露及因果／承諾狀態')
            for axis, kind in COVERAGE.items():
                ref = case['coverage'][axis]
                if not isinstance(ref, dict) or set(ref) != {'domain', 'key'} or ref['key'] not in final.get(ref['domain'], {}) or final[ref['domain']][ref['key']].get('kind') != kind:
                    fail('跨章驗收覆蓋定位無法解析：' + axis)
            hook_ref = case['coverage']['promise-payoff']
            early = presented[0]['state'].get(hook_ref['domain'], {}).get(hook_ref['key'], {})
            late = final[hook_ref['domain']][hook_ref['key']]
            if early.get('status') != 'open' or late.get('status') != 'resolved':
                fail('完整弧必須實測先種植、跨章保留再回收')
            variants[variant] = presented
        corpus[case['case_id']] = variants
    rng = random.Random(spec['seed'])
    judge_order = sorted(judges)
    rng.shuffle(judge_order)
    packets, mapping = {}, {}
    for ji, judge in enumerate(judge_order):
        items = []
        for ci, case in enumerate(cases):
            for pi, pair in enumerate(PAIRS):
                left, right = pair if (ji + ci + pi) % 2 == 0 else pair[::-1]
                pid = digest({'spec_sha256': digest(spec), 'seed': spec['seed'], 'judge': judge, 'case': case['case_id'], 'pair': pi})[:24]
                mapping[pid] = {'judge': judge, 'case_id': case['case_id'], 'left': left, 'right': right}
                items.append({'pair_id': pid, 'left': corpus[case['case_id']][left], 'right': corpus[case['case_id']][right]})
        rng.shuffle(items)
        packets[judge] = {'study_binding': digest(spec), 'anchors': ANCHORS, 'dimensions': list(DIMENSIONS),
                          'choices': ['left', 'right', 'tie', 'both_bad', 'abstain'], 'items': items}
    return {'private': {'spec': deepcopy(spec), 'spec_sha256': digest(spec), 'mapping': mapping}, 'packets': packets,
            'status': 'PASS', 'human_evaluation': 'NOT_RUN', 'blinding_limit': 'known metadata removed; organizer must inspect prose/state for condition leaks'}


def report(project: Path, prepared: dict, votes: list, measurements: list | None = None):
    from runtime.studio.upgrade_cli import read_json
    root = validate_external_project_root(project)
    spec = prepared['private']['spec']
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', str(spec.get('study_id'))):
        fail('比較識別無效')
    frozen = regular_project_path(root, '.studio/evaluations/' + spec['study_id'] + '/private/prepared.json')
    if read_json(frozen) != prepared:
        fail('比較結果不符已保存的預先登錄；不可事後改門檻或對照')
    rebuilt = build(project, prepared['private']['spec'])  # Drift invalidates old evaluation.
    if digest(rebuilt) != digest(prepared):
        fail('比較包、順序或私有對照已漂移')
    if not isinstance(votes, list):
        fail('評分須為陣列')
    mapping = prepared['private']['mapping']
    seen, decoded, scores = set(), [], []
    for vote in votes:
        keys = {'pair_id', 'judge', 'choice', 'ratings', 'issues', 'reason', 'origin', 'source_ref'}
        if not isinstance(vote, dict) or set(vote) != keys or vote['pair_id'] not in mapping or vote['pair_id'] in seen:
            fail('評分識別錯誤或重複')
        seen.add(vote['pair_id'])
        match = mapping[vote['pair_id']]
        if vote['judge'] != match['judge'] or vote['choice'] not in ('left', 'right', 'tie', 'both_bad', 'abstain') or vote['origin'] not in ('human', 'engineering-fixture') or not text(vote['source_ref']) or not text(vote['reason']):
            fail('評審、選擇或來源欄位錯誤')
        ratings = vote['ratings']
        if not isinstance(ratings, dict) or set(ratings) != {'left', 'right'}:
            fail('兩側都須保存錨點評分')
        for side in ('left', 'right'):
            if not isinstance(ratings[side], dict) or set(ratings[side]) != set(DIMENSIONS) or any(type(v) is not int or not 1 <= v <= 5 for v in ratings[side].values()):
                fail('評分須涵蓋五軸，值為 1–5')
            scores.append({'case_id': match['case_id'], 'judge': vote['judge'], 'variant': match[side], 'ratings': ratings[side]})
        if not isinstance(vote['issues'], list):
            fail('問題定位須為陣列')
        packet = next(item for item in prepared['packets'][vote['judge']]['items'] if item['pair_id'] == vote['pair_id'])
        for issue in vote['issues']:
            if not isinstance(issue, dict) or set(issue) != {'side', 'chapter', 'line', 'reason'} or issue['side'] not in ('left', 'right') or not text(issue['reason']):
                fail('問題須有側別、章序、行號與原因')
            chapter = next((r for r in packet[issue['side']] if r['chapter'] == issue['chapter']), None)
            if chapter is None or type(issue['line']) is not int or not 1 <= issue['line'] <= len(chapter['prose'].splitlines()):
                fail('評分問題定位超出正文')
        decoded.append({**match, **vote, 'winner': match[vote['choice']] if vote['choice'] in ('left', 'right') else vote['choice']})
    spec = prepared['private']['spec']
    primary = [v for v in decoded if {v['left'], v['right']} == {'baseline', 'candidate'} and v['choice'] != 'abstain']
    case_scores, disagreements = [], []
    for case in spec['cases']:
        rows = [v for v in primary if v['case_id'] == case['case_id']]
        if rows:
            case_scores.append(statistics.mean(1 if v['winner'] == 'candidate' else 0.5 if v['winner'] == 'tie' else 0 for v in rows))
            disagreements.append(len({v['winner'] for v in rows}) > 1)
    human = bool(votes) and spec['origin'] == 'human-study' and all(v['origin'] == 'human' for v in votes)
    complete = len(votes) == len(mapping)
    # Cost evidence is intentionally separate; absent provider counters are never inferred from prose.
    threshold = spec['thresholds']
    eligible = human and complete and threshold is not None and len(spec['cases']) >= threshold['min_complete_arcs'] and all(sum(v['case_id'] == c['case_id'] for v in primary) >= threshold['min_judges'] for c in spec['cases'])
    share = statistics.mean(case_scores) if case_scores else None
    disagreement = statistics.mean(disagreements) if disagreements else None
    cost_status, token_total, elapsed_total, costs = 'NOT_RUN', None, None, []
    if measurements is not None:
        if not isinstance(measurements, list):
            fail('成本量測須為陣列')
        costs, counted = [], set()
        root = validate_external_project_root(project)
        for item in measurements:
            if not isinstance(item, dict) or set(item) != {'case_id', 'variant', 'receipt'} or item['variant'] not in VARIANTS:
                fail('成本量測定位錯誤')
            case = next((c for c in spec['cases'] if c['case_id'] == item['case_id']), None)
            identity = (item['case_id'], item['variant'])
            if case is None or identity in counted:
                fail('成本量測未知或重複')
            counted.add(identity)
            receipt = json.loads(_read(root, item['receipt']))
            after = b''.join(_read_bytes(root, r['prose']) for r in case['variants'][item['variant']])
            before = _read_bytes(root, case['source_draft'])
            if receipt.get('before_sha256') != case['source_draft']['sha256'] or receipt.get('after_sha256') != hashlib.sha256(after).hexdigest():
                fail('量測未綁定同一原稿與本次版本')
            usage = receipt.get('usage')
            if isinstance(usage, dict):
                validate_usage(usage)
            expected_origin = 'human' if item['variant'] == 'human_reference' else 'model'
            recomputed = measured_revision(before, after, origin=expected_origin)
            for field in ('changed_codepoints', 'human_edit_codepoints'):
                if field not in receipt or receipt[field] != recomputed[field]:
                    fail('修改量收據與固定原稿／實際版本不符')
            if (receipt.get('usage_kind') != 'observed' or receipt.get('elapsed_kind') != 'observed'
                    or not text(receipt.get('evidence_ref')) or not isinstance(usage, dict)
                    or type(usage.get('total_tokens')) is not int or usage['total_tokens'] < 0
                    or type(receipt.get('elapsed_seconds')) not in (int, float)
                    or not 0 <= receipt['elapsed_seconds'] < float('inf')
                    or type(receipt.get('rollback_count')) is not int or receipt['rollback_count'] < 0
                    or receipt.get('origin') != ('human' if item['variant'] == 'human_reference' else 'model')):
                costs.append(None)
            else:
                costs.append(receipt)
        if len(counted) == len(spec['cases']) * 3 and all(c is not None for c in costs):
            token_total = sum(c['usage']['total_tokens'] for c in costs)
            elapsed_total = sum(c['elapsed_seconds'] for c in costs)
            cost_status = 'PASS'
            if threshold and (token_total > threshold['max_total_tokens'] or elapsed_total > threshold['max_elapsed_seconds']):
                cost_status = 'FAIL'
        else:
            cost_status = 'BLOCKED'
    result = 'NOT_RUN' if not votes else 'PASS' if not human else 'BLOCKED'
    hypothesis = 'NOT_RUN'
    if eligible:
        hypothesis = 'FAIL' if share is None or share < threshold['min_candidate_preference'] or disagreement > threshold['max_disagreement'] or cost_status == 'FAIL' else 'PASS' if cost_status == 'PASS' else 'BLOCKED'
        result = hypothesis
    if human and cost_status == 'FAIL':
        result = hypothesis = 'FAIL'
    return {'status': result, 'human_evaluation': 'caller-recorded-not-independently-attested' if human else 'NOT_RUN',
            'engineering_only': not human, 'complete': complete, 'hypothesis_status': hypothesis,
            'primary_metric': 'mean-per-arc-candidate-preference; tie=0.5; both_bad=0; abstain excluded',
            'candidate_preference': share, 'arc_disagreement_rate': disagreement, 'ratings': scores, 'votes': decoded,
            'thresholds': threshold, 'cost_validation': cost_status, 'total_observed_tokens': token_total,
            'total_observed_elapsed_seconds': elapsed_total, 'quality_improvement_claimed': False,
            'measurements': costs, 'stop_reason': 'predeclared-cost-limit-exceeded' if cost_status == 'FAIL' else None,
            'hypothesis_scope': 'supplied complete arcs only; no population or literary-quality claim',
            'remaining': [*(['actual-cost-and-stop-checks'] if cost_status != 'PASS' else []), *(['predeclared-thresholds'] if threshold is None else []), *(['real-human-evaluation'] if not human else [])]}


def save(project: Path, spec: dict):
    """匿名檔與主持人私有對照分開；只在有效外部專案保存。"""
    import os
    import tempfile
    from runtime.studio.task_lock import task_write_lock, publish_new_directory
    with task_write_lock(project, 'comparison-study') as root:
        prepared = build(root, spec)
        directory = regular_project_path(root, '.studio/evaluations/' + spec['study_id'])
        payloads = {'private/prepared.json': json.dumps(prepared, ensure_ascii=False, sort_keys=True).encode('utf-8')}
        for judge, packet in prepared['packets'].items():
            payloads['reviewers/' + digest(judge)[:24] + '.json'] = json.dumps(packet, ensure_ascii=False, sort_keys=True).encode('utf-8')
        replay = directory.exists()
        if replay:
            if any(p.is_symlink() for p in directory.rglob('*')):
                fail('比較包不得含符號連結')
            existing = {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob('*') if p.is_file()}
            if existing != payloads:
                fail('同一比較 ID 已綁定不同內容，禁止事後改假設或門檻')
        else:
            directory.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.study-stage-', dir=directory.parent) as temp:
                pending = Path(temp) / 'study'
                pending.mkdir()
                for relative, raw in payloads.items():
                    path = pending / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                if directory.exists():
                    fail('比較目的地已被建立')
                publish_new_directory(pending, directory)
        return {'status': 'PASS', 'directory': str(directory), 'idempotent': replay, 'human_evaluation': 'NOT_RUN',
                'reviewer_directory': str(directory / 'reviewers'), 'private_file': str(directory / 'private/prepared.json')}

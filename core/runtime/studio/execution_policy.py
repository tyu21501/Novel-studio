"""Host-neutral context budgets and revision plans; no provider calls or credentials."""
from __future__ import annotations
import json
from typing import Any
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError


def fail(message):
    raise StudioCoreError(message, code='EXECUTION_POLICY_BLOCKED')


def integer(value, *, positive=False):
    return type(value) is int and value >= (1 if positive else 0)


def validate_profile(profile):
    required = {'host', 'model', 'model_version', 'profile_version', 'evidence_ref', 'limits', 'structured_output', 'cache', 'thinking_in_output'}
    if not isinstance(profile, dict) or set(profile) != required:
        fail('宿主能力欄位錯誤')
    if not all(text(profile[k]) for k in ('host', 'model', 'model_version', 'profile_version')):
        fail('宿主／模型／版本不可省略；不明版本請明示 unknown')
    limits = profile['limits']
    if not isinstance(limits, dict) or set(limits) != {'input_tokens', 'output_tokens', 'thinking_tokens', 'shared_context_tokens'}:
        fail('能力須區分輸入、輸出、推理與共享上限')
    if any(v is not None and not integer(v) for v in limits.values()):
        fail('能力上限須為非負整數或 null（未知）')
    if profile['thinking_in_output'] is not None and type(profile['thinking_in_output']) is not bool:
        fail('推理是否計入 output 上限須明示 true/false/null')
    cache = profile['cache']
    if not isinstance(cache, dict) or set(cache) != {'supported', 'api'} or (cache['supported'] is not None and type(cache['supported']) is not bool) or (cache['api'] is not None and not text(cache['api'])):
        fail('快取能力格式錯誤')
    if profile['structured_output'] is not None and type(profile['structured_output']) is not bool:
        fail('結構化輸出能力須為 true/false/null')
    if not isinstance(profile['evidence_ref'], str) or ((any(v is not None for v in limits.values()) or profile['structured_output'] is not None or cache['supported'] is not None) and not text(profile['evidence_ref'])):
        fail('已知能力值須提供版本化證據定位')
    return profile


def plan_context(prompt, execution, *, tokenizer=None):
    """Count exact serialized brief, never truncate facts; callbacks are host-owned only."""
    if not isinstance(execution, dict) or not {'profile', 'budget'} <= set(execution) or not set(execution) <= {'profile', 'budget', 'measurement', 'dispatch'}:
        fail('execution 欄位錯誤')
    profile = validate_profile(execution['profile'])
    budget = execution['budget']
    if not isinstance(budget, dict) or set(budget) != {'output_tokens', 'thinking_tokens', 'overhead_tokens', 'allow_estimate'}:
        fail('須明示輸出、推理、宿主額外提示預留與估算政策')
    if any(not integer(budget[k]) for k in ('output_tokens', 'thinking_tokens', 'overhead_tokens')) or budget['output_tokens'] < 1 or type(budget['allow_estimate']) is not bool:
        fail('token 預算格式錯誤')
    serialized = json.dumps(prompt, ensure_ascii=False, sort_keys=True)
    binding = {'context_sha256': digest(prompt), 'model': profile['model'], 'model_version': profile['model_version']}
    measurement = execution.get('measurement')
    if measurement is not None:
        required = {'method', 'tokens', 'context_sha256', 'model', 'model_version', 'evidence_ref', 'counter_version'}
        if not isinstance(measurement, dict) or set(measurement) != required or measurement['method'] not in ('provider-count', 'tokenizer') or not integer(measurement['tokens']):
            fail('計量格式錯誤')
        if any(measurement[k] != v for k, v in binding.items()) or not text(measurement['evidence_ref']) or not text(measurement['counter_version']):
            fail('token 計量未綁定目前上下文／模型版本')
        counted = dict(measurement)
        counted['trust'] = 'caller-recorded-evidence; not-independent-provider-verification'
    elif tokenizer is not None:
        # The callable is supplied in process by a host, never imported from a request path.
        amount = tokenizer(serialized)
        if not integer(amount):
            fail('宿主 tokenizer 回傳無效計量')
        counted = {**binding, 'method': 'host-tokenizer', 'tokens': amount, 'trust': 'host-callback'}
    else:
        # UTF-8 byte count is deliberately a labelled rough estimate, not a token guarantee.
        counted = {**binding, 'method': 'utf8-byte-estimate', 'tokens': len(serialized.encode('utf-8')), 'trust': 'estimate-only'}
    estimated = counted['method'] == 'utf8-byte-estimate'
    input_reserve = counted['tokens'] + budget['overhead_tokens']
    total = input_reserve + budget['output_tokens'] + budget['thinking_tokens']
    limits = profile['limits']
    blockers = []
    if estimated and not budget['allow_estimate']:
        blockers.append('measured-token-count-required')
    # A shared budget or a known input limit is necessary for a fit claim.
    if limits['input_tokens'] is None and limits['shared_context_tokens'] is None:
        blockers.append('unknown-input-capacity')
    if budget['thinking_tokens'] and profile['thinking_in_output'] is None:
        blockers.append('unknown-output-thinking-accounting')
    output_reserve = budget['output_tokens'] + (budget['thinking_tokens'] if profile['thinking_in_output'] is True else 0)
    for name, needed in [('input_tokens', input_reserve), ('output_tokens', output_reserve), ('thinking_tokens', budget['thinking_tokens']), ('shared_context_tokens', total)]:
        ceiling = limits[name]
        if ceiling is None and name in ('output_tokens', 'thinking_tokens') and needed:
            blockers.append('unknown-' + name)
        elif ceiling is not None and needed > ceiling:
            blockers.append('exceeds-' + name)
    return {'profile': profile, 'profile_sha256': digest(profile), 'measurement': counted,
            'reserved': {**budget, 'input_with_overhead': input_reserve, 'shared_total': total},
            'status': 'blocked' if blockers else 'estimated-fit' if estimated else 'measured-fit',
            'blockers': blockers, 'provider_connected': False, 'scope': 'serialized-scene-brief-plus-declared-overhead',
            'sdk_tools_and_future_turns_measured': False, 'provider_parameter_enforcement': 'host-responsibility-not-claimed', 'facts_dropped': [],
            'overflow_action': 'reduce optional research or split at an explicit scene boundary; preserve purpose, decision and consequences'}


def usage_report(usage, profile, *, evidence_ref):
    """Normalize supplied usage, without fabricating missing counters or currency savings."""
    validate_profile(profile)
    fields = {'input_tokens', 'output_tokens', 'thinking_tokens', 'cached_tokens'}
    if not isinstance(usage, dict) or not set(usage) <= fields or any(v is not None and not integer(v) for v in usage.values()) or not text(evidence_ref):
        fail('用量須含有效計數與回應證據定位')
    values = {k: usage.get(k) for k in fields}
    if values['cached_tokens'] is not None and values['input_tokens'] is not None and values['cached_tokens'] > values['input_tokens']:
        fail('快取計數不能大於輸入')
    compatible = profile['cache']['supported'] is True and text(profile['cache']['api'])
    return {'usage': values, 'profile_sha256': digest(profile), 'evidence_ref': evidence_ref,
            'evidence_kind': 'caller-supplied-response-record',
            'cache_hit_reported': bool(compatible and (values['cached_tokens'] or 0) > 0),
            'cost_savings': None, 'cost_status': 'unverified-no-price-or-billing-comparison'}


def revision_plan(request):
    if not isinstance(request, dict) or set(request) != {'task_kind', 'lead_voice_ref', 'defects', 'reasoning_need'}:
        fail('修訂計畫欄位錯誤')
    if request['task_kind'] not in ('format', 'index', 'draft', 'revise') or request['reasoning_need'] not in ('routine', 'causal', 'complex') or not text(request['lead_voice_ref']) or not isinstance(request['defects'], list):
        fail('修訂模式／主筆聲音定位錯誤')
    for defect in request['defects']:
        if not isinstance(defect, dict) or set(defect) != {'location', 'reason', 'goal'} or not all(text(v) for v in defect.values()):
            fail('每個缺陷須有定位、原因與修復目標')
    deterministic = request['task_kind'] in ('format', 'index')
    blocked = request['task_kind'] == 'revise' and not request['defects']
    return {'route': 'deterministic' if deterministic else 'bounded-model-candidate',
            'model_needed': not deterministic and not blocked, 'status': 'blocked-no-localized-defect' if blocked else 'ready',
            'revision_scope': request['defects'], 'lead_voice_ref': request['lead_voice_ref'],
            'reasoning_need': request['reasoning_need'], 'provider_thinking_parameter': None,
            'automatic_rewrite_rounds': 0, 'whole_chapter_rewrite_authorized': False}


def semantic_rules(catalog, query, assessment, context):
    """Caller semantic decisions are bound to observable scene fields; no inferred truth."""
    from runtime.studio.research_rules import select_rules
    select_rules(catalog, query)  # Keep every existing catalog/preference validation.
    if not isinstance(assessment, dict) or set(assessment) != {'context_sha256', 'judgments'} or assessment['context_sha256'] != digest(context) or not isinstance(assessment['judgments'], list):
        fail('語義判斷未綁定目前場景／狀態／決策')
    rules = {r['rule_id']: r for r in catalog['rules']}
    judged = {}
    for item in assessment['judgments']:
        fields = {'rule_id', 'status', 'scene_label', 'reason', 'evidence_refs'}
        if not isinstance(item, dict) or set(item) != fields or item['rule_id'] not in rules or item['rule_id'] in judged or item['status'] not in ('applicable', 'not-applicable', 'unknown') or not text(item['reason']):
            fail('語義判斷須明示規則、理由與狀態')
        if item['scene_label'] not in rules[item['rule_id']]['scenes'] or not isinstance(item['evidence_refs'], list) or not item['evidence_refs']:
            fail('語義場景映射或依據定位缺失')
        for reference in item['evidence_refs']:
            if not isinstance(reference, str):
                fail('語義依據定位格式錯誤')
            domain, _, key = reference.partition(':')
            source = context['story_contract'].get('scene', {}) if domain == 'scene' else context['current_state'] if domain == 'state' else {}
            if key not in source:
                fail('語義依據未解析到目前場景／狀態')
        judged[item['rule_id']] = item
    selected = []; decisions = []; used = 0
    for rule in sorted(rules.values(), key=lambda r: (r['rule_id'] in query['recent_rule_ids'], r['rule_id'])):
        rid = rule['rule_id']; judgment = judged.get(rid)
        if judgment is None or judgment['status'] != 'applicable':
            decisions.append({'rule_id': rid, 'decision': 'semantic-unknown-or-not-applicable', 'judgment': judgment})
            continue
        one = {**query, 'scene': judgment['scene_label'], 'preferences': {k: v for k, v in query['preferences'].items() if k == rid}}
        result = select_rules({'schema_version': 1, 'rules': [rule]}, one)
        for candidate in result['selected']:
            cost = len(json.dumps(candidate, ensure_ascii=False, sort_keys=True))
            if len(selected) >= query['limit'] or used + cost > query['max_chars']:
                result['decisions'] = [{'rule_id': rid, 'decision': 'budget_excluded'}]
            else:
                selected.append(candidate); used += cost
        decisions.extend({**d, 'judgment': judgment} for d in result['decisions'])
    return {'selected': selected, 'decisions': decisions, 'catalog_sha256': digest(catalog),
            'query_sha256': digest(query), 'assessment_sha256': digest(assessment),
            'authority': 'candidate-support-only', 'semantic_verification': 'caller-judgment-not-independent-validation',
            'selected_chars': used, 'release_credit_granted': False}

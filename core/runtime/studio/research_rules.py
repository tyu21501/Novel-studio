"""有界、唯讀的候選研究規則檢索；不執行模型、不晉升研究。"""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from runtime.studio.studio_core import StudioCoreError


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def invalid(message):
    raise StudioCoreError(message, code='INVALID_RESEARCH_RULES')


def text(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return isinstance(value, list) and all(text(x) for x in value) and len(value) == len(set(value))


def validate_catalog(catalog):
    if not isinstance(catalog, dict) or set(catalog) != {'schema_version', 'rules'} or type(catalog['schema_version']) is not int or catalog['schema_version'] != 1 or not isinstance(catalog['rules'], list):
        invalid('規則清單須為 schema_version=1 與 rules 陣列')
    seen = set()
    fields = {'rule_id', 'revision', 'supersedes_sha256', 'change_reason', 'evidence_kind', 'sources', 'observation', 'effect_inference', 'scenes', 'prerequisites', 'failure_conditions', 'variants', 'guidance'}
    for rule in catalog['rules']:
        if not isinstance(rule, dict) or set(rule) != fields:
            invalid('規則欄位缺失或含未知欄位')
        for key in ('rule_id', 'revision', 'change_reason', 'observation', 'effect_inference', 'guidance'):
            if not text(rule[key]):
                invalid(f'{key} 必須為非空文字')
        if rule['rule_id'] in seen:
            invalid('同一快照不得含重複 rule_id；修訂歷史應保存為不同快照')
        seen.add(rule['rule_id'])
        previous = rule['supersedes_sha256']
        if previous is not None and (not isinstance(previous, str) or not re.fullmatch('[0-9a-f]{64}', previous)):
            invalid('前版必須為 SHA-256 或 null')
        if rule['evidence_kind'] not in ('ENGINEERING_FIXTURE', 'UNVERIFIED_CANDIDATE'):
            invalid('此接入不授予已驗證或 R4 地位')
        for key in ('scenes', 'prerequisites', 'failure_conditions', 'variants'):
            if not strings(rule[key]) or (key in ('scenes', 'failure_conditions', 'variants') and not rule[key]):
                invalid(f'{key} 必須為不重複文字陣列，場景、失效條件與變體不可空白')
        if not isinstance(rule['sources'], list) or not rule['sources']:
            invalid('缺少來源定位')
        for source in rule['sources']:
            if not isinstance(source, dict) or set(source) != {'source_id', 'locator', 'sha256'} or not all(text(source[k]) for k in source) or not re.fullmatch('[0-9a-f]{64}', source['sha256']):
                invalid('來源須含 source_id、精確 locator 與 sha256；不會自動讀取來源')
    return catalog


def select_rules(catalog, query, *, include_fixtures=False):
    validate_catalog(catalog)
    expected = {'scene', 'conditions', 'preferences', 'recent_rule_ids', 'limit', 'max_chars'}
    if not isinstance(query, dict) or set(query) != expected or not text(query['scene']) or not strings(query['conditions']) or not strings(query['recent_rule_ids']):
        invalid('查詢缺少場景、條件、偏好、近期規則或預算')
    for key, maximum in (('limit', 20), ('max_chars', 50000)):
        if type(query[key]) is not int or not 1 <= query[key] <= maximum:
            invalid(f'{key} 超出有界範圍 1..{maximum}')
    prefs = query['preferences']
    if not isinstance(prefs, dict):
        invalid('preferences 必須為物件')
    ids = {r['rule_id'] for r in catalog['rules']}
    for key, preference in prefs.items():
        if key not in ids or not isinstance(preference, dict) or set(preference) != {'action', 'reason', 'guidance'} or preference['action'] not in ('disable', 'replace') or not text(preference['reason']) or not isinstance(preference['guidance'], str) or (preference['action'] == 'replace' and not text(preference['guidance'])):
            invalid('偏好須引用現有規則，使用 disable/replace 並保存理由及 guidance')
    selected, decisions, used = [], [], 0
    conditions = set(query['conditions'])
    # Recent use ranks last; never silently forces a universal narrative formula.
    ordered = sorted(catalog['rules'], key=lambda r: (r['rule_id'] in query['recent_rule_ids'], r['rule_id']))
    for rule in ordered:
        rid = rule['rule_id']; preference = prefs.get(rid)
        reason = None
        if rule['evidence_kind'] == 'ENGINEERING_FIXTURE' and not include_fixtures:
            reason = 'fixture_excluded'
        elif preference and preference['action'] == 'disable':
            reason = 'user_disabled'
        elif query['scene'] not in rule['scenes']:
            reason = 'scene_mismatch'
        elif not set(rule['prerequisites']) <= conditions:
            reason = 'prerequisites_missing'
        elif set(rule['failure_conditions']) & conditions:
            reason = 'failure_condition_present'
        if reason:
            decisions.append({'rule_id': rid, 'decision': reason}); continue
        entry = deepcopy(rule)
        entry.update(rule_sha256=digest(rule), authority='candidate-support-only', review_status='pending', source_verification='not-run')
        if preference:
            entry['guidance'] = preference['guidance']
            entry['user_override'] = deepcopy(preference)
        cost = len(json.dumps(entry, ensure_ascii=False, sort_keys=True))
        if len(selected) >= query['limit'] or used + cost > query['max_chars']:
            decisions.append({'rule_id': rid, 'decision': 'budget_excluded'}); continue
        selected.append(entry); used += cost
        decisions.append({'rule_id': rid, 'decision': 'selected', 'recently_used': rid in query['recent_rule_ids']})
    return {'catalog_sha256': digest(catalog), 'query_sha256': digest(query), 'include_fixtures': include_fixtures,
            'authority': 'candidate-support-only', 'release_credit_granted': False,
            'selected': selected, 'decisions': decisions, 'selected_chars': used,
            'budget_unit': 'serialized_unicode_characters_not_tokens'}

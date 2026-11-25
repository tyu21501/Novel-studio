"""Stage34 原生候選包適配；保留原欄位，不開啟歷史來源路徑。"""
from copy import deepcopy
import json
from runtime.studio.research_rules import digest, strings, text
from runtime.studio.studio_core import StudioCoreError


def fail(message):
    raise StudioCoreError(message, code='INVALID_STAGE34_CANDIDATE')


def validate_package(package):
    if not isinstance(package, dict) or package.get('status') != 'candidate' or package.get('usage') != 'research-only':
        fail('只接受 candidate/research-only 原生包')
    for name in ('rules','variants','evidence','sources','limits'):
        if not isinstance(package.get(name),dict):fail('缺少原生集合：'+name)
    if not isinstance(package.get('concepts'),list) or not isinstance(package.get('scene_menus'),list) or not isinstance(package.get('corrections'),list):
        fail('缺少概念、選單或校正紀錄')
    for rid,rule in package['rules'].items():
        if not isinstance(rule,dict) or rule.get('id') != rid or rule.get('status') != 'candidate' or rule.get('usage') != 'research-only':fail('操作身份／層級錯誤')
        for name in ('preconditions','failure_conditions','variant_refs','evidence_refs'):
            if not strings(rule.get(name)):fail('操作條件／引用格式錯誤')
        if not text(rule.get('skip_when')) or not isinstance(rule.get('textual_observations'),list) or not isinstance(rule.get('effect_inference'),dict):fail('缺少觀察／推論或跳過條件')
        if any(x not in package['evidence'] for x in rule['evidence_refs']):fail('操作引用缺失證據')
        for vid in rule['variant_refs']:
            if vid not in package['variants'] or rid not in package['variants'][vid].get('rule_ids',[]):fail('操作／變體雙向引用不一致')
    for variant in package['variants'].values():
        if any(x not in package['rules'] for x in variant.get('rule_ids',[])) or any(x not in package['evidence'] for x in variant.get('evidence_refs',[])):fail('變體引用缺失')
    for concept in package['concepts']:
        if any(rid not in package['rules'] or package['rules'][rid].get('concept_id') != concept.get('id') for rid in concept.get('rule_ids',[])):fail('概念引用不一致')
    for menu in package['scene_menus']:
        if any(rid not in package['rules'] for rid in menu.get('primary_rule_ids',[])):fail('選單操作引用缺失')
    for item in [*package['rules'].values(),*package['variants'].values(),*package['evidence'].values()]:
        ref=item.get('provenance',{})
        if ref.get('source') not in package['sources'] or not text(ref.get('pointer')) or not ref['pointer'].startswith('/'):
            fail('缺少來源 ID 或 JSON Pointer；不會跟隨外部路徑')
    return package


def select_stage34(package, query):
    validate_package(package)
    fields={'scene_menu','selections','disabled_rule_ids','limit','max_chars','context_sha256'}
    if not isinstance(query,dict) or set(query)!=fields or not isinstance(query['selections'],list) or not strings(query['disabled_rule_ids']):fail('原生場景查詢欄位錯誤')
    if not isinstance(query['context_sha256'],str) or len(query['context_sha256'])!=64 or any(c not in '0123456789abcdef' for c in query['context_sha256']):fail('缺少場景與狀態綁定 SHA-256')
    for name,maximum in [('limit',20),('max_chars',50000)]:
        if type(query[name]) is not int or not 1<=query[name]<=maximum:fail('無效有界預算')
    menus={m['id']:m for m in package['scene_menus']}
    if query['scene_menu'] not in menus:fail('未知場景選單')
    if any(rid not in package['rules'] for rid in query['disabled_rule_ids']):fail('偏好引用未知操作')
    selected=[]; decisions=[]; used=0; seen=set()
    for selection in query['selections']:
        expected={'rule_id','variant_ids','why_this_scene','preconditions','failure_conditions','skip_when','preference_override'}
        if not isinstance(selection,dict) or set(selection)!=expected or not text(selection['rule_id']) or selection['rule_id'] not in package['rules'] or not strings(selection['variant_ids']) or not text(selection['why_this_scene']):fail('選擇缺少操作、理由或條件判斷')
        rid=selection['rule_id'];rule=package['rules'][rid]
        if rid in seen:fail('重複選擇操作')
        seen.add(rid)
        if any(v not in rule['variant_refs'] for v in selection['variant_ids']):fail('變體不是該操作的變體')
        override=selection['preference_override']
        if override is not None and (not isinstance(override,dict) or set(override)!={'guidance','reason','approval_ref'} or not all(text(v) for v in override.values())):fail('偏好覆寫须保留授權定位及理由')
        unknown=False; unmet=False
        for key,desired in [('preconditions','met'),('failure_conditions','absent'),('skip_when','absent')]:
            assessments=selection[key] if key!='skip_when' else [selection[key]]
            originals=rule[key] if key!='skip_when' else [rule[key]]
            if not isinstance(assessments,list) or len(assessments)!=len(originals):fail('須逐條保留原條件判斷')
            for item in assessments:
                if not isinstance(item,dict) or set(item)!={'status','reason'} or item['status'] not in ('met','not-met','present','absent','unknown') or not text(item['reason']):fail('條件判斷须有狀態與理由')
                unknown |= item['status']=='unknown'
                unmet |= item['status'] not in (desired,'unknown')
        reason='user_disabled' if rid in query['disabled_rule_ids'] else 'unknown_conditions' if unknown else 'unmet_or_failure_condition' if unmet else None
        if reason:
            decisions.append({'rule_id':rid,'decision':reason,'assessment':deepcopy(selection)});continue
        variants={vid:deepcopy(package['variants'][vid]) for vid in selection['variant_ids']}
        refs=set(rule['evidence_refs'])
        for variant in variants.values():refs.update(variant['evidence_refs'])
        evidence={eid:deepcopy(package['evidence'][eid]) for eid in sorted(refs)}
        source_ids={item['provenance']['source'] for item in [rule,*variants.values(),*evidence.values()]}
        entry={'rule_id':rid,'revision':package['schema_version'],'rule_sha256':digest(rule),
               'rule':deepcopy(rule),'variants':variants,'evidence':evidence,
               'effective_guidance':override['guidance'] if override else rule.get('suggested_operation'),
               'sources':{sid:deepcopy(package['sources'][sid]) for sid in sorted(source_ids)},
               'corrections':deepcopy([c for c in package['corrections'] if c.get('target_variant') in variants or c.get('target_evidence') in evidence]), 'selection':deepcopy(selection),
               'source_availability':'historical-provenance-only; external-files-unavailable',
               'authority':'candidate-support-only','review_status':'pending',
               'limits':deepcopy(package['limits'])}
        cost=len(json.dumps(entry,ensure_ascii=False,sort_keys=True))
        if len(selected)>=query['limit'] or used+cost>query['max_chars']:
            decisions.append({'rule_id':rid,'decision':'budget_excluded'});continue
        selected.append(entry);used+=cost;decisions.append({'rule_id':rid,'decision':'selected','why_this_scene':selection['why_this_scene']})
    return {'package_id':package.get('package_id'),'catalog_sha256':digest(package),'query_sha256':digest(query),
            'context_sha256':query['context_sha256'],'authority':'candidate-support-only','release_credit_granted':False,
            'selected':selected,'decisions':decisions,'selected_chars':used,'budget_unit':'serialized_unicode_characters_not_tokens',
            'source_availability':'external-provenance-unavailable','independent_semantic_review':'not-run'}

"""把既有研究的有界片段接入寫手輸入；不執行模型、不判定作品品質。"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import re

from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / '.agents/skills/novel-studio/references/optional/generic-craft'
CORE = ROOT / 'engine/verified-core/references'


def fail(message):
    raise StudioCoreError(message, code='RESEARCH_APPLICATION_INVALID')


def read_bytes(path, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        fail('研究資源缺少、不是一般檔案或超過讀取上限')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        fail('研究資源在讀取期間超過上限')
    return raw


def index():
    """既有十九模組索引；不是新的規則清單或完整研究 inventory。"""
    source = json.loads(read_bytes(GUIDE / 'RESEARCH-SOURCES.json', 1_000_000))
    return [{'module_id': s['module_id'], 'section_id': s['section_id']} for s in source['sections']]


def inspect_method(module_id, candidate_id):
    """讀既有 brief 的原資料；只解開指定模組，不載入全庫或私人原檔。"""
    sections = index()
    section = next((s for s in sections if s['module_id'] == module_id), None)
    if section is None or not text(candidate_id):
        fail('未知研究模組或候選定位')
    raw_guide = read_bytes(GUIDE / 'RESEARCH-GUIDE.md', 1_000_000)
    number = section['section_id'][1:]
    match = re.search(r'^## ' + number + r'\u3000[^\n]+\n(.*?)(?=^## |\Z)', raw_guide.decode('utf-8'), re.M | re.S)
    if match is None:
        fail('手冊節與既有來源索引不一致')
    result = {'module_id': module_id, 'candidate_id': candidate_id,
              'guide': {'locator': 'RESEARCH-GUIDE.md#' + section['section_id'],
                        'text': match.group(0).strip(), 'sha256': hashlib.sha256(raw_guide).hexdigest()},
              'authority': 'optional-candidate-support-only',
              'primary_source_verification': 'NOT_REVERIFIED', 'literary_effect': 'NOT_RUN'}
    if candidate_id != 'guide':
        raw_index = read_bytes(CORE / 'internalized-craft-system.json', 1_000_000)
        compiled = json.loads(raw_index)
        ref = next((s for s in compiled['module_shards'] if s['id'] == module_id), None)
        if ref is None:
            fail('已編譯核心沒有此模組；不可偽造或以手冊冒充同一候選')
        path = CORE / ref['path']
        if not path.resolve().is_relative_to(CORE.resolve()):
            fail('研究分片路徑越界')
        raw = read_bytes(path, 2_000_000)
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            fail('研究分片位元組漂移')
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            decoded = stream.read(16_000_001)
        if len(decoded) != ref['json_bytes'] or len(decoded) > 16_000_000 or hashlib.sha256(decoded).hexdigest() != ref['json_sha256']:
            fail('研究分片內容雜湊或容量不符')
        module = json.loads(decoded)
        if module['id'] != module_id:
            fail('研究分片身分不符')
        # Same fields as craft_system's deep brief, without its whole-library loader
        # or summary default that omits single-work observations and boundaries.
        selection = None
        locator = None
        for collection in ('cross_work_candidates', 'learned_options', 'boundary_options'):
            if candidate_id.startswith(collection + ':'):
                suffix = candidate_id[len(collection) + 1:]
                if not suffix.isdigit() or int(suffix) >= len(module[collection]):
                    fail('候選序號不存在')
                offset = int(suffix)
                selection, locator = module[collection][offset], f'/{collection}/{offset}'
                break
            for offset, item in enumerate(module[collection]):
                if item.get('candidate_id') == candidate_id:
                    selection, locator = item, f'/{collection}/{offset}'
                    break
            if selection is not None:
                break
        if selection is None:
            fail('候選不在既有模組；不得以任意標籤補造研究')
        result['core'] = {'locator': ref['path'] + '#' + locator, 'sha256': ref['sha256'],
                          'json_sha256': ref['json_sha256'], 'candidate': selection,
                          'inputs': module['inputs'], 'procedure': module['procedure'],
                          'failure_signals': module['failure_signals'], 'verification': module['verification'],
                          'evidence_summary': {k: module.get('evidence_summary', {}).get(k) for k in
                              ('analyzed_chapter_count', 'chapter_evidenced_work_count', 'aggregate_work_count',
                               'catalog_signal_work_count', 'executable_observation_count', 'observation_count',
                               'effective_observation_density') if module.get('evidence_summary', {}).get(k) is not None},
                          'source_status_scope': 'embedded-historical-claim; not fresh source verification'}
    result['method_sha256'] = digest(result)
    return result


def resolve_refs(context, refs):
    if not isinstance(refs, list) or not refs or not all(text(r) for r in refs) or len(refs) != len(set(refs)):
        fail('適用性判斷須引用本次場景、視角或狀態')
    observed = {}
    for ref in refs:
        if not isinstance(ref, str):
            fail('適用性依據格式錯誤')
        domain, _, key = ref.partition(':')
        values = (context['story_contract'].get(domain, {}) if domain in ('scene', 'viewpoint')
                  else context['current_state'] if domain == 'state' else {})
        if key not in values:
            fail('適用性依據未解析到目前場景／視角／狀態')
        observed[ref] = values[key]
    return observed


def application_context(prompt):
    return {k: prompt[k] for k in ('story_contract', 'current_state', 'planning_decisions',
                                   'project_writing_contract', 'task_constraints')}


def assessment_matches(expected, observed):
    """Canonical JSON consistency only; not permission or host attestation."""
    return digest(expected) == digest(observed)


def bind_assessment(notes, context):
    """助理作語義判斷；工具只解析依據、讀取原資料並綁定版本。"""
    fields = {'problem', 'considered', 'conclusion'}
    if not isinstance(notes, dict) or set(notes) != fields or not all(text(notes[k]) for k in ('problem', 'conclusion')) or not isinstance(notes['considered'], list):
        fail('不能將未查研究補成無適用研究；須有具體問題、已查候選與結論')
    if not notes['considered']:
        if (GUIDE / 'RESEARCH-SOURCES.json').is_file() or (CORE / 'internalized-craft-system.json').is_file():
            fail('已有可查資源時，空選擇不證明無適用研究；須查具體候選並說明')
        return {'schema_version': 1, 'context_sha256': digest(context), **notes}
    if len(notes['considered']) > 64:
        fail('單次資源讀取範圍過大；按眼前問題縮小範圍，這不是每章技法數量規定')
    considered, seen = [], set()
    for item in notes['considered']:
        required = {'module_id', 'candidate_id', 'decision', 'reason', 'evidence_refs',
                    'preconditions', 'limitations', 'project_application', 'expected_textual_sign', 'editor_question'}
        if not isinstance(item, dict) or set(item) != required or item['decision'] not in ('apply', 'not-applicable', 'unknown'):
            fail('研究判斷欄位或採用狀態錯誤')
        if not text(item['module_id']) or not text(item['candidate_id']):
            fail('研究模組與候選定位必須為文字')
        if not all(text(item[k]) for k in ('reason', 'preconditions', 'limitations')):
            fail('需說明本案適用前提與失效邊界；不是選幾條即算有用')
        if item['decision'] == 'apply' and not all(text(item[k]) for k in ('project_application', 'expected_textual_sign', 'editor_question')):
            fail('採用項須說明本作如何寫、可觀察徵象與編修問題')
        if any(not isinstance(item[k], str) for k in ('project_application', 'expected_textual_sign', 'editor_question')):
            fail('專案化判斷必須為文字')
        key = (item['module_id'], item['candidate_id'])
        if key in seen:
            fail('重複研究候選')
        seen.add(key)
        method = inspect_method(*key)
        considered.append({**item, 'observed_context': resolve_refs(context, item['evidence_refs']),
                           'method_sha256': method['method_sha256']})
    return {'schema_version': 1, 'context_sha256': digest(context), 'problem': notes['problem'],
            'conclusion': notes['conclusion'], 'considered': considered}


def writer_support(assessment, context, *, max_chars):
    if assessment is None:
        return {'status': 'LEGACY_NOT_ASSESSED', 'writer_input_prepared': False,
                'model_execution': 'NOT_RUN', 'text_effect': 'NOT_RUN', 'human_acceptance': 'NOT_RUN'}
    fields = {'schema_version', 'context_sha256', 'problem', 'conclusion', 'considered'}
    if not isinstance(assessment, dict) or set(assessment) != fields or type(assessment['schema_version']) is not int or assessment['schema_version'] != 1 or assessment['context_sha256'] != digest(context):
        fail('研究適用性未綁定目前場景；需重新判斷')
    if not isinstance(assessment['considered'], list) or any(not isinstance(i, dict) for i in assessment['considered']):
        fail('研究判斷清單格式錯誤')
    # Revalidate judgments and source bytes; never trust a persisted caller body.
    notes = {k: assessment[k] for k in ('problem', 'conclusion')}
    notes['considered'] = [{k: v for k, v in item.items() if k not in ('observed_context', 'method_sha256')}
                           for item in assessment['considered']]
    if not assessment_matches(bind_assessment(notes, context), assessment):
        fail('研究候選或依據已漂移，不能沿用舊適用性判斷')
    applied = []
    for item in assessment['considered']:
        if item['decision'] == 'apply':
            material = inspect_method(item['module_id'], item['candidate_id'])
            if material['method_sha256'] != item['method_sha256']:
                fail('準備寫手內容期間研究來源漂移')
            applied.append({'assessment': item, 'source_material': material})
    unresolved = [i['candidate_id'] for i in assessment['considered'] if i['decision'] == 'unknown']
    status = ('PREPARED_FOR_WRITER' if applied else 'ASSESSED_UNRESOLVED' if unresolved
              else 'ASSESSED_NONE_ADOPTED' if assessment['considered'] else 'SOURCE_UNAVAILABLE')
    result = {'status': status, 'unresolved_candidates': unresolved,
              'problem': assessment['problem'], 'conclusion': assessment['conclusion'],
              'considered': [{k: v for k, v in item.items() if item['decision'] != 'apply' or
                              k in ('module_id', 'candidate_id', 'decision', 'reason', 'method_sha256')}
                             for item in assessment['considered']], 'applied': applied,
              'applicability_verification': 'caller-assessed; not independently established by field completeness',
              'instruction': '先依本作契約處理眼前問題；方法是可撤回支援，不複製來源情節或措辭。不為展示研究插入解說；若妨礙人物、因果、對白、節奏或語感，向編輯提出具體反例。非線性與留白不自動算因果錯誤；敘事量測不作通用門檻。',
              'writer_input_prepared': True, 'methods_in_writer_input': len(applied), 'model_execution': 'NOT_RUN',
              'text_effect': 'NOT_RUN', 'human_acceptance': 'NOT_RUN', 'release_credit_granted': False}
    if len(json.dumps(result, ensure_ascii=False)) > max_chars:
        fail('研究支援超過本次字元預算；縮小所查範圍，不靜默刪除邊界與依據')
    return result


def store_handoff(ledger, request_path, prepared):
    """沿既有 tool-report 保存實際準備內容；不是新帳本或模型執行收據。"""
    from runtime.studio.narrative_memory import registered
    from runtime.studio.studio_core import atomic_write_json, confined
    if prepared['writer_handoff'] is None:
        return None
    request_path = Path(request_path)
    request_path = (request_path.resolve().relative_to(ledger.project_root.resolve()).as_posix()
                    if request_path.is_absolute() else request_path.as_posix())
    _, record = registered(ledger, request_path, {'tool-report'})
    if record['sha256'] != prepared['receipt']['request_sha256']:
        fail('寫手交接未綁定目前請求位元組')
    data = {'kind': 'research-writer-preparation', 'request_path': request_path,
            'request_sha256': record['sha256'], 'context_sha256': prepared['receipt']['context_sha256'],
            'input': prepared['writer_handoff']['input'], 'dispatch_status': 'NOT_SENT'}
    relative = f'.studio-work/{ledger.task_id}/research-handoff-{record["sha256"][:16]}-{digest(data)}.json'
    path = confined(ledger.project_root, relative)
    if path.exists() and json.loads(read_bytes(path, 16_000_000)) != data:
        fail('既有寫手準備快照不同；保留並拒絕覆寫')
    if not path.exists():
        atomic_write_json(path, data)
    ledger.record_artifact(relative, kind='tool-report', role='director', revision=digest(data))
    return relative


def review_preparation(ledger, request, handoff_path=None):
    """讀已保存的歷史準備，不以目前可生成資格刪除過去的編修依據。"""
    from runtime.studio.narrative_memory import registered
    request = Path(request)
    request = (request.resolve().relative_to(ledger.project_root.resolve()).as_posix()
               if request.is_absolute() else request.as_posix())
    _, request_record = registered(ledger, request, {'tool-report'})
    candidates = []
    paths = [handoff_path] if handoff_path else [p for p, r in ledger.load(create=False)['artifacts'].items()
             if r['current']['kind'] == 'tool-report' and Path(p).name.startswith('research-handoff-' + request_record['sha256'][:16] + '-')]
    if len(paths) > 64:
        fail('準備快照超出有界檢索範圍，請明示 handoff')
    for relative in paths:
        path, record = registered(ledger, relative, {'tool-report'})
        raw = read_bytes(path, 16_000_000)
        if hashlib.sha256(raw).hexdigest() != record['sha256']:
            fail('讀取期間寫手準備快照漂移')
        data = json.loads(raw)
        if data.get('kind') != 'research-writer-preparation' or data.get('request_path') != request:
            if handoff_path:
                fail('指定交接快照不屬於此請求')
            continue
        if data.get('request_sha256') != request_record['sha256'] or data.get('dispatch_status') != 'NOT_SENT':
            fail('準備快照與原請求不符，或試圖冒充派送證據')
        packet = json.loads(data['input'])
        if digest(packet) != data.get('context_sha256'):
            fail('歷史寫手準備內容與雜湊不符')
        candidates.append((relative, packet, data['context_sha256'], record['sha256']))
    if len(candidates) > 1:
        fail('同請求有多份準備內容，請明示 handoff，不猜測是哪次寫作')
    return candidates[0] if candidates else None


def review_draft(project, task, revision, request, draft_path, observations, *, handoff_path=None):
    """既有外部稿件的行定位與編輯判斷；不改稿、不推論真人效果。"""
    from runtime.studio.generation_preflight import prepare
    from runtime.studio.narrative_memory import registered
    from runtime.studio.studio_core import TaskStateLedger
    ledger = TaskStateLedger(project, task, 'drafting', revision)
    frozen = review_preparation(ledger, request, handoff_path)
    if frozen is None:
        prepared = prepare(project, task, revision, Path(request))
        handoff, packet, context_hash, handoff_hash = None, prepared['prompt'], prepared['receipt']['context_sha256'], None
    else:
        handoff, packet, context_hash, handoff_hash = frozen
    support = packet['research_application']
    manual = packet.get('manual_research_application', {})
    if manual and frozen is None:
        fail('手動研究編修須引用已保存的精確寫手快照；先 scene_prepare 或 prepare-generation --record')
    if support['status'] == 'LEGACY_NOT_ASSESSED' and not manual:
        fail('舊請求沒有研究適用性判斷，不能事後標成研究落地驗收')
    path, record = registered(ledger, draft_path, {'draft'})
    raw = read_bytes(path, 16_000_000)
    if hashlib.sha256(raw).hexdigest() != record['sha256']:
        fail('讀取期間草稿位元組漂移，不能把行定位綁到另一修訂版')
    lines = raw.decode('utf-8').splitlines(keepends=True)
    methods = {r['assessment']['module_id'] + '/' + r['assessment']['candidate_id'] for r in support.get('applied', [])}
    methods.update(r['method'] for r in manual.get('applied', []))
    if not isinstance(observations, list):
        fail('編修觀察須為有定位的清單')
    output, seen = [], set()
    for item in observations:
        fields = {'method', 'line_start', 'line_end', 'finding', 'effect', 'reason', 'next_action'}
        if not isinstance(item, dict) or set(item) != fields or item['method'] not in methods or item['method'] in seen:
            fail('編修觀察必須對應已準備的方法')
        a, b = item['line_start'], item['line_end']
        if type(a) is not int or type(b) is not int or not 1 <= a <= b <= len(lines):
            fail('編修觀察超出目前草稿行範圍')
        if item['finding'] not in ('supports', 'refutes', 'not-observed') or item['effect'] not in ('helpful', 'harmful', 'unclear') or not all(text(item[k]) for k in ('reason', 'next_action')):
            fail('需說明本段是否落地、讀感影響及下一步；不得由方法數量推算效果')
        seen.add(item['method'])
        output.append({**item, 'line_sha256': hashlib.sha256(''.join(lines[a-1:b]).encode()).hexdigest()})
    return {'status': 'EDITOR_OBSERVATIONS_RECORDED', 'context_sha256': context_hash,
            'preparation_path': handoff, 'preparation_sha256': handoff_hash,
            'generation_linkage': 'caller-selected-preparation; not proof of model use',
            'draft_path': draft_path, 'draft_sha256': hashlib.sha256(raw).hexdigest(),
            'observations': output, 'unreviewed_methods': sorted(methods - seen),
            'semantic_verification': 'caller-editor-judgment; not independent execution or quality evidence',
            'model_execution': 'NOT_PROVEN', 'quality_improvement_claimed': False,
            'human_acceptance': 'NOT_RUN', 'release_credit_granted': False, 'prose_mutated': False}

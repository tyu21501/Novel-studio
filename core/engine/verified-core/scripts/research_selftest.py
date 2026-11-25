#!/usr/bin/env python3
"""Non-mutating regression tests for identity, synchronization, and learning."""
from __future__ import annotations
import copy
import hashlib
import importlib.util
import json
import tempfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
ROOT = Path(__file__).resolve().parents[1]

def require(condition: bool, message: object='self-test assertion failed') -> None:
    if not condition:
        raise AssertionError(message)

def load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'cannot load {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def main() -> int:
    research = load_module('chapter_research_db', ROOT / 'scripts' / 'chapter_research_db.py')
    learning = load_module('novel_learning', ROOT / 'scripts' / 'novel_learning.py')
    craft = load_module('craft_system', ROOT / 'scripts' / 'craft_system.py')
    governance_tool = load_module('research_governance', ROOT / 'scripts' / 'research_governance.py')
    corpus_research = load_module('user_corpus_research', ROOT / 'scripts' / 'user_corpus_research.py')
    corpus_index = load_module('user_corpus_index', ROOT / 'scripts' / 'user_corpus_index.py')
    corpus_reader = load_module('user_corpus_reader', ROOT / 'scripts' / 'user_corpus_reader.py')
    corpus_storage = load_module('user_corpus_storage_selftest', ROOT / 'scripts' / 'user_corpus_storage.py')
    ranking = research.load_json(research.RANKING_DB)
    inventory = research.load_json(research.INVENTORY_DB)
    database = research.load_json(research.RESEARCH_DB)
    states = research.expand_inventory(inventory)
    for state in states:
        synthetic = {'platform': state['platform'], 'section': state['section'], 'chart': state['chart'], 'category': state['category']}
        require(research.snapshot_state_id(synthetic, states) == state['id'], state['id'])
    require(research.make_work_id('qidian', '同名作品') != research.make_work_id('fanqie', '同名作品'), 'assertion failed at line 65')
    before = copy.deepcopy(database)
    work = before['works'][0]
    work['aliases'].append('PRESERVATION_ALIAS')
    work['identity']['aliases'].append('PRESERVATION_ALIAS')
    work['identity']['provenance'].append({'source_type': 'selftest', 'locator': 'PRESERVATION_SENTINEL'})
    work['aggregate_metrics'] = {'preservation_sentinel': 1}
    chapter = work['chapters'][0]
    chapter['status'] = 'analyzed'
    chapter['analysis'] = {field: '未出現' if field == 'internet_language' else 'PRESERVATION_SENTINEL' for field in research.ANALYSIS_FIELDS}
    chapter['source_url'] = 'https://example.invalid/chapter/1'
    chapter['accessed_at'] = '2026-07-16'
    chapter['catalog_title'] = 'PRESERVATION_SENTINEL'
    research.refresh_work_derived_fields(work)
    research.refresh_database_derived_fields(before)
    after = research.build_database(ranking, inventory, before)
    require(not research.research_preservation_errors(before, after), 'assertion failed at line 90')
    after_work = next((item for item in after['works'] if item['work_id'] == work['work_id']))
    require('PRESERVATION_ALIAS' in after_work['aliases'], 'assertion failed at line 92')
    require(work['identity']['provenance'] == after_work['identity']['provenance'], 'assertion failed at line 93')
    require(after_work['aggregate_metrics'] == {'preservation_sentinel': 1}, 'assertion failed at line 94')
    after_chapter = after_work['chapters'][0]
    require(after_chapter['analysis'] == chapter['analysis'], 'assertion failed at line 96')
    require(after_chapter['source_url'] == chapter['source_url'], 'assertion failed at line 97')
    require(after_chapter['catalog_title'] == chapter['catalog_title'], 'assertion failed at line 98')
    after_errors, _ = research.validate(after, strict=True)
    require(not after_errors, after_errors)
    errors, _ = research.validate(database, strict=True)
    require(not errors, errors)
    alias_args = SimpleNamespace(work_id=[], title=['沒錢修什麼仙？'], platform=None, category=None, min_grade='B', max_works=5)
    alias_matches = learning.select_works(database, alias_args)
    require(len(alias_matches) == 1, 'assertion failed at line 114')
    require(alias_matches[0]['title'] == '没钱修什么仙？', 'assertion failed at line 115')
    eligible = [item for item in database['works'] if learning.is_eligible(item, 'B')]
    require(eligible, 'expected at least one evidence-scoped learning profile')
    brief = learning.build_brief(database, eligible[:5])
    require(brief['reference_work_count'] == min(len(eligible), 5), 'assertion failed at line 124')
    require(all((key in brief['dimensions'] for key in learning.DIMENSIONS)), 'assertion failed at line 125')
    combined = learning.load_research_data()
    governance = governance_tool.build_governance(combined)
    require(not governance_tool.validate_governance(governance, combined), 'assertion failed at line 129')
    require('generated_at' not in governance, 'governance must not use a calendar date as its version')
    require(governance['version_selector'] == 'active_source_fingerprint', 'governance version selector mismatch')
    require(governance['active_revision'] == governance['source_fingerprint'], 'active governance revision mismatch')
    stale_governance = copy.deepcopy(governance)
    stale_governance['active_revision'] = '0' * 64
    require(governance_tool.validate_governance(stale_governance, combined), 'content-revision mismatch was not rejected')
    require(governance['governance_complete'], 'assertion failed at line 130')
    require(governance['summary']['database_records'] == len(combined['works']), 'assertion failed at line 131')
    require(governance['schema_version'] == '1.2', 'expanded governance schema mismatch')
    require(governance['summary']['analyzed_chapters'] == combined['cohort']['analyzed_chapter_records'], 'expanded analyzed chapter total mismatch')
    require(governance['summary']['exact_source_chapters'] == combined['cohort']['provenanced_chapter_records'], 'expanded exact-source total mismatch')
    require(governance['summary']['chapters_without_preserved_revision'] == 0, 'analyzed chapter lacks an immutable revision')
    require(governance['summary']['aggregate_lagging_analyzed_chapters'] == sum((record['evidence']['aggregate']['lagging_analyzed_chapter_count'] for row in governance['titles'] for record in row['records'])), 'aggregate lag summary mismatch')
    require(governance['summary']['aggregate_scope_unknown_analyzed_chapters'] == sum((record['evidence']['aggregate']['scope_unknown_analyzed_chapter_count'] for row in governance['titles'] for record in row['records'])), 'aggregate unknown-scope summary mismatch')
    analyzed_governance_records = [record for row in governance['titles'] for record in row['records'] if record['evidence']['analyzed_chapter_count']]
    require(analyzed_governance_records, 'expanded governance lacks analyzed work rows')
    require(all(('coverage_shape' in record['evidence'] and 'aggregate' in record['evidence'] and 'source_index' in record['evidence'] for record in analyzed_governance_records)), 'expanded governance axes are incomplete')
    governance_markdown = governance_tool.render_markdown(governance)
    require('## 已分析作品' in governance_markdown and '### 稀疏分析實際章段' in governance_markdown, 'expanded chapter status is absent from governance markdown')
    chapter_status = governance_tool.build_status_payload(governance)
    require(chapter_status['active_revision'] == governance['active_revision'], 'chapter status active revision mismatch')
    require(len(chapter_status['works']) == governance['summary']['database_records'], 'chapter status work coverage mismatch')
    require(all(('analyzed_chapters' not in work['chapter_analysis'] for work in chapter_status['works'])), 'chapter status duplicates individual chapter numbers')
    require(all(('continuous_windows' in work['chapter_analysis'] for work in chapter_status['works'])), 'chapter status omits exact coverage windows')
    require(all((not row['counted_as_learned'] for row in governance['titles'] if row['analysis_state'] != 'chapter_analyzed')), 'assertion failed at line 132')
    internalized = craft.build_system(combined)
    require(not craft.validate_system(internalized, combined), 'assertion failed at line 138')
    require(len(internalized['modules']) == len(craft.MODULES), 'assertion failed at line 139')
    craft_markdown = craft.render_markdown(internalized)
    require('## 技法學習狀態總表' in craft_markdown, 'expanded craft status table is absent')
    require('採／避／界／紋／假' in craft_markdown, 'craft candidate roles are not expanded')
    craft_status = craft.build_status_payload(internalized)
    require(craft_status['version_selector'] == 'source_fingerprint', 'craft status version selector mismatch')
    require(craft_status['active_revision'] == internalized['source_fingerprint'], 'craft status active revision mismatch')
    require(len(craft_status['modules']) == len(craft.MODULES), 'craft status module coverage mismatch')
    require(all((module['cross_work_candidates'] for module in craft_status['modules'])), 'craft status lacks cross-work candidate details')
    require(craft.generic_scaffold_reason('主要人物圍繞「測試事件」調整目標；選擇依當章可知資訊。') == 'generic_character_goal', 'assertion failed at line 140')
    require(craft.generic_scaffold_reason('把談判者的公開報價、退出條件與實際成交價分開追蹤。') is None, 'assertion failed at line 146')
    for module in internalized['modules']:
        learned_options = module['learned_options']
        require(module['internalization_status'] == 'cross_work_validated', 'assertion failed at line 151')
        require(module['cross_work_candidates'], 'assertion failed at line 152')
        require(all((candidate['work_count'] >= 2 and len(candidate['evidence_anchors']) >= 2 for candidate in module['cross_work_candidates'])), 'assertion failed at line 153')
        require(module['maturity_axes']['cross_work_synthesis']['status'] == 'validated', 'assertion failed at line 158')
        require(module['maturity_axes']['reader_validation']['status'] in {'observed', 'textual_effect_hypothesis_only'}, 'assertion failed at line 162')
        require(all((craft.generic_scaffold_reason(option['mechanism']) is None for option in learned_options)), 'assertion failed at line 166')
        role_lists = {'adopt': module['learned_options'], 'boundary': module['boundary_options'], 'avoid': module['avoid_options'], 'source_fingerprint_do_not_copy': module['source_fingerprint_cautions'], 'hypothesis': module['effect_hypotheses']}
        require(all((option['candidate_role'] == role for role, options in role_lists.items() for option in options)), 'assertion failed at line 179')
        available_dimensions = {option['dimension'] for option in learned_options}
        preview_dimensions = {option['dimension'] for option in learned_options[:12]}
        require(len(preview_dimensions) >= min(3, len(available_dimensions)), 'assertion failed at line 190')
        summary = module['evidence_summary']
        require(summary['executable_observation_count'] + summary['excluded_scaffold_observation_count'] == summary['observation_count'], 'assertion failed at line 192')
        require(summary['retained_candidate_count'] == sum((len(options) for options in role_lists.values())), 'assertion failed at line 197')
    with tempfile.TemporaryDirectory() as temporary_directory:
        compiled_path = Path(temporary_directory) / 'compiled.json'
        shard_directory = craft.write_sharded_system(compiled_path, internalized)
        reloaded = craft.load_json(compiled_path)
        require(reloaded['modules'] == internalized['modules'], 'assertion failed at line 204')
        require(len(list(shard_directory.glob('*.json.gz'))) == len(craft.MODULES), 'assertion failed at line 205')
        require(reloaded['storage_format'] == 'sharded_modules_gzip_v2', 'assertion failed at line 206')
        require(all((reference['compression'] == 'gzip' and reference['bytes'] > 0 and (reference['json_bytes'] > reference['bytes']) for reference in reloaded['module_shards'])), 'assertion failed at line 207')
    require(len(internalized['capability_systems']) == 7, 'assertion failed at line 213')
    grouped_module_ids = [module_id for capability_system in internalized['capability_systems'] for module_id in capability_system['module_ids']]
    require(len(grouped_module_ids) == len(set(grouped_module_ids)), 'assertion failed at line 219')
    require(set(grouped_module_ids) == {module['id'] for module in craft.MODULES}, 'assertion failed at line 220')
    require(set(craft.MODE_MODULES['finalization']) == {module['id'] for module in craft.MODULES}, 'assertion failed at line 221')
    require(all((source['grade'] != 'D' for source in internalized['source_works'])), 'assertion failed at line 222')
    if combined['cohort']['analyzed_chapter_records'] == 0:
        require(not any((module['maturity'].startswith('chapter_evidenced') for module in internalized['modules'])), 'assertion failed at line 224')
    routed = craft.build_application_brief(internalized, 'drafting', None, ['對白與章尾需要改善'], [], 2)
    routed_ids = {module['id'] for module in routed['selected_modules']}
    require('dialogue_performance' in routed_ids, 'assertion failed at line 237')
    require('ending_payoff' in routed_ids, 'assertion failed at line 238')
    require('domain_lens_integration' not in routed_ids, 'assertion failed at line 239')
    require('consent_safety_consequence' not in routed_ids, 'assertion failed at line 240')
    require(routed_ids == {'dialogue_performance', 'ending_payoff'}, 'assertion failed at line 241')
    require(routed['execution_stages'], 'assertion failed at line 242')
    require(routed['execution_stages'][0]['id'] == 'scene', 'assertion failed at line 243')
    require(all((module.get('system_id') for module in routed['selected_modules'])), 'assertion failed at line 244')
    dialogue_module = next((module for module in craft.MODULES if module['id'] == 'dialogue_performance'))
    continuity_module = next((module for module in craft.MODULES if module['id'] == 'continuity_causality'))
    domain_module = next((module for module in craft.MODULES if module['id'] == 'domain_lens_integration'))
    staging_module = next((module for module in craft.MODULES if module['id'] == 'staging_camera_language'))
    consent_module = next((module for module in craft.MODULES if module['id'] == 'consent_safety_consequence'))
    require(any(('策略性主張' in step for step in dialogue_module['procedure'])), 'assertion failed at line 261')
    require(any(('差別定價' in step for step in dialogue_module['procedure'])), 'assertion failed at line 262')
    require(any(('不同價格' in gate for gate in dialogue_module['verification'])), 'assertion failed at line 263')
    require(any(('角色手段' in step for step in continuity_module['procedure'])), 'assertion failed at line 264')
    require(any(('成交價' in step for step in continuity_module['procedure'])), 'assertion failed at line 265')
    require(any(('誤判' in signal for signal in continuity_module['failure_signals'])), 'assertion failed at line 266')
    require(any(('實證知識' in step for step in domain_module['procedure'])), 'assertion failed at line 267')
    require(any(('空間錨點' in step for step in staging_module['procedure'])), 'assertion failed at line 268')
    require('不刪除題材' in consent_module['purpose'], 'assertion failed at line 269')
    require(any(('侵害' in gate and '均可保留' in gate for gate in consent_module['verification'])), 'assertion failed at line 270')
    require(any(('風險標記' in step and '負權重' in step for step in consent_module['procedure'])), 'assertion failed at line 271')
    require(any(('詐騙' in gate and '學習資格' in gate for gate in consent_module['verification'])), 'assertion failed at line 272')
    domain_routed_ids = {module['id'] for module in craft.select_modules(internalized, 'drafting', ['以犯罪心理學與易經輔佐場景'], [])}
    require('domain_lens_integration' in domain_routed_ids, 'assertion failed at line 285')
    staging_routed_ids = {module['id'] for module in craft.select_modules(internalized, 'drafting', ['場面調度、人物走位與鏡頭語言需要改善'], [])}
    require('staging_camera_language' in staging_routed_ids, 'assertion failed at line 295')
    consent_routed_ids = {module['id'] for module in craft.select_modules(internalized, 'developmental_review', ['檢查親密場景的同意、權力差與後果'], [])}
    require('consent_safety_consequence' in consent_routed_ids, 'assertion failed at line 305')
    crime_routed_ids = {module['id'] for module in craft.select_modules(internalized, 'developmental_review', ['檢查詐騙、背叛、掩蓋罪行與成功逃脫的技法'], [])}
    require('consent_safety_consequence' in crime_routed_ids, 'assertion failed at line 315')
    consent_card = next((module for module in internalized['modules'] if module['id'] == 'consent_safety_consequence'))
    require('風險標記只界定適用條件，不降低學習資格' in consent_card['application_rule'], 'assertion failed at line 321')
    consent_keywords = consent_card['evidence_keywords']
    require(all((any((keyword.casefold() in option['mechanism'].casefold() for keyword in consent_keywords)) for option in consent_card['learned_options'])), 'assertion failed at line 323')
    required_craft_dimensions = {'prose_style', 'writing_methods', 'diction', 'internet_language', 'dialogue_script', 'paragraph_line_rhythm', 'chapter_opening', 'chapter_ending', 'cross_chapter_transition'}
    require(required_craft_dimensions <= set(learning.DIMENSIONS), 'assertion failed at line 339')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / '0070-0072.txt'
        source.write_bytes('正文 第七十章 探查\n甲\n正文 地七十一章 蕭家形勢\n乙\n正文 第七十二章 初學煉藥\n丙\n'.encode('big5'))
        repaired_segment = corpus_index.scan_source(source, 'big5')
        repaired_chapters = repaired_segment['chapters']
        require([item['chapter_number'] for item in repaired_chapters] == [70, 71, 72], 'assertion failed at line 352')
        require(repaired_chapters[1]['heading_repair'] == '正文地→正文第', 'assertion failed at line 353')
        require(all((item['boundary_confidence'] == 'high' for item in repaired_chapters)), 'assertion failed at line 354')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / '0086-0088.txt'
        source.write_bytes('正文 第八十六章 挑戰\n甲\n正文 第八十七 下殺手\n乙\n正文 第八十八章 落幕\n丙\n'.encode('big5'))
        repaired_segment = corpus_index.scan_source(source, 'big5')
        repaired_chapters = repaired_segment['chapters']
        require([item['chapter_number'] for item in repaired_chapters] == [86, 87, 88], 'assertion failed at line 367')
        require(repaired_chapters[1]['heading_repair'] == '補章字', 'assertion failed at line 368')
        require(all((item['boundary_confidence'] == 'high' for item in repaired_chapters)), 'assertion failed at line 369')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / 'range-with-trailing-chapter.txt'
        source.write_text('第一章 甲\n正文甲\n第二章 乙\n正文乙\n第三章 丙\n正文丙\n第四章 丁\n正文丁\n', encoding='utf-8')
        bounded_segment = corpus_index.scan_source(source, 'utf-8', expected_range=(1, 3))
        bounded_chapters = bounded_segment['chapters']
        require([item['chapter_number'] for item in bounded_chapters] == [1, 2, 3], 'bounded range must select only requested chapters')
        require(bounded_chapters[-1]['line_end'] == 6, 'bounded range must stop before the next real heading')
        require(bounded_chapters[-1]['boundary_confidence'] == 'high', 'bounded range sentinel must preserve high confidence')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / 'volume-reset.txt'
        source.write_text('第一部 起始\n第一章 甲\n正文甲\n第二章 乙\n正文乙\n第二部 轉折\n第一章 丙\n正文丙\n第二章 丁\n正文丁\n', encoding='utf-8')
        occurrence_segment = corpus_index.scan_source(source, 'utf-8', numbering_mode='occurrence', expected_range=(1, 4))
        occurrence_chapters = occurrence_segment['chapters']
        require([item['chapter_number'] for item in occurrence_chapters] == [1, 2, 3, 4], 'assertion failed at line 391')
        require([item['source_chapter_number'] for item in occurrence_chapters] == [1, 2, 1, 2], 'assertion failed at line 392')
        require([item['source_section_number'] for item in occurrence_chapters] == [1, 1, 2, 2], 'assertion failed at line 393')
        require(all((item['boundary_confidence'] == 'high' for item in occurrence_chapters)), 'assertion failed at line 394')
        sanitized = corpus_research.sanitize_manifest({'manifest_type': 'fiction_locator_index', 'policy': {'source_basis': 'publicly_accessible_fallback_text', 'analysis_source_url': 'https://example.invalid/book', 'storage_rights': 'derivative_analysis_only'}, 'numbering_mode': 'occurrence', 'segments': [occurrence_segment], 'chapters': occurrence_chapters})
        require(sanitized['numbering_mode'] == 'occurrence', 'assertion failed at line 403')
        require(sanitized['chapters'][2]['source_section_title'] == '轉折', 'assertion failed at line 404')
        require(sanitized['policy']['source_basis'] == 'publicly_accessible_fallback_text', 'public fallback source basis was dropped')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / 'combined-section-headings.txt'
        source.write_text('第一卷 開端 第一章 甲\n正文甲\n第一卷 開端 第二章 乙\n正文乙\n第二部 第一章 丙\n正文丙\n第二部 通知\n副文本\n第二部 第二章 丁\n正文丁\n第二部 第三 戊\n正文戊\n第七集 浴血修羅 第一章 己\n正文己\n第七集 浴血修羅 第二章 庚\n正文庚\n', encoding='utf-8')
        combined_segment = corpus_index.scan_source(source, 'utf-8', numbering_mode='occurrence', expected_range=(1, 7))
        combined_chapters = combined_segment['chapters']
        require([item['chapter_number'] for item in combined_chapters] == [1, 2, 3, 4, 5, 6, 7], 'assertion failed at line 428')
        require([item['source_chapter_number'] for item in combined_chapters] == [1, 2, 1, 2, 3, 1, 2], 'assertion failed at line 437')
        require([item['source_section_number'] for item in combined_chapters] == [1, 1, 2, 2, 2, 7, 7], 'assertion failed at line 446')
        require([item.get('source_section_title') for item in combined_chapters] == ['開端', '開端', None, None, None, '浴血修羅', '浴血修羅'], 'assertion failed at line 455')
        require([item['title'] for item in combined_chapters] == ['甲', '乙', '丙', '丁', '戊', '己', '庚'], 'assertion failed at line 464')
        require(combined_chapters[4]['heading_repair'] == '補章字', 'assertion failed at line 473')
        require(all((item['boundary_confidence'] == 'high' for item in combined_chapters)), 'assertion failed at line 474')
    cleaned = corpus_reader.clean_lines(['正文 第八十一章 察覺', '', '真正的小說章尾。', '', '（下章更新或許會在一兩點左右，建議天明再看。）'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 485')
    cleaned = corpus_reader.clean_lines(['正文 第八十六章 挑戰', '真正的小說章尾。', '（這是昨天的第二更，抱歉了，晚上出去辦了點事，所以耽擱了。）'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 494')
    cleaned = corpus_reader.clean_lines(['正文 第八十四章 廢掉', '真正的小說章尾。', '[ 本帖最後由 1006869617 於 2009-5-27 04:45 PM 編輯 ]'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 503')
    cleaned = corpus_reader.clean_lines(['正文 第八十七 下殺手', '真正的小說章尾。', '（這是昨天的第三更，^_^，大家還有推薦票咩？）'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 512')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第九章 測試', '第一個場景。', '※※※※※※※※', '第二個正文場景。', '※※※※※※※※', '說明兩點:一，站務內容。二，角色預告。'])
    require(cleaned == ['第一個場景。', '※※※※※※※※', '第二個正文場景。'], 'assertion failed at line 524')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第十章 測試', '真正的小說章尾。', '※※※※※※※※', '以下是本文作者對兩個角色的採訪：', '作者與角色的章外對話。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 539')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第十一章 測試', '真正的小說章尾。', '起點中文網歡迎廣大書友光臨閱讀。', 'Copyright(C) All Rights Reserved'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 549')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第十二章 測試', '推薦朋友的一本書：《測試書》', '地址：http://example.invalid', '~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~', '真正的小說開頭。', '真正的小說章尾。'])
    require(cleaned == ['真正的小說開頭。', '真正的小說章尾。'], 'assertion failed at line 561')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第十三章 測試', '今天更新的這章結尾部分加了最新內容。', '之所以提醒一下，因為今天更新時發生了一些問題。', '更新不會停止，還會繼續。', '※※※※※※※※', '第一個正文場景。', '※※※', '第二個正文場景。', '※※※※※※※※', '兄弟們，神墓惡搞結束了，請大家支持！'])
    require(cleaned == ['第一個正文場景。', '※※※', '第二個正文場景。'], 'assertion failed at line 577')
    cleaned = corpus_reader.clean_lines(['第五卷 風起 第十四章 測試', '真正的小說章尾。', '~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~', '好吧，我承認我邪惡，不斷折磨主角，還有一章。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 591')
    cleaned = corpus_reader.clean_lines(['第七集 浴血修羅 第九章 測試', '真正的小說章尾。', '~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~', '再傳這一章時我猶豫了很久。', '後續作者說明。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 602')
    cleaned = corpus_reader.clean_lines(['第十四集 上古奇屍 第十二章 測試', '書友手打章節，轉載請保留。', '看完後覺得好的請支持作者一票！', '真正的小說開頭。', '真正的小說章尾。', '書友手打章節，轉載請保留。', '看完後覺得好的請支持作者一票！'])
    require(cleaned == ['真正的小說開頭。', '真正的小說章尾。'], 'assertion failed at line 615')
    cleaned = corpus_reader.clean_lines(['第十五卷 豐都大戰 第四章 測試', '真正的小說章尾。', '某人——她，終於要出現了，我想絕大多數人都喜歡她。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 624')
    cleaned = corpus_reader.clean_lines(['第十五卷 豐都大戰 第八章 測試', '前半句，www。後半句。', '另一句。【www.整理收藏】會員手打', '書友手打正文仍然繼續。', '整理收藏章尾。'])
    require(cleaned == ['前半句，後半句。', '另一句。', '正文仍然繼續。', '章尾。'], 'assertion failed at line 635')
    cleaned = corpus_reader.clean_lines(['第十六卷 西土 第三章 測試', '書友手打章節，轉載清保留。', '如果覺得好，請投作者一票！', '真正的小說正文。'])
    require(cleaned == ['真正的小說正文。'], 'assertion failed at line 650')
    cleaned = corpus_reader.clean_lines(['第二部 第一章 測試', '真正的小說章尾。', '嗯嗯，有書友發問，上一章是不是太強了？', '我說的是下週開始一天一章。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 660')
    cleaned = corpus_reader.clean_lines(['第二部 第四章 測試', '真正的小說章尾。', '以前神墓是周推薦榜上的常客。', '希望恢復更新後，兄弟們多砸推薦票和訂閱。', '本週日晚上更新沖榜。', '本集將有一個高潮。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 672')
    cleaned = corpus_reader.clean_lines(['第二部 第四章 測試', '真正的小說章尾。', '＃＃＃＃＃＃＃＃', '以下不收費。', '作者更新說明。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 683')
    cleaned = corpus_reader.clean_lines(['第二部 第五章 測試', '真正的小說章尾。', '今天已經更新一章了，不過更新的時間較早。', '我要推薦票！'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 693')
    cleaned = corpus_reader.clean_lines(['第二部 第六章 測試', '真正的小說章尾。', '以下不在收費字數當中。', '作者更新與讀者爭議。', '強烈呼喚推薦票！'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 704')
    cleaned = corpus_reader.clean_lines(['第二部 第七章 測試', '真正的小說章尾。', '神墓中強者如林，目前哪一個最強？', 'A。第一個選項', 'B。第二個選項', '嗯嗯，以上是一個調查，請到首頁投票。', '當然，也可以在書評區留下理由。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 717')
    cleaned = corpus_reader.clean_lines(['第二部 第八章 測試', '真正的小說正文。（後文會有幾句說明，這不是bug）正文繼續。', '真正的小說章尾。'])
    require(cleaned == ['真正的小說正文。正文繼續。', '真正的小說章尾。'], 'assertion failed at line 726')
    cleaned = corpus_reader.clean_lines(['第二部 第九章 測試', '真正的小說章尾。', '~~~~~~~~', '嗯嗯，我回來了。', '在書評區建了幾座精華樓。', '沒領到也不要緊，週日繼續派送。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 738')
    cleaned = corpus_reader.clean_lines(['第二部 第十章 測試', '真正的小說章尾。', '有朋友指出，失憶人物不應該知道舊事，這是一個小bug。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 747')
    cleaned = corpus_reader.clean_lines(['第二部 第十一章 測試', '真正的小說章尾。', '老娘召喚我回去，明天回家，暫停一天。', '另，看到有人在書評區假稱看過手稿和預告，那是假的。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 757')
    cleaned = corpus_reader.clean_lines(['第二部 第十二章 測試', '角色在故事中唱了一段歌。', '~~~~~~~~', '感覺某人的《測試歌曲》很不錯，角色很喜歡聽。'])
    require(cleaned == ['角色在故事中唱了一段歌。'], 'assertion failed at line 767')
    cleaned = corpus_reader.clean_lines(['第二部 第十三章 測試', '真正的小說章尾。', '兄弟們端午節快樂！'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 776')
    cleaned = corpus_reader.clean_lines(['第二部 第十四章 測試', '真正的小說章尾。', '兄弟們期待下章吧，接下來的情節很熱血。', '感覺爽的話，就投票，訂閱支持，強烈呼喚推薦票！'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 786')
    cleaned = corpus_reader.clean_lines(['第二部 第十五章 測試', '真正的小說章尾。', '~~~~~~~~', '如果哪一天兄弟們看到更新了兩章，不要驚訝，嗯，補發的。', '最近還是維持現狀，究竟哪一天出現，待定。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 797')
    cleaned = corpus_reader.clean_lines(['第二部 第十六章 測試', '書友手打章節，轉載請保留。', '間斷性補一些的，手中能更的章節少，請兄弟們理解。', '真正的小說開頭。', '真正的小說章尾。', '~~~~~~~~', '今天八月十五，祝各位兄弟中秋快樂！'])
    require(cleaned == ['真正的小說開頭。', '真正的小說章尾。'], 'assertion failed at line 810')
    cleaned = corpus_reader.clean_lines(['第二部 第一百二十五章 半隻青蛙', '書友手打章節，轉載請保留。', '更正一下，昨天的那一章提到的遠古大神，應該是十二翼神靈，已經改正過來。', '~~~~~~', '真正的小說開頭。', '真正的小說章尾。'])
    require(cleaned == ['真正的小說開頭。', '真正的小說章尾。'], 'assertion failed at line 822')
    cleaned = corpus_reader.clean_lines(['第二部 第一百二十九章 鎮魔石', '真正的小說章尾。', '~~~~~~~~~~~', '鋪墊完畢，回歸主角線，等待觸發。'])
    require(cleaned == ['真正的小說章尾。'], 'assertion failed at line 832')
    cleaned = corpus_reader.clean_lines(['第二部 第一百三十五章 大戰佈局者', '前半句(手機看神墓,****文字版更新最快.請支持手打,進看書)後半句。', '另一句（手機看神墓，＊＊＊＊文字版更新最快。請支持手打，進看書）正文。'])
    require(cleaned == ['前半句後半句。', '另一句正文。'], 'assertion failed at line 841')
    corpus = corpus_research.load_json(corpus_research.DB_PATH)
    with tempfile.TemporaryDirectory() as directory:
        sharded_path = Path(directory) / 'user-corpus-research.json'
        corpus_research.write_database(sharded_path, corpus, canonical_path=sharded_path)
        sharded_index = json.loads(sharded_path.read_text(encoding='utf-8'))
        require(sharded_index['storage_format'] == 'work_shards_text_carriers_v3', 'assertion failed at line 852')
        require(len(sharded_index['work_shards']) == len(corpus.get('works', [])), 'assertion failed at line 853')
        shard_entries = {entry['work_id']: entry for entry in sharded_index['work_shards']}
        for corpus_work in corpus.get('works', []):
            entry = shard_entries[corpus_work['work_id']]
            require(entry['encoding'] == corpus_storage.CARRIER_ENCODING, 'text-carrier encoding marker missing')
            require(entry['parts'], 'text-carrier parts missing')
            require(entry['gzip_byte_count'] < entry['json_byte_count'], 'gzip carrier did not reduce bytes')
            require(entry['semantic_sha256'] == corpus_storage._semantic_sha256(corpus_work), 'semantic checksum mismatch')
            for part in entry['parts']:
                part_path = sharded_path.parent / part['path']
                part_payload = part_path.read_bytes()
                require(len(part_payload) <= corpus_storage.MAX_CARRIER_FILE_BYTES, 'text carrier exceeds safe file size')
                wrapper = json.loads(part_payload.decode('utf-8'))
                require(wrapper['carrier_type'] == corpus_storage.CARRIER_ENCODING, 'text carrier is not valid UTF-8 JSON')
            carrier_directory = (sharded_path.parent / entry['parts'][0]['path']).parent
            recovered_work, recovered_entry = corpus_storage.recover_text_carrier_work(
                carrier_directory,
                root=sharded_path.parent,
            )
            require(recovered_work == corpus_work, 'inactive text carriers cannot recover the work')
            require(recovered_entry == entry, 'recovered carrier index entry is not deterministic')
        require(corpus_research.load_json(sharded_path) == corpus, 'assertion failed at line 861')
        legacy_path = Path(directory) / 'legacy.json'
        legacy_directory = Path(directory) / 'legacy-works'
        legacy_entries = []
        for corpus_work in corpus.get('works', []):
            payload = corpus_storage._work_shard_bytes(corpus_work)
            shard_path = legacy_directory / f"{corpus_work['work_id']}.json"
            shard_path.parent.mkdir(parents=True, exist_ok=True)
            shard_path.write_bytes(payload)
            legacy_entries.append({'work_id': corpus_work['work_id'], 'title': corpus_work.get('title'), 'path': shard_path.relative_to(legacy_path.parent).as_posix(), 'byte_count': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()})
        legacy_index = {key: value for key, value in corpus.items() if key != 'works'}
        legacy_index['storage_format'] = 'work_shards_v1'
        legacy_index['work_shards'] = legacy_entries
        legacy_path.write_text(json.dumps(legacy_index, ensure_ascii=False), encoding='utf-8')
        require(corpus_research.load_json(legacy_path) == corpus, 'legacy work shards no longer load')
        compacted_work_id = corpus['works'][0]['work_id']
        legacy_shard_path = legacy_directory / f"{compacted_work_id}.json"
        reports = corpus_storage.compact_works_to_carriers(
            legacy_path,
            {compacted_work_id},
            delete_obsolete=True,
        )
        require(len(reports) == 1, 'atomic carrier compaction did not report one work')
        require(not legacy_shard_path.exists(), 'atomic carrier compaction retained the obsolete shard')
        compacted_index = json.loads(legacy_path.read_text(encoding='utf-8'))
        compacted_entry = next(entry for entry in compacted_index['work_shards'] if entry['work_id'] == compacted_work_id)
        require(compacted_entry['encoding'] == corpus_storage.CARRIER_ENCODING, 'atomic carrier compaction did not activate text carriers')
        require(corpus_research.load_json(legacy_path) == corpus, 'atomic carrier compaction changed the expanded database')
    if corpus.get('works') and corpus['works'][0].get('chapters'):
        sample_work = corpus['works'][0]
        sample_chapter = next((chapter for chapter in sample_work['chapters'] if chapter.get('status') == 'analyzed'))
        historical_work = copy.deepcopy(sample_work)
        historical_chapter = next((chapter for chapter in historical_work['chapters'] if chapter.get('status') == 'analyzed'))
        historical_chapter.setdefault('analysis_revisions', []).append({'revision_id': 'historical-superseded-selftest', 'analysis': {field: 'SUPERSEDED_REVISION_MUST_NOT_BE_LEARNED' for field in corpus_research.ANALYSIS_FIELDS}})
        learned_values = learning.values_by_dimension(historical_work)
        require(not any(('SUPERSEDED_REVISION_MUST_NOT_BE_LEARNED' in observation['value'] for observations in learned_values.values() for observation in observations)), 'assertion failed at line 885')
        profile = {'scope': {'chapter_start': sample_chapter['chapter_number'], 'chapter_end': sample_chapter['chapter_number'], 'coverage_type': 'selftest_derivative_analysis'}, 'metrics': {'selftest': True}, 'craft': {field: f'SELFTEST_{field}' for field in corpus_research.AGGREGATE_CRAFT_FIELDS}, 'provenance': [{'basis': 'selftest'}], 'notes': ['append-only idempotency fixture']}
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / 'corpus.json'
            profile_path = Path(directory) / 'profile.json'
            analysis_path = Path(directory) / 'chapter-analysis.json'
            database_path.write_text(json.dumps(corpus, ensure_ascii=False), encoding='utf-8')
            profile_path.write_text(json.dumps(profile, ensure_ascii=False), encoding='utf-8')
            analysis_path.write_text(json.dumps(sample_chapter['analysis'], ensure_ascii=False), encoding='utf-8')
            chapter_args = SimpleNamespace(database=database_path, work=sample_work['title'], chapter=sample_chapter['chapter_number'], catalog_title=sample_chapter.get('catalog_title'), source_locator=sample_chapter.get('excerpt_locator'), accessed_at=sample_chapter.get('accessed_at'), revision_at='2026-07-16', analysis_file=analysis_path, strict=True, dry_run=False)
            initial_chapter_revisions = len(sample_chapter.get('analysis_revisions', []))
            corpus_research.cmd_upsert_chapter(chapter_args)
            corpus_research.cmd_upsert_chapter(chapter_args)
            stable = corpus_research.load_json(database_path)
            stable_work = corpus_research.find_work(stable, sample_work['title'])
            stable_chapter = next((chapter for chapter in stable_work['chapters'] if chapter['chapter_number'] == sample_chapter['chapter_number']))
            require(len(stable_chapter['analysis_revisions']) == initial_chapter_revisions, 'assertion failed at line 939')
            revised_analysis = copy.deepcopy(sample_chapter['analysis'])
            revised_analysis['summary'] += ' SELFTEST_REVISION'
            analysis_path.write_text(json.dumps(revised_analysis, ensure_ascii=False), encoding='utf-8')
            corpus_research.cmd_upsert_chapter(chapter_args)
            revised = corpus_research.load_json(database_path)
            revised_work = corpus_research.find_work(revised, sample_work['title'])
            revised_chapter = next((chapter for chapter in revised_work['chapters'] if chapter['chapter_number'] == sample_chapter['chapter_number']))
            require(len(revised_chapter['analysis_revisions']) == initial_chapter_revisions + 1, 'assertion failed at line 953')
            require(any((revision['analysis'] == sample_chapter['analysis'] for revision in revised_chapter['analysis_revisions'])), 'assertion failed at line 954')
            args = SimpleNamespace(database=database_path, work=sample_work['title'], profile_file=profile_path, created_at='2026-07-16', dry_run=False)
            before_revisions = len(sample_work.get('aggregate_revisions', []))
            corpus_research.cmd_upsert_aggregate(args)
            once = corpus_research.load_json(database_path)
            corpus_research.cmd_upsert_aggregate(args)
            twice = corpus_research.load_json(database_path)
            once_work = corpus_research.find_work(once, sample_work['title'])
            twice_work = corpus_research.find_work(twice, sample_work['title'])
            require(len(once_work['aggregate_revisions']) == before_revisions + 1, 'assertion failed at line 972')
            require(len(twice_work['aggregate_revisions']) == before_revisions + 1, 'assertion failed at line 973')
            corpus_errors, _ = corpus_research.validate(twice, strict=True)
            require(not corpus_errors, corpus_errors)
    print('PASS: all inventory targets map, platform identities remain separate, research survives synchronization, aliases resolve, strict validation passes, learning briefs build, evidence-scoped craft modules route, and strategic character claims remain distinct from objective continuity, transgressive-content craft routes without censorship, and chapter plus aggregate profiles remain append-only')
    return 0
if __name__ == '__main__':
    raise SystemExit(main())

"""Traditional Chinese display helpers for Novel Studio.

Machine identifiers, JSON keys, enums, command names and transaction IDs stay
unchanged. This module only renders a human-facing zh-Hant-TW view.
"""
from __future__ import annotations

import json
from typing import Any

from runtime.studio.role_registry import load_registry

ROLE_LABELS = {
    "director": "總導演",
    "canon-steward": "設定管理員",
    "story-architect": "劇情架構師",
    "research-analyst": "研究分析員",
    "scene-writer": "場景寫手",
    "editor": "編輯",
    "reader-qa": "讀者驗收員",
    "Director": "總導演",
    "Canon Steward": "設定管理員",
    "Story Architect": "劇情架構師",
    "Research Analyst": "研究分析員",
    "Scene Writer": "場景寫手",
    "Editor": "編輯",
    "Reader QA": "讀者驗收員",
}
ROLE_LABELS.update({item["role_id"]: item["title_zh_tw"] for item in load_registry()["roles"]})

COMMAND_LABELS = {
    "list-roles": "列出正式角色",
    "show-role": "檢視角色契約",
    "build-research-task": "建立研究任務契約",
    "authorize-research-commit": "取得精確研究提交核准",
    "verify-reader": "驗證獨立讀者收據",
    "export-final": "匯出定稿",
    "prepare-exchange": "準備檔案交換",
    "apply-exchange": "套用檔案交換",
    "system-check": "系統檢查",
    "engine-check": "已驗證核心檢查",
    "resource-check": "資源來源檢查",
    "resources": "列出支援資源",
    "init": "建立小說專案",
    "adopt": "接入既有專案",
    "author-sources": "作者來源設定",
    "status": "專案狀態檢查",
    "route": "任務路由",
    "validate-contract": "契約驗證",
    "audit": "章節稽核",
    "stats": "專案文字統計",
    "validate-lore": "設定與伏筆檢查",
    "export": "匯出作品",
    "validate-task": "任務簡報契約驗證",
    "validate-story": "故事契約驗證",
    "validate-planning-contract": "企劃契約驗證",
    "validate-spoiler-boundary": "劇透邊界契約驗證",
    "validate-editorial": "編輯報告契約驗證",
    "validate-narrative-evidence": "敘事證據契約驗證",
    "validate-release": "發布門檻契約驗證",
    "list-recipes": "列出寫作工作配方",
    "show-recipe": "顯示寫作工作配方",
    "build-task-brief": "依配方建立任務摘要",
    "adapter-status": "外部能力適配狀態",
    "start-task": "建立任務",
    "snapshot": "建立恢復快照",
    "verify-recovery": "驗證恢復快照",
    "resume-plan": "產生續作計畫",
    "record-artifact": "登錄工作產物",
    "record-handoff": "登錄角色交接",
    "revalidate-task": "重新驗證任務",
    "pause-task": "暫停任務",
    "resume-task": "恢復任務",
    "complete-task": "完成任務",
    "setting-scan": "設定主檔掃描",
    "setting-register": "設定登錄",
    "setting-history": "設定登錄歷程",
    "setting-search": "設定查詢",
    "style-decide": "記錄文風作者決定",
    "author-signoff": "作者自行簽收（非讀者驗收、非正式定稿）",
    "author-signoff-status": "查詢作者自行簽收紀錄",
    "continuity-record": "記下一章的連續性筆記（作者確認過的記事，不是正式設定）",
    "continuity-brief": "寫下一場前的連續性摘要",
    "continuity-status": "檢查連續性紀錄",
    "proofread": "機械校對（只列提醒）",
}

MODE_LABELS = {
    "setting-room": "設定討論",
    "setting": "設定",
    "planning": "規劃",
    "research": "研究",
    "drafting": "創作",
    "continuation": "續寫",
    "copy": "文案",
    "developmental-review": "發展審稿",
    "line-copy-edit": "文字編修與校對",
    "line-edit": "文字編修",
    "continuity-audit": "連續性稽核",
    "reader-qa": "讀者驗收",
    "finalization": "定稿",
}

STATUS_LABELS = {
    "approved": "已核准",
    "denied": "已拒絕",
    "LOCAL_OPERATION_COMMITTED": "本機操作已提交",
    "PASS": "通過",
    "FAIL": "失敗",
    "pass": "通過",
    "fail": "失敗",
    "block": "阻擋",
    "blocked": "已阻擋",
    "not-run": "未執行",
    "not-applicable": "不適用",
    "CURRENT": "目前有效",
    "AUDIT_PASSED": "稽核通過",
    "VERIFIED": "已驗證",
    "NATIVE_VALIDATED": "原生驗證完成",
    "NOT_CONFIGURED": "未設定",
    "BLOCKED_EXTERNAL_QUOTA": "受外部額度阻擋",
    "VERIFIED_DOUBLE_RUN_MATCH": "雙次執行結果一致",
    "R0_DISCOVERY": "R0｜探索",
    "R1_METADATA_VERIFIED": "R1｜中繼資料已驗證",
    "R2_SOURCE_CATALOGED": "R2｜來源已建目錄",
    "R3_CHAPTER_ANALYZED": "R3｜章節分析完成",
    "R4_KNOWLEDGE_PROMOTED": "R4｜知識已晉升",
    "ACTIVE_ANALYSIS_VERIFIED": "有效分析已驗證",
    "SOURCE_VERIFIED_PENDING_CHAPTER_EXTRACTION": "來源已驗證，等待章節擷取",
    "SELF_EVALUATED_SIMULATION": "自我評估模擬",
    "ACTIVE": "執行中",
    "BLOCKED": "已阻擋",
    "PAUSED": "已暫停",
    "READY_TO_COMPLETE": "等待完成驗收",
    "COMPLETED": "已完成",
}

KEY_LABELS = {
    "packet": "交換封包",
    "exchange_id": "交換 ID",
    "exchange_receipts": "交換收據",
    "receipt": "收據",
    "request_sha256": "請求 SHA-256",
    "result_sha256": "結果 SHA-256",
    "state_sha256": "帳本 SHA-256",
    "config_sha256": "設定 SHA-256",
    "current_state_revision": "目前帳本版本",
    "after_state_revision": "操作後帳本版本",
    "precondition": "前置條件",
    "operation": "操作",
    "arguments": "操作參數",
    "before": "操作前",
    "result": "操作結果",
    "ok": "是否通過",
    "command": "指令",
    "data": "資料",
    "warnings": "警告",
    "errors": "錯誤",
    "error": "錯誤",
    "code": "代碼",
    "message": "訊息",
    "status": "狀態",
    "contract": "契約",
    "projectRoot": "專案根目錄",
    "project_root": "專案根目錄",
    "title": "作品名稱",
    "author": "作者",
    "roles": "角色鏈",
    "assigned_roles": "指派角色",
    "expected_role": "下一角色",
    "mode": "模式",
    "primaryMode": "主要模式",
    "task": "任務",
    "task_id": "任務 ID",
    "revision": "修訂版",
    "task_revision": "任務修訂版",
    "artifacts": "工作產物",
    "artifact": "工作產物",
    "artifact_count": "工作產物數量",
    "blockers": "阻塞項",
    "pause_reason": "暫停原因",
    "can_resume": "是否可恢復",
    "can_complete": "是否可完成",
    "artifact_ledger": "工作產物帳本",
    "recovery_manifest": "恢復快照",
    "completion": "完成紀錄",
    "recipe": "工作配方",
    "recipes": "工作配方",
    "recipe_id": "配方 ID",
    "recipe_count": "配方數量",
    "recipe_sha256": "配方 SHA-256",
    "catalog_version": "目錄版本",
    "input_refs": "輸入參照",
    "required_inputs": "必要輸入",
    "optional_capabilities": "可選外部能力",
    "task_brief": "任務摘要",
    "write": "寫入結果",
    "core_ready": "核心是否可用",
    "core_required_adapters": "核心必要適配器",
    "registered_adapter_count": "已綁定適配器數量",
    "capabilities": "外部能力",
    "capability": "能力 ID",
    "allowed_actions": "允許動作",
    "available_adapters": "可用適配器",
    "required_for_core": "核心是否需要",
    "adapter_policy_version": "適配政策版本",
    "authority": "權威層級",
    "instruction": "使用說明",
    "topics": "主題",
    "outputCount": "輸出數量",
    "classification": "分類",
    "chapterCount": "章節數",
    "chapters": "章節",
    "totals": "總計",
    "contractStatus": "契約狀態",
    "hardRules": "硬性規則",
    "blocking": "阻擋項",
    "advisories": "建議項",
    "schema": "結構描述",
    "schemaVersion": "結構版本",
    "manifest_path": "快照路徑",
    "files": "檔案",
    "valid": "是否有效",
    "verified": "是否已驗證",
    "resume_from": "續作起點",
    "next_role": "下一角色",
    "research_tier": "研究層級",
    "analysis_status": "分析狀態",
    "exact_commit_binding_recorded": "已保存精確提交綁定",
    "commit_authorization_recorded": "已保存宿主核准收據",
    "commit_authorization_decision": "宿主核准決議",
    "chapters_analyzed": "已分析章節",
    "active_chapter_evidence_count": "有效章節證據數",
    "source_backed_unique_chapters": "來源可追溯章節數",
    "missing_expected_artifact_kinds": "缺少的產物類型",
    "missing_expected_artifact_groups": "缺少的產物類型組",
    "author_reserved": "作者保留",
    "blocks_completion": "是否阻擋完成",
    "writing_contract": "文風契約",
    "unrecorded_adoption_fields": "接入時保留但未記錄作者決定的欄位",
    "marker_errors": "作者保留標記錯誤",
    "filled_reserved": "是否填入作者保留欄位",
    "replaced": "是否取代舊值",
    "previous_status": "先前狀態",
    "previous_value_sha256": "先前值 SHA-256",
    "plan_sha256": "計畫 SHA-256",
    "write_possible": "是否可寫入",
    "new_author_visible_files": "新增的作者可見檔案",
    "author_files": "作者檔案（只讀）",
    "author_files_changed": "接入期間有變動的作者檔案",
    "author_sources": "作者來源設定",
    "authorSources": "作者來源設定",
    "reserved_config_fields": "接入時保留的文風欄位",
    "consent_ref": "同意紀錄定位",
    "consent_evidence": "同意紀錄性質",
    "next_step": "下一步",
    "adoptIncomplete": "未完成的接入",
    "writingContractReservations": "文風契約的作者保留欄位",
    "rebind_notice": "需重建的綁定",
    "adoption_finished": "接入是否已完成",
    "journal_plan_sha256": "暫存紀錄的計畫 SHA-256",
    "old_block": "原作者來源設定",
    "new_block": "新作者來源設定",
    "config_sha256_will_change": "設定 SHA-256 是否改變",
    "config_sha256_after": "寫入後設定 SHA-256",
    "tab_resolution": "頁籤對應",
    "excluded_ranges": "排除範圍",
    "settingMaster": "設定主檔",
    "adoptionReserved": "接入時保留的欄位",
    "resolvedWithRecord": "已有作者決定紀錄的欄位",
    "resolvedWithoutRecord": "改動卻沒有作者決定紀錄的欄位",
}
# ---------------------------------------------------------------------------
# Command-scoped labels (REGISTRY-09／COMPAT-02／COMPAT-11). The labels below apply only when the named command is
# rendered, and there they take priority over the global maps; every other command keeps exactly its earlier labels
# (for example start-task's artifact `current`, verify-recovery's `exact`, planning's `dynamic`, the adopt file count
# `author_files.entries`). Keys and values that look generic (entries, current, record, state, absent, …) mean
# different things in different commands, so they are never added to the global maps.

# adopt / author-sources (novel_agents.py) output keys
ADOPT_KEY_LABELS = {
    "create": "將建立",
    "reuse": "沿用",
    "created": "已建立",
    "reused": "已沿用",
    "conflicts": "衝突",
    "type": "類型",
    "transient": "是否只在接入期間暫存",
    "author_visible": "是否為作者可見的檔案",
    "author_snapshot": "作者檔案盤點",
    "entries": "項目數",
    "bytes": "位元組數",
    "top_level": "最上層的項目",
    "partial": "是否只盤點了一部分",
    "skipped": "略過的項目",
    "unreadable": "無法讀取的項目數",
    "block": "作者來源設定內容",
    "readOnly": "唯讀",
    "stray_temp_files": "殘留暫存檔",
    "tabs": "頁籤",
    "heading": "頁籤標題",
    "heading_line": "標題行",
    "excluded": "作者排除",
    "tab": "頁籤",
    "reason": "理由",
    "decisionRef": "決定紀錄定位",
    "master": "設定主檔",
    "path": "路徑",
    "sha256": "SHA-256",
    "lines": "行數",
    "bom": "是否有 UTF-8 BOM",
    "start": "起始行",
    "end": "結束行",
    "via": "對應方式",
    "line": "行號",
    "preamble": "前言範圍",
    "changed": "是否變更",
    "config": "專案設定（novel.project.json）",
    "project_id": "專案 ID",
    "language": "語言",
    "written": "是否已寫入",
    "roundSize": "每輪數量",
    "statusNotes": "狀態備註",
    # --existing-folder: a declared existing folder kept read-only
    "existing_folders": "宣告沿用的作者既有資料夾（唯讀）",
    "existing_folder_notes": "既有資料夾說明",
    "existing_content": "是否為作者既有內容",
    "content_sha256": "內容 SHA-256",
    "links": "連結項目",
    "special": "特殊檔案",
    "unreadable_entries": "無法讀取的項目",
}
# status (novel_agents.py status; adopt --write embeds the same status report) — only keys the earlier status report lacked
PROJECT_STATUS_KEY_LABELS = {
    "present": "是否存在",
    "path": "路徑",
    "bytes": "位元組數",
    "lines": "行數",
    "sha256Prefix": "SHA-256 前綴",
    "bom": "是否有 UTF-8 BOM",
    "tabs": "頁籤",
    "heading_line": "標題行",
    "start": "起始行",
    "end": "結束行",
    "excluded": "作者排除",
    "tab": "頁籤",
    "reason": "理由",
    "decisionRef": "決定紀錄定位",
    "excludedRanges": "排除範圍",
    "roundSize": "每輪數量",
    "statusNotes": "狀態備註數",
    "problems": "問題",
    "reserved": "作者保留的欄位",
    "resolvedWithInvalidRecord": "作者決定紀錄格式不正確的欄位",
    "resolvedWithExcludedSource": "以作者排除的來源決定的欄位",
    "resolvedWithUnclearSource": "以不明確或無法核對的來源決定的欄位",
    "markerErrors": "作者保留標記或作者決定紀錄錯誤",
    # adoptIncomplete (DOCREG-07)
    "journal": "暫存紀錄",
    "readable": "是否可讀取",
    "created": "紀錄中的項目",
    "journal_temps": "未完成的暫存檔",
    "studio_entries": ".studio 目前的項目",
    "automatic_cleanup": "可否自動清理",
    "refusal": "無法自動清理的原因",
    # existingFolders: folders declared with adopt --existing-folder, as recorded in the adoption receipt
    "existingFolders": "接入時宣告沿用的作者既有資料夾（唯讀）",
    "declared": "宣告的資料夾",
    "notes": "說明",
    "entries": "項目數",
    "content_sha256": "內容 SHA-256",
}
# revalidate-task／resume-plan: the author_reserved report (studio_core), labelled by the key that holds each key, so
# the same names elsewhere in those payloads keep their earlier rendering (DOCREG-07)
AUTHOR_RESERVED_CONTEXT_KEY_LABELS = {
    "author_reserved/contracts": "含作者保留或作者決定的契約",
    "author_reserved/unresolved": "尚未決定的作者保留欄位（依契約種類）",
    "author_reserved/evidence": "作者決定紀錄性質",
    "contracts/path": "路徑",
    "contracts/kind": "契約種類",
    "contracts/reserved": "作者保留的欄位",
    "contracts/resolved": "已記錄作者決定的欄位",
    "errors/path": "路徑",
    "errors/kind": "契約種類",
    "unresolved/planning-contract": "企劃契約",
    "unresolved/spoiler-boundary": "劇透邊界",
    "unresolved/story-contract": "故事契約",
    "writing_contract/reserved": "作者保留的欄位",
}
# setting-scan／setting-register／setting-history／setting-search output keys (SPEC §5.4)
SETTING_KEY_LABELS = {
    "entry_title": "條目標題",
    "key": "鍵",
    "keys": "鍵",
    "id": "條目編號",
    "family": "類別",
    "tab": "頁籤",
    "tabs": "頁籤",
    "lines": "行號",
    "line": "行號",
    "start": "起始行",
    "end": "結束行",
    "heading_line": "標題行",
    "excluded": "是否排除",
    "path": "路徑",
    "sha256": "SHA-256",
    "bytes": "位元組數",
    "bom": "是否有 UTF-8 BOM",
    "file": "檔案",
    "selection": "選取範圍",
    "selection_mode": "選取方式",
    "entries": "條目與分類列",
    "diffs": "與上次登錄的差異",
    "diff_summary": "差異統計",
    "issues": "問題",
    "issue_id": "問題代號",
    "issue_codes": "問題代碼",
    "issue_summary": "問題統計",
    "severity": "嚴重度",
    "scope": "範圍",
    "raw": "原始值",
    "near_miss_id": "近似條目標題的編號",
    "heading_level": "標題層級",
    "jaccard": "相似度（Jaccard）",
    "lines_total": "行號總數",
    "required_acknowledgements": "需確認的問題",
    "acknowledged": "已確認的問題",
    "acknowledged_global": "已確認的全域問題",
    "missing_acknowledgements": "尚未確認的問題",
    "unknown_acknowledgements": "不在清單內的確認代號",
    "acknowledgement_evidence": "確認紀錄性質",
    "blocking_issues": "阻擋寫入的錯誤",
    "registry": "設定登錄",
    "sequence": "登錄序號",
    "head_sequence": "HEAD 序號",
    "latest_sequence": "最近一次登錄序號",
    "previous_sequence": "上次登錄序號",
    "receipt_sha256": "收據 SHA-256",
    "receipt_path": "收據路徑",
    "receipt_bytes": "收據位元組數",
    "receipt_bytes_estimate": "收據位元組數（不含來源定位與理由）",
    "receipt_bytes_limit": "收據位元組上限",
    "receipt_text_budget_bytes": "來源定位與理由可用的位元組數",
    "receipts": "收據數",
    "publish_method": "公開方式",
    "head_repaired": "是否修復 HEAD",
    "write_warnings": "寫入警告",
    "stray_temp_files": "殘留暫存檔",
    "project_write_lock_present": "專案寫入鎖是否存在",
    "ignored_files": "忽略的系統檔",
    "problems": "問題",
    "verified_prefix_only": "只採用已驗證的前段收據",
    "status_raw": "主檔狀態原文",
    "status_state": "狀態判定",
    "carried_over": "沿用接受",
    "carried_from": "沿用來源輪次",
    "carried_note": "沿用註記",
    "superseded": "已被取代",
    "content_sha256": "內容 SHA-256",
    "content_sha256_prefix": "內容 SHA-256 前綴",
    "master_sha256_prefix": "主檔 SHA-256 前綴",
    "author_sources_sha256": "作者來源設定 SHA-256",
    "master": "設定主檔",
    "unchanged": "無變更",
    "written": "是否已寫入",
    "changed_fields": "變更欄位",
    "changed_from_previous": "與前一筆登錄相比的變更",
    "changed_since_last_registration": "自上次登錄後是否變更",
    "changed_since_registration": "登錄後是否變更",
    "lines_moved": "行號是否移動",
    "transition": "狀態變更",
    "from": "原狀態",
    "to": "新狀態",
    "regression": "是否倒退",
    "direction": "變更方向",
    "occurrences": "出現次數",
    "round": "輪次",
    "round_label": "輪次",
    "round_size": "每輪數量",
    "rounds": "輪次",
    "label": "輪次",
    "members": "索引成員數",
    "round_headings": "輪次標題行",
    "missing_entries": "範圍內缺少的條目",
    "index_extra": "索引多出的編號",
    "index_missing": "索引缺少的編號",
    "index_spelling_differs": "索引寫法與條目不同的編號",
    "not_imported": "未讀入的寫法",
    "trial_lines": "試用編號行",
    "cpwi_lines": "C／P／W／I 編號行",
    "alternative_lines": "「N．」替代方案行",
    "tables_without_status_column": "沒有「採用狀態」欄的表格",
    "compound_status_columns": "複合狀態欄",
    "near_miss_status_tables": "表頭近似「採用狀態」的表格",
    "preamble_tables": "前言表格",
    "id_lines_outside_range_sections": "範圍段落外的編號行",
    "excluded_lines": "排除範圍的行數",
    "near_miss_entry_headings": "近似條目標題的一、二級標題",
    "id_like_subheadings": "以編號開頭的三級以下標題",
    "status_sections": "以狀態詞開頭的段落",
    "counts": "計數",
    "index_lines": "索引行",
    "range_sections": "範圍段落",
    "rows": "分類列",
    "excluded_ids": "排除範圍內的編號",
    "entries_by_tab": "各頁籤的條目數",
    "rows_by_tab": "各頁籤的分類列數",
    "entries_by_state": "各狀態判定的條目數",
    "rows_by_state": "各狀態判定的分類列數",
    "entries_by_status": "各狀態的條目數",
    "rows_by_status": "各狀態的分類列數",
    "issues_by_code": "各代碼的問題數",
    "issues_by_severity": "各嚴重度的問題數",
    "parsed": "是否已解析",
    "format": "主檔格式",
    "sections": "3.x 章節",
    "exclusions": "作者排除的來源",
    "reason": "理由",
    "decisionRef": "決定紀錄定位",
    "preamble": "前言範圍",
    "status_notes": "狀態備註",
    "duplicate_check": "重複檢查",
    "near_duplicate_pairs_truncated": "相近標題配對是否截斷",
    "writes_blocked": "是否阻擋寫入",
    "registrations": "登錄紀錄",
    "registered": "已登錄紀錄",
    "registered_only": "只存在於登錄紀錄",
    "excluded_since_registration": "登錄後已被作者排除",
    "current": "目前主檔狀態",
    "available": "是否可讀取",
    "state": "狀態",
    "record": "目前紀錄",
    "similar": "相似標題",
    "similar_to": "比對標題",
    "similar_is_hint_only": "相似標題只供提示",
    "normalized": "正規化後的標題",
    "exact": "正規化後相同",
    "near": "相近",
    "registered_only_exact": "只存在於登錄紀錄、正規化後相同",
    "registered_only_near": "只存在於登錄紀錄、相近",
    "match_count": "符合數量",
    "results": "查詢結果",
    "filters": "查詢條件",
    "text": "文字",
    "include_registered": "含只存在於登錄紀錄的鍵",
    "source_ref": "來源定位",
    "generation_mapping_documentation_only": "生成對照（僅文件說明，未投入生成）",
    # counts and summaries use status, state and severity words as keys
    "approved": "已核准",
    "dynamic": "可調整（試用中）",
    "candidate": "候選",
    "withdrawn": "已撤回",
    "unresolved": "未判定",
    "determined": "已判定",
    "ambiguous": "未判定（固定語法外）",
    "absent": "缺狀態",
    "reserved": "作者保留",
    "conflict": "證據衝突",
    "mixed": "正式／試用並列",
    "ack": "需確認",
    "warn": "警告",
    "new": "新登錄",
    "changed": "已變更",
    "missing": "主檔已找不到",
    "duplicate": "重複定義",
    "regressions": "倒退數",
    # ROW_CITES_UNKNOWN_ID raw ends with {"total": n} after the listed ids (REG3-05)
    "total": "總數",
}
# setting-* string values, by the key that holds them (a value is labelled only under these keys)
_SETTING_STATUS_VALUES = {
    "approved": "已核准",
    "dynamic": "可調整（試用中）",
    "candidate": "候選",
    "withdrawn": "已撤回",
    "unresolved": "未判定",
}
SETTING_VALUE_LABELS = {
    "status": _SETTING_STATUS_VALUES,
    "status_state": {
        "determined": "已判定",
        "ambiguous": "未判定（固定語法外）",
        "absent": "缺狀態",
        "reserved": "作者保留",
        "conflict": "證據衝突",
        "mixed": "正式／試用並列（待作者決定）",
    },
    "format": {"2.x-entries": "2.x 編號條目", "3.x-sections": "3.x 段落", "mixed": "兩種格式混用（不讀入）"},
    "severity": {"error": "錯誤", "ack": "需確認", "warn": "警告"},
    "direction": {"regression": "倒退", "forward": "前進", "lateral": "同級"},
    "family": {"entry": "條目", "row": "分類列"},
    "mode": {"dry-run": "預覽", "write": "寫入", "round": "輪次", "keys": "指定鍵", "baseline": "全部（基準）"},
    "selection_mode": {"round": "輪次", "keys": "指定鍵", "baseline": "全部（基準）"},
    "publish_method": {"no-replace-rename": "不覆寫的改名", "hard-link": "不覆寫的硬連結", "exclusive-create": "獨占建立"},
    "scope": {"global": "全域", "keys": "所列的鍵"},
    "state": {
        "empty": "尚無登錄",
        "ok": "正常",
        "behind": "HEAD 落後一筆",
        "tampered": "已被改動或損壞",
        "new": "新登錄",
        "unchanged": "無變更",
        "changed": "已變更",
        "duplicate": "重複定義",
        "missing": "主檔已找不到",
        "present": "主檔有此鍵",
        "absent": "主檔沒有此鍵",
        "excluded": "已被作者排除",
    },
    "approved": {"hard": "硬性設定"},
    "dynamic": {"adaptive": "可調整設定"},
}

# setting-* keys whose meaning depends on the key holding them ("<holder>/<key>"): counts are numbers, while the same
# keys elsewhere are lists or ranges (issues[].lines are line numbers, entries[].lines a {start, end} range)
SETTING_CONTEXT_KEY_LABELS = {
    "master/lines": "行數",
    "counts/entries": "條目數",
    "counts/rows": "分類列數",
    "counts/index_lines": "索引行數",
    "counts/rounds": "輪次數",
    "counts/range_sections": "範圍段落數",
    "counts/excluded_ids": "排除範圍內的編號數",
}

SETTING_COMMANDS = ("setting-scan", "setting-register", "setting-history", "setting-search")
SCOPED_KEY_LABELS: dict[str, dict[str, str]] = {
    "adopt": {**PROJECT_STATUS_KEY_LABELS, **ADOPT_KEY_LABELS},
    "author-sources": ADOPT_KEY_LABELS,
    "status": PROJECT_STATUS_KEY_LABELS,
    **{command: SETTING_KEY_LABELS for command in SETTING_COMMANDS},
}
# setting-search's similar[].title is the compared title, not the work title (the global 作品名稱)
SCOPED_KEY_LABELS["setting-search"] = {**SETTING_KEY_LABELS, "title": "比對標題"}
SCOPED_CONTEXT_KEY_LABELS: dict[str, dict[str, str]] = {command: SETTING_CONTEXT_KEY_LABELS for command in SETTING_COMMANDS}
SCOPED_CONTEXT_KEY_LABELS.update({command: AUTHOR_RESERVED_CONTEXT_KEY_LABELS for command in ("revalidate-task", "resume-plan")})
# adopt / author-sources string values, by the key that holds them
ADOPT_VALUE_LABELS = {
    "mode": {"dry-run": "預覽", "write": "寫入"},
    "type": {"directory": "資料夾", "file": "檔案"},
    "changed": {"decision-ref-only": "只有同意定位可能不同"},
    "config_sha256_will_change": {"if --consent-ref differs": "同意定位不同時才會改變"},
}
SCOPED_VALUE_LABELS: dict[str, dict[str, dict[str, str]]] = {
    "adopt": ADOPT_VALUE_LABELS,
    "author-sources": ADOPT_VALUE_LABELS,
    **{command: SETTING_VALUE_LABELS for command in SETTING_COMMANDS},
}


def key_labels_for(command: str | None) -> dict[str, str]:
    """Key labels used when rendering one command: the global map plus that command's scoped labels (scoped first)."""
    scoped = SCOPED_KEY_LABELS.get(command or "")
    return {**KEY_LABELS, **scoped} if scoped else KEY_LABELS


def value_labels_for(command: str | None) -> dict[str, dict[str, str]]:
    """Key-aware value labels for one command (adopt, author-sources and setting-* only)."""
    return SCOPED_VALUE_LABELS.get(command or "", {})


def display_command(command: str | None) -> str:
    if not command:
        return "Novel Studio"
    label = COMMAND_LABELS.get(command)
    return f"{label}（{command}）" if label else command


def _display_scalar(value: Any, scoped: dict[str, str] | None = None) -> Any:
    if not isinstance(value, str):
        return value
    if scoped and value in scoped:
        return f"{scoped[value]}（{value}）"
    if value in ROLE_LABELS:
        return f"{ROLE_LABELS[value]}（{value}）"
    if value in STATUS_LABELS:
        return f"{STATUS_LABELS[value]}（{value}）"
    if value in MODE_LABELS:
        return f"{MODE_LABELS[value]}（{value}）"
    return value


def _localize(value: Any, labels: tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]], holder: str | None) -> Any:
    key_labels, context_labels, value_labels = labels
    if isinstance(value, dict):
        localized: dict[str, Any] = {}
        for key, item in value.items():
            label = key_labels.get(key, key)
            if context_labels and holder is not None:
                label = context_labels.get(f"{holder}/{key}", label)
            display_key = f"{label}（{key}）" if label != key else key
            localized[display_key] = _localize(item, labels, key)
        return localized
    if isinstance(value, list):
        return [_localize(item, labels, holder) for item in value]
    return _display_scalar(value, value_labels.get(holder) if holder is not None else None)


def localize_for_display(value: Any, command: str | None = None) -> Any:
    """Return a display-only localized copy without mutating machine values.

    Without a command only the global labels apply (the labels every command shares); with a command its scoped
    labels apply as well (see SCOPED_KEY_LABELS／SCOPED_CONTEXT_KEY_LABELS／SCOPED_VALUE_LABELS)."""
    labels = (key_labels_for(command), SCOPED_CONTEXT_KEY_LABELS.get(command or "", {}), value_labels_for(command))
    return _localize(value, labels, None)


def render_payload(payload: dict[str, Any], command: str | None = None) -> str:
    """Render an envelope or Studio Core payload in Traditional Chinese."""
    lines: list[str] = []
    ok = payload.get("ok")
    effective_command = command or payload.get("command")
    if isinstance(ok, bool):
        lines.append(f"[{'通過' if ok else '失敗'}] {display_command(effective_command)}")
    elif effective_command:
        lines.append(display_command(effective_command))

    body = {
        key: value
        for key, value in payload.items()
        if key not in {"ok", "command", "warnings", "errors"}
    }
    if body:
        lines.append(json.dumps(localize_for_display(body, effective_command), ensure_ascii=False, indent=2))

    for warning in payload.get("warnings", []) or []:
        lines.append(f"警告：{warning}")
    for error in payload.get("errors", []) or []:
        lines.append(f"錯誤：{error}")
    return "\n".join(lines)

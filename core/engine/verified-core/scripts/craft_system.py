#!/usr/bin/env python3
"""Compile evidence-scoped research into an actionable fiction craft system."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import novel_learning as learning  # noqa: E402
import research_governance as governance_tool  # noqa: E402


DB_PATH = ROOT / "references" / "chapter-research-database.json"
SYSTEM_JSON = ROOT / "references" / "internalized-craft-system.json"
SYSTEM_MARKDOWN = ROOT / "references" / "internalized-craft-system.md"
SYNTHESIS_PATH = ROOT / "references" / "cross-work-synthesis.json"
GOVERNANCE_PATH = ROOT / "references" / "research-governance.json"
FORBIDDEN_KEYS = {"raw_text", "chapter_text", "full_text", "正文", "原文"}
MAX_SINGLE_WORK_OPTIONS_PER_DIMENSION = 32
CANDIDATE_ROLES = {
    "adopt",
    "avoid",
    "boundary",
    "source_fingerprint_do_not_copy",
    "hypothesis",
}
GENERIC_SCAFFOLD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("scene_function_wrapper", re.compile(r"^本章以「.+」推動")),
    (
        "generic_character_goal",
        re.compile(r"^主要人物圍繞「.+」調整目標；選擇依當章"),
    ),
    ("generic_pressure", re.compile(r"^〈.*〉的阻力來自")),
    ("generic_turn", re.compile(r"^核心轉折是：")),
    (
        "generic_outcome",
        re.compile(r"^章末狀態由「.+」確立，下一章不得重置"),
    ),
    (
        "generic_viewpoint",
        re.compile(r"^第三人稱在主要行動者的即時判斷"),
    ),
    (
        "generic_prose",
        re.compile(r"^〈.*〉以動作、能力效果、物件或環境變化承載狀態"),
    ),
    (
        "generic_diction",
        re.compile(r"^〈.*〉(?:使用本章特有|以(?:本章的)?能力)"),
    ),
    ("generic_internet", re.compile(r"^(?:稱號、互罵|〈.*〉沿用早期連載)")),
    ("generic_dialogue", re.compile(r"^對話以立場宣告、試探")),
    ("generic_opening", re.compile(r"^章首(?:接管前章|直接支付上一章)")),
    ("generic_ending", re.compile(r"^章尾以「.+」形成支付")),
    ("generic_transition", re.compile(r"^前章條件在本章被轉化為")),
    ("generic_hook", re.compile(r"^章首支付既有承諾，章尾把")),
    ("generic_strength", re.compile(r"^最有效的可轉移機制是：")),
    (
        "generic_fingerprint",
        re.compile(r"^〈.*〉(?:的角色|及其人物).+只(?:轉移|學習)抽象機制"),
    ),
    (
        "generic_reader_response",
        re.compile(r"^本批未(?:抽樣|取得)讀者(?:評論|回饋)"),
    ),
)


MODULES: tuple[dict[str, Any], ...] = (
    {
        "id": "setting_world_operation",
        "label": "設定與世界運作",
        "purpose": "讓世界規則、制度與背景沿人物處境產生可見後果。",
        "dimensions": ["writing_methods", "scene_function", "outcome_or_state_change"],
        "modes": ["setting", "drafting", "developmental_review", "finalization"],
        "inputs": ["硬設定與軟設定", "人物可知資訊", "規則成本、限制與例外"],
        "procedure": ["確認故事問題", "建立規則的原因與代價", "讓規則改變行動、關係或資源", "控制揭露時機"],
        "failure_signals": ["只有名詞沒有後果", "臨時新增規則解題", "人物提前知道設定"],
        "verification": ["刪掉設定名詞後仍能看見其作用", "例外與成本可以回溯"],
    },
    {
        "id": "plot_arc_architecture",
        "label": "情節與篇章架構",
        "purpose": "把題材承諾組成事件、關係、資訊與回報的長短線結構。",
        "dimensions": ["writing_methods", "hook_and_payoff", "cross_chapter_transition", "outcome_or_state_change"],
        "modes": ["setting", "drafting", "developmental_review", "finalization"],
        "inputs": ["核心承諾", "篇章目標", "主要轉折與回報", "不可提前揭露內容"],
        "procedure": ["拆出承諾與回報鏈", "配置推進與停留", "讓每個節點改變可追蹤狀態", "檢查長線是否由短線自然累積"],
        "failure_signals": ["事件堆疊但狀態不變", "每章重新起步", "只延遲不發展"],
        "verification": ["每個主要節點能指出前因與後果", "近期回報與長線承諾同時可見"],
    },
    {
        "id": "scene_design",
        "label": "場景設計",
        "purpose": "選擇適合場景功能的運作引擎並形成有效變化。",
        "dimensions": ["scene_function", "scene_engine", "character_goal_or_orientation", "pressure_or_counterforce", "turn_or_reinterpretation", "outcome_or_state_change", "writing_methods"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["視角人物", "場景功能", "起始狀態", "允許與禁止揭露"],
        "procedure": ["選擇場景引擎", "建立有效壓力或累積方式", "安排轉折或重新理解", "落實狀態變化"],
        "failure_signals": ["套用固定場景公式", "操作很多但沒有變化", "為了衝突而製造無因阻礙"],
        "verification": ["能一句話說明場景功能與變化", "刪除任何段落時可判斷損失的功能"],
    },
    {
        "id": "staging_camera_language",
        "label": "場面調度與鏡頭語言",
        "purpose": "用人物站位、移動、視線、物件、距離與揭露順序，把小說場景寫成連續可見的表演。",
        "dimensions": ["narrative_viewpoint_and_distance", "dialogue_script", "paragraph_line_rhythm", "scene_engine", "writing_methods", "chapter_opening", "chapter_ending"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["視角與可知範圍", "場景空間與出入口", "人物初始站位", "關鍵物件與視線", "預期揭露順序"],
        "procedure": ["先建立足夠的空間錨點", "依人物目的安排走位與距離變化", "以敘事景別控制全景、動作、細節與反應", "讓視線和動作觸發信息或權力變化", "核對每次移動、看見與取物的連續性"],
        "failure_signals": ["人物像在空白舞台說話", "無因切到視角外信息", "每句台詞都配模板表情", "為模仿電影而濫用運鏡術語", "物件與人物瞬間換位"],
        "verification": ["能簡要畫出人物與關鍵物件的位置", "每次特寫或反應都改變理解或節奏", "不寫攝影術語仍能感到景別和焦點變化", "走位與視線符合視角及空間"],
    },
    {
        "id": "character_interiority",
        "label": "人物與內在活動",
        "purpose": "讓反應、判斷、心聲與行動由人物經驗及當下處境產生。",
        "dimensions": ["character_goal_or_orientation", "pressure_or_counterforce", "turn_or_reinterpretation", "outcome_or_state_change", "prose_style", "dialogue_script"],
        "modes": ["drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["人物經驗與文化", "身體與情緒狀態", "關係與風險", "既有聲音證據"],
        "procedure": ["確認人物注意什麼", "區分感知、念頭與對外表現", "保留延遲、誤判或自我欺騙的可能", "讓反應改變下一步"],
        "failure_signals": ["正常人模板", "作者借人物整理報告", "所有角色同一聲音"],
        "verification": ["反應可由人物設定回溯", "內在活動會影響語言、選擇或關係"],
    },
    {
        "id": "viewpoint_voice",
        "label": "視角與敘述聲音",
        "purpose": "控制讀者從哪裡看、知道多少以及與人物保持何種距離。",
        "dimensions": ["narrative_viewpoint_and_distance", "prose_style", "diction", "distinctive_fingerprints"],
        "modes": ["drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["視角規則", "敘述距離", "旁白存在感", "已接受正文"],
        "procedure": ["固定資訊邊界", "以視角人物的注意方式選細節", "校準直接陳述與表演比例", "清除無因越界"],
        "failure_signals": ["上帝視角洩漏", "旁白突然替作品下結論", "語域無因跳變"],
        "verification": ["每項資訊都有可知來源", "敘述聲音能與其他作品區分"],
    },
    {
        "id": "dialogue_performance",
        "label": "對白與互動表演",
        "purpose": "讓台詞同時承擔人物目的、關係、權力、信息與節奏。",
        "dimensions": ["dialogue_script", "pressure_or_counterforce", "turn_or_reinterpretation", "outcome_or_state_change"],
        "modes": ["drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["每人的公開目的與隱藏目的", "關係與權力", "可知資訊", "底線、替代方案與驗證能力", "估值條件與計價口徑", "說話場合", "對外口徑與客觀事實的差距"],
        "procedure": ["設定每輪話語行動", "區分事實、認知與策略性主張", "依人物選用錨定、差別定價、選擇性披露、有利比較、試探或讓步交換", "讓回答接受、偏移、反擊、追問或隱瞞", "只加入會改變含義的動作節拍", "以新條件或關係變化結束回合"],
        "failure_signals": ["輪流說設定", "每句配置模板表情", "台詞可互換說話者"],
        "verification": ["遮住人名仍可辨認說話者", "對話結束後信息或權力位置已改變", "角色台詞未被誤當成作者認證的客觀設定", "不同價格或條件能回溯到對象、時點、口徑或策略"],
    },
    {
        "id": "diction_register",
        "label": "用語與語域",
        "purpose": "協調人物詞彙、時代感、專業語言、網路語言與作品調性。",
        "dimensions": ["diction", "internet_language", "prose_style", "distinctive_fingerprints"],
        "modes": ["drafting", "line_edit", "finalization"],
        "inputs": ["語言地域與年代", "人物教育與社群", "敘述者聲音", "禁用與接受用語"],
        "procedure": ["區分旁白與人物語域", "選擇具體而必要的詞彙", "控制迷因與術語密度", "檢查詞語是否屬於此人此時"],
        "failure_signals": ["流行語無差別擴散", "抽象強調取代具體結果", "所有人物共享作者口頭禪"],
        "verification": ["用語符合人物與世界", "網路語言即使刪除也不破壞因果"],
    },
    {
        "id": "paragraph_rhythm",
        "label": "句段與閱讀節奏",
        "purpose": "讓句長、段長、留白與信息密度配合場景和閱讀媒介。",
        "dimensions": ["paragraph_line_rhythm", "prose_style", "writing_methods"],
        "modes": ["drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["閱讀媒介", "場景速度", "敘述聲音", "段落格式慣例", "專案契約明示的句段限制"],
        "procedure": ["先讀取契約採用的句段限制", "按功能組段", "以句法控制呼吸", "合併同效果重複"],
        "failure_signals": ["已採用的句段限制仍有命中", "全篇一句一段", "長段塞入多個無關焦點", "只改版面不改信息"],
        "verification": ["專案採用的文風門檻已通過", "段落邊界對應焦點或節拍", "朗讀時速度變化符合場景"],
    },
    {
        "id": "exposition_delivery",
        "label": "信息與世界規則投放",
        "purpose": "沿人物問題、選擇與結果提供理解當下所需的信息。",
        "dimensions": ["writing_methods", "diction", "scene_function", "chapter_opening"],
        "modes": ["setting", "drafting", "developmental_review", "line_edit"],
        "inputs": ["讀者已知內容", "人物已知內容", "當前問題", "延遲揭露清單"],
        "procedure": ["確認現在必須知道什麼", "選擇行動、對話、感知或摘要載體", "讓信息改變理解或行動", "刪除重複解釋"],
        "failure_signals": ["百科式停頓", "設定先於關心", "同一規則多次換句重講"],
        "verification": ["信息出現後立即具有用途", "讀者能理解當下而不被迫記完整設定集"],
    },
    {
        "id": "emotion_humor",
        "label": "情緒與幽默",
        "purpose": "依作品調性安排情感或喜劇的來源、時機、對象與後果。",
        "dimensions": ["prose_style", "internet_language", "character_goal_or_orientation", "outcome_or_state_change", "dialogue_script"],
        "modes": ["drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["情緒範圍", "幽默政策", "人物防衛方式", "場景重量"],
        "procedure": ["確認情緒或笑點由誰產生", "建立觸發與節奏", "讓外在表演符合人物", "保留或處理事後影響"],
        "failure_signals": ["固定吐槽聲口", "笑點取消事件重量", "情緒只靠形容詞加碼"],
        "verification": ["效果屬於人物與情境", "刪除笑點後仍保有事件因果"],
    },
    {
        "id": "opening_contract",
        "label": "章首契約",
        "purpose": "定位閱讀位置、承接必要狀態並建立本章期待。",
        "dimensions": ["chapter_opening", "scene_function", "hook_and_payoff", "writing_methods"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["上一章結束狀態", "本章功能", "讀者必要定位", "預期速度"],
        "procedure": ["決定承接或有意跳轉", "選擇切入載體", "在適當距離建立承諾", "避免重述上一章"],
        "failure_signals": ["人物突然到場", "重開故事", "開場刺激與後文無關"],
        "verification": ["讀者知道該關心什麼", "開場元素在章內得到發展"],
    },
    {
        "id": "ending_payoff",
        "label": "章尾與回報",
        "purpose": "完成本章效果並以符合形式的方式形成餘韻或後續推力。",
        "dimensions": ["chapter_ending", "hook_and_payoff", "outcome_or_state_change", "writing_methods"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["本章承諾", "已發生變化", "下一章功能", "出版形式"],
        "procedure": ["確認本章已支付的回報", "選擇完成、轉向、揭示或懸置", "加入具體後續變數", "避免作者式預告"],
        "failure_signals": ["硬切在隨機句子", "只問問題沒有新變數", "用作者評語代替後果"],
        "verification": ["章尾同時回看本章並指向後續", "下一章能寫其後果"],
    },
    {
        "id": "cross_chapter_seriality",
        "label": "跨章連載",
        "purpose": "把章尾變量、章首承接與長線回報組成持續推進。",
        "dimensions": ["cross_chapter_transition", "chapter_opening", "chapter_ending", "hook_and_payoff", "writing_methods"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["跨章狀態帳", "近程問題", "中長線承諾", "視角與時間切換"],
        "procedure": ["記錄章尾新增狀態", "讓下一章處理後果", "交錯近期回報與長線發展", "有意跳轉時補足必要定位"],
        "failure_signals": ["每章重設目標", "鉤子下一章消失", "連續延遲回報"],
        "verification": ["相鄰兩章存在可指出的因果橋", "多章承諾有進度而非只被提及"],
    },
    {
        "id": "continuity_causality",
        "label": "連續性與因果",
        "purpose": "維持人物、關係、知識、時空、物件、資源與規則的可回溯狀態。",
        "dimensions": ["outcome_or_state_change", "cross_chapter_transition", "writing_methods", "weaknesses"],
        "modes": ["drafting", "developmental_review", "finalization"],
        "inputs": ["本作高風險狀態", "時間與地圖", "知識來源", "規則版本", "價格與條款的對象、時點和口徑"],
        "procedure": ["只選相關狀態追蹤", "記錄改變事件", "把旁白事實、角色認知、策略性主張與傳聞分層", "價格分記標價、成交價、比較價、對外報價與還價", "回溯高風險出現點", "區分硬矛盾、條件性差異、角色手段與有意留白"],
        "failure_signals": ["無因瞬移或增減", "資訊越界", "關係與能力跳變", "把角色的謊言、吹價或選擇性真話誤判為設定錯誤"],
        "verification": ["每項重要改變有事件證據", "相異口徑已核對說話者動機與交易條件", "轉場省略符合目標讀者推知能力"],
    },
    {
        "id": "domain_lens_integration",
        "label": "跨學科研究鏡頭",
        "purpose": "以合適的心理、行為、交易、犯罪、社會科學或傳統知識深化人物、制度與世界，而不把小說寫成講義。",
        "dimensions": ["writing_methods", "scene_function", "character_goal_or_orientation", "pressure_or_counterforce", "diction", "turn_or_reinterpretation", "outcome_or_state_change"],
        "modes": ["setting", "drafting", "developmental_review", "finalization"],
        "inputs": ["故事問題與場景功能", "人物知識與利益", "時代、地域與文化", "理論或傳統的證據地位", "作品內是否具有真實因果效力"],
        "procedure": ["只選能解決當前問題的研究鏡頭", "區分實證知識、形式模型、文化傳統與作品內規則", "把概念轉成人物行為、制度、線索、成本或後果", "保留誤用、偏見與不確定性", "刪除不改變故事的術語說明"],
        "failure_signals": ["用人格標籤取代人物塑造", "把爭議理論寫成必然因果", "角色無因獲得專業知識", "專業對話變成講義", "把術數、信仰、魔法規則與科學證據混為一談"],
        "verification": ["知識地位與來源可追溯", "符合人物、時代、地域與敘事距離", "移除術語後仍看得見選擇、誤判、權力或後果", "作品內超自然規則具有成本、限制與連續性"],
    },
    {
        "id": "consent_safety_consequence",
        "label": "越界、同意與後果",
        "purpose": "讓親密、侵害、殺戮、縱火、脅迫、報復、犯罪或權力不對等情節準確實現作者預定的視角、調性與讀者效果；本模組分類和校準，不刪除題材。",
        "dimensions": ["character_goal_or_orientation", "pressure_or_counterforce", "dialogue_script", "narrative_viewpoint_and_distance", "outcome_or_state_change", "writing_methods", "strengths", "weaknesses", "transferable_mechanisms"],
        "evidence_keywords": ["同意", "未經同意", "成人", "性侵", "強暴", "騷擾", "侵害", "窺視", "身體接觸", "暴力", "殺人", "殺戮", "縱火", "自衛", "報復", "私刑", "犯罪", "違法", "詐騙", "欺騙", "背叛", "滅口", "掩蓋", "脅迫", "威脅", "拘束", "未成年", "權力差", "受害", "創傷", "羞辱", "主體性", "停止點"],
        "modes": ["setting", "drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["作者預定的事件與讀者效果", "角色年齡、能力、欲望與底線", "關係與權力差", "同意、拒絕或脅迫信號", "暴力升級與停止點", "預定調性", "後果或刻意無後果的設計"],
        "procedure": ["先確認作品要寫的是自願親密、侵害、誘惑、操控、自衛、報復、犯罪、詐騙、背叛、黑色幽默或受控歧義", "把風險標記當作適用條件而非負權重，完整保留可學機制", "重建誰先做了什麼以及每一步的選擇、能力與信息", "區分自願同意、沉默、僵住、恐懼服從、脅迫與不可靠角色口徑", "標出暴力從威脅、自衛、制止轉成報復、私刑或享樂的節點，但不替角色刪除越界", "依預定視角決定呈現或隱去誰的主體、感受與資訊", "安排身體、情緒、關係、權力、制度、法律後果，或確認刻意無報應／無後果本身具有一致的世界與主題作用", "核對幽默、情慾、恐怖、爽感或厭惡是否正好落在作者指定對象"],
        "failure_signals": ["作品想寫自願親密，實際信號卻只支持僵住、恐懼服從或脅迫", "作品想寫侵害或操控，動作與權力關係卻含糊到失去事件性", "作品想把行為維持在正當自衛，威脅解除後的升級卻未被敘事意識到", "作品想寫黑色幽默或情慾，實際笑點／欲望對象與目標讀者定位相反", "受影響者或加害者突然失去既有性格，只為作者完成橋段", "重大事件在後文無痕消失，卻不是有意的無後果世界或主題設計"],
        "verification": ["所有侵害、犯罪、詐騙、欺瞞、殺戮、成人或越界情節均可保留，風險標記未降低其學習資格，且事件分類與作者意圖一致", "若設定為自願親密，同意基礎和撤回變化可辨；若設定為侵害或脅迫，非自願性與權力運作可辨或被有意控制為歧義", "自衛、制止、報復、私刑與享樂性暴力的轉換點符合人物弧線", "所選視角與信息遮蔽服務預定讀者效果", "事件後果或刻意缺席均與人物、世界、類型和長線連續性一致", "場景帶來的幽默、情慾、恐怖、爽感、厭惡或道德不安與作品目標相符"],
    },
    {
        "id": "editing_risk_control",
        "label": "編修與風險控制",
        "purpose": "辨認文字、表演、連續性、場景與篇章問題的真正層級。",
        "dimensions": ["strengths", "weaknesses", "reader_response_evidence", "distinctive_fingerprints", "writing_methods"],
        "modes": ["developmental_review", "line_edit", "finalization"],
        "inputs": ["任務授權", "作品剖面", "正文與設定", "使用者已指出問題", "專案契約明示的文風門檻"],
        "procedure": ["先診斷問題層級", "先執行契約採用的門檻再處理情境訊號", "選擇最小完整修訂單位", "保留有效機制", "重跑同機制回歸檢查"],
        "failure_signals": ["已採用的文風門檻仍有命中", "逐句同義改寫掩蓋結構問題", "情境訊號被誤當新增禁令", "越改越不像原作"],
        "verification": ["專案採用的文風門檻已通過", "修改直接改善指定問題", "新稿未引入設定、聲音或節奏回歸"],
    },
    {
        "id": "craft_transfer_adaptation",
        "label": "技法轉移與原創化",
        "purpose": "把來源功能轉化為符合主動專案的原創做法。",
        "dimensions": ["transferable_mechanisms", "distinctive_fingerprints", "strengths", "weaknesses", "prose_style", "writing_methods"],
        "modes": ["setting", "drafting", "developmental_review", "line_edit", "finalization"],
        "inputs": ["專案剖面", "目標弱點", "兩個以上證據來源", "已接受正文"],
        "procedure": ["分離共通機制與作品指紋", "只選能解決目標問題的功能", "混合多來源與本作聲音", "按效果而非相似度驗證"],
        "failure_signals": ["單一來源主導", "複製措辭或場景骨架", "排行榜順位被當成品質證明"],
        "verification": ["成稿不依賴讀者認識來源", "人物、設定與語言仍屬於主動專案"],
    },
)


MODULE_SYSTEMS: tuple[dict[str, Any], ...] = (
    {
        "id": "adaptation_governance",
        "label": "專案適配與來源治理",
        "purpose": "先確立本作權威、目標與證據邊界，再決定哪些外部技法可以轉入。",
        "module_ids": ["craft_transfer_adaptation"],
    },
    {
        "id": "story_architecture",
        "label": "故事架構與世界運作",
        "purpose": "管理世界規則、題材承諾、事件鏈、篇章變化與長短線回報。",
        "module_ids": ["setting_world_operation", "plot_arc_architecture"],
    },
    {
        "id": "scene_character_performance",
        "label": "場景、人物與互動演出",
        "purpose": "把事件落成具有空間、視角、心理、對白、情緒與可見變化的場景。",
        "module_ids": [
            "scene_design",
            "staging_camera_language",
            "character_interiority",
            "viewpoint_voice",
            "dialogue_performance",
            "emotion_humor",
        ],
    },
    {
        "id": "prose_information_delivery",
        "label": "文字節奏與信息呈現",
        "purpose": "控制詞彙、句段呼吸、閱讀密度與設定進入正文的方式。",
        "module_ids": ["diction_register", "paragraph_rhythm", "exposition_delivery"],
    },
    {
        "id": "chapter_seriality",
        "label": "章節契約與連載動力",
        "purpose": "讓章首定位、章中支付、章尾推力與下一章後果形成連續閱讀。",
        "module_ids": ["opening_contract", "ending_payoff", "cross_chapter_seriality"],
    },
    {
        "id": "specialist_lenses",
        "label": "專題研究與高風險情節鏡頭",
        "purpose": "在需要時調用跨學科知識，並精確校準親密、暴力、犯罪與權力不對等情節。",
        "module_ids": ["domain_lens_integration", "consent_safety_consequence"],
    },
    {
        "id": "quality_assurance",
        "label": "連續性與編輯品質控制",
        "purpose": "維持可回溯狀態，診斷真正問題層級，並在修訂後執行回歸檢查。",
        "module_ids": ["continuity_causality", "editing_risk_control"],
    },
)


MODULE_TO_SYSTEM = {
    module_id: system["id"]
    for system in MODULE_SYSTEMS
    for module_id in system["module_ids"]
}
SYSTEM_BY_ID = {system["id"]: system for system in MODULE_SYSTEMS}
SYSTEM_ORDER = {system["id"]: index for index, system in enumerate(MODULE_SYSTEMS)}
MODULE_ORDER_IN_SYSTEM = {
    module_id: index
    for system in MODULE_SYSTEMS
    for index, module_id in enumerate(system["module_ids"])
}


MODE_PIPELINES: dict[str, tuple[dict[str, Any], ...]] = {
    "setting": (
        {"id": "adapt", "label": "權威與適配", "module_ids": ["craft_transfer_adaptation"]},
        {"id": "design", "label": "世界與篇章設計", "module_ids": ["setting_world_operation", "plot_arc_architecture"]},
        {"id": "delivery", "label": "按需信息投放", "module_ids": ["exposition_delivery"], "default_module_ids": []},
        {"id": "specialist", "label": "按需專題鏡頭", "module_ids": ["domain_lens_integration", "consent_safety_consequence"], "default_module_ids": []},
        {"id": "integrity", "label": "因果核對", "module_ids": ["continuity_causality"]},
    ),
    "drafting": (
        {"id": "adapt", "label": "權威與適配", "module_ids": ["craft_transfer_adaptation"]},
        {"id": "architecture", "label": "本章結構", "module_ids": ["plot_arc_architecture"]},
        {"id": "scene", "label": "場景與人物演出", "module_ids": ["scene_design", "staging_camera_language", "character_interiority", "viewpoint_voice", "dialogue_performance", "emotion_humor"], "default_module_ids": ["scene_design", "character_interiority", "viewpoint_voice"]},
        {"id": "prose", "label": "文字與信息", "module_ids": ["diction_register", "paragraph_rhythm", "exposition_delivery"], "default_module_ids": ["paragraph_rhythm"]},
        {"id": "serial", "label": "章節與連載", "module_ids": ["opening_contract", "ending_payoff", "cross_chapter_seriality"]},
        {"id": "specialist", "label": "按需專題鏡頭", "module_ids": ["domain_lens_integration", "consent_safety_consequence"], "default_module_ids": []},
        {"id": "integrity", "label": "連續性核對", "module_ids": ["continuity_causality"]},
    ),
    "developmental_review": (
        {"id": "diagnose", "label": "問題定層", "module_ids": ["editing_risk_control"]},
        {"id": "architecture", "label": "結構與場景", "module_ids": ["plot_arc_architecture", "scene_design"]},
        {"id": "performance", "label": "人物與演出", "module_ids": ["staging_camera_language", "character_interiority", "viewpoint_voice", "dialogue_performance", "emotion_humor"], "default_module_ids": ["character_interiority", "viewpoint_voice"]},
        {"id": "delivery", "label": "文字與信息", "module_ids": ["diction_register", "paragraph_rhythm", "exposition_delivery"], "default_module_ids": ["paragraph_rhythm"]},
        {"id": "serial", "label": "連載效果", "module_ids": ["opening_contract", "ending_payoff", "cross_chapter_seriality"]},
        {"id": "specialist", "label": "按需專題鏡頭", "module_ids": ["domain_lens_integration", "consent_safety_consequence"], "default_module_ids": []},
        {"id": "integrity", "label": "因果校準", "module_ids": ["continuity_causality"]},
        {"id": "adapt", "label": "技法適配回歸", "module_ids": ["craft_transfer_adaptation"]},
    ),
    "line_edit": (
        {"id": "diagnose", "label": "問題定層", "module_ids": ["editing_risk_control"]},
        {"id": "voice", "label": "人物與敘述聲音", "module_ids": ["character_interiority", "viewpoint_voice", "dialogue_performance", "emotion_humor"], "default_module_ids": ["character_interiority", "viewpoint_voice"]},
        {"id": "prose", "label": "用語、句段與信息", "module_ids": ["diction_register", "paragraph_rhythm", "exposition_delivery"], "default_module_ids": ["diction_register", "paragraph_rhythm"]},
        {"id": "specialist", "label": "按需專題鏡頭", "module_ids": ["domain_lens_integration", "consent_safety_consequence"], "default_module_ids": []},
        {"id": "integrity", "label": "局部連續性", "module_ids": ["continuity_causality"]},
        {"id": "adapt", "label": "聲音回歸", "module_ids": ["craft_transfer_adaptation"]},
    ),
    "finalization": (
        {"id": "diagnose", "label": "定稿範圍與權威", "module_ids": ["editing_risk_control", "craft_transfer_adaptation"]},
        {"id": "architecture", "label": "世界、結構與場景", "module_ids": ["setting_world_operation", "plot_arc_architecture", "scene_design"]},
        {"id": "performance", "label": "人物、視角與演出", "module_ids": ["staging_camera_language", "character_interiority", "viewpoint_voice", "dialogue_performance", "emotion_humor"]},
        {"id": "prose", "label": "文字與信息", "module_ids": ["diction_register", "paragraph_rhythm", "exposition_delivery"]},
        {"id": "serial", "label": "章節與跨章", "module_ids": ["opening_contract", "ending_payoff", "cross_chapter_seriality"]},
        {"id": "specialist", "label": "專題與高風險情節", "module_ids": ["domain_lens_integration", "consent_safety_consequence"]},
        {"id": "integrity", "label": "最終連續性", "module_ids": ["continuity_causality"]},
    ),
}


MODE_MODULES = {
    mode: [
        module_id
        for stage in stages
        for module_id in stage.get("default_module_ids", stage["module_ids"])
    ]
    for mode, stages in MODE_PIPELINES.items()
}


KEYWORD_ROUTES = {
    "setting_world_operation": ["設定", "世界", "規則", "制度", "能力", "體系"],
    "plot_arc_architecture": ["情節", "劇情", "主線", "篇章", "結構", "爽點"],
    "scene_design": ["場景", "進場", "轉場", "戲", "冗長"],
    "staging_camera_language": ["場面調度", "演出", "表演", "走位", "站位", "視線", "鏡頭", "運鏡", "景別", "特寫", "空間"],
    "character_interiority": ["人物", "角色", "反應", "心理", "心聲", "動機"],
    "viewpoint_voice": ["視角", "旁白", "文風", "敘述", "聲音", "上帝"],
    "dialogue_performance": ["對白", "台詞", "互動", "表情", "動作"],
    "diction_register": ["用語", "詞彙", "口語", "網路", "迷因", "語氣"],
    "paragraph_rhythm": ["段落", "分段", "短句", "長句", "節奏", "碎片", "破折號", "三段式", "金句"],
    "exposition_delivery": ["資訊", "說明", "設定投放", "解釋", "灌水"],
    "emotion_humor": ["情緒", "感情", "幽默", "搞笑", "吐槽", "笑點"],
    "opening_contract": ["開頭", "章首", "進場"],
    "ending_payoff": ["結尾", "章尾", "鉤子", "回報"],
    "cross_chapter_seriality": ["承先啟後", "下一章", "連載", "跨章"],
    "continuity_causality": ["連續", "因果", "位置", "數量", "時間", "道具"],
    "domain_lens_integration": ["心理學", "心理", "行為學", "行為科學", "交易學", "談判", "博弈", "犯罪心理", "犯罪學", "社會學", "經濟學", "易經", "八卦", "奇門遁甲", "星象", "占星", "星座", "命理", "生命靈數", "玄學", "術數"],
    "consent_safety_consequence": ["越界", "同意", "親密", "性", "成人", "性侵", "強暴", "騷擾", "脅迫", "暴力", "殺人", "殺戮", "縱火", "自衛", "報復", "私刑", "犯罪", "違法", "詐騙", "欺騙", "背叛", "滅口", "掩蓋", "未成年", "權力差", "受害", "創傷", "安全", "後果"],
    "editing_risk_control": ["審稿", "校稿", "潤稿", "定稿", "AI", "模板", "重複"],
    "craft_transfer_adaptation": ["學習", "模仿", "熱門", "排行榜", "對標", "內化"],
}


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_json(path: Path) -> dict[str, Any]:
    data = read_json(path)
    shard_references = data.get("module_shards")
    if shard_references is None:
        return data
    modules = []
    base = path.parent.resolve()
    seen_ids: set[str] = set()
    for reference in shard_references:
        module_id = str(reference.get("id") or "")
        relative = Path(str(reference.get("path") or ""))
        if not module_id or relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"invalid module shard reference: {reference}")
        shard_path = (path.parent / relative).resolve()
        try:
            shard_path.relative_to(base)
        except ValueError as error:
            raise ValueError(f"module shard escapes the compiled-system directory: {relative}") from error
        raw = shard_path.read_bytes()
        expected_hash = reference.get("sha256")
        actual_hash = hashlib.sha256(raw).hexdigest()
        if expected_hash and expected_hash != actual_hash:
            raise ValueError(f"module shard checksum mismatch: {relative}")
        compression = reference.get("compression")
        if compression == "gzip":
            decoded = gzip.decompress(raw)
        elif compression in (None, "none"):
            decoded = raw
        else:
            raise ValueError(f"unsupported module shard compression: {compression}")
        expected_json_hash = reference.get("json_sha256")
        actual_json_hash = hashlib.sha256(decoded).hexdigest()
        if expected_json_hash and expected_json_hash != actual_json_hash:
            raise ValueError(f"module shard JSON checksum mismatch: {relative}")
        module = json.loads(decoded.decode("utf-8"))
        if module.get("id") != module_id or module_id in seen_ids:
            raise ValueError(f"module shard identity mismatch: {relative}")
        modules.append(module)
        seen_ids.add(module_id)
    data["modules"] = modules
    return data


def source_fingerprint(data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def document_fingerprint(data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def eligible_works(data: dict[str, Any]) -> list[dict[str, Any]]:
    args = SimpleNamespace(
        work_id=[],
        title=[],
        platform=None,
        category=None,
        min_grade="C",
        max_works=10000,
    )
    return learning.select_works(data, args)


def unique_json(values: list[Any]) -> list[Any]:
    result: list[Any] = []
    seen: set[str] = set()
    for value in values:
        key = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def evenly_spaced(values: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if len(values) <= limit:
        return values
    if limit <= 1:
        return values[:1]
    indexes = {
        round(index * (len(values) - 1) / (limit - 1))
        for index in range(limit)
    }
    return [values[index] for index in sorted(indexes)]


def generic_scaffold_reason(mechanism: str) -> str | None:
    """Identify known analysis scaffolds that are locators, not craft instructions."""

    normalized = str(mechanism or "").strip()
    for name, pattern in GENERIC_SCAFFOLD_PATTERNS:
        if pattern.search(normalized):
            return name
    return None


def candidate_role_for_dimension(dimension: str) -> str:
    if dimension == "weaknesses":
        return "boundary"
    if dimension == "distinctive_fingerprints":
        return "source_fingerprint_do_not_copy"
    if dimension == "reader_response_evidence":
        return "hypothesis"
    return "adopt"


def observation_fingerprint(
    work_id: str,
    dimension: str,
    observation: dict[str, Any],
) -> str:
    payload = {
        "work_id": work_id,
        "dimension": dimension,
        "evidence_scope": observation.get("evidence_scope"),
        "chapter": observation.get("chapter"),
        "value": observation.get("value"),
    }
    return document_fingerprint(payload)


def resolve_synthesis_candidates(
    synthesis: dict[str, Any],
    works: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Resolve human semantic synthesis against active derivative evidence."""

    if synthesis.get("schema_version") != "1.0":
        raise ValueError("invalid cross-work synthesis schema")
    works_by_id = {work["work_id"]: work for work in works}
    values_cache = {
        work_id: learning.values_by_dimension(work)
        for work_id, work in works_by_id.items()
    }
    module_ids = {definition["id"] for definition in MODULES}
    resolved: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_ids: set[str] = set()
    for candidate in synthesis.get("candidates", []):
        candidate_id = str(candidate.get("id") or "")
        module_id = str(candidate.get("module_id") or "")
        role = str(candidate.get("candidate_role") or "")
        if not candidate_id or candidate_id in seen_ids:
            raise ValueError(f"duplicate or missing synthesis candidate id: {candidate_id!r}")
        if module_id not in module_ids:
            raise ValueError(f"{candidate_id}: unknown synthesis module {module_id!r}")
        if role not in CANDIDATE_ROLES:
            raise ValueError(f"{candidate_id}: invalid candidate role {role!r}")
        if not str(candidate.get("mechanism") or "").strip():
            raise ValueError(f"{candidate_id}: missing synthesized mechanism")
        anchors = []
        support_work_ids: set[str] = set()
        for selector in candidate.get("supports", []):
            work_id = str(selector.get("work_id") or "")
            dimension = str(selector.get("dimension") or "")
            work = works_by_id.get(work_id)
            if work is None:
                raise ValueError(f"{candidate_id}: unknown or ineligible support work {work_id!r}")
            if dimension not in learning.DIMENSIONS:
                raise ValueError(f"{candidate_id}: unknown support dimension {dimension!r}")
            matches = []
            needle = str(selector.get("contains") or "")
            if not needle:
                raise ValueError(f"{candidate_id}: support selector lacks contains text")
            for observation in values_cache[work_id].get(dimension, []):
                if "chapter" in selector and observation.get("chapter") != selector.get("chapter"):
                    continue
                if (
                    selector.get("evidence_scope")
                    and observation.get("evidence_scope") != selector.get("evidence_scope")
                ):
                    continue
                if needle not in str(observation.get("value") or ""):
                    continue
                matches.append(observation)
            if len(matches) != 1:
                raise ValueError(
                    f"{candidate_id}: support selector for {work_id}/{dimension} "
                    f"resolved to {len(matches)} observations"
                )
            observation = matches[0]
            scaffold_reason = generic_scaffold_reason(str(observation.get("value") or ""))
            if scaffold_reason:
                raise ValueError(
                    f"{candidate_id}: support resolves to generic scaffold {scaffold_reason}"
                )
            support_work_ids.add(work_id)
            anchors.append(
                {
                    "work_id": work_id,
                    "work_title": work["title"],
                    "platform": work.get("identity", {}).get("platform"),
                    "dimension": dimension,
                    "evidence_scope": observation.get("evidence_scope"),
                    "chapter": observation.get("chapter"),
                    "observation_sha256": observation_fingerprint(
                        work_id,
                        dimension,
                        observation,
                    ),
                    "provenance": observation.get("provenance"),
                }
            )
        if len(support_work_ids) < 2:
            raise ValueError(f"{candidate_id}: cross-work synthesis needs two independent works")
        resolved[module_id].append(
            {
                "candidate_id": candidate_id,
                "mechanism": candidate["mechanism"],
                "candidate_role": role,
                "transfer_status": "validated_cross_work",
                "work_count": len(support_work_ids),
                "work_ids": sorted(support_work_ids),
                "evidence_anchors": anchors,
                "differences": list(candidate.get("differences") or []),
                "boundaries": list(candidate.get("boundaries") or []),
            }
        )
        seen_ids.add(candidate_id)
    return dict(resolved)


def continuity_evidence(
    works: list[dict[str, Any]],
    chapter_work_ids: set[str],
) -> dict[str, Any]:
    rows = []
    total_adjacent_pairs = 0
    total_possible_pairs = 0
    for work in works:
        if work["work_id"] not in chapter_work_ids:
            continue
        numbers = sorted(set(learning.learning_scope(work)["analyzed_chapters"]))
        adjacent_pairs = sum(
            right == left + 1
            for left, right in zip(numbers, numbers[1:])
        )
        windows = 0
        previous = None
        for number in numbers:
            if previous is None or number != previous + 1:
                windows += 1
            previous = number
        possible_pairs = max(0, len(numbers) - 1)
        total_adjacent_pairs += adjacent_pairs
        total_possible_pairs += possible_pairs
        rows.append(
            {
                "work_id": work["work_id"],
                "work_title": work["title"],
                "analyzed_chapters": len(numbers),
                "continuous_windows": windows,
                "adjacent_chapter_pairs": adjacent_pairs,
                "possible_adjacent_pairs": possible_pairs,
                "adjacent_pair_ratio": (
                    round(adjacent_pairs / possible_pairs, 4)
                    if possible_pairs
                    else 0.0
                ),
            }
        )
    return {
        "works": rows,
        "adjacent_chapter_pairs": total_adjacent_pairs,
        "possible_adjacent_pairs": total_possible_pairs,
        "adjacent_pair_ratio": (
            round(total_adjacent_pairs / total_possible_pairs, 4)
            if total_possible_pairs
            else 0.0
        ),
    }


def option_quality_key(option: dict[str, Any]) -> tuple[Any, ...]:
    """Prefer corroborated and synthesized observations without hiding provenance."""

    scopes = set(option.get("evidence_scopes", []))
    return (
        0 if option.get("work_count", 0) >= 2 else 1,
        0 if "aggregate_profile" in scopes else 1,
        min(option.get("chapters") or [10**9]),
        option["mechanism"],
    )


def order_module_options(
    definition: dict[str, Any],
    options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Round-robin module dimensions so a preview represents the capability card."""

    dimension_order = list(definition["dimensions"])
    unknown_dimensions = sorted(
        {
            option["dimension"]
            for option in options
            if option["dimension"] not in dimension_order
        }
    )
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for option in options:
        buckets[option["dimension"]].append(option)
    for bucket in buckets.values():
        bucket.sort(key=option_quality_key)

    result: list[dict[str, Any]] = []
    ordered_dimensions = [*dimension_order, *unknown_dimensions]
    index = 0
    while True:
        added = False
        for dimension in ordered_dimensions:
            bucket = buckets.get(dimension, [])
            if index < len(bucket):
                result.append(bucket[index])
                added = True
        if not added:
            break
        index += 1
    return result


def retain_module_options(
    definition: dict[str, Any],
    options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep a balanced executable digest while the research DB retains all evidence."""

    selected: set[tuple[str, str]] = {
        (option["dimension"], option["mechanism"])
        for option in options
        if option.get("work_count", 0) >= 2
    }
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for option in options:
        if option.get("work_count", 0) >= 2:
            continue
        for work_id in option.get("work_ids", []):
            grouped[(option["dimension"], work_id)].append(option)
    for group in grouped.values():
        group.sort(
            key=lambda option: (
                min(option.get("chapters") or [10**9]),
                option["mechanism"],
            )
        )
        for option in evenly_spaced(
            group,
            MAX_SINGLE_WORK_OPTIONS_PER_DIMENSION,
        ):
            selected.add((option["dimension"], option["mechanism"]))
    retained = [
        option
        for option in options
        if (option["dimension"], option["mechanism"]) in selected
    ]
    return order_module_options(definition, retained)


def build_module_card(
    definition: dict[str, Any],
    works: list[dict[str, Any]],
    synthesized_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    system_id = MODULE_TO_SYSTEM[definition["id"]]
    capability_system = SYSTEM_BY_ID[system_id]
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    chapter_works: set[str] = set()
    aggregate_works: set[str] = set()
    catalog_works: set[str] = set()
    all_works: set[str] = set()
    observation_count = 0
    excluded_scaffold_observation_count = 0
    excluded_scaffold_reasons: Counter[str] = Counter()
    analyzed_chapters: set[tuple[str, int]] = set()
    observation_quality_by_work: dict[str, Counter[str]] = defaultdict(Counter)
    evidence_platforms: set[str] = set()

    for work in works:
        wid = work["work_id"]
        values = learning.values_by_dimension(work)
        scope = learning.learning_scope(work)["scope"]
        for dimension in definition["dimensions"]:
            for observation in values.get(dimension, []):
                evidence_keywords = definition.get("evidence_keywords") or []
                observation_value = str(observation.get("value") or "")
                if evidence_keywords and not any(
                    keyword.casefold() in observation_value.casefold()
                    for keyword in evidence_keywords
                ):
                    continue
                observation_count += 1
                observation_quality_by_work[wid]["raw"] += 1
                all_works.add(wid)
                platform = work.get("identity", {}).get("platform")
                if platform:
                    evidence_platforms.add(platform)
                evidence_scope = observation["evidence_scope"]
                if evidence_scope == "chapter_analysis":
                    chapter_works.add(wid)
                    if observation.get("chapter") is not None:
                        analyzed_chapters.add((wid, int(observation["chapter"])))
                elif scope == "catalog_progression_only":
                    catalog_works.add(wid)
                else:
                    aggregate_works.add(wid)
                value = observation["value"]
                scaffold_reason = generic_scaffold_reason(str(value))
                if scaffold_reason:
                    excluded_scaffold_observation_count += 1
                    excluded_scaffold_reasons[scaffold_reason] += 1
                    observation_quality_by_work[wid]["scaffold"] += 1
                    continue
                observation_quality_by_work[wid]["executable"] += 1
                key = (dimension, learning.normalize(value))
                item = grouped.setdefault(
                    key,
                    {
                        "dimension": dimension,
                        "mechanism": value,
                        "work_ids": set(),
                        "work_titles": set(),
                        "platforms": set(),
                        "grades": set(),
                        "evidence_scopes": set(),
                        "chapters": set(),
                        "provenance": [],
                    },
                )
                item["work_ids"].add(wid)
                item["work_titles"].add(work["title"])
                item["platforms"].add(work.get("identity", {}).get("platform"))
                item["grades"].add(work.get("work_evidence_grade", "D"))
                item["evidence_scopes"].add(evidence_scope)
                if observation.get("chapter") is not None:
                    item["chapters"].add(observation["chapter"])
                provenance = observation.get("provenance")
                if provenance:
                    if isinstance(provenance, list):
                        item["provenance"].extend(provenance)
                    else:
                        item["provenance"].append(provenance)

    if len(chapter_works) >= 2:
        maturity = "chapter_evidenced_multi_work"
    elif len(chapter_works) == 1:
        maturity = "chapter_evidenced_single_work"
    elif len(aggregate_works) >= 2:
        maturity = "aggregate_multi_work_candidate"
    elif len(aggregate_works) == 1:
        maturity = "aggregate_single_work_candidate"
    elif catalog_works:
        maturity = "catalog_signal_only"
    else:
        maturity = "framework_only"

    options = []
    for item in grouped.values():
        work_count = len(item["work_ids"])
        options.append(
            {
                "dimension": item["dimension"],
                "mechanism": item["mechanism"],
                "candidate_role": candidate_role_for_dimension(item["dimension"]),
                "transfer_status": "cross_work_candidate" if work_count >= 2 else "single_work_candidate",
                "work_count": work_count,
                "work_ids": sorted(item["work_ids"]),
                "work_titles": sorted(item["work_titles"]),
                "platforms": sorted(value for value in item["platforms"] if value),
                "grades": sorted(item["grades"], key=lambda grade: -learning.GRADE_PRIORITY.get(grade, 0)),
                "evidence_scopes": sorted(item["evidence_scopes"]),
                "chapters": sorted(item["chapters"]),
                "provenance": unique_json(item["provenance"]),
            }
        )
    options.sort(key=lambda item: (-item["work_count"], item["dimension"], item["mechanism"]))
    exact_shared = [item for item in options if item["work_count"] >= 2]
    retained_all_roles = retain_module_options(definition, options)
    retained_options = [
        option
        for option in retained_all_roles
        if option["candidate_role"] == "adopt"
    ]
    boundary_options = [
        option
        for option in retained_all_roles
        if option["candidate_role"] == "boundary"
    ]
    avoid_options = [
        option
        for option in retained_all_roles
        if option["candidate_role"] == "avoid"
    ]
    source_fingerprint_cautions = [
        option
        for option in retained_all_roles
        if option["candidate_role"] == "source_fingerprint_do_not_copy"
    ]
    effect_hypotheses = [
        option
        for option in retained_all_roles
        if option["candidate_role"] == "hypothesis"
    ]
    role_counts = Counter(option["candidate_role"] for option in options)
    quality_rows = []
    for work in works:
        counts = observation_quality_by_work.get(work["work_id"], Counter())
        if not counts["raw"]:
            continue
        quality_rows.append(
            {
                "work_id": work["work_id"],
                "work_title": work["title"],
                "raw_observations": counts["raw"],
                "executable_observations": counts["executable"],
                "scaffold_observations": counts["scaffold"],
                "effective_density": round(
                    counts["executable"] / counts["raw"],
                    4,
                ),
            }
        )
    structured_reader_evidence = sum(
        len(chapter.get("reader_response_evidence") or [])
        for work in works
        if work["work_id"] in all_works
        for chapter in work.get("chapters", [])
    )
    continuity = continuity_evidence(works, chapter_works)
    cross_work_status = (
        "validated"
        if synthesized_candidates
        else "none"
    )

    return {
        **definition,
        "system_id": system_id,
        "system_label": capability_system["label"],
        "system_order": SYSTEM_ORDER[system_id],
        "module_order_in_system": MODULE_ORDER_IN_SYSTEM[definition["id"]],
        "maturity": maturity,
        "internalization_status": (
            "cross_work_validated"
            if synthesized_candidates
            else "multi_work_evidence_unsynthesized"
            if len(chapter_works) >= 2 or len(aggregate_works) >= 2
            else "single_work_or_framework"
        ),
        "maturity_axes": {
            "evidence_volume": {
                "analyzed_chapters": len(analyzed_chapters),
                "executable_observations": (
                    observation_count - excluded_scaffold_observation_count
                ),
            },
            "work_diversity": {
                "all_evidence_works": len(all_works),
                "chapter_evidenced_works": len(chapter_works),
                "aggregate_works": len(aggregate_works),
            },
            "platform_diversity": {
                "platform_count": len(evidence_platforms),
                "platforms": sorted(evidence_platforms),
            },
            "cross_work_synthesis": {
                "status": cross_work_status,
                "validated_candidate_count": len(synthesized_candidates),
            },
            "reader_validation": {
                "structured_evidence_items": structured_reader_evidence,
                "status": (
                    "observed"
                    if structured_reader_evidence
                    else "textual_effect_hypothesis_only"
                ),
            },
            "continuity": continuity,
        },
        "evidence_summary": {
            "work_count": len(all_works),
            "chapter_evidenced_work_count": len(chapter_works),
            "aggregate_work_count": len(aggregate_works),
            "catalog_signal_work_count": len(catalog_works),
            "analyzed_chapter_count": len(analyzed_chapters),
            "observation_count": observation_count,
            "executable_observation_count": (
                observation_count - excluded_scaffold_observation_count
            ),
            "excluded_scaffold_observation_count": (
                excluded_scaffold_observation_count
            ),
            "excluded_scaffold_reason_counts": dict(
                sorted(excluded_scaffold_reasons.items())
            ),
            "candidate_inventory_count": len(options),
            "retained_candidate_count": len(retained_all_roles),
            "candidate_role_counts": dict(sorted(role_counts.items())),
            "observation_quality_by_work": quality_rows,
            "effective_observation_density": (
                round(
                    (
                        observation_count - excluded_scaffold_observation_count
                    )
                    / observation_count,
                    4,
                )
                if observation_count
                else 0.0
            ),
            "event_evidence_method": (
                "keyword_recall_plus_validated_cross_work_synthesis"
                if definition["id"] == "consent_safety_consequence"
                else "dimension_routing"
            ),
            "structured_event_evidence_count": (
                0
                if definition["id"] == "consent_safety_consequence"
                else None
            ),
        },
        "cross_work_candidates": synthesized_candidates,
        "exact_cross_work_matches": exact_shared,
        "learned_options": retained_options,
        "boundary_options": boundary_options,
        "avoid_options": avoid_options,
        "source_fingerprint_cautions": source_fingerprint_cautions,
        "effect_hypotheses": effect_hypotheses,
        "retained_candidate_count_all_roles": len(retained_all_roles),
        "learned_options_truncated": len(retained_all_roles) < len(options),
        "learned_option_retention_policy": {
            "cross_work_candidates": (
                "retain validated semantic syntheses with at least two resolved "
                "independent work anchors"
            ),
            "exact_cross_work_matches": "retain separately; exact wording is not required for synthesis",
            "single_work_candidates": (
                "retain an evenly distributed digest of up to "
                f"{MAX_SINGLE_WORK_OPTIONS_PER_DIMENSION} options per work and dimension"
            ),
            "candidate_roles": (
                "separate adopt, avoid, boundary, source fingerprints that must "
                "not be copied, and unvalidated effect hypotheses"
            ),
            "generic_analysis_scaffolds": (
                "retain in the research database but exclude from executable candidates"
            ),
            "display_order": (
                "round-robin by the module's declared dimensions; within each dimension "
                "prefer cross-work and aggregate-profile evidence"
            ),
            "complete_evidence_location": "chapter and aggregate research databases",
        },
        "application_rule": "先以主動專案剖面篩選功能，再抽象化、混合並驗證；編譯卡只收具體可執行候選，格式化輔助句保留在研究庫但不列入技法；完整觀察仍以研究庫為準；風險標記只界定適用條件，不降低學習資格；不得直接複製來源措辭、角色或場景骨架。",
    }


def build_system(
    data: dict[str, Any],
    synthesis: dict[str, Any] | None = None,
    governance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    works = eligible_works(data)
    synthesis = synthesis if synthesis is not None else read_json(SYNTHESIS_PATH)
    governance = governance if governance is not None else read_json(GOVERNANCE_PATH)
    governance_errors = governance_tool.validate_governance(governance, data)
    if governance_errors:
        raise ValueError("; ".join(governance_errors))
    resolved_synthesis = resolve_synthesis_candidates(synthesis, works)
    modules = [
        build_module_card(
            definition,
            works,
            resolved_synthesis.get(definition["id"], []),
        )
        for definition in MODULES
    ]
    cohort = data.get("cohort", {})
    scope_counts = Counter(
        learning.learning_scope(work)["scope"] for work in works
    )
    identity_counts = Counter(
        work.get("identity", {}).get("identity_status") or "missing"
        for work in works
    )
    source_rows = []
    for work in works:
        scope = learning.learning_scope(work)
        analyzed_chapters = scope["analyzed_chapters"]
        source_rows.append(
            {
                "work_id": work["work_id"],
                "title": work["title"],
                "platform": work.get("identity", {}).get("platform"),
                "identity_status": work.get("identity", {}).get("identity_status"),
                "grade": work.get("work_evidence_grade", "D"),
                "scope": scope["scope"],
                "analyzed_chapters": analyzed_chapters,
                "coverage_label": (
                    "single_chapter_pilot"
                    if len(analyzed_chapters) == 1
                    else "multi_chapter_sample"
                    if analyzed_chapters
                    else "aggregate_or_catalog_only"
                ),
                "populated_learning_dimensions": scope["populated_learning_dimensions"],
            }
        )
    maturity_counts = Counter(module["maturity"] for module in modules)
    analyzed = cohort.get("analyzed_chapter_records", 0)
    warnings = []
    if analyzed == 0:
        warnings.append("目前沒有完成的逐章分析；所有資料庫內化觀察最多只能標為聚合候選或目錄信號。")
    if len(works) < 2:
        warnings.append("合格來源少於兩部，不能形成跨作品候選。")
    provisional_identities = sum(
        work.get("identity", {}).get("identity_status") != "verified_source_id"
        for work in works
    )
    if provisional_identities:
        warnings.append(f"合格來源中有 {provisional_identities} 部作品身分仍為暫定，跨平台比較需保守。")
    pilot_count = sum(
        row["coverage_label"] == "single_chapter_pilot" for row in source_rows
    )
    if pilot_count:
        warnings.append(
            f"合格來源中有 {pilot_count} 部只有單章試點；可形成章級候選，"
            "不得表述為平台或全作已內化。"
        )
    return {
        "schema_version": "2.0",
        "system_type": "evidence_scoped_internalized_fiction_craft",
        "generated_at": date.today().isoformat(),
        "source_database": ["chapter-research-database.json", "user-corpus-research.json"],
        "source_fingerprint": source_fingerprint(data),
        "cross_work_synthesis": "cross-work-synthesis.json",
        "cross_work_synthesis_fingerprint": document_fingerprint(synthesis),
        "research_governance": "research-governance.json",
        "research_governance_fingerprint": document_fingerprint(governance),
        "database_snapshot": {
            "target_chart_states": data.get("inventory", {}).get("target_chart_states", 0),
            "ranking_snapshots": cohort.get("ranking_snapshot_count", 0),
            "active_works": cohort.get("active_unique_works", 0),
            "eligible_learning_works": len(works),
            "chapter_evidenced_works": scope_counts["chapter_analysis"],
            "aggregate_profile_works": scope_counts["aggregate_profile"],
            "catalog_progression_works": scope_counts["catalog_progression_only"],
            "verified_source_id_works": identity_counts["verified_source_id"],
            "other_identity_works": len(works) - identity_counts["verified_source_id"],
            "analyzed_chapters": analyzed,
            "provenanced_chapters": cohort.get("provenanced_chapter_records", 0),
            "reader_evidence_items": cohort.get("reader_evidence_items", 0),
            "user_corpus_works": data.get("user_corpus_summary", {}).get("work_count", 0),
            "user_corpus_target_chapters": data.get("user_corpus_summary", {}).get("target_chapters", 0),
            "normalized_titles": governance["summary"]["normalized_titles"],
            "governed_database_records": governance["summary"]["database_records"],
            "governance_complete": governance["governance_complete"],
            "analysis_state_counts": governance["summary"]["analysis_state_counts"],
        },
        "authority_order": [
            "使用者最新指令",
            "已定稿正文與主動專案硬設定",
            "核准章綱與連續性帳",
            "主動專案自適化剖面",
            "內化技法模組",
            "排行榜與未內化觀察",
        ],
        "internalization_rules": [
            "資料庫觀察必須保留證據範圍與成熟度",
            "空白章節槽、排名與書名不是正文技法證據",
            "單一作品觀察不得升格為普遍規律",
            "先抽象化功能，再與本作聲音及其他來源混合",
            "格式化分析輔助句保留在研究庫，但不得編入可執行技法候選",
            "以人物、因果、敘事距離、段落功能與讀者效果驗證",
            "犯罪、侵害、詐騙、殺戮及其他風險標記只界定適用條件，不降低小說技法學習資格",
            "編譯前須通過跨資料庫完整性稽核；稀疏章號不得表述成連續研究範圍",
            "專案專名與專案限定規則不得寫回通用技能",
            "跨作品候選必須由至少兩部獨立作品的可解析證據錨點支持；語義綜合與逐字重複分開保存",
            "可採用方法、避免模式、適用邊界、不可複製來源指紋與讀者效果假說分流",
            "未分析作品只進入研究治理與優先佇列，不得計入技法成熟度",
        ],
        "maturity_counts": dict(sorted(maturity_counts.items())),
        "learning_scope_counts": dict(sorted(scope_counts.items())),
        "identity_status_counts": dict(sorted(identity_counts.items())),
        "source_works": source_rows,
        "capability_systems": [
            {
                **system,
                "module_count": len(system["module_ids"]),
            }
            for system in MODULE_SYSTEMS
        ],
        "mode_pipelines": {
            mode: [dict(stage) for stage in stages]
            for mode, stages in MODE_PIPELINES.items()
        },
        "modules": modules,
        "warnings": warnings,
    }


def find_forbidden_keys(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if learning.normalize(key) in {learning.normalize(item) for item in FORBIDDEN_KEYS}:
                found.append(child_path)
            found.extend(find_forbidden_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(find_forbidden_keys(child, f"{path}[{index}]"))
    return found


def validate_system(
    system: dict[str, Any],
    data: dict[str, Any],
    synthesis: dict[str, Any] | None = None,
    governance: dict[str, Any] | None = None,
) -> list[str]:
    errors: list[str] = []
    if system.get("system_type") != "evidence_scoped_internalized_fiction_craft":
        errors.append("invalid system type")
    if system.get("schema_version") != "2.0":
        errors.append("invalid craft-system schema version")
    if system.get("source_fingerprint") != source_fingerprint(data):
        errors.append("compiled craft system is stale relative to the research database")
    synthesis = synthesis if synthesis is not None else read_json(SYNTHESIS_PATH)
    if system.get("cross_work_synthesis_fingerprint") != document_fingerprint(synthesis):
        errors.append("compiled craft system is stale relative to cross-work synthesis")
    governance = governance if governance is not None else read_json(GOVERNANCE_PATH)
    governance_errors = governance_tool.validate_governance(governance, data)
    errors.extend(
        f"research governance: {error}"
        for error in governance_errors
    )
    if system.get("research_governance_fingerprint") != document_fingerprint(governance):
        errors.append("compiled craft system is stale relative to research governance")
    modules = system.get("modules", [])
    module_ids = [module.get("id") for module in modules]
    expected_ids = [module["id"] for module in MODULES]
    if module_ids != expected_ids:
        errors.append("module list or order does not match the capability taxonomy")
    assigned_ids = [
        module_id
        for capability_system in MODULE_SYSTEMS
        for module_id in capability_system["module_ids"]
    ]
    if len(assigned_ids) != len(set(assigned_ids)):
        errors.append("a leaf module is assigned to more than one capability system")
    if set(assigned_ids) != set(expected_ids):
        errors.append("capability systems do not cover exactly the leaf-module taxonomy")
    compiled_systems = system.get("capability_systems", [])
    if [item.get("id") for item in compiled_systems] != [item["id"] for item in MODULE_SYSTEMS]:
        errors.append("compiled capability-system list or order is stale")
    for module in modules:
        expected_system = MODULE_TO_SYSTEM.get(module.get("id"))
        if module.get("system_id") != expected_system:
            errors.append(f"{module.get('id')}: incorrect capability-system assignment")
    compiled_pipelines = system.get("mode_pipelines", {})
    if set(compiled_pipelines) != set(MODE_PIPELINES):
        errors.append("compiled mode-pipeline set is stale")
    for mode, stages in MODE_PIPELINES.items():
        flattened = [module_id for stage in stages for module_id in stage["module_ids"]]
        if len(flattened) != len(set(flattened)):
            errors.append(f"{mode}: duplicate leaf module in execution pipeline")
        if not set(flattened).issubset(expected_ids):
            errors.append(f"{mode}: unknown leaf module in execution pipeline")
    if set(MODE_MODULES["finalization"]) != set(expected_ids):
        errors.append("finalization pipeline does not audit every leaf module")
    source_ids = {work.get("work_id") for work in system.get("source_works", [])}
    if any(work.get("grade") == "D" for work in system.get("source_works", [])):
        errors.append("ranking-only D-grade work entered the internalized craft system")
    analyzed = system.get("database_snapshot", {}).get("analyzed_chapters", 0)
    if analyzed == 0 and any(str(module.get("maturity", "")).startswith("chapter_evidenced") for module in modules):
        errors.append("chapter-evidenced maturity declared with zero analyzed chapters")
    expected_works = eligible_works(data)
    try:
        expected_synthesis = resolve_synthesis_candidates(synthesis, expected_works)
    except ValueError as error:
        errors.append(f"cross-work synthesis cannot be resolved: {error}")
        expected_synthesis = {}
    expected_scope_counts = dict(
        sorted(
            Counter(
                learning.learning_scope(work)["scope"] for work in expected_works
            ).items()
        )
    )
    expected_identity_counts = dict(
        sorted(
            Counter(
                work.get("identity", {}).get("identity_status") or "missing"
                for work in expected_works
            ).items()
        )
    )
    if system.get("learning_scope_counts") != expected_scope_counts:
        errors.append("learning-scope counts are stale or opaque")
    if system.get("identity_status_counts") != expected_identity_counts:
        errors.append("identity-status counts are stale or opaque")
    snapshot = system.get("database_snapshot", {})
    if snapshot.get("eligible_learning_works") != sum(expected_scope_counts.values()):
        errors.append("eligible-work count does not equal the explicit learning scopes")
    if snapshot.get("chapter_evidenced_works") != expected_scope_counts.get(
        "chapter_analysis", 0
    ):
        errors.append("chapter-evidenced work count mismatch")
    if snapshot.get("aggregate_profile_works") != expected_scope_counts.get(
        "aggregate_profile", 0
    ):
        errors.append("aggregate-profile work count mismatch")
    if snapshot.get("catalog_progression_works") != expected_scope_counts.get(
        "catalog_progression_only", 0
    ):
        errors.append("catalog-progression work count mismatch")
    if snapshot.get("normalized_titles") != governance["summary"]["normalized_titles"]:
        errors.append("governed normalized-title count mismatch")
    if snapshot.get("governed_database_records") != governance["summary"]["database_records"]:
        errors.append("governed database-record count mismatch")
    if snapshot.get("governance_complete") is not True:
        errors.append("compiled system does not confirm all-work governance")
    if snapshot.get("analysis_state_counts") != governance["summary"]["analysis_state_counts"]:
        errors.append("compiled analysis-state counts are stale")
    for module in modules:
        if not module.get("purpose") or not module.get("procedure") or not module.get("verification"):
            errors.append(f"{module.get('id')}: incomplete executable capability card")
        summary = module.get("evidence_summary", {})
        observation_count = int(summary.get("observation_count") or 0)
        executable_count = int(summary.get("executable_observation_count") or 0)
        excluded_count = int(
            summary.get("excluded_scaffold_observation_count") or 0
        )
        inventory_count = int(summary.get("candidate_inventory_count") or 0)
        retained_count = int(summary.get("retained_candidate_count") or 0)
        if executable_count + excluded_count != observation_count:
            errors.append(
                f"{module.get('id')}: executable and excluded observations "
                "do not equal the raw observation count"
            )
        if min(observation_count, executable_count, excluded_count) < 0:
            errors.append(f"{module.get('id')}: negative evidence count")
        role_lists = {
            "adopt": module.get("learned_options", []),
            "boundary": module.get("boundary_options", []),
            "avoid": module.get("avoid_options", []),
            "source_fingerprint_do_not_copy": module.get(
                "source_fingerprint_cautions",
                [],
            ),
            "hypothesis": module.get("effect_hypotheses", []),
        }
        retained_role_count = sum(len(values) for values in role_lists.values())
        if retained_count != retained_role_count:
            errors.append(f"{module.get('id')}: retained candidate count mismatch")
        if module.get("retained_candidate_count_all_roles") != retained_role_count:
            errors.append(f"{module.get('id')}: all-role retained count mismatch")
        if retained_count > inventory_count:
            errors.append(f"{module.get('id')}: retained candidates exceed inventory")
        if bool(module.get("learned_options_truncated")) != (
            retained_count < inventory_count
        ):
            errors.append(f"{module.get('id')}: candidate truncation flag mismatch")
        learned_options = module.get("learned_options", [])
        available_dimensions = {
            option.get("dimension") for option in learned_options
        }
        preview_dimensions = {
            option.get("dimension") for option in learned_options[:12]
        }
        expected_preview_dimensions = min(3, len(available_dimensions))
        if len(preview_dimensions) < expected_preview_dimensions:
            errors.append(
                f"{module.get('id')}: first 12 candidates do not represent "
                "enough module dimensions"
            )
        for expected_role, options_for_role in role_lists.items():
            for option in options_for_role:
                if option.get("candidate_role") != expected_role:
                    errors.append(
                        f"{module.get('id')}: candidate stored under wrong role "
                        f"{expected_role}"
                    )
                scaffold_reason = generic_scaffold_reason(option.get("mechanism", ""))
                if scaffold_reason:
                    errors.append(
                        f"{module.get('id')}: generic scaffold entered executable "
                        f"candidates ({scaffold_reason})"
                    )
                if not set(option.get("work_ids", [])).issubset(source_ids):
                    errors.append(f"{module.get('id')}: option cites a noneligible source work")
                if "ranking_only" in option.get("evidence_scopes", []):
                    errors.append(f"{module.get('id')}: ranking-only observation used as craft evidence")
        expected_module_synthesis = expected_synthesis.get(module.get("id"), [])
        if module.get("cross_work_candidates") != expected_module_synthesis:
            errors.append(f"{module.get('id')}: semantic cross-work synthesis is stale")
        if not module.get("cross_work_candidates"):
            errors.append(f"{module.get('id')}: no validated cross-work synthesis candidate")
        for candidate in module.get("cross_work_candidates", []):
            if candidate.get("candidate_role") not in CANDIDATE_ROLES:
                errors.append(f"{module.get('id')}: invalid synthesized candidate role")
            if int(candidate.get("work_count") or 0) < 2:
                errors.append(f"{module.get('id')}: synthesized candidate lacks two works")
            if len(candidate.get("evidence_anchors", [])) < 2:
                errors.append(f"{module.get('id')}: synthesized candidate lacks anchors")
        axes = module.get("maturity_axes", {})
        synthesis_axis = axes.get("cross_work_synthesis", {})
        if synthesis_axis.get("status") != "validated":
            errors.append(f"{module.get('id')}: cross-work synthesis maturity is not validated")
        if synthesis_axis.get("validated_candidate_count") != len(
            module.get("cross_work_candidates", [])
        ):
            errors.append(f"{module.get('id')}: cross-work maturity count mismatch")
    forbidden = find_forbidden_keys(system)
    if forbidden:
        errors.append("forbidden raw-text fields: " + ", ".join(forbidden[:10]))
    return errors


def render_markdown(system: dict[str, Any]) -> str:
    snapshot = system["database_snapshot"]
    module_by_id = {module["id"]: module for module in system["modules"]}
    lines = [
        "# 已內化小說技法體系",
        "",
        f"作用中研究修訂：`{system['source_fingerprint']}`",
        f"編譯稽核日期（不參與版本判定）：{system['generated_at']}",
        "",
        f"排行榜目標／快照／有效作品：{snapshot['target_chart_states']}／{snapshot['ranking_snapshots']}／{snapshot['active_works']}",
        f"合格學習作品／完成逐章分析：{snapshot['eligible_learning_works']}／{snapshot['analyzed_chapters']}",
        (
            "全作品治理（資料紀錄／規範化標題／治理完成）："
            f"{snapshot['governed_database_records']}／{snapshot['normalized_titles']}／"
            f"{snapshot['governance_complete']}"
        ),
        (
            "作品證據範圍（逐章／聚合／目錄進程）："
            f"{snapshot['chapter_evidenced_works']}／{snapshot['aggregate_profile_works']}／"
            f"{snapshot['catalog_progression_works']}"
        ),
        (
            "作品身分（平台作品 ID 已驗證／其他）："
            f"{snapshot['verified_source_id_works']}／{snapshot['other_identity_works']}"
        ),
        "",
        "本檔是可重建的技法編譯結果。主動專案正文與設定始終優先。",
        "",
        "## 成熟度",
        "",
    ]
    for maturity, count in system["maturity_counts"].items():
        lines.append(f"- {maturity}：{count} 個模組")
    lines.extend(
        [
            "",
            "## 技法學習狀態總表",
            "",
            "| 功能系統 | 葉模組 | 成熟度 | 逐章／聚合／目錄作品 | 章數 | 可執行／原始觀察 | 密度 | 保留／候選 | 採／避／界／紋／假 | 平台 | 相鄰章對 | 跨作綜合 | 讀者證據 |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: | --- |",
        ]
    )
    for capability_system in system["capability_systems"]:
        for module_id in capability_system["module_ids"]:
            module = module_by_id[module_id]
            summary = module["evidence_summary"]
            axes = module["maturity_axes"]
            roles = summary.get("candidate_role_counts") or {}
            lines.append(
                f"| {capability_system['label']} | {module['label']} | "
                f"`{module['maturity']}` | "
                f"{summary['chapter_evidenced_work_count']}／"
                f"{summary['aggregate_work_count']}／"
                f"{summary['catalog_signal_work_count']} | "
                f"{summary['analyzed_chapter_count']} | "
                f"{summary['executable_observation_count']}／"
                f"{summary['observation_count']} | "
                f"{summary['effective_observation_density']:.1%} | "
                f"{summary['retained_candidate_count']}／"
                f"{summary['candidate_inventory_count']} | "
                f"{roles.get('adopt', 0)}／{roles.get('avoid', 0)}／"
                f"{roles.get('boundary', 0)}／"
                f"{roles.get('source_fingerprint_do_not_copy', 0)}／"
                f"{roles.get('hypothesis', 0)} | "
                f"{'、'.join(axes['platform_diversity']['platforms']) or '—'} | "
                f"{axes['continuity']['adjacent_chapter_pairs']} | "
                f"{axes['cross_work_synthesis']['validated_candidate_count']} | "
                f"{axes['reader_validation']['structured_evidence_items']}／"
                f"`{axes['reader_validation']['status']}` |"
            )
    lines.extend(
        [
            "",
            "## 分層架構",
            "",
            f"目前由 {len(system['capability_systems'])} 個功能系統管理 {len(system['modules'])} 個可追溯葉模組。功能系統負責路由，葉模組保留證據與驗證門檻；不要求每次任務同時套用全部模組。",
            "",
        ]
    )
    for capability_system in system["capability_systems"]:
        lines.append(
            f"- **{capability_system['label']}**（{capability_system['module_count']}）："
            f"{capability_system['purpose']}"
        )
    lines.extend(["", "## 功能系統與葉模組", ""])
    for capability_system in system["capability_systems"]:
        lines.extend(
            [
                f"### {capability_system['label']}",
                "",
                capability_system["purpose"],
                "",
            ]
        )
        for module_id in capability_system["module_ids"]:
            module = module_by_id[module_id]
            summary = module["evidence_summary"]
            axes = module["maturity_axes"]
            lines.extend(
                [
                    f"#### {module['label']}",
                    "",
                    f"- 證據成熟度：`{module['maturity']}`",
                    f"- 內化狀態：`{module['internalization_status']}`",
                    f"- 功能：{module['purpose']}",
                    f"- 證據：{summary['work_count']} 部作品、{summary['analyzed_chapter_count']} 章逐章分析、{summary['observation_count']} 項觀察",
                    (
                        "- 可執行觀察／排除格式化輔助句："
                        f"{summary['executable_observation_count']}／"
                        f"{summary['excluded_scaffold_observation_count']}"
                    ),
                    f"- 有效觀察密度：{summary['effective_observation_density']:.1%}",
                    (
                        "- 成熟度五軸：逐章作品 "
                        f"{axes['work_diversity']['chapter_evidenced_works']}；平台 "
                        f"{axes['platform_diversity']['platform_count']}；跨作綜合 "
                        f"{axes['cross_work_synthesis']['validated_candidate_count']}；"
                        f"讀者實證 {axes['reader_validation']['structured_evidence_items']}；"
                        f"相鄰章對 {axes['continuity']['adjacent_chapter_pairs']}"
                    ),
                    f"- 候選摘要：保留 {summary['retained_candidate_count']}／{summary['candidate_inventory_count']} 項；完整證據仍在研究庫",
                    "- 操作：" + " → ".join(module["procedure"]),
                    "- 驗證：" + "；".join(module["verification"]),
                ]
            )
            if module["cross_work_candidates"]:
                lines.append("- 已驗證跨作品綜合：")
                for candidate in module["cross_work_candidates"]:
                    lines.append(
                        f"  - [{candidate['candidate_role']}] {candidate['mechanism']}"
                        f"（{candidate['work_count']} 部獨立作品）"
                    )
                    for boundary in candidate.get("boundaries", []):
                        lines.append(f"    - 邊界：{boundary}")
            if module["learned_options"]:
                lines.append("- 單一作品與逐字重複的可採用候選摘要：")
                for option in module["learned_options"][:12]:
                    lines.append(
                        f"  - [{learning.DIMENSIONS.get(option['dimension'], option['dimension'])}] "
                        f"{option['mechanism']}（{option['work_count']} 部，{','.join(option['evidence_scopes'])}）"
                    )
            if module["boundary_options"]:
                lines.append(
                    f"- 適用邊界候選：{len(module['boundary_options'])} 項；"
                    "與可採用方法分開保存。"
                )
            if module["source_fingerprint_cautions"]:
                lines.append(
                    f"- 不可複製來源指紋：{len(module['source_fingerprint_cautions'])} 項；"
                    "只用於相似性與污染檢查。"
                )
            if module["effect_hypotheses"]:
                lines.append(
                    f"- 未驗證讀者效果假說：{len(module['effect_hypotheses'])} 項；"
                    "不得表述為實際讀者反應。"
                )
            lines.append("")
    if system["warnings"]:
        lines.extend(["## 證據警告", ""])
        for warning in system["warnings"]:
            lines.append(f"- {warning}")
        lines.append("")
    return "\n".join(lines)


def atomic_write(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def atomic_write_bytes(path: Path, content: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def write_sharded_system(path: Path, system: dict[str, Any]) -> Path:
    shard_directory = path.parent / f"{path.stem}-modules"
    shard_directory.mkdir(parents=True, exist_ok=True)
    references = []
    expected_files: set[Path] = set()
    for module in system["modules"]:
        shard_path = shard_directory / f"{module['id']}.json.gz"
        content = json.dumps(
            module,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ) + "\n"
        encoded = content.encode("utf-8")
        compressed = gzip.compress(encoded, compresslevel=9, mtime=0)
        atomic_write_bytes(shard_path, compressed)
        expected_files.add(shard_path)
        references.append(
            {
                "id": module["id"],
                "path": shard_path.relative_to(path.parent).as_posix(),
                "compression": "gzip",
                "bytes": len(compressed),
                "sha256": hashlib.sha256(compressed).hexdigest(),
                "json_bytes": len(encoded),
                "json_sha256": hashlib.sha256(encoded).hexdigest(),
            }
        )
    for stale_path in list(shard_directory.glob("*.json")) + list(
        shard_directory.glob("*.json.gz")
    ):
        if stale_path not in expected_files:
            stale_path.unlink()
    index = {key: value for key, value in system.items() if key != "modules"}
    index["storage_format"] = "sharded_modules_gzip_v2"
    index["module_shards"] = references
    atomic_write(path, json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return shard_directory


def select_modules(system: dict[str, Any], mode: str, problems: list[str], explicit: list[str]) -> list[dict[str, Any]]:
    """Route a task to the smallest useful module set.

    A described problem is authoritative routing evidence.  Mode defaults are
    only the fallback when no problem keyword resolves, so a focused request
    does not drag the whole drafting or finalization pipeline into context.
    Explicit modules are always retained.
    """

    selected: list[str] = []
    module_by_id = {module["id"]: module for module in system["modules"]}
    joined = learning.normalize(" ".join(problems))
    if joined:
        for module_id, keywords in KEYWORD_ROUTES.items():
            if any(learning.normalize(keyword) in joined for keyword in keywords) and module_id not in selected:
                selected.append(module_id)
    if not selected:
        selected.extend(MODE_MODULES[mode])
    for module_id in explicit:
        if module_id not in module_by_id:
            raise ValueError(f"unknown module: {module_id}")
        if module_id not in selected:
            selected.append(module_id)
    pipeline_order = [
        module_id
        for stage in MODE_PIPELINES[mode]
        for module_id in stage["module_ids"]
    ]
    pipeline_rank = {module_id: index for index, module_id in enumerate(pipeline_order)}
    selected.sort(
        key=lambda module_id: (
            0 if module_id in pipeline_rank else 1,
            pipeline_rank.get(module_id, SYSTEM_ORDER[MODULE_TO_SYSTEM[module_id]]),
            MODULE_ORDER_IN_SYSTEM[module_id],
        )
    )
    return [module_by_id[module_id] for module_id in selected]


def compact_cross_work_candidate(candidate: dict[str, Any], detail: str) -> dict[str, Any]:
    if detail == "full":
        return candidate
    compact = {
        key: candidate.get(key)
        for key in (
            "candidate_id",
            "mechanism",
            "candidate_role",
            "transfer_status",
            "work_count",
            "work_ids",
            "work_titles",
            "differences",
            "boundaries",
        )
        if candidate.get(key) not in (None, [], {})
    }
    anchors = candidate.get("evidence_anchors") or []
    compact["evidence_anchor_count"] = len(anchors)
    if detail == "deep":
        compact["evidence_scope_counts"] = dict(
            sorted(Counter(str(anchor.get("evidence_scope") or "unknown") for anchor in anchors).items())
        )
    return compact


def compact_observation(option: dict[str, Any], detail: str) -> dict[str, Any]:
    if detail == "full":
        return option
    fields = [
        "mechanism",
        "candidate_role",
        "transfer_status",
        "dimension",
        "work_count",
        "work_ids",
        "work_titles",
    ]
    if detail == "deep":
        fields.extend(["grades", "platforms", "chapters", "evidence_scopes"])
    return {
        key: option.get(key)
        for key in fields
        if option.get(key) not in (None, [], {})
    }


def compact_evidence_summary(module: dict[str, Any]) -> dict[str, Any]:
    summary = module.get("evidence_summary") or {}
    return {
        key: summary.get(key)
        for key in (
            "analyzed_chapter_count",
            "chapter_evidenced_work_count",
            "aggregate_work_count",
            "catalog_signal_work_count",
            "executable_observation_count",
            "observation_count",
            "effective_observation_density",
        )
        if summary.get(key) is not None
    }


def execution_stage(mode: str, module_id: str) -> dict[str, str]:
    for stage in MODE_PIPELINES[mode]:
        if module_id in stage["module_ids"]:
            return {"id": stage["id"], "label": stage["label"]}
    capability_system = SYSTEM_BY_ID[MODULE_TO_SYSTEM[module_id]]
    return {
        "id": f"on_demand_{capability_system['id']}",
        "label": f"按需：{capability_system['label']}",
    }


def build_application_brief(
    system: dict[str, Any],
    mode: str,
    profile: dict[str, Any] | None,
    problems: list[str],
    explicit: list[str],
    max_options: int,
    detail: str = "summary",
    max_observations: int | None = None,
) -> dict[str, Any]:
    if detail not in {"summary", "deep", "full"}:
        raise ValueError(f"unknown brief detail: {detail}")
    if max_options < 0:
        raise ValueError("max options must be zero or greater")
    if max_observations is None:
        max_observations = {"summary": 0, "deep": min(max_options, 3), "full": max_options}[detail]
    if max_observations < 0:
        raise ValueError("max observations must be zero or greater")
    modules = select_modules(system, mode, problems, explicit)
    cards = []
    for module in modules:
        stage = execution_stage(mode, module["id"])
        card = {
            "id": module["id"],
            "label": module["label"],
            "system_id": module["system_id"],
            "system_label": module["system_label"],
            "stage_id": stage["id"],
            "stage_label": stage["label"],
            "purpose": module["purpose"],
            "maturity": module["maturity"],
            "evidence_summary": compact_evidence_summary(module),
            "reader_evidence": {
                "expanded": detail == "full",
                **(module.get("maturity_axes", {}).get("reader_validation") or {}),
            },
            "procedure": module["procedure"],
            "verification": module["verification"],
            "cross_work_candidates": [
                compact_cross_work_candidate(candidate, detail)
                for candidate in module["cross_work_candidates"][:max_options]
            ],
            "learned_options": [
                compact_observation(option, detail)
                for option in module["learned_options"][:max_observations]
            ],
            "boundary_options": [
                compact_observation(option, detail)
                for option in module["boundary_options"][:max_observations]
            ],
        }
        if detail in {"deep", "full"}:
            card["inputs"] = module["inputs"]
            card["failure_signals"] = module["failure_signals"]
        if detail == "full":
            card["maturity_axes"] = module.get("maturity_axes", {})
        cards.append(card)
    execution_stages = []
    for card in cards:
        if not execution_stages or execution_stages[-1]["id"] != card["stage_id"]:
            execution_stages.append(
                {
                    "id": card["stage_id"],
                    "label": card["stage_label"],
                    "module_ids": [],
                }
            )
        execution_stages[-1]["module_ids"].append(card["id"])
    warnings = list(system.get("warnings", []))
    if profile is None:
        warnings.append("未提供主動專案剖面；候選技法不可直接套用到正文。")
    return {
        "brief_type": "project_adapted_fiction_capability_brief",
        "mode": mode,
        "detail": detail,
        "observation_limit": max_observations,
        "reader_evidence_expanded": detail == "full",
        "target_problems": problems,
        "active_project_profile": profile,
        "authority_order": system["authority_order"],
        "selected_modules": cards,
        "execution_stages": execution_stages,
        "execution_order": [card["id"] for card in cards],
        "final_gate": [
            "未違反使用者最新指令與已定稿正文",
            "所有文風檢查均依主動專案或任務契約判定，未採用的訊號不阻擋交付",
            "技法改善了明確問題而非增加表面花樣",
            "人物聲音、視角、因果與連續性仍屬於主動專案",
            "沒有可辨識的來源措辭、角色配置或場景骨架依賴",
            "未把文本效果假說表述成已觀察的讀者反應",
        ],
        "warnings": list(dict.fromkeys(warnings)),
    }


def render_application_markdown(brief: dict[str, Any]) -> str:
    lines = [
        "# 小說技法執行摘要",
        "",
        f"模式：{brief['mode']}；細節：{brief.get('detail', 'summary')}",
        "",
    ]
    if brief["target_problems"]:
        lines.append("目標問題：" + "；".join(brief["target_problems"]))
        lines.append("")
    module_by_id = {module["id"]: module for module in brief["selected_modules"]}
    for stage in brief["execution_stages"]:
        lines.extend([f"## {stage['label']}", ""])
        for module_id in stage["module_ids"]:
            module = module_by_id[module_id]
            lines.extend(
                [
                    f"### {module['label']}",
                    "",
                    f"所屬系統：{module['system_label']}；成熟度：`{module['maturity']}`",
                    "",
                    "操作：" + " → ".join(module["procedure"]),
                    "",
                    "驗證：" + "；".join(module["verification"]),
                    "",
                ]
            )
            if module["cross_work_candidates"]:
                lines.append("已驗證跨作品候選：")
                lines.append("")
                for candidate in module["cross_work_candidates"]:
                    lines.append(
                        f"- {candidate['mechanism']}（{candidate['candidate_role']}；"
                        f"{candidate['work_count']} 部獨立作品）"
                    )
                    for boundary in candidate.get("boundaries", []):
                        lines.append(f"  - 適用邊界：{boundary}")
                lines.append("")
            if module["learned_options"]:
                lines.append("單一作品或逐字重複候選：")
                lines.append("")
                for option in module["learned_options"]:
                    lines.append(f"- {option['mechanism']}（{option['transfer_status']}）")
                lines.append("")
            if module["boundary_options"]:
                lines.append("資料庫適用邊界：")
                lines.append("")
                for option in module["boundary_options"]:
                    lines.append(f"- {option['mechanism']}")
                lines.append("")
            reader = module.get("reader_evidence") or {}
            lines.append(
                "讀者證據："
                f"{reader.get('status', 'unknown')}；"
                f"結構化項目 {reader.get('structured_evidence_items', 0)}；"
                f"{'已展開' if reader.get('expanded') else '預設折疊'}"
            )
            lines.append("")
    lines.extend(["## 最終門檻", ""])
    for item in brief["final_gate"]:
        lines.append(f"- {item}")
    if brief["warnings"]:
        lines.extend(["", "## 警告", ""])
        for warning in brief["warnings"]:
            lines.append(f"- {warning}")
    return "\n".join(lines) + "\n"


def cmd_rebuild(args: argparse.Namespace) -> int:
    data = learning.load_research_data(args.database, args.corpus_database)
    synthesis = read_json(args.synthesis)
    governance = read_json(args.governance)
    system = build_system(data, synthesis, governance)
    errors = validate_system(system, data, synthesis, governance)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    if args.dry_run:
        print(json.dumps(system, ensure_ascii=False, indent=2))
        return 0
    shard_directory = write_sharded_system(args.output_json, system)
    atomic_write(args.output_markdown, render_markdown(system))
    print(f"rebuilt {args.output_json}")
    print(f"rebuilt {shard_directory}")
    print(f"rebuilt {args.output_markdown}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    data = learning.load_research_data(args.database, args.corpus_database)
    system = load_json(args.system)
    synthesis = read_json(args.synthesis)
    governance = read_json(args.governance)
    errors = validate_system(system, data, synthesis, governance)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(
        f"VALID: {len(system['modules'])} modules, "
        f"{system['database_snapshot']['eligible_learning_works']} eligible works, "
        f"{system['database_snapshot']['analyzed_chapters']} analyzed chapters, "
        f"{sum(len(module['cross_work_candidates']) for module in system['modules'])} "
        "validated semantic cross-work candidates"
    )
    return 0


def build_status_payload(system: dict[str, Any]) -> dict[str, Any]:
    """Return a complete but compact machine-readable learning status."""
    modules = []
    for module in system["modules"]:
        candidates = []
        for candidate in module["cross_work_candidates"]:
            anchors = candidate.get("evidence_anchors") or []
            candidates.append(
                {
                    "candidate_id": candidate["candidate_id"],
                    "candidate_role": candidate["candidate_role"],
                    "transfer_status": candidate["transfer_status"],
                    "mechanism": candidate["mechanism"],
                    "work_count": candidate["work_count"],
                    "work_ids": candidate["work_ids"],
                    "work_titles": sorted(
                        {
                            anchor["work_title"]
                            for anchor in anchors
                            if anchor.get("work_title")
                        }
                    ),
                    "platforms": sorted(
                        {
                            anchor["platform"]
                            for anchor in anchors
                            if anchor.get("platform")
                        }
                    ),
                    "evidence_anchor_count": len(anchors),
                    "boundaries": candidate.get("boundaries") or [],
                    "differences": candidate.get("differences") or [],
                }
            )
        modules.append(
            {
                "system_id": module["system_id"],
                "system_label": module["system_label"],
                "module_id": module["id"],
                "module_label": module["label"],
                "maturity": module["maturity"],
                "internalization_status": module["internalization_status"],
                "evidence_summary": module["evidence_summary"],
                "maturity_axes": module["maturity_axes"],
                "cross_work_candidates": candidates,
            }
        )
    return {
        "schema_version": "1.0",
        "report_type": "expanded_craft_learning_status",
        "version_selector": "source_fingerprint",
        "active_revision": system["source_fingerprint"],
        "source_fingerprint": system["source_fingerprint"],
        "date_fields_are_provenance_only": True,
        "compile_audit_date": system.get("generated_at"),
        "database_snapshot": system["database_snapshot"],
        "summary": {
            "capability_systems": len(system["capability_systems"]),
            "leaf_modules": len(system["modules"]),
            "maturity_counts": system["maturity_counts"],
            "cross_work_candidates": sum(
                len(module["cross_work_candidates"])
                for module in system["modules"]
            ),
            "reader_evidence_items": system["database_snapshot"][
                "reader_evidence_items"
            ],
        },
        "modules": modules,
    }


def cmd_status(args: argparse.Namespace) -> int:
    system = load_json(args.system)
    if getattr(args, "json", False):
        print(json.dumps(build_status_payload(system), ensure_ascii=False, indent=2))
        return 0
    snapshot = system["database_snapshot"]
    print(
        f"功能系統／葉模組／合格作品／完成逐章分析：{len(system['capability_systems'])}／{len(system['modules'])}／"
        f"{snapshot['eligible_learning_works']}／{snapshot['analyzed_chapters']}"
    )
    print(
        "作品證據範圍（逐章／聚合／目錄進程）："
        f"{snapshot['chapter_evidenced_works']}／{snapshot['aggregate_profile_works']}／"
        f"{snapshot['catalog_progression_works']}"
    )
    print(
        "作品身分（平台作品 ID 已驗證／其他）："
        f"{snapshot['verified_source_id_works']}／{snapshot['other_identity_works']}"
    )
    print(
        "全作品治理（資料庫紀錄／規範化標題／治理完成）："
        f"{snapshot['governed_database_records']}／{snapshot['normalized_titles']}／"
        f"{'是' if snapshot['governance_complete'] else '否'}"
    )
    module_by_id = {module["id"]: module for module in system["modules"]}
    for capability_system in system["capability_systems"]:
        print(f"[{capability_system['id']}]\t{capability_system['label']}")
        for module_id in capability_system["module_ids"]:
            module = module_by_id[module_id]
            summary = module["evidence_summary"]
            print(
                f"  {module['id']}\t{module['maturity']}\tworks={summary['work_count']}\t"
                f"chapter_works={summary['chapter_evidenced_work_count']}\t"
                f"aggregate_works={summary['aggregate_work_count']}\t"
                f"catalog_works={summary['catalog_signal_work_count']}\t"
                f"chapters={summary['analyzed_chapter_count']}\t"
                f"effective={summary['executable_observation_count']}/"
                f"{summary['observation_count']} "
                f"({summary['effective_observation_density']:.1%})\t"
                f"cross_work={len(module['cross_work_candidates'])}\t"
                f"reader={module['maturity_axes']['reader_validation']['status']}\t"
                f"{module['label']}"
            )
            if args.expanded:
                axes = module["maturity_axes"]
                roles = summary.get("candidate_role_counts") or {}
                print(
                    "    candidates="
                    f"{summary['retained_candidate_count']}/"
                    f"{summary['candidate_inventory_count']} "
                    "roles="
                    f"adopt:{roles.get('adopt', 0)},"
                    f"avoid:{roles.get('avoid', 0)},"
                    f"boundary:{roles.get('boundary', 0)},"
                    "fingerprint:"
                    f"{roles.get('source_fingerprint_do_not_copy', 0)},"
                    f"hypothesis:{roles.get('hypothesis', 0)}"
                )
                print(
                    "    platforms="
                    f"{','.join(axes['platform_diversity']['platforms']) or '-'} "
                    "continuity="
                    f"{axes['continuity']['adjacent_chapter_pairs']}/"
                    f"{axes['continuity']['possible_adjacent_pairs']} "
                    "cross_work="
                    f"{axes['cross_work_synthesis']['validated_candidate_count']} "
                    "reader_items="
                    f"{axes['reader_validation']['structured_evidence_items']}"
                )
                for candidate in module["cross_work_candidates"]:
                    print(
                        "    cross_work_candidate\t"
                        f"{candidate['candidate_role']}\t"
                        f"works={candidate['work_count']}\t"
                        f"anchors={len(candidate.get('evidence_anchors') or [])}\t"
                        f"{candidate['mechanism']}"
                    )
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    system = load_json(args.system)
    profile = None
    if args.project_profile:
        profile = load_json(args.project_profile)
        unknown = set(profile) - set(learning.PROJECT_PROFILE_FIELDS)
        if unknown:
            print(f"unknown project profile fields: {sorted(unknown)}")
            return 1
        profile = {field: profile.get(field) for field in learning.PROJECT_PROFILE_FIELDS}
    try:
        brief = build_application_brief(
            system,
            args.mode,
            profile,
            args.problem or [],
            args.module or [],
            args.max_options,
            args.detail,
            args.max_observations,
        )
    except ValueError as error:
        print(error)
        return 1
    output = (
        json.dumps(brief, ensure_ascii=False, indent=2) + "\n"
        if args.format == "json"
        else render_application_markdown(brief)
    )
    print(output, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    rebuild = sub.add_parser("rebuild", help="compile the research database into capability cards")
    rebuild.add_argument("--database", type=Path, default=DB_PATH)
    rebuild.add_argument("--corpus-database", type=Path, default=learning.CORPUS_DB_PATH)
    rebuild.add_argument("--synthesis", type=Path, default=SYNTHESIS_PATH)
    rebuild.add_argument("--governance", type=Path, default=GOVERNANCE_PATH)
    rebuild.add_argument("--output-json", type=Path, default=SYSTEM_JSON)
    rebuild.add_argument("--output-markdown", type=Path, default=SYSTEM_MARKDOWN)
    rebuild.add_argument("--dry-run", action="store_true")

    validate = sub.add_parser("validate", help="validate evidence scope and source freshness")
    validate.add_argument("--database", type=Path, default=DB_PATH)
    validate.add_argument("--corpus-database", type=Path, default=learning.CORPUS_DB_PATH)
    validate.add_argument("--synthesis", type=Path, default=SYNTHESIS_PATH)
    validate.add_argument("--governance", type=Path, default=GOVERNANCE_PATH)
    validate.add_argument("--system", type=Path, default=SYSTEM_JSON)

    status = sub.add_parser("status", help="show module maturity and evidence counts")
    status.add_argument("--system", type=Path, default=SYSTEM_JSON)
    status_detail = status.add_mutually_exclusive_group()
    status_detail.add_argument(
        "--expanded",
        action="store_true",
        help="also show candidate roles, platform and continuity axes, and cross-work candidates",
    )
    status_detail.add_argument(
        "--json",
        action="store_true",
        help="emit the expanded learning status as JSON",
    )

    brief = sub.add_parser("brief", help="route internalized modules to an active project task")
    brief.add_argument("--system", type=Path, default=SYSTEM_JSON)
    brief.add_argument(
        "--mode",
        choices=["setting", "drafting", "developmental_review", "line_edit", "finalization"],
        required=True,
    )
    brief.add_argument("--project-profile", type=Path)
    brief.add_argument("--problem", action="append")
    brief.add_argument("--module", action="append")
    brief.add_argument("--max-options", type=int, default=6)
    brief.add_argument("--detail", choices=["summary", "deep", "full"], default="summary")
    brief.add_argument("--max-observations", type=int)
    brief.add_argument("--format", choices=["markdown", "json"], default="markdown")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "rebuild": cmd_rebuild,
        "validate": cmd_validate,
        "status": cmd_status,
        "brief": cmd_brief,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

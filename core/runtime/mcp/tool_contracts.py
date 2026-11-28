"""Single source of advertised MCP tool contracts and pre-dispatch validation."""
from __future__ import annotations

from typing import Any

OBJECT_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False}
IDENTITY_PROPERTIES = {
    "project": {"type": "string", "description": "倉庫外的小說專案路徑。"},
    "task": {"type": "string"},
    "mode": {"type": "string"},
    "task_revision": {"type": "string"},
}
RESEARCH_IDENTITY = {"workspace": {"type": "string"}, "task": {"type": "string"}}
RESEARCH_OPERATION = {**RESEARCH_IDENTITY, "idempotency_key": {"type": "string"},
                      "expected_revision": {"type": "integer", "minimum": 1}}
# adopt／author-sources: every property carries an explicit type (nested closed objects included). Length, item and
# range bounds (title ≤ 200, heading ≤ 500, refs ≤ 1,000, reasons ≤ 2,000, ≤ 64 items, round_size ≤ 1,000) are
# enforced by the shared handler code, because this validator checks types, minimum and enum only.
AUTHOR_SOURCE_PROPERTIES = {
    "setting_master": {"type": "string", "description": "設定主檔的專案相對路徑（只讀）。"},
    "tabs": {"type": "array", "description": "頁籤，依主檔由上而下；每項只填 heading（一級標題全文）或 line（一級標題行號）其中之一。",
             "items": {"type": "object", "properties": {"code": {"type": "string"}, "heading": {"type": "string"},
                                                        "line": {"type": "integer", "minimum": 1}},
                       "required": ["code"], "additionalProperties": False}},
    "excluded": {"type": "array", "description": "作者排除的來源；tab 只用於設定主檔的頁籤。",
                 "items": {"type": "object", "properties": {"path": {"type": "string"}, "tab": {"type": "string"}},
                           "required": ["path"], "additionalProperties": False}},
    "exclude_reason": {"type": "string"},
    "round_size": {"type": "integer", "minimum": 1},
    "status_notes": {"type": "array", "items": {"type": "string"}},
}
# setting_*：每個屬性都有明確型別；數量與長度上限（keys／acknowledge ≤ 1,000、similar_to ≤ 20 × 200 字、text ≤ 200、
# source_ref ≤ 1,000、reason ≤ 2,000）由共用的 runtime/studio/setting_registry.py 在讀任何檔案前檢查。
SETTING_SELECTION_PROPERTIES = {
    "project": {"type": "string", "description": "倉庫外、已設定 authorSources 的小說專案路徑。"},
    "round": {"type": "string", "description": "輪次 AAA–BBB（例如 901–910）：選取編號在範圍內的條目並核對附索引的輪次標題；與 keys、baseline 擇一。"},
    "keys": {"type": "array", "items": {"type": "string"}, "description": "條目編號、「頁籤/第一欄」分類列鍵，或 3.x 主檔的「章節代號/中文數字」設定項鍵（例如 01/一）；與 round、baseline 擇一（3.x 主檔不支援 round）。"},
    "baseline": {"type": "boolean", "description": "true 時選取主檔全部條目與分類列（基準登錄）；與 round、keys 擇一。"},
    "acknowledge": {"type": "array", "items": {"type": "string"}, "description": "作者已決定的需確認問題代號（issue_id）；確認清單也計入 plan_sha256。"},
}
SETTING_REGISTER_WRITE_PROPERTIES = {
    "write": {"type": "boolean", "description": "預設 false 只預覽；true 才寫入一筆不可變收據，且須有 source_ref、reason 與預覽的 plan_sha256。"},
    "source_ref": {"type": "string", "description": "使用者實際指示或作者決定的定位；呼叫端記錄，不是獨立人工驗證。"},
    "reason": {"type": "string"},
    "expected_plan_sha256": {"type": "string"},
}
SETTING_REGISTER_DESCRIPTION = (
    "把設定主檔（authorSources.settingMaster）一輪、指定鍵或全部條目與分類列的狀態登錄到專案的 .studio/setting-registry/"
    "（固定對照：已確認、沿用接受＝approved，試用中＝dynamic，候選＝candidate，已撤回＝withdrawn；語法外的狀態不判定）。"
    "預設只預覽差異、相關問題與 plan_sha256；錯誤不能略過，需確認的衝突、重複、狀態變更與已登錄鍵消失須逐一以 acknowledge 確認。"
    "主檔一律唯讀，不改寫。"
)
CONSENTED_WRITE_PROPERTIES = {
    "write": {"type": "boolean", "description": "預設 false 只預覽；true 才寫入，且須有 consent_ref 與預覽的 plan_sha256。"},
    "consent_ref": {"type": "string", "description": "使用者實際同意紀錄的定位；呼叫端記錄，不是獨立人工驗證。"},
    "expected_plan_sha256": {"type": "string"},
}


def schema(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


def tool(name: str, title: str, description: str, input_schema: dict[str, Any], *, read_only: bool, idempotent: bool = True, open_world: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": input_schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": False,
            "idempotentHint": idempotent,
            "openWorldHint": open_world,
        },
    }


TOOLS = [
    tool("planning_start", "啟動空白企劃", "沿用 init 與 project-planning；不需稿件，不授權正文生成。source_ref 須為實際使用者指示。已有作者檔案的既有資料夾先以 project_adopt 接入。重新規劃時以 prior_contract 引用舊任務的企劃契約，新任務登錄企劃契約時會帶入該任務企劃契約的全部作者保留紀錄；引用在任務開始時固定。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "title": {"type": "string"}, "language": {"type": "string"}, "source_ref": {"type": "string"}, "prior_contract": {"type": "string", "description": "舊任務企劃契約的定位 project:.studio-work/<舊任務>/<契約檔>；只接受另一個任務已登錄且未漂移的 planning-contract（作者保留紀錄只在同種契約之間帶入）。重跑時省略沿用開始時的引用，改引用其他契約須用新的任務代號。"}}, ["project", "source_ref"]), read_only=False),
    tool("planning_status", "讀取企劃", "讀取決策版本、未決事項及下一輪問題；不代表真人已核准或作品品質已驗收。", schema({"project": {"type": "string"}, "task": {"type": "string"}}, ["project"]), read_only=True),
    tool("planning_set", "保存企劃決策", "以目前 base_version 新增版本；approved／dynamic 必須有真實確認定位，不得由模型捏造。此鍵已有不同的值時須 replace=true 才取代（舊值保留在先前版本）；「作者保留」只可寫標準格式且不能核准，填入作者保留的鍵須附作者決定定位。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "base_version": {"type": "integer", "minimum": 1}, "key": {"type": "string"}, "value": {"type": "string"}, "status": {"type": "string", "enum": ["candidate", "pending", "approved", "dynamic", "withdrawn", "rejected"]}, "source_ref": {"type": "string"}, "reason": {"type": "string"}, "replace": {"type": "boolean", "description": "確認以不同的值取代此鍵既有的值；只改狀態不需要。"}}, ["project", "base_version", "key", "value", "reason"]), read_only=False, idempotent=False),
    tool("planning_require", "確認必要企劃項", "保存使用者確認的本場必要設定鍵；不要求填滿整部長篇設定。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "base_version": {"type": "integer", "minimum": 1}, "keys": {"type": "array", "items": {"type": "string"}}, "source_ref": {"type": "string"}, "reason": {"type": "string"}}, ["project", "base_version", "keys", "source_ref", "reason"]), read_only=False, idempotent=False),
    tool("planning_scene", "準備首場交接", "讀取專案內助理準備且使用者已確認的 notes，驗證必要設定並準備首場請求；不呼叫模型、不產生正文。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "scene_task": {"type": "string"}, "notes": {"type": "string"}}, ["project", "scene_task", "notes"]), read_only=False, idempotent=False),
    tool("planning_finalize", "產生企劃結案交付", "依目前企劃版本產生並登錄 project-planning 的三項必要交付：canon-snapshot.json（canon-steward；只綁定狀態帳本，facts 為空，企劃決策不是正式設定）、planning-contract.json 與 planning-report.md（story-architect）。內容只照企劃記錄整理：企劃沒有決定的契約欄位一律寫「作者保留」，候選保留原狀態，不代作者決定。須先通過 planning_status 的就緒判定；同一企劃版本與相同 source_ref 重跑是冪等，企劃更新後重跑登錄新修訂。不記錄交接、不結案：結案仍須 register_handoff（status completed、to_role null）與 complete_task。source_ref 須為實際使用者指示。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "source_ref": {"type": "string"}}, ["project", "source_ref"]), read_only=False),
    tool("init_research_workspace", "初始化研究工作區", "只初始化倉庫外空目錄，不建立小說專案或啟動模型。", schema({"workspace": {"type": "string"}}, ["workspace"]), read_only=False),
    tool("start_research_task", "開始研究任務", "核對工作區內的契約檔、來源封包與實際檔案雜湊，建立帳本；不執行模型。", schema({**RESEARCH_IDENTITY, "contract": {"type": "string"}, "sources": {"type": "string"}, "idempotency_key": {"type": "string"}}, [*RESEARCH_IDENTITY, "contract", "sources", "idempotency_key"]), read_only=False),
    tool("get_research_task", "研究任務狀態", "重驗來源及候選雜湊；只回傳進度中繼資料，不回傳正文或候選內容。", schema(RESEARCH_IDENTITY, list(RESEARCH_IDENTITY)), read_only=True),
    tool("authorize_research_commit", "核准精確研究提交", "只向預先接入的宿主取得及保存指定資料包的核准收據，不執行提交；不能由工具參數自填批准。", schema({**RESEARCH_OPERATION, "bundle": {"type": "string"}, "expected_manifest_sha256": {"type": "string"}}, [*RESEARCH_OPERATION, "bundle", "expected_manifest_sha256"]), read_only=False, open_world=True),
    *[tool(f"{action}_research_task", label, description, schema(RESEARCH_OPERATION, list(RESEARCH_OPERATION)), read_only=False, open_world=action in {"run", "review", "adjudicate", "reconcile"})
      for action, label, description in (
          ("run", "執行研究任務", "需要預先接入的受信研究宿主；缺少時保存阻塞，不能以參數自稱模型已執行。"),
          ("review", "覆核研究候選", "由宿主安排不同研究脈絡並核驗收據；不代填人工聲明。"),
          ("adjudicate", "裁決研究分歧", "只在首輪受信覆核有分歧時交第三個不同脈絡；保留候選及首輪覆核，不得反覆重抽結果。"),
          ("pause", "暫停研究任務", "驗證來源與成果後保存暫停檢查點。"),
          ("resume", "恢復研究任務", "重驗契約、來源與成果；未知執行結果不自動重試。"),
          ("commit", "提交研究成果", "須重驗獨立覆核及指定有界交易；此工具不提供任意資料寫入能力。"),
          ("reconcile", "查核中斷研究結果", "只向原宿主查核未知結果並驗證回補；不重跑模型、不代填成果或自動清除殘留鎖。"),
      )],
    tool("prepare_exchange", "準備檔案交換", "唯讀產生綁定專案、任務、狀態及輸入雜湊的交換封包；參數檔必須位於外部專案內。", schema({**IDENTITY_PROPERTIES, "exchange_id": {"type": "string"}, "operation": {"type": "string", "enum": ["record_artifact", "register_handoff"]}, "arguments": {"type": "string"}}, [*IDENTITY_PROPERTIES, "exchange_id", "operation", "arguments"]), read_only=True),
    tool("apply_exchange", "套用檔案交換", "明確套用所選本機交換檔，只允許登錄產物或交接；收據不代表模型或讀者隔離證明。", schema({"project": {"type": "string"}, "request": {"type": "string"}}, ["project", "request"]), read_only=False),
    tool("system_check", "系統檢查", "驗證單一技能入口、同源角色契約、設定與本機核心。", schema(), read_only=True),
    tool("list_roles", "列出角色", "讀取正式角色、工作模式及產物責任，不啟動模型。", schema({"group": {"type": "string", "enum": ["all", "creative", "research"]}}), read_only=True),
    tool("show_role", "檢視角色", "讀取單一角色與正式角色卡 SHA-256 綁定。", schema({"role": {"type": "string"}}, ["role"]), read_only=True),
    tool("list_recipes", "列出工作配方", "查詢 11 組寫作與 5 組研究配方；預設保留原寫作範圍。", schema({"scope": {"type": "string", "enum": ["writing", "research", "all"]}}), read_only=True),
    tool("build_research_task", "建立研究任務契約", "僅建立來源整理、小說分析、領域研究、技法或覆核契約，不執行模型或入庫。", schema({"recipe": {"type": "string"}, "task": {"type": "string"}, "task_revision": {"type": "string"}, "input_refs": {"type": "object", "additionalProperties": {"type": "string"}}}, ["recipe", "task", "task_revision", "input_refs"]), read_only=True),
    tool("show_recipe", "檢視工作配方", "回傳指定正式配方與 SHA-256 綁定。", schema({"recipe": {"type": "string"}}, ["recipe"]), read_only=True),
    tool("route_task", "任務路由", "選擇小說任務所需的最小角色鏈，不寫入正文。", schema({"mode": {"type": "string"}, "task": {"type": "string"}}, ["mode"]), read_only=True),
    tool(
        "build_task_brief",
        "建立任務簡報",
        "依正式配方建立經驗證且不含正文的任務簡報。",
        schema(
            {
                "recipe": {"type": "string"},
                "task": {"type": "string"},
                "task_revision": {"type": "string"},
                "input_refs": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "配方輸入代號 → scheme:reference，必要輸入各自填入。重新規劃時以鍵 prior-contract 引用舊任務的同種契約（project:.studio-work/<舊任務>/<契約檔>），新任務登錄同種契約時會帶入舊任務這種契約的全部作者保留紀錄；此工具不寫檔也不核對，start_task 時才核對它是另一個任務已登錄、未漂移且同種的契約。",
                },
                "project_revision": {"type": "string"},
                "style_revision": {"type": "string"},
                "canon_revision": {"type": "string"},
                "story_revision": {
                    "type": "string",
                    "description": "本次 story-contract.json 的 revision；會執行 prepare-generation 的任務必須提供，且兩者要相同。文案任務（title-and-blurb、submission-summary、promotional-copy）改填 spoiler-boundary.json（劇透邊界）的 revision",
                },
                "hard_constraints": {"type": "array", "items": {"type": "string"}},
                "soft_constraints": {"type": "array", "items": {"type": "string"}},
            },
            ["recipe", "task", "task_revision", "input_refs"],
        ),
        read_only=True,
    ),
    tool("project_status", "專案狀態", "讀取經驗證的倉庫外小說專案狀態，含作者來源設定、文風契約的作者保留與決定紀錄（writingContractReservations）、未完成的接入（adoptIncomplete）及接入時宣告沿用的作者既有資料夾（existingFolders）。", schema({"project": {"type": "string"}}, ["project"]), read_only=True),
    tool("project_adopt", "接入既有專案", "把倉庫外的既有資料夾就地接入：預設只預覽建立清單與 plan_sha256；write=true 時須附使用者實際同意定位與相同的 plan_sha256。只新增系統設定、帳本與空資料夾，缺文風契約時另建中性模板 STYLE_CONTRACT.md；作者原檔一律唯讀。existing_folders 宣告沿用作者既有、已有內容的系統名稱資料夾（例如已有定稿章節的 chapters），內容維持唯讀；未宣告時非空的系統名稱資料夾仍會被拒絕。excluded 必須附 exclude_reason。resume_cleanup=true 清理上次未完成的接入（只刪除紀錄中、能確認是該次接入建立且未被改動的系統項目，其餘保留並列出）。",
         schema({"project": {"type": "string"}, "title": {"type": "string"}, "language": {"type": "string"},
                 "project_id": {"type": "string"}, **AUTHOR_SOURCE_PROPERTIES,
                 "existing_folders": {"type": "array", "items": {"type": "string", "enum": ["canon", "outlines", "chapters", "reviews", "exports"]},
                                      "description": "宣告沿用的作者既有資料夾（系統資料夾名稱；必須是非空的實體資料夾）。內容維持唯讀，並納入 plan_sha256。"},
                 "resume_cleanup": {"type": "boolean"}, **CONSENTED_WRITE_PROPERTIES}, ["project"]),
         read_only=False, idempotent=False),
    tool("project_author_sources", "作者來源設定", "更新已建立或已接入專案的 authorSources（設定主檔、頁籤、作者排除的來源、每輪數量、狀態備註）：每個給定的部分整段取代、其餘保留；預設只預覽，寫入為 compare-and-swap；宣告有變動時 novel.project.json 的雜湊會改變，與現有設定相同的重複宣告不寫入。",
         schema({"project": {"type": "string"}, **AUTHOR_SOURCE_PROPERTIES, **CONSENTED_WRITE_PROPERTIES}, ["project"]),
         read_only=False, idempotent=False),
    tool("setting_scan", "設定主檔掃描", "唯讀掃描設定主檔：各家族、頁籤與狀態判定的計數、全部問題（error／ack／warn 與行號）、未讀入的寫法、頁籤、作者排除範圍與設定登錄摘要；不改寫主檔，排除頁籤只回報編號與行號。",
         schema({"project": {"type": "string"}}, ["project"]), read_only=True),
    tool("setting_register", "設定登錄", SETTING_REGISTER_DESCRIPTION,
         schema({**SETTING_SELECTION_PROPERTIES, **SETTING_REGISTER_WRITE_PROPERTIES}, ["project"]),
         read_only=False, idempotent=False),
    tool("setting_history", "設定登錄歷程", "唯讀列出一個鍵的每筆登錄（序號、主檔雜湊前綴、狀態、狀態原文、標題、頁籤、內容雜湊前綴與確認的問題）、目前主檔狀態及自上次登錄後的變更；頁籤已被作者排除時另列 EXCLUDED_SINCE_REGISTRATION。",
         schema({"project": {"type": "string"}, "key": {"type": "string"}}, ["project", "key"]), read_only=True),
    tool("setting_search", "設定查詢", "唯讀查詢條目與分類列（文字、頁籤、狀態、輪次可組合）；similar_to 只提供正規化後相同或雙字組相近的標題提示，include_registered 一併列出只存在於登錄紀錄的鍵。",
         schema({"project": {"type": "string"}, "text": {"type": "string"}, "tab": {"type": "string"},
                 "status": {"type": "string", "enum": ["approved", "dynamic", "candidate", "withdrawn", "unresolved"]},
                 "round": {"type": "string"}, "similar_to": {"type": "array", "items": {"type": "string"}},
                 "include_registered": {"type": "boolean"}}, ["project"]), read_only=True),
    tool("start_task", "開始任務", "驗證外部專案內的任務簡報並建立本機狀態帳本；簡報的 prior-contract 輸入（重新規劃時引用的舊任務契約）在此核對，須是另一個任務已登錄、未漂移且同種的契約。簡報列出永遠無法登錄的交付（任務工作區外的路徑、檔案系統無法建立的路徑、系統產生的檔案或種類）時拒絕。", schema({"project": {"type": "string"}, "task_brief": {"type": "string"}, "context_id": {"type": "string"}}, ["project", "task_brief"]), read_only=False),
    tool("pause_task", "暫停任務", "建立恢復快照後暫停本機任務。", schema({**IDENTITY_PROPERTIES, "reason": {"type": "string"}}, [*IDENTITY_PROPERTIES, "reason"]), read_only=False),
    tool("resume_task", "恢復任務", "重新驗證並恢復暫停的本機任務。", schema(IDENTITY_PROPERTIES, list(IDENTITY_PROPERTIES)), read_only=False),
    tool("resume_plan", "檢視續作計畫", "依同一帳本讀取缺漏產物、阻塞與最小續作範圍。", schema(IDENTITY_PROPERTIES, list(IDENTITY_PROPERTIES)), read_only=True),
    tool("revalidate_task", "重新驗證任務", "唯讀核對任務產物雜湊、契約產物內容與恢復快照。", schema(IDENTITY_PROPERTIES, list(IDENTITY_PROPERTIES)), read_only=True),
    tool("record_artifact", "登錄工作產物", "登錄既存任務檔案的版本與雜湊；角色所有權由共用帳本驗證（企劃契約與劇透邊界只由 story-architect 登錄），故事契約、企劃契約、劇透邊界、編輯報告與發布門檻另以 validate_artifact 的同一驗證器檢查內容（故事契約、編輯報告與發布門檻與 contracts/ 的 JSON Schema 不同：不拒絕契約外欄位，但另有跨欄位規則；企劃契約與劇透邊界拒絕契約外欄位）。三種契約另核對「作者保留」：曾標記作者保留的欄位須以 author_resolutions 記錄作者決定（field 與 source_ref）才可填入，保留記憶含簡報輸入引用（例如 prior-contract）的另一任務同種契約，作者排除的來源不可引用。編輯（editor）登錄的 draft 在 novel.project.json 的 writingContract 仍有「作者保留」欄位或作者決定紀錄不完整時，任何任務都拒絕（REVISION_CANDIDATE_REFUSED）；不接受正文內容。設定變更（canon-delta）在登錄與結案時依 canon-delta 契約檢查；task-state.json 與 recovery-manifest.json 由系統產生，登錄一律以 SYSTEM_GENERATED_ARTIFACT 拒絕。", schema({**IDENTITY_PROPERTIES, "path": {"type": "string"}, "kind": {"type": "string"}, "role": {"type": "string"}, "revision": {"type": "string"}, "context_id": {"type": "string"}}, [*IDENTITY_PROPERTIES, "path", "kind", "role", "revision"]), read_only=False),
    tool("snapshot", "建立恢復快照", "產生不含正文的任務快照；只有 write 為 true 才寫入外部專案。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "write": {"type": "boolean"}}, ["project", "task"]), read_only=False),
    tool("verify_recovery", "驗證恢復快照", "核對指定任務的快照身分與實際產物雜湊；快照檔不得位於專案外。", schema({"project": {"type": "string"}, "task": {"type": "string"}, "manifest": {"type": "string"}}, ["project", "task"]), read_only=True),
    tool("register_handoff", "登錄角色交接", "依 handoff 契約驗證後登錄角色交接（沒有 schema_version 的舊版交接只要求原本 10 個欄位，契約外欄位仍會被拒絕）；只有設定管理員能把設定變更標為 accepted。", schema({**IDENTITY_PROPERTIES, "handoff": {"type": "string"}}, [*IDENTITY_PROPERTIES, "handoff"]), read_only=False),
    tool("complete_task", "完成任務", "嘗試以確定性驗證完成任務，已登錄的契約產物須通過內容驗證；正文（drafting）任務在契約或文風契約的作者保留未決時、文字編修（line-copy-edit）任務在文風契約的作者保留未決時不能完成（AUTHOR_RESERVED_UNRESOLVED）。沒有宿主可驗證的獨立 Reader QA 時，仍阻擋正式定稿。", schema(IDENTITY_PROPERTIES, list(IDENTITY_PROPERTIES)), read_only=False),
    tool("verify_reader", "驗證獨立讀者收據", "依宿主啟動時預設的信任根驗章，不接受請求自訂公鑰、旗標或驗證器。", schema(IDENTITY_PROPERTIES, list(IDENTITY_PROPERTIES)), read_only=True),
    tool("export_final", "匯出定稿", "重驗已完成定稿與恢復快照，原子建立 Markdown、TXT、ZIP；相同識別重播，不覆寫其他交付。", schema({**IDENTITY_PROPERTIES, "export_id": {"type": "string"}}, [*IDENTITY_PROPERTIES, "export_id"]), read_only=False),
    tool("prepare_generation", "核對生成前條件",
         "與指令 prepare-generation 相同：核對必要企劃、文風契約的作者保留與目前狀態，回傳寫作用的 prompt；不呼叫模型、不產生正文。"
         "request 是專案內生成請求檔的路徑；record=true 時另寫一筆核對收據。",
         schema({"project": IDENTITY_PROPERTIES["project"], "task": {"type": "string"}, "task_revision": {"type": "string"},
                 "request": {"type": "string", "description": "專案內的生成請求檔，例如 .studio-work/SCENE-001/generation-request.json。"},
                 "record": {"type": "boolean", "description": "預設 false；true 才寫入生成前核對收據。"}},
                ["project", "task", "task_revision", "request"]),
         read_only=False),
    tool("style_decide", "記錄作者的文風決定",
         "與指令 style-decide 相同：記錄作者已經說出口的文風決定（預設只預覽）。write=true 才寫入設定與一筆不可變收據，"
         "且須附預覽回傳的 expected_plan_sha256；source_ref 是作者原話的定位，由呼叫端記錄，不是獨立人工驗證，不得由模型代作者決定。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "set": {"type": "array", "items": {"type": "string"},
                         "description": "每項寫成 欄位=值，例如 writingContract.punctuation.dialogueQuotes=corner-brackets。"},
                 "source_ref": {"type": "string", "description": "作者決定的定位，寫成「種類:定位」的單行文字。"},
                 "note": {"type": "string"},
                 "write": {"type": "boolean", "description": "預設 false 只預覽；作者看過預覽並同意後才設為 true。"},
                 "expected_plan_sha256": {"type": "string"}},
                ["project", "set", "source_ref"]),
         read_only=False, idempotent=False),
    tool("author_signoff", "作者自行簽收章節",
         "與指令 author-signoff 相同：記錄作者把指定章節當作定稿並匯出只含這些章節的合併稿（預設只預覽）。"
         "這是作者自己的聲明，不是讀者驗收、不是正式定稿，也不產生發布門檻。write=true 須附 decision_ref"
         "（作者看過預覽後表示簽收的原話定位）與預覽回傳的 expected_plan_sha256；預覽時不可帶 decision_ref。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "chapters": {"type": "array", "items": {"type": "string"},
                              "description": "相對於章節資料夾的路徑；不給就是全部章節。"},
                 "author": {"type": "string"}, "output_name": {"type": "string"},
                 "write": {"type": "boolean", "description": "預設 false 只預覽；作者看過預覽並表示簽收後才設為 true。"},
                 "decision_ref": {"type": "string"}, "expected_plan_sha256": {"type": "string"}},
                ["project"]),
         read_only=False, idempotent=False),
    tool("author_signoff_status", "作者簽收狀態",
         "與指令 author-signoff-status 相同：唯讀列出每一筆作者簽收、章節是否改動或不見，以及逐章檢視；不代表任何驗收結果。",
         schema({"project": IDENTITY_PROPERTIES["project"]}, ["project"]), read_only=True),
    tool("project_export", "合併章節成工作稿",
         "與專案工具的 export 相同：把章節資料夾合併成匯出資料夾裡的工作稿（md、txt 或兩者）。它是工作稿，不記錄任何決定，也不是驗收或定稿。"
         "同名的工作稿已存在時會拒絕；force=true 才覆寫那兩個工作稿檔，覆寫前先問作者。",
         schema({"project": IDENTITY_PROPERTIES["project"], "format": {"type": "string", "enum": ["md", "txt", "both"]},
                 "author": {"type": "string"}, "output_name": {"type": "string"},
                 "force": {"type": "boolean", "description": "預設 false；true 會覆寫同名的既有工作稿。"}},
                ["project"]),
         read_only=False, idempotent=False),
    tool("continuity_record", "記下一章的連續性筆記",
         "與指令 continuity-record 相同：把一章的連續性筆記（誰知道什麼、發生了什麼、留下哪些待交代的事）記進專案的 .studio/continuity/"
         "（預設只預覽）。這是作者確認過的記事索引，不是正式設定，不改狀態帳本。write=true 須附 source_ref"
         "（作者看過清單後表示同意的原話定位，由呼叫端記錄，不是獨立人工驗證）與預覽回傳的 expected_plan_sha256；預覽時不可帶 source_ref。"
         "不得由模型代作者確認。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "input": {"type": "string", "description": "連續性筆記檔（JSON）的路徑；格式見技能參考 continuity-record.md。"},
                 "write": {"type": "boolean", "description": "預設 false 只預覽；作者看過清單並同意後才設為 true。"},
                 "source_ref": {"type": "string", "description": "作者同意的定位，寫成「種類:定位」的單行文字；只用於 write=true。"},
                 "expected_plan_sha256": {"type": "string"}},
                ["project", "input"]),
         read_only=False, idempotent=False),
    tool("continuity_brief", "寫下一場前的連續性摘要",
         "與指令 continuity-brief 相同：唯讀列出已記下的事實、視角人物知道與相信的事、還沒交代與已過期限的事項。"
         "只有記下來的才查得到，沒有列出的事不代表沒有發生；內容是作者確認過的記事，不是正式設定，也不保證語意正確。"
         "給了 focus 就把和這一場對得上的舊紀錄排到前面，另外列出會碰到的未回收事項與建議重讀的章節行號；那是字面比對，不懂語意。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "chapter": {"type": "integer", "description": "要寫的章序；不給就是已記錄的最後一章的下一章。"},
                 "story_time": {"type": "integer", "description": "故事時間（整數刻度）；倒敘時填較早的時間。"},
                 "actor": {"type": "string", "description": "視角人物；給了才列出這個人物知道、相信、聽過與想要的事。"},
                 "about": {"type": "array", "items": {"type": "string"}, "description": "關鍵字；任一符合即列出。"},
                 "focus": {"type": "string", "description": "這一場的構想（一兩句話，最多 2000 字），用作品裡的人名與說法寫；"
                                                           "給了就依相關程度排列，並回傳 related_open_items 與 reread。"},
                 "limit": {"type": "integer", "description": "最多列出幾筆（預設 60）。"},
                 "max_chars": {"type": "integer", "description": "列出的文字總長上限（預設 20000）。"}},
                ["project"]),
         read_only=True),
    tool("continuity_status", "檢查連續性紀錄",
         "與指令 continuity-status 相同（不含 --repair-evidence，補留底請用指令）：唯讀檢查紀錄鏈是否完整、每章記了幾筆、"
         "哪些章節檔還沒記、哪些章節記錄後被改過、章節留底是否齊全；roster 是已經用過的人物名稱與事實主題（整理新筆記時沿用同一個寫法）；"
         "graph=true 另外回傳人物與紀錄的關聯。不代表任何驗收結果。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "graph": {"type": "boolean", "description": "預設 false；true 另外回傳 nodes 與 edges。"}},
                ["project"]),
         read_only=True),
    tool("proofread", "機械校對",
         "與指令 proofread 相同：唯讀檢查專案裡的一個草稿或章節檔——半形標點夾在中文裡、引號與刪節號和專案標點設定不一致、重複標點、"
         "多餘空白、簡體字。只列提醒、不改檔、不擋任何步驟；同音或形近的錯字、漏字與用詞查不到，仍要通讀。",
         schema({"project": IDENTITY_PROPERTIES["project"],
                 "path": {"type": "string", "description": "相對於專案資料夾的路徑，例如 .studio-work/SCENE-002/draft.md。"}},
                ["project", "path"]),
         read_only=True),
    tool("validate_artifact", "驗證工作產物", "驗證 Novel Studio JSON 工作產物，不修改內容；task-brief 另列出永遠無法登錄的交付（新簡報會被 start-task 拒絕；已開始任務的簡報也照列）。", schema({"kind": {"type": "string", "enum": ["task-brief", "story-contract", "planning-contract", "spoiler-boundary", "editorial-report", "narrative-evidence", "release-gate"]}, "path": {"type": "string"}}, ["kind", "path"]), read_only=True),
    tool("research_query", "研究查詢", "只讀取核准的衍生研究中繼資料，不回傳 Drive 原始位元組或小說正文。", schema({"work_id": {"type": "string"}, "source_id": {"type": "string"}, "task_id": {"type": "string"}, "rule_id": {"type": "string"}}), read_only=True),
]


class ToolArgumentError(ValueError):
    """Arguments do not satisfy the advertised, bounded schema."""


def _validate(value: Any, contract: dict[str, Any], location: str) -> None:
    kind = contract.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int}
    if kind not in types:
        raise ToolArgumentError("工具契約包含不支援的型別；已停止執行。")
    if not isinstance(value, types[kind]) or (kind == "integer" and type(value) is not int):
        raise ToolArgumentError(f"{location} 必須符合 {kind} 型別。")
    if kind == "integer" and value < contract.get("minimum", value):
        raise ToolArgumentError(f"{location} 低於允許範圍。")
    if "enum" in contract and value not in contract["enum"]:
        raise ToolArgumentError(f"{location} 不在允許值範圍內。")
    if kind == "object":
        properties = contract.get("properties", {})
        if any(key not in value for key in contract.get("required", [])):
            raise ToolArgumentError(f"{location} 缺少必要欄位。")
        for key, item in value.items():
            if not isinstance(key, str):
                raise ToolArgumentError(f"{location} 的欄位名稱必須是字串。")
            child = properties.get(key, contract.get("additionalProperties", False))
            if child is False:
                raise ToolArgumentError(f"{location} 含有未允許的欄位。")
            if not isinstance(child, dict):
                raise ToolArgumentError("工具契約缺少子欄位型別；已停止執行。")
            # Never reflect an arbitrary key or argument value in an error.
            _validate(item, child, f"{location}.{key}" if key in properties else f"{location}.*")
    elif kind == "array":
        for item in value:
            _validate(item, contract["items"], f"{location}[]")


def validate_tool_arguments(name: str, arguments: Any) -> None:
    contract = next((item["inputSchema"] for item in TOOLS if item["name"] == name), None)
    if contract is None:
        raise ToolArgumentError("不支援的工具。")
    _validate(arguments, contract, "arguments")

# 單一入口與角色路由

本文件使用繁體中文顯示名稱；角色機器 ID、模式列舉值、JSON 欄位鍵與檔案名稱維持原值。完整對照見 [繁體中文術語表](zh-tw-terminology.md)。

所有小說設定、創作、續寫、審稿、校稿、研究與定稿要求，都先進入**總導演（Director / `director`）**。路由依任務功能與授權範圍決定，不依個人資料、平台或角色偏好切換整套規則。

常用寫作任務先依 [工作配方](work-recipes.md)讀取機器目錄中的最小角色鏈。配方只把使用者本次指示轉成可驗證契約，不會自行取得創作、改稿、研究、正式設定提交、定稿或外部寫入權限。

若執行環境支援多代理，總導演應把角色工作派到各自隔離的執行脈絡，並以 schema 產物交接。**讀者驗收員（Reader QA / `reader-qa`）**必須由未參與該修訂版寫作或編修的獨立執行脈絡執行；若環境無法提供隔離審查，只能標示為一般自檢，正式發布門檻必須維持 `block` 或 `not-run`，不得假稱獨立通過。

V2.6 起，多角色實作路由還必須維護 `.studio-work/<task-id>/task-state.json` 的宿主端工作產物保管鏈。此狀態帳本記錄工作產物修訂版／雜湊、交接端點、阻塞項與預期角色；它不取代角色 schema，也不取代 Reader QA 的宿主驗證。

## 啟動順序

1. 讀取 `authority.md`，確認專案契約、任務契約與有效修訂版。
2. 總導演建立並驗證 `task-brief.json`，指定主要模式、權限矩陣、必要輸入、交付位置、驗收條件與恢復要求。
3. 若 `.studio-work/<task-id>/task-state.json` 已存在，先產生續作計畫並核對任務修訂版；不得用對話記憶覆蓋既有狀態帳本。
4. 依主要模式載入必要角色文件；研究與專題視角只有在任務實際需要時加入。
5. 每個機器工作產物產生後，以路徑、種類、角色、修訂版、SHA-256、大小與執行脈絡 ID 記錄到任務狀態帳本；系統產生的 `task-state.json` 與 `recovery-manifest.json` 不登錄（見本文「交接產物」）。
6. 每次角色交接都產生符合 `contracts/handoff.schema.json` 的 sidecar，且必要輸入必須已在狀態帳本中存在同一修訂版。執行層登錄時依此契約驗證；沒有 `schema_version` 的舊版交接只要求原本 10 個欄位，但契約外的欄位仍會被拒絕，`contract_revisions.task` 一出現就必須是目前任務修訂版。交接 sidecar 以 `handoff` 種類登錄後可列為必要項目。只有設定管理員能把 `canon_delta` 標為 `accepted`。
7. 只有定稿模式（`finalization`）可產生 `contracts/release-gate.schema.json` 的正式發布判定；對外提交前還必須建立並驗證 `recovery-manifest.json`。
8. 外部服務不屬於角色鏈；需要時經 [能力適配層](plugin-adapters.md)提供候選支援。adapter 缺席不得增加替代角色或阻擋核心路由。

若任務沒有指定固定字數、結構模板、平台策略或標點政策，總導演不得代填硬性預設。這些選項只在專案／任務契約明示時傳給後續角色。

作者尚未決定的契約或文風欄位寫「作者保留」或「作者保留：說明」，任何角色都不得代為填入；作者決定後，劇情架構師在契約的 `author_resolutions` 記錄 `field` 與 `source_ref` 並以新的修訂號重新登錄；文風契約的決定記在 `novel.project.json` 的 `writingContract.authorResolutions`（每筆 `{field, source_ref, note?}`，`field` 以 `writingContract.` 開頭）。場景只在明示引用企劃契約時受其保留欄位阻擋：引用 `#<unit_id>` 只看該大綱單元，引用整份則看全部欄位。引用來自故事契約的 `research_refs`、任務簡報的輸入引用、文案任務劇透邊界的 `source_refs` 與 `planning-scene` 的 notes；`@<雜湊前綴>` 釘選的引用照樣核對。被引用的企劃契約也要符合所屬任務的作者保留紀錄（與該任務自己登錄時用的記憶相同，含其簡報引用的舊契約）：同任務另一份企劃契約把欄位標為「作者保留」，被引用的版本卻已填寫且沒有 `author_resolutions` 紀錄時，`prepare-generation` 與 `planning-scene` 以 `GENERATION_BLOCKED`「引用的企劃契約 <定位> 不符合所屬任務 <任務> 的作者保留紀錄…」阻擋並列出欄位；請改引用記有作者決定的版本，或只引用已決定的大綱單元。

## 主要模式

- `setting-room`：設定建立、挑戰、分類、版本化與正式設定決策。
- `drafting`：大綱、場景、章節、續寫或其他敘事草稿。
- `developmental-review`：只診斷結構、人物、節奏、因果與閱讀效果；不得改原文。
- `line-copy-edit`：在明示改寫授權下，保留事實、聲音與敘事功能做句段、對白、用語及校對。
- `finalization`：凍結權威，執行必要編修、連續性核對、恢復快照與獨立發布門檻。

混合要求依序拆成：設定決策 → 發展決策 → 創作／改寫 → 文字／校對編修 → 定稿。每一階段各自交接，避免尚未核准的決策直接滲入正文。

## 11 個正式角色

角色識別、工作模式與產物責任以 [角色登錄表](role-registry.json)為機器權威；以下保留原有七個識別碼並重整職責，新增四個研究角色。創作組 6 角色、研究組 5 角色，不代表每次都啟動全部角色。

| 中文顯示名稱 | 機器 ID | 何時載入 | 唯一職責 | 不得代辦 |
| --- | --- | --- | --- | --- |
| 總導演（Director） | `director` | 每個任務 | 契約、授權、路由、任務狀態與對外交付 | 正式設定核准、正文、自己放行發布門檻 |
| 設定管理員（Canon Steward） | `canon-steward` | 正式設定、續寫、跨章狀態、定稿 | 快照、連續性、核准或拒絕變更 | 提故事方案、寫正文 |
| 劇情架構師（Story Architect） | `story-architect` | 設定、篇章、章節、場景規劃 | 因果與狀態變化的故事契約 | 核准正式設定、交付正文 |
| 研究分析員（Research Analyst） | `research-analyst` | 外部證據會改變決策時 | 有來源、有限界的研究摘要 | 建正式設定、寫／改正文 |
| 場景寫手（Scene Writer） | `scene-writer` | 寫作、續寫、授權改寫 | 依契約演出原創正文 | 自行核准設定變更、宣告發布 |
| 編輯（Editor） | `editor` | 診斷、發展編修、文字／校對編修 | 舉證問題與授權範圍內修訂 | 暗改正式設定、核准自己的稿 |
| 讀者驗收員（Reader QA） | `reader-qa` | 盲讀、發布評估、定稿 | 獨立門檻與阻塞項 | 修改稿件、虛構讀者數據 |
| 資料策展員 | `corpus-curator` | 來源、作品身分、章界或重複待整理時 | 有證據的整理候選 | 自行核准來源／排除、原文入 Git |
| 小說分析員 | `novel-analyst` | 逐章、跨章或全書研究 | 真正來源支持的分析候選 | 自稱完成未讀章節、直接晉升 R3 |
| 技法提煉員 | `craft-synthesizer` | 比較研究並支援小說決策 | 有限制與反例的技法／R4 候選 | 自行核准技法、挪用作品指紋 |
| 研究覆核員 | `evidence-reviewer` | 身分、章界、R3、領域或 R4 待覆核 | 綁定來源快照的獨立覆核 | 核准自己參與製作的候選、代辦小說發布 |

舊技能名稱不是可啟動入口；若歷史任務提及 `novel-architect` 等名稱，總導演只把意圖映射到本表角色，不載入第二份規則。

## 標準路由

### 通用研究與創作研究子任務

依 [五組研究配方](research-recipes.md)安排 `總導演 → 負責研究角色 → 研究覆核員 → 總導演`。Drive 身分與章界先由資料策展員提案、獨立覆核後走原有交易；有效章節再交小說分析員，技法整合交技法提煉員。跨領域專題交 `research-analyst`，不讓單一角色代辦整庫研究及自我核准。

寫作配方本身不被研究工作取代。需要研究時建立獨立的有界研究子契約，包含問題、來源範圍、下游返回角色與決策位置；研究結果以有版本／雜湊的輸入參照交回原寫作任務。增加研究或改稿權限必須有使用者授權及新任務修訂，不偷偷修改配方的角色清單。

研究契約建立只代表 `PLANNED`，不代表執行模型或入庫。只有宿主可核驗的獨立研究覆核，加上相應來源／R3／R4 正式交易，才能取得對應研究資格。研究角色無小說正文、正式設定或發布核准權。

### 設定與正式設定

`總導演 → 設定管理員 → 研究分析員（按需）→ 劇情架構師 → 設定管理員 → 總導演`

劇情架構師只能提出候選與影響；設定管理員依上位決策核准或標示待決。未被接受的候選不得傳成硬性正式設定。設定與企劃（route `setting`、`planning`）的機器輸出使用 `planning-contract.json`：範圍、處理的候選、影響頁籤、待作者決定事項、運作引擎、可變狀態與後續義務，大綱另含單元功能、因果、揭露與伏筆，不寫視角、人稱、時間或地點。舊版未綁定的設定任務若已交付 `story-contract.json`，仍可照原規則完成。若另有 `.md` 人類可讀版本，JSON 修訂版仍是機器權威。

作者有自己的設定主檔（`authorSources.settingMaster`）時，設定管理員先以 `setting-scan` 唯讀讀入條目、分類列與問題，再以 `setting-register` 預覽一輪、指定鍵或全部條目的登錄；主檔不改寫，作者排除的頁籤不取任何設定。證據衝突、重複標題、狀態變更與已登錄鍵消失等需確認的問題，由作者決定後才確認並寫入專案層級的 `.studio/setting-registry/`；這不是任務產物，不經 `record-artifact`，工作台只能預覽。企劃契約 `candidates[].id` 須用主檔的原寫法，`status_seen` 須與主檔目前的判定一致（重複定義或未判定時寫 `unresolved`，只在排除頁籤出現的編號一律拒絕）。規則見 [設定主檔](setting-master.md)。

### 草稿與續寫

`總導演 → 設定管理員 → 劇情架構師 → 研究分析員（按需）→ 場景寫手 → 設定管理員（變更／連續性）→ 總導演`

場景寫手開始前，`story-contract.json`、必要 `canon-snapshot.json` 與任務摘要必須已記錄在狀態帳本；契約、文風契約或核准決策仍有「作者保留」時，生成前檢查會阻擋，直到作者決定並記錄。場景寫手交付 `draft.md` 後要登錄草稿修訂版／雜湊；之後任何位元組變更都必須使用新的工作產物修訂版，禁止沿用舊修訂版覆蓋。

若任務同時要求編修或可交付成品，續接 `編輯 → 設定管理員（驗證變更，不提交）→ 讀者驗收員 → 設定管理員（通過後按授權提交）→ 總導演`。沒有正式設定變更時，Reader QA 通過後可直接交回總導演。純草稿任務不必假裝已通過發布門檻。

### 書名簡介、投稿摘要與宣傳文案

`總導演 → 設定管理員 → 劇情架構師 → 場景寫手 → 編輯 → 總導演`（route `copy`，主要模式仍是 `drafting`）

劇情架構師只交付 `spoiler-boundary.json`：可揭露與不可揭露的範圍及來源引用，不寫場景契約。劇透邊界只由劇情架構師登錄。生成請求以原鍵名 `story_path` 指向本任務已登錄的劇透邊界，簡報的 `contract_revisions.story` 綁定劇透邊界的 `revision`；文案任務不使用研究規則、語義選用、敘事切片、回饋或 `assist-scene`，生成前檢查直接核對劇透邊界、正式狀態切片、企劃決策與文風契約。編輯交付的 `editorial-report.json` 以 `mode` 為 `drafting` 登錄：嚴重度與證據規則與其他模式相同，只審不改（`mutation_performed=false`），修改由場景寫手以新的草稿修訂版交付；`drafting` 模式只可在主要模式為 `drafting` 的任務登錄。

### 發展審稿

`總導演 → 設定管理員 → 編輯 → 讀者驗收員（按需）→ 總導演`

編輯產生 `editorial-report.json`，以問題項目記錄症狀 → 原因 → 證據 → 最小修復 → 重跑範圍。`developmental-review` 必須保持 `mutation_performed=false`；如果診斷後需要改寫，先回總導演變更任務權限／模式，再交場景寫手或進入授權改寫路由。Reader QA 提供獨立閱讀證據；兩者都不得在只審不改任務中改寫正文。

### 文字與校對

`總導演 → 設定管理員 → 編輯 → 設定管理員（變更檢查）→ 讀者驗收員（交付前按需）→ 總導演`

編輯只有在任務摘要的 `modify_prose=true` 時才可變更正文，並必須對新的草稿修訂版重新登錄雜湊。若修改跨越句段層級並改變事件、動機或揭露順序，編輯必須停止並改走發展決策或場景寫手路由。

`novel.project.json` 的 `writingContract` 仍有「作者保留」欄位，或其作者決定紀錄不完整（接入時保留的欄位改值卻沒有 `writingContract.authorResolutions` 紀錄、標記或紀錄格式錯誤、接入收據 `.studio/adoption.json` 無法讀取，或決定的 `source_ref` 被引用檢查拒絕）時，編輯的正文修訂可能替作者決定文風，因此在每種任務都被拒絕：CLI／MCP `record-artifact`、工作台 `stage_artifact`（寫檔前就拒絕）與 `record_artifact`、檔案交換，以及 `revision-stage` 的 `action=stage`（`veto` 仍可用）。錯誤碼是 `REVISION_CANDIDATE_REFUSED`，訊息為「文風契約仍有作者保留欄位，不能套用語言／對白修訂；請先由作者決定：<欄位>」或「文風契約的作者保留紀錄不完整…」。這段期間正文（`drafting`）與文字編修（`line-copy-edit`）任務也不能完成（`AUTHOR_RESERVED_UNRESOLVED`）。作者決定記錄完成後，暫存、登錄與結案照常。`revision-stage` 的候選寫在 `.studio-work/<任務>/revisions/<修訂>/draft.md`；`zh-tw-proofreading` 交付的 `.studio-work/<任務>/draft.md`（由編輯負責）以工作台 `stage_artifact` 或 `record-artifact` 登錄，同樣受此限制。以下不在此限制內：以沒有角色所有權規則的種類（`accepted-prose`、`other`、`tool-report`）登錄的文字、其他角色登錄的稿件、定稿／發展審稿／設定任務的結案，以及有檔案權限的宿主直接改檔。

### 敘事自然度與去模板感

這類要求仍使用既有模式，不建立 Sepia 平行入口：

- 只找問題的 `review` 映射到 `developmental-review`，載入 `narrative-naturalness.md`，且保持 `mutation_performed=false`。
- 若需跨中斷保留診斷，編輯把已判讀 finding 正規化為 `narrative-evidence.json`；它必須綁定目前候選稿 revision／SHA-256 與 editor context，且只存行定位、不存正文短引。
- CLI policy、布林旗標或角色欄位沒有阻擋權。只有宿主核對目前 `task-brief.json` 的 revision／SHA-256，並找到完全相符的 `blocking-rule:<rule-id>` 硬限制後，該 observed rule 才可列入 `blocked_rule_ids`。
- 不改事件、動機、揭露或結尾效果的局部 `refactor` 映射到 `line-copy-edit`，並要求 `modify_prose=true`。
- 需要改變結構的 `refactor` 先退回總導演，依序交給劇情架構師提出候選、設定管理員檢查影響，再由場景寫手在新故事契約下改寫。
- `recreate` 是新的 `drafting` 任務，任務摘要必須另外明示 rewrite 授權與可改寫範圍；原稿事實、正式設定與禁止揭露仍受上位契約約束。
- `write` 使用原有 drafting 路由；自然度參考只能提供候選問題，不能強制支線、非線性、特殊結局或固定手法數量。

### 定稿與發布

`總導演 → 設定管理員（凍結快照）→ 編輯 → 設定管理員（最終連續性與變更驗證）→ 讀者驗收員 → 設定管理員（通過後按授權提交）→ 總導演`

定稿任務摘要必須包含設定管理員與讀者驗收員，且 `recovery.snapshot_required=true`。在 Reader QA 前後若候選位元組改變，原發布候選的修訂版／雜湊立即失效，必須重跑受影響門檻。對外提交或正式設定提交前建立 `recovery-manifest.json`，再以雜湊驗證整個任務工作區。

Reader QA 只給 `pass`、`block` 或 `not-run`。`pass` 必須記錄獨立執行脈絡、已排除的創作／編修脈絡、候選 SHA-256、實際可見產物，以及由宿主驗證能力簽發的不可竄改收據；自行填寫 `context_id`、`independent=true` 或收據欄位不構成證明。沒有可信宿主驗證時使用 `not-run` 並保留阻塞項。`block` 與 `not-run` 都必須指出門檻、證據、修復負責人與重跑範圍；總導演不得略過阻塞項宣稱完成。

## 交接產物

| 產物 | 擁有角色 | 必要內容 |
| --- | --- | --- |
| `task-brief.json` | 總導演 | 主要模式、權限矩陣、輸入、目標、契約修訂版、驗收條件、恢復要求 |
| `canon-snapshot.json` | 設定管理員 | 依 `contracts/generation-canon-snapshot.schema.json` 只有 `state_sha256`、`state_version`、`facts` 三個鍵：綁定狀態帳本目前版本與雜湊，`facts` 放本任務需要且與帳本一致的有效事實（角色知識邊界、時空與資源狀態等）；未決候選寫在企劃契約 `candidates[]`（`status_seen`），來源修訂版記在任務簡報的 `contract_revisions`／`input_refs` |
| `story-contract.json` | 劇情架構師 | 功能、視角、起始狀態、揭露邊界、預期變化、結尾效果、連續性／研究引用 |
| `story-contract.md` | 劇情架構師 | 可選人類可讀版本；不得成為另一份機器權威，以 `other` 種類登錄 |
| `planning-contract.json` | 劇情架構師 | 企劃與大綱的範圍、候選、影響頁籤、待作者決定事項、運作引擎、可變狀態、後續義務；大綱單元功能、因果、揭露與伏筆 |
| `spoiler-boundary.json` | 劇情架構師 | 書名簡介、投稿摘要與宣傳文案的允許／禁止揭露範圍與來源引用 |
| `research-brief.md` | 研究分析員 | 問題、來源、證據、適用界線、不確定性 |
| `draft.md` | 場景寫手／授權編輯 | 無行內編輯註解的乾淨草稿；每個變更修訂版具 SHA-256 |
| `canon-delta.json` | 提出變更的角色；判定由設定管理員 | 依 `contracts/canon-delta.schema.json`：每項的 `delta_id`、操作、目標、摘要、狀態、依據（`authority_refs`）、是否需使用者決策，可另附前值、後值與影響範圍（`impact_refs`）；含 `accepted` 的版本只由設定管理員登錄 |
| `editorial-report.json` | 編輯 | 模式（文案等正文任務用 `drafting`，只審不改）、問題 ID、嚴重度、類別、症狀、原因、證據、最小修復、重跑範圍、修改權限 |
| `editorial-report.md` | 編輯 | 可選人類可讀版本，以 `other` 種類登錄 |
| `narrative-evidence.json` | 編輯 | 候選稿 revision／SHA-256、editor context、行定位、功能損失、過度修正風險、限制與可信契約綁定；不得嵌入正文 |
| `release-gate.json` | 讀者驗收員 | 各門檻結果、阻塞項、證據與下一路由 |
| `task-state.json` | 系統產生（不登錄） | 工作產物修訂版／雜湊、交接端點、阻塞項、預期角色；由 `start-task` 建立，之後每次登錄、交接、暫停、續作與完成都會改寫 |
| `recovery-manifest.json` | 系統產生（不登錄） | 任務工作區路徑／種類／大小／雜湊快照；不得嵌入正文；由 `pause-task`、`snapshot --write` 與定稿的 `complete-task` 寫入，以 `verify-recovery` 核對 |

標為「系統產生（不登錄）」的兩個檔案不是角色產物，一律不登錄：以任何種類、在任何子資料夾或換大小寫登錄都會以 `SYSTEM_GENERATED_ARTIFACT` 拒絕（檔案交換在準備時就以 `INVALID_EXCHANGE_INPUT` 拒絕），因為登錄後帳本記下的雜湊會與檔案永遠不符，任務將無法暫停、續作或完成；`task-state`／`recovery-manifest` 種類也只用來標示這兩個檔案，不能拿來登錄其他檔案。帳本裡不會有它們的紀錄，所以交接也不能把它們列為必要輸入或輸出。任務簡報也不能把永遠無法登錄的項目列為交付：這類檔案或種類以 `SYSTEM_GENERATED_DELIVERABLE` 拒絕，不在任務工作區 `.studio-work/<任務>/` 內的路徑以 `DELIVERABLE_OUTSIDE_WORKSPACE` 拒絕（登錄只接受工作區內的檔案），檔案系統無法建立的路徑（單一名稱超過 255 位元組，或把工作區裡的 `task-brief.json`、系統檔當成資料夾）以 `DELIVERABLE_PATH_UNUSABLE` 拒絕。新簡報在寫入配方簡報、工作台暫存與 `start-task` 時拒絕；`validate-task`（MCP `validate_artifact`）對任何簡報檔都列為錯誤，包含已開始任務的簡報（帳本仍接受那份簡報），`contracts/task-brief.schema.json` 不表達這條規則。請從 `deliverables` 移除、改用其他檔名與種類，或把路徑改到工作區內。已寫入或暫存但尚未開始的簡報不會被 `write-task-brief` 或工作台暫存取代（相同位元組的重播仍是冪等）：要修正就由宿主直接修改或移除 `.studio-work/<任務>/task-brief.json`，或改用新的任務代號。已開始、簡報仍列著這種交付的任務，`deliverable_readiness` 會以同一代碼說明它永遠無法登錄，`start-task` 不接受替已開始的任務更換簡報，請以新的任務代號重新規劃。系統檔的唯一例外是定稿任務自己的 `.studio-work/<任務>/recovery-manifest.json`（種類 `recovery-manifest`）。定稿任務簡報列出的 `recovery-manifest.json` 交付在完成前列於 `pending_host_outputs`，由 `complete-task` 在完成交易中產生，再以 `verify-recovery` 核對。

## 中斷與恢復

若任務被中斷：

1. 讀取 `task-state.json`，確認任務修訂版、狀態、預期角色、交接端點與阻塞項。
2. 若有 `recovery-manifest.json`，先重新計算雜湊驗證；不一致時必須回到對應工作產物負責角色修復，不可直接續路由。
3. 產生 `runtime/studio/main.py resume-plan`，以現有工作產物種類與狀態帳本判斷最小恢復點。
4. 若必要機器工作產物缺失，不可憑對話內容重建成同一修訂版；應建立新修訂版並重跑受影響交接。
5. Reader QA 的發布證據不會因恢復 manifest 存在而自動成立；若 Reader 候選位元組或執行脈絡來源鏈改變，必須重新取得宿主驗證。

## 路由停止條件

- 缺少的高權威來源會實質改變結果。
- 存在無法依修訂版解決的正式設定衝突。
- 要求的寫入或改寫超出任務授權。
- 固定形式選項未明示，但交付必須依賴該選項。
- 研究來源未實際取得，卻需要對其內容作實證聲稱。
- 必要角色交接輸入缺失、修訂版過時、工作產物位元組與修訂版不一致，或恢復 manifest 驗證失敗。
- 發布門檻為 `block` 或 `not-run`。

停止時仍應保存已完成的唯讀分析，並以角色交接指出最小必要決策，不得用推測補齊。

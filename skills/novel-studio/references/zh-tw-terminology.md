# Novel Studio 繁體中文術語表（zh-Hant-TW）

本文件只規範**人類可讀顯示名稱**。程式中的 JSON 欄位鍵、列舉值、角色 ID、CLI 指令名、函式／類別名、環境變數、交易 ID、狀態碼與檔案路徑一律維持原值，不可因中文化而改名。

## 11 個角色

| 中文顯示名稱 | 機器識別名稱 | 說明 |
| --- | --- | --- |
| 小說總導演 | `Director` / `director` | 契約、授權、路由與最終交付 |
| 設定與連續性管理員 | `Canon Steward` / `canon-steward` | 正式設定、連續性與狀態變更管理 |
| 故事設計師 | `Story Architect` / `story-architect` | 企劃、世界、人物、大綱及場景契約 |
| 跨領域研究員 | `Research Analyst` / `research-analyst` | 具來源與適用界線的專題研究 |
| 小說寫手 | `Scene Writer` / `scene-writer` | 依契約撰寫或授權改寫正文 |
| 小說編輯 | `Editor` / `editor` | 結構與人物診斷、文字編修及校對 |
| 獨立讀者驗收員 | `Reader QA` / `reader-qa` | 隔離閱讀、發布門檻與阻塞項判定 |
| 資料策展員 | `corpus-curator` | 來源、作品身分、章界與重複候選 |
| 小說分析員 | `novel-analyst` | 逐章、跨章及全書分析 |
| 技法提煉員 | `craft-synthesizer` | 技法、反例、練習契約與 R4 候選 |
| 研究覆核員 | `evidence-reviewer` | 身分、章界、R3、領域與 R4 的獨立覆核 |

第一次出現可寫「總導演（Director）」；同一段落後續可只使用中文名稱。機器資料必須繼續使用 `director` 等原始 ID。

## 核心術語

| 原術語 | 中文顯示 | 備註 |
| --- | --- | --- |
| canon | 正式設定 | 指作品中已被接受的事實與狀態 |
| hard canon | 硬性正式設定 | 儲存值如 `hard` 仍依機器契約保留 |
| candidate | 候選 | 尚未被接受 |
| evidence | 證據 | 若有來源鏈可稱「來源可追溯證據」 |
| source-backed evidence | 來源可追溯證據 | 不改 `source_backed_*` JSON 欄位鍵 |
| provenance | 溯源資訊／來源鏈 | 視句意選用 |
| contract | 契約 | 檔名如 `story-contract.json` 不翻 |
| story contract | 故事契約／場景契約 | 場景與續寫用 `story-contract.json` |
| planning contract | 企劃契約 | 企劃與大綱用 `planning-contract.json` |
| spoiler boundary | 劇透邊界 | 書名簡介、投稿摘要與宣傳文案用 `spoiler-boundary.json` |
| setting master | 設定主檔 | `authorSources.settingMaster`；系統只讀、讀入與核對，不改寫 |
| setting registry | 設定登錄 | `.studio/setting-registry/` 的不可變收據；指令 `setting-scan`／`setting-register`／`setting-history`／`setting-search` |
| entry title | 條目標題 | 輸出欄位 `entry_title` |
| acknowledgement | 確認（需確認的問題） | `--acknowledge <issue_id>`；呼叫端記錄，不是獨立人工驗證 |
| author-reserved marker | 作者保留 | 契約值只寫「作者保留」或「作者保留：說明」；作者決定記在 `author_resolutions`（文風契約記在 `writingContract.authorResolutions`） |
| prior contract | 舊任務契約 | 重新規劃時的選填輸入 `prior-contract`（企劃任務為 `planning-start --prior-contract`）；只帶入同種契約的作者保留紀錄 |
| gate | 門檻／驗收門檻 | 列舉值如 `pass`、`block` 不翻 |
| release gate | 發布門檻 | 檔名仍是 `release-gate.json` |
| artifact | 工作產物 | 路徑與種類值不翻 |
| ledger | 紀錄簿／狀態帳本 | `task-state.json` 不改名 |
| handoff | 角色交接 | `handoff.schema.json` 不改名 |
| snapshot | 快照 | 如 `canon-snapshot.json` |
| recovery | 恢復 | 如 `recovery-manifest.json` |
| runtime | 執行層 | 程式模組名不翻 |
| hosted runtime | 託管執行層 | 只影響文件顯示 |
| provider | 模型供應端 | API／SDK 正式名稱維持英文 |
| provider-free | 不依賴模型供應端 | 指確定性／離線核心 |
| deterministic | 確定性 | 必要時可附英文協助技術對照 |
| verified core | 已驗證核心 | 路徑 `engine/verified-core/` 不改 |
| ingestion | 資料匯入 | 研究流程用語 |
| promotion | 晉升 | 研究層級與知識升級語境 |
| revision | 修訂版 | 機器欄位仍為 `revision` |
| blocker | 阻塞項 | 機器值仍照契約 |
| major | 重大 | 編輯嚴重度；機器值仍照 `editorial-report.json` 契約 |
| moderate | 中等 | 編輯嚴重度；機器值仍照契約 |
| minor | 次要 | 編輯嚴重度；機器值仍照契約 |
| note | 備註 | 編輯嚴重度；風格偏好記在這一級 |
| offline eval | 離線驗證 | 不代表真實模型供應端已執行 |
| live eval | 線上實測 | 需要真實模型供應端 |

## 研究層級顯示

- `R0_DISCOVERY` → **R0｜探索**
- `R1_METADATA_VERIFIED` → **R1｜中繼資料已驗證**
- `R2_SOURCE_CATALOGED` → **R2｜來源已建目錄**
- `R3_CHAPTER_ANALYZED` → **R3｜章節分析完成**
- `R4_KNOWLEDGE_PROMOTED` → **R4｜知識已晉升**

顯示時可寫「R3｜章節分析完成（`R3_CHAPTER_ANALYZED`）」，但正式 JSON 永遠只能保存原始列舉值。

## 不可中文化的機器契約

以下內容不得翻譯或改名：

- JSON 欄位鍵與 JSON Schema 屬性名稱。
- `R0_DISCOVERY` 至 `R4_KNOWLEDGE_PROMOTED` 等列舉值。
- `WORK-*`、`TX-*`、`STATE-*` 等識別碼。
- SHA-256，以及來源 ID、Drive 檔案 ID、追蹤／群組／執行／脈絡 ID。
- Python 函式、類別與模組名稱。
- CLI 指令、旗標與檔案路徑。
- `OPENAI_API_KEY` 等環境變數。
- GitHub Actions 工作與步驟所使用的精確程式依賴名稱。

中文化只是一層顯示轉換，不得改變權威、溯源、發布或恢復語義。

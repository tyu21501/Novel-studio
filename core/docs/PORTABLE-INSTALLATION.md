# Novel Studio 跨平台本機安裝

正式來源只有 `.agents/skills/novel-studio/SKILL.md`。安裝器從其中的 canonical portable block 建立各平台技能，不複製十一角色邏輯，也不要求使用者向本專案提供 API key、正文或帳號憑證。

## 需求

- Python 3.10 以上。
- 來源為 Git clone 或經雜湊驗證的正式核心包；安裝器不從缺少受控清單的任意資料夾封裝。
- 已安裝並可本機讀取技能或檔案的 AI 宿主。
- 有效小說專案必須位於本 repository 之外。

## 安裝位置

| 平台 | project scope | user scope | 說明 |
| --- | --- | --- | --- |
| Codex | `<workspace>/.agents/skills/novel-studio` | `~/.agents/skills/novel-studio` | 亦可用 `--target` 指定自訂 skills 根目錄 |
| Claude Code | `<workspace>/.claude/skills/novel-studio` | `~/.claude/skills/novel-studio` | 遵循 Agent Skills 目錄 |
| Antigravity | `<workspace>/.agents/skills/novel-studio` | `~/.gemini/config/skills/novel-studio` | `.agent/skills` 僅保留向後相容；可用 `--target` 覆寫 |
| ChatGPT | 使用 `--target` 產生資料夾或 Release ZIP | 不自動寫入帳號 | 在 ChatGPT Skills UI 由使用者上傳 |
| Generic | `<workspace>/.agents/skills/novel-studio` | `~/.agents/skills/novel-studio` | 適用支援開放 Agent Skills 結構的宿主 |

Google 官方文件指定 Antigravity workspace 使用 `.agents/skills/`、全域使用 `~/.gemini/config/skills/`；Claude Code 使用 `.claude/skills/` 與 `~/.claude/skills/`；Codex repository 與 user scope 都使用 `.agents/skills/`。宿主版本若採不同位置，使用 `--target`，不要手動改 canonical skill。

## 安裝、檢查、更新與移除

```bash
python -B scripts/install_novel_agents.py install --platform codex --scope user
python -B scripts/install_novel_agents.py install --platform claude --scope project --target /path/to/workspace
python -B scripts/install_novel_agents.py doctor --platform claude --scope project --target /path/to/workspace --json
python -B scripts/install_novel_agents.py update --platform claude --scope project --target /path/to/workspace
python -B scripts/install_novel_agents.py uninstall --platform claude --scope project --target /path/to/workspace
```

每個安裝含 `INSTALL-MANIFEST.json` 與逐檔 SHA-256。`update`、`uninstall` 只處理受管且雜湊未漂移的檔案；若使用者修改過安裝內容，預設停止。`--force` 是明確覆蓋／移除授權，使用前應自行備份修改。

`doctor` 先檢查安裝內容是否與自己的清單一致，再用執行 `doctor` 的這份來源，在暫存目錄依同樣的 MCP 選配重建一份比對用候選（完成即刪除，不改動安裝），逐項比對版本、正式入口雜湊（`canonical_skill_sha256` 與產生的 `SKILL.md`）與檔案清單及內容。任何一項不同就回報 `outdated`（JSON 的 `source_status`），結果為 FAIL，並列出不同之處與可直接執行的 `update` 指令（`update_command`／`update_argv`）。拉取新版程式後，請用新版來源執行 `doctor`；看到 `outdated` 就執行列出的指令重裝，否則宿主仍在使用舊規則。

來源的技能資料夾、授權文件、`package.json` 或建包腳本有未提交的修改（已暫存或未暫存）時，`doctor` 會列出這些檔案並發出警告：比對與 `update` 讀的是工作樹內容，裝進去的可能是尚未提交的版本。未追蹤的檔案不會被收進安裝內容，不列入警告。核心包沒有 Git 狀態，以核心包自己的清單核對來源。含 `--with-mcp` 的安裝另檢查 `MCP-SETUP.json` 指向的 Python 與 server 是否仍存在，不存在也算 `outdated`；片段只是換了 Python 或來源位置時只發警告，`update` 會重新產生，宿主設定仍須自行核對。無法重建比對用候選時（例如找不到 `git`），`doctor` 會警告無法確認是否為最新版，不會把結果當成已是最新：文字輸出在該路徑後顯示 `unverified` 而不是 `ok`，JSON 的 `source_status` 為 `unavailable`；安裝內容本身完整，所以結束碼仍為 0。

更新先於同磁碟建立並驗證候選，再以排他鎖切換；切換或驗證失敗會復原舊版。安裝器拒絕覆寫本倉庫及正式技能來源。若程序意外終止，殘留的 `.novel-studio.install.lock` 或 `.novel-studio.previous` 會阻擋後續操作，避免不明舊版被刪除；確認無執行中的安裝後，先檢查目的地與備份清單，再由本機管理者復原。`--force` 不跳過這項交易保護。

安裝、更新、檢查與移除皆在解析目標前檢查目標路徑本身及其祖先，拒絕符號連結與 Windows 重新解析點（包含接合點），不讓 `--force` 繞過；錯誤訊息會指出由根目錄算起第一個違規的路徑。普通短路徑別名及未經連結的合法 `..` 路徑仍可使用。

家目錄只在使用者範圍（`--scope user`）且未指定 `--target`、需要由家目錄推得預設位置時才檢查。專案範圍與 `--target` 只檢查目標路徑，家目錄經過連結不影響它們。家目錄本身經過連結時（例如 Fedora Silverblue／Kinoite 的 `/home` 指向 `/var/home`，或把使用者資料夾搬到另一顆磁碟再建連結），使用者範圍的預設位置會被拒絕，錯誤訊息會指出連結所在並附上實際路徑的寫法；請改用 `--scope user --target` 指定不經連結的實際技能目錄，例如 `--target /var/home/<使用者>/.claude/skills`。直接放在家目錄下的 `novel-studio`（`--target` 就是家目錄）一律以「目的地過寬」拒絕；比對用的是家目錄的實際位置，所以家目錄經過連結、或 `HOME` 是相對路徑（以目前目錄為準）時也一樣。POSIX 上 `HOME` 是空字串時，安裝器改用帳號資料庫的家目錄，不會把檔案系統根目錄當成家目錄；判定得出家目錄卻無法解析時（例如相對的 `HOME` 而目前目錄已不存在）拒絕執行。

## 本機 MCP

完整 repository 可啟動無外部 Python 套件、無 API key 的 stdio MCP：

```bash
python -B runtime/mcp/server.py
```

安裝時加入 `--with-mcp`，安裝內容會產生 `MCP-SETUP.json`，內含絕對 Python 與 server 路徑。基於安全與避免破壞既有設定，安裝器不自動改寫 Codex、Claude 或 Antigravity 的全域 MCP 設定；由使用者將片段合併到宿主設定。

全新安裝省略 MCP 選項時不加入片段；一般 `update` 省略選項時保留已驗證安裝的既有選配，並依目前 Python 與核心位置重新產生片段，不複製或執行舊 JSON。`--with-mcp` 明確加入，`--without-mcp` 明確移除，兩者互斥。片段變更不會自動更新宿主既有設定，搬移核心或 Python 後仍須由使用者核對並套用新片段。

安裝內容漂移時，更新仍預設拒絕。即使使用 `--force`，若無法確認舊 MCP 選配，也必須明確指定其中一個旗標；安裝器不猜測，也不覆寫未知檔案後假稱選配已保留。

MCP 遵循 2025-06-18 lifecycle、newline-delimited UTF-8 stdio 與 `tools/list`／`tools/call`。它提供本機契約、配方、任務帳本及核准的衍生研究查詢，另有三個需同意才寫入的工具：`project_adopt` 與 `project_author_sources` 寫入專案設定 `novel.project.json`（接入時另建帳本與空的系統資料夾），`setting_register` 在 `write=true` 時寫入 `.studio/setting-registry/` 的不可變收據。三者預設只預覽；寫入須附實際同意或指示的定位（`consent_ref`，或 `setting_register` 的 `source_ref` 與 `reason`）與預覽的 `plan_sha256`，作者原檔與設定主檔一律不改寫。工作台不提供接入工具，`setting_register` 也只能預覽。MCP 不提供模型、不上傳正文，也不能用自行填寫的旗標偽造獨立 Reader QA。

MCP 與 Studio CLI 明確固定 UTF-8 輸出，不依賴 `PYTHONUTF8` 或 Windows 系統碼頁；獨立核心包另以 Python `-I` 隔離模式驗證交換結果與倉庫入口相同。

CLI 與 MCP 的配方、產物驗證及任務生命週期共用 [StudioApplication](../runtime/studio/application.py)，底層仍是原本的 `TaskStateLedger`，沒有第二套角色或狀態機。`start_task` 的收據指向實際的專案內 `task-state.json`，不代表模型執行或獨立驗收收據。

MCP 除既有任務工具外，也提供 `record_artifact`、`resume_plan`、`revalidate_task`、`snapshot` 與 `verify_recovery`。產物先由本機宿主寫入指定任務工作區，再以相對路徑登錄；工具參數不接受正文。`snapshot` 預設只回傳中繼資料，`write: true` 才寫入恢復快照，且只接受真正的布林值。

`resume_plan`／`revalidate_task` 的 `deliverable_readiness` 列出契約交付的 `ready_count`／`required_count`、問題定位及 `pending_host_outputs`；沒有有效任務簡報時分母為 `null`，不是零項完成。完成前會逐項核對路徑、類型、配方指定角色、非空檔案及登錄雜湊，不接受只放檔案但未登錄。選用產物只有被任務明確宣告時才變成必要交付；此檢查不代表報告內容或小說品質已合格。

`completion_blockers` 解釋為何不可完成，定稿的 `can_complete` 包含受信 Reader QA 結果。缺交付不阻擋未完成任務暫停／恢復。定稿標準 `recovery-manifest.json` 屬宿主在完成交易中產生的產物，不由角色登錄進自己的雜湊帳本；完成後重播仍檢查目前檔案及定稿快照。舊任務若缺交，不會被自動補檔或改成完成，須依契約補交；已完成但不合格的舊任務須另開修正任務，不手改帳本。

生命週期輸入的任務簡報、交接 JSON 與恢復快照必須位於指定的外部專案內；使用絕對檔案路徑可避免宿主工作目錄差異。啟動或登錄前先驗證 `novel.project.json` 與實際路徑範圍。恢復快照若屬於其他任務，即使檔案雜湊正確也會被拒絕。一般 `validate_artifact` 仍是指定 JSON 的唯讀契約診斷，不會建立或核准任務。

目前 MCP 的 `build_task_brief` 保持唯讀；將簡報寫入外部專案可用 CLI 的 `build-task-brief --write --project <外部專案>`。`verify_reader`／`export_final` 已與 CLI 共用公鑰驗章及 Markdown／TXT／ZIP 匯出；設定與真正宿主的責任見 [受信讀者驗證與定稿匯出](../.agents/skills/novel-studio/references/reader-finalization.md)。預設未配置受信宿主，各平台的真實獨立模型執行仍須另行驗收。

## 受限本機檔案交換

不能直接呼叫 MCP 的宿主，可由使用者將產物與中繼資料檔案帶回本機，再明確執行交換。CLI 的 `prepare-exchange`／`apply-exchange` 和 MCP 的 `prepare_exchange`／`apply_exchange` 共用同一應用層；契約只有 [file-exchange.schema.json](../.agents/skills/novel-studio/contracts/file-exchange.schema.json) 一份。

目前僅允許 `record_artifact` 與 `register_handoff`。先建立並啟動外部專案任務，再將產物放進該任務的 `.studio-work/<task>/`。參數檔及請求檔建議放在專案內 `.studio/exchanges/`，不要放進會被恢復快照掃描的任務工作區。

產物登錄的參數檔範例（只含定位及版本，不含正文）：

```json
{"path":".studio-work/TASK/canon.json","kind":"canon-snapshot","role":"canon-steward","revision":"c1"}
```

在完整倉庫或核心包中執行：

```bash
python -B runtime/studio/main.py --json prepare-exchange --project /path/to/novel --task TASK --mode setting-room --task-revision t1 --exchange-id X-1 --operation record_artifact --arguments /path/to/novel/.studio/exchanges/arguments.json
python -B runtime/studio/main.py --json apply-exchange --project /path/to/novel --input /path/to/novel/.studio/exchanges/request.json
```

兩個命令之間，將第一個回應中的 **`packet` 物件本身**儲存為 `request.json`，不是整個回應。使用 UTF-8，可含 Windows BOM。`prepare` 不寫檔也不授權後續操作；使用者／受信宿主必須先確認操作、角色、路徑與修訂版，再執行 `apply`。角色交接改用 `register_handoff`，參數檔為 `{"handoff":".studio-work/TASK/handoff.json"}`。

封包綁定專案 ID、設定檔 SHA-256、任務身分與修訂版、帳本版本與 SHA-256、輸入檔 SHA-256。輸入不得越出指定任務、經過符號連結／Windows 接合點，或指向帳本／恢復快照。修改輸入或帳本後須重新準備封包，不能手工移除前置條件。移動同一邏輯專案時不綁絕對機器路徑；複製相同 ID 與設定仍視為同一邏輯專案，不是雲端租戶隔離。

操作結果與 `exchange_receipts` 在同一次帳本原子置換中保存；相同交換 ID／請求雜湊重送只回傳歷史收據，不重做操作。`current_state_revision` 是目前版本，歷史收據不保證產物仍是最新版。每任務最多 1,024 筆收據，達上限停止，不自動清除；交換／參數／交接中繼資料各限 64 KiB。收據不含簽章，不能當作 Astra 執行或 Reader QA 隔離證明。

應用層的 CLI、MCP 與交換寫入共同使用 `.studio/operation-locks/` 排他鎖。殘留鎖不自動接管；確認沒有執行中的寫入後，先備份並檢查帳本與最後收據，再由本機管理者處理該任務的鎖。這是支援入口間的合作式保護，不是對惡意本機程式、直接檔案編輯或直接呼叫底層帳本的安全沙箱。交換不執行任意命令、不建立模型工作、不刪除專案，也不直接完成或定稿。

## ChatGPT 與 Release 封裝

本機核心包只攜帶單一技能、必要執行模組、stdio MCP、安裝／封裝工具與唯讀核心。維護者研究／資料寫入腳本、舊模型執行器、可選 OpenAI SDK 及測試不隨核心包分發；需要這些維護能力時使用完整 Git checkout。核心包裡的引擎（`engine/verified-core`）把自己的指令列工具一併帶著，其中有寫入類的子指令，但核心包把引擎當唯讀的查閱資料用（設定檔的 `engine.mode` 是唯讀支援），不支援用它們改動研究資料。核心包的入口說明是產生的 `CORE-BUNDLE.md`，不複製完整倉庫的歷史研究操作清單。

```bash
python -B scripts/build_portable_release.py --output dist --json
python -B scripts/build_portable_release.py --output dist --include-research --json
```

目前 `2.9.0` 會產生：

- `novel-studio-skill-v2.9.0.zip`
- `novel-studio-prompt-v2.9.0.md`（Prompt-only 完整版）
- `novel-studio-prompt-compact-v2.9.0.md`（Prompt-only 精簡版）
- `novel-ai-agents-core-v2.9.0.zip`
- 選用的 `novel-ai-agents-research-pack-v2.9.0.zip`
- `SHA256SUMS`

研究包（只有完整倉庫的建置才會產生；公開版的宿主安裝包不含，它的研究資料在引擎的 `references/` 裡）只含 Git 已核准的來源定位、雜湊、衍生分析與收據，不含原始小說位元組。正式 `v3.0.0` 檔名只會在全部 V3 gate 通過並提升版本後產生。

## Prompt-only 宿主

如果宿主無 Agent Skills 或 MCP，從下列兩版提示包擇一，作為唯一系統／專案指令入口。兩版都由 canonical `SKILL.md` 確定性產生，不需要開啟本機相對連結。宿主只能單一對話時依序套用角色職責；同一脈絡的 Reader QA 必須標 `SELF_EVALUATED_SIMULATION` 或 `not-run`。

| 版本 | 檔名 | 大小（2.9.0 建置） | 內容 | 適合的宿主 |
| --- | --- | --- | --- | --- |
| 完整版 | `novel-studio-prompt-vX.Y.Z.md` | 約 46 萬字元、64 萬位元組，粗估約 18 萬 token | 技能包內全部 Markdown 與 JSON 原文：十一角色、十一配方、全部契約、參考政策、可攜研究證據、來源紀錄與授權文件 | 能把整份檔案一次放進脈絡、且還留有對話空間的長脈絡宿主（約 20 萬 token 以上）；只能分段檢索的知識檔上傳不算完整載入 |
| 精簡版 | `novel-studio-prompt-compact-vX.Y.Z.md` | 約 8 萬字元、14 萬位元組，粗估約 4.4 萬 token；上限 100,000 字元 | SKILL 可攜核心、權威、路由、配方說明、可攜模式、十一張角色卡全文，加上工作配方摘要、必要契約（各配方的必要交付、交接與任務簡報）的欄位摘要及授權文件；不含來源紀錄與研究證據檔 | 系統或專案指令可放約十萬字元，或脈絡約 128K token、放進全文後仍有對話空間的宿主 |

token 數以「中文每字約 1 token、英數約 4 字元 1 token」粗估，未用實際 tokenizer 驗證；精確字元數與位元組數以建置 JSON 各提示包的 `characters`／`bytes` 為準。精簡版超過 100,000 字元時建置直接失敗，不會截斷後發布。精簡版的契約只列欄位、型別、必填與列舉值，條件規則未展開；需要其中標為「精簡版未內嵌」的資源（例如零作品企劃清單、設定主檔或定稿驗證），或要確認 JSON 完全合格時，改用完整版、技能資料夾或 Repository Mode，並如實說明精簡版沒有載入該資源。

兩版都放不下的宿主（例如只有幾千字元的自訂指令欄），不能靠截斷取得完整行為：可把精簡版整份放在對話開頭或宿主會完整讀入的專案檔案，並先確認宿主實際載入全文；做不到時如實告知使用者缺少哪些角色、契約或規則，不得宣稱已完整載入。

## 核心包的手動研究入口

核心包包含 `runtime/studio/manual_research.py` 與 `drive_candidate_handoff.py`，供新增 CLI、任務內衍生投影及寫手／編輯交接載入；不擴入 `integrations/`、Workbench 或整套 Hermes／ainovel 來源。工件須由正式 builder 重建，再核對 `INSTALL-MANIFEST.json` 的檔案集合、大小及 SHA，不能只檢查來源 allowlist 字串。

`generation-request` 與 `scene-feedback` 正式契約支援 runtime 的手動研究判斷。核心自附 validator 可在隔離 Python `-I -S` 下驗證這些契約，不依賴外裝 JSON Schema 套件；正式型別／欄位驗證不取代任務、產物帳本及來源資格檢查。

一般 Core 專案僅依正式入口檢查與實際 repo 不重疊及有效設定，不能一概用 `/tmp/.git` 判作不合法。私人候選封包、Workbench 及研究 workspace 另有 Git 外私人根守門，這些限制保持原樣。包內的手動 CLI 可冷啟動，不代表私人來源匯入或模型已驗收。既有安裝不因建包而自動替換。

## 宿主安裝包

給一般作者的另一種交付形式：把可攜技能與本機核心放進同一個目錄，由 Claude Code、Codex、Gemini CLI 或 Antigravity 以各自的安裝指令安裝，不必執行本文件的安裝器。目錄由完整倉庫的 `scripts/build_host_package.py` 在倉庫外產生；建立方式、目錄內容、實測範圍與限制見完整倉庫的 `docs/HOST-PACKAGE.md`（完整倉庫是維護者的倉庫，這個檔案與建置程式都不在公開版裡）。安裝後，技能資料夾內的 `LOCAL-CORE.json` 指向隨附的核心，助理依技能的 `references/local-core.md` 接入，再依 `references/first-session.md` 帶作者開始。

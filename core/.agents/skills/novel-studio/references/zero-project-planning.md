# 從零開始的小說企劃

目前沒有作品也能開始。先討論想寫什麼、想帶來什麼閱讀感受；不要求稿件、示範章節、完整大綱或 API。助理整理選項、取捨及待決問題，使用者只需用平常的話回覆。書名可以暫用「未命名企劃」。

## 使用者操作清單

1. 說「從零建立企劃」，再提供已有的想法或限制；沒有想法時，助理提出少量方向供討論，不先寫故事。
2. 每輪處理最多三個真正影響下一步的問題。已說過的決定先摘要核對，不反覆問同一份問卷。
3. 可說「這點確定」、「先試這方向但可調整」、「先保留候選」、「延後到需要時再決定」或「撤回」。助理保存值、狀態、理由、來源及版本。
4. 隨時說「先暫停」。回來說「接續企劃」，助理恢復最後已核對的版本，列出未決項及下一個問題。
5. 想進入創作時，先確認本次必要決策、近期場景目標、文風與禁區。助理整理可閱讀的場景契約，取得實際創作指示後才準備生成請求。準備完成不等於已生成或已接受正文。

不必自行提供 JSON、hash 或內部檔名。助理需要保存位置時只詢問專案放在哪裡；所有作品資料留在 repository 外。

助理第一次帶使用者上手、接入既有資料夾、回來接續與寫下一場的逐步做法及指令，見 [第一次使用與接續](first-session.md)。

## 通用寫作前設定集

這是討論地圖，不是十九項都填滿才准開始。未決項可以標明延後的原因及回訪條件；精確篇幅、完整章數與遠期結局不強制預填。

| 設定 | 討論與保存內容 | 可以延後的部分 |
| --- | --- | --- |
| 作品定位、讀者、形式 | 自娛或讀者期待、媒介、語言；未知就明說 | 市場與平台策略 |
| 類型、核心吸引力 | 採用或混合的期待、主要問題與閱讀感受 | 嚴格分類 |
| 主角、欲望、代價 | 核心人物／群體、想要與害怕、選擇的後果 | 完整生平 |
| 關係、衝突、聲音 | 利益、親疏、態度、說話差異與阻力 | 尚未出場的角色網 |
| 世界觀 | 本次事件需要的時空、生活、制度及限制 | 無關地理與歷史百科 |
| 力量或資源（選用） | 取得方式、能做與不能做、成本、誰知道什麼 | 不影響故事的等級表；非相關題材可不採用 |
| 視角、文風 | 人稱、距離、知識邊界、語域、文字密度及對白偏好 | 非本階段的視角切換 |
| 禁忌、篇幅 | 不可擅改事項、內容界線、本次交付範圍 | 未指定的精確字數與章數 |
| 主線、伏筆、節奏 | 因果、承諾、揭露與回收條件；避免重複的方式 | 遠期只留方向，不先排滿長篇 |
| 階段目標 | 下一場的作用、選擇、實質變化與結尾效果 | 後續場景配方 |

機器欄位與逐項問題在 [設定問題清單](planning-checklist.json)。助理可因回答而跳題；不要把提示當作小說設定。

## 設定權威與變更

- `candidate`：助理或使用者提出的候選，尚不約束創作。
- `approved`：有實際使用者確認定位的硬設定；修改須重新確認，保留舊版本。
- `dynamic`：使用者明示允許調整的目前方向；保存適用範圍、條件與回報要求。不是自動改 canon 的權限。
- `pending`：未決／延後；在理由中保存觸發決策的條件。被列入本場必要決策時才阻擋準備。
- `rejected`／`withdrawn`：退回或撤回，舊版本保留，不再帶入生效設定。
- 「作者保留」：值只寫「作者保留」或「作者保留：說明」，表示等作者本人決定。它不能搭配 `approved` 或 `dynamic`（以 `PLANNING_BLOCKED`「作者保留表示尚未決定，請用 pending 或 candidate」拒絕），未決定時用 `pending` 或 `candidate`。加括號、半形冒號或句號，或在「作者」與「保留」之間夾空白、換行或組合符號等其他寫法，以 `MALFORMED_AUTHOR_RESERVED_MARKER` 拒絕。之後填入作者的決定時須附作者決定的定位（`source_ref`），回應會標示 `filled_reserved`。助理不得代作者填入。
- 技能更新後的既有資料：先前存下的企劃決策值、批准定位與契約內容，凡以其他寫法提到「作者保留」（例如「版權作者保留」「（作者保留）」），都算格式不正確的標記：`planning-status` 列為阻擋，`planning-scene` 與 `prepare-generation` 拒絕，`revalidate-task`／`complete-task` 回報 `INVALID_REGISTERED_ARTIFACT`；請以 `planning-set --replace` 改寫（取代這類舊值須附作者決定的 `--source-ref`），或以新修訂版登錄改寫後的契約。`novel.project.json` 的 `writingContract`（例如 `hardRules` 的「版權聲明：作者保留所有權利」）同樣會阻擋正文生成，`status` 也以 `MALFORMED_AUTHOR_RESERVED_MARKER` 提醒；請改寫為一般措辭（例如「版權所有」），「作者保留」只用於待作者決定的值。

`source_ref` 必須指向實際訊息／任務，不能由助理捏造。這是可追溯的紀錄，不是 cryptographic 人類身分驗證；更不是正文接受、獨立讀者通過或研究晉升。未收到確認一律保留候選。來源內容保留在外部專案／宿主，不進公開 repo。

## 宿主／助理執行

沿用 `project-planning` 配方、Studio 任務帳本、產物 hash、暫停／恢復。沒有新增角色或第二套 canon。要完成企劃任務時，故事設計師另交付 `planning-contract.json`（企劃契約：範圍、處理的候選、影響頁籤、待作者決定事項、運作引擎、可變狀態與後續義務；大綱另含單元功能、因果、揭露與伏筆），不寫視角、人稱、時間或地點；企劃查詢、保存與首場交接不需要它。零作品企劃任務的三項必要交付由 `planning-finalize` 依目前企劃版本產生並登錄（見下方說明與「企劃任務何時完成」）。以下命令由助理執行，範例中的訊息定位須替換為真實來源，不能照抄為證據。

- `planning-start --project <外部目錄> --source-ref <實際訊息定位>`：呼叫既有 init；不存在稿件不是錯誤。既有非空目錄不覆寫。預設任務 PLAN、版本 planning-1、無正文權限。已有 `novel.project.json` 時不重新 init，但會核對 `paths.stateLedger` 是 Studio 帳本；作者自有的狀態檔（例如 `project/PROJECT_STATE.json`）不能當 Studio 帳本，會被拒絕並提示改用 adopt。
- 重新規劃既有專案的企劃時，用新的任務代號：`planning-start --project <目錄> --task <新任務> --source-ref <實際訊息定位> --prior-contract project:.studio-work/<舊任務>/<契約檔>`。引用必須是另一個任務已登錄、內容未漂移的企劃契約；新任務登錄企劃契約時會帶入舊任務企劃契約的全部作者保留紀錄（只在同種契約之間帶入）。全新資料夾不能使用（以 `PLANNING_BLOCKED` 拒絕）。引用在 PLAN 任務開始時固定：同一引用重跑是冪等，省略 `--prior-contract` 重跑沿用開始時的引用，改引用其他契約或替開始時沒有引用的任務加上引用都以 `TASK_BRIEF_CONFLICT` 拒絕，請用新的任務代號；引用不合格時不建立任務。較早技能版本建立的 PLAN 仍保留原版簡報並提示。
- 已有作者資料夾（設定主檔、筆記）而沒有系統設定時，先用 `novel_agents.py adopt <既有資料夾> --title <作品名稱>` 就地接入：預覽列出要新增的系統檔與空資料夾及 `plan_sha256`，使用者同意後以相同參數加 `--write --consent-ref <實際同意定位> --expected-plan-sha256 <plan_sha256>` 寫入；作者原檔唯讀，缺文風契約時另建中性模板 `STYLE_CONTRACT.md`。資料夾裡已有內容的系統名稱資料夾（例如已有定稿章節的 `chapters`）要加 `--existing-folder <名稱>` 宣告沿用（否則以 `SYSTEM_PATH_CONFLICT` 拒絕）：內容維持唯讀並納入 `plan_sha256`；帳本仍從 version 0 開始，既有章節的敘事狀態沒有記錄，這種專案不適用下面的 planning-scene 首場交接，改用既有的場景與狀態流程（逐步做法見 [第一次使用與接續](first-session.md) 的「下一場」）。有設定主檔時一併宣告 `--setting-master`、`--tab` 與 `--exclude`（`--exclude` 必須附 `--exclude-reason`），寫法見 [設定主檔](setting-master.md)。接入後照常用 planning-start。
  - 文風契約：接入時三個標點欄位（`writingContract.punctuation` 的 `dialogueQuotes`、`emDash`、`ellipsis`）為「作者保留」。作者決定後修改該值，並在 `writingContract.authorResolutions` 陣列加一筆封閉物件 `{field, source_ref, note?}`：`field` 是相對於 `novel.project.json` 的路徑，須以 `writingContract.` 開頭；`source_ref` 不可空白、不可含作者保留標記，也要通過引用檢查（不可是作者排除或無法判定的來源）。合成示例：`{"field": "writingContract.punctuation.dialogueQuotes", "source_ref": "user:<作者決定的定位>"}`。不是陣列時回報「writingContract.authorResolutions 必須是陣列」；`prepare-generation` 與 `planning-scene` 先指出紀錄本身的錯誤（例如「writingContract.authorResolutions[0].field 須以 writingContract. 開頭（路徑相對於 novel.project.json）：punctuation.dialogueQuotes」），再回報沒有作者決定紀錄的欄位。決定記錄完成前，首場交接、正文生成與編輯的正文修訂都會被阻擋。有本機指令時，這一步一律改用 `runtime/studio/main.py style-decide --project <目錄> --set <欄位>=<值> --source-ref <作者決定的定位>` 處理，不手改 `novel.project.json`：先預覽（列出每個欄位的舊值與新值及 `plan_sha256`），作者同意後以相同參數加上 `--write --expected-plan-sha256 <plan_sha256>` 寫入；它會一併寫入作者決定紀錄，並列出因專案設定雜湊改變而須重建的項目。請在建立任務與準備場景之前完成；之後才改動時，先重新執行 `prepare-generation` 再寫。
  - `status`（MCP `project_status`）的 `writingContractReservations` 列出仍保留的欄位（`reserved`）、接入時保留卻沒有紀錄就改值的欄位（`resolvedWithoutRecord`）、格式錯誤（`markerErrors`：作者保留標記寫錯以 `MALFORMED_AUTHOR_RESERVED_MARKER` 警告，作者決定紀錄本身格式不正確以 `AUTHOR_RESOLUTION_INVALID` 警告，兩者都排在沒有紀錄的警告之前；只有格式不正確紀錄的欄位列在 `resolvedWithInvalidRecord`，不算 `resolvedWithRecord`，也不列為沒有紀錄（例如 `field` 少了 `writingContract.` 開頭的紀錄）），以及每一筆 `source_ref` 被引用檢查拒絕的決定紀錄，不限接入時保留的欄位，沒有接入收據也照列：`resolvedWithExcludedSource`（「以作者排除的來源決定的欄位」，`EXCLUDED_SOURCE_REFERENCE`）與 `resolvedWithUnclearSource`（「以不明確或無法核對的來源決定的欄位」，例如在一般文字、網址或第二個定位裡提到設定主檔的 `AMBIGUOUS_MASTER_REFERENCE`、`INVALID_SOURCE_REFERENCE`，或作者來源設定有問題時的 `AUTHOR_SOURCES_INVALID`）。每種代碼各有一則以代碼開頭的警告；這些紀錄不算有效決定，正文生成與起草結案仍會被阻擋。請把 `source_ref` 改寫成單一定位「主檔路徑#頁籤／條目／行號」或不指向設定主檔的引用；`AUTHOR_SOURCES_INVALID` 須先以 `author-sources` 修正設定。
  - 接入中斷留下 `.studio/adoption-pending.json` 時，以 `adopt <既有資料夾> --resume-cleanup` 預覽，同意後加 `--write --consent-ref <實際同意定位> --expected-plan-sha256 <plan_sha256>` 清理：只移除接入紀錄中、能確認是該次接入建立且未被改動的系統項目——資料夾須是空的且身分已記錄，檔案的身分與內容須仍相符（身分還沒記錄的就地寫入，只在內容與預定寫入相同時移除）；身分未記錄的資料夾（例如中斷後才出現的同名空資料夾）、可能是寫入中斷的不完整檔或已被其他檔案取代的項目會保留並列出，請人工核對。`.studio` 的身分與紀錄不符，或 `novel.project.json` 不是這份紀錄完成或寫入的，清理以 `ADOPT_CLEANUP_REFUSED` 拒絕。無法自動清理時，`status`（MCP `project_status`）的 `adoptIncomplete.automatic_cleanup` 為 `false`，附上原因（`refusal`，即 resume-cleanup 的拒絕訊息）與人工處理的下一步（`next_step`）：沒有 `novel.project.json` 時（暫存紀錄無法使用、`.studio` 被取代、只有未完成的暫存檔、`.studio` 是空的，或 `.studio` 有內容卻沒有暫存紀錄），`status` 以 `ADOPT_INCOMPLETE` 不通過；已有 `novel.project.json` 而清理被拒絕時，`status` 照常檢查專案，另附 `adoptIncomplete` 與 `ADOPT_JOURNAL_LEFTOVER` 警告；`novel.project.json` 無法讀取時，同樣的說明附在 `status` 的錯誤訊息後。接入預覽也會同樣說明。
  - 之後以 `author-sources` 更新設定主檔、頁籤或排除來源時，`novel.project.json` 的 SHA-256 會改變，綁定舊設定的檔案交換封包、敘事候選 journal、讀者驗證與定稿匯出收據須重新建立。重新宣告與目前相同的設定不會改寫檔案：預覽的 `changed` 為 `false` 時不能寫入（`AUTHOR_SOURCES_UNCHANGED`）；重新宣告排除來源時只有同意定位可能不同，預覽的 `changed` 為 `decision-ref-only`、`config_sha256_will_change` 為 `if --consent-ref differs`，以已記錄的同意定位寫入時不改寫檔案（`written` 為 `false`，不需重新建立綁定），換成其他同意定位才會改記並改變 SHA-256。寫入會保留 `novel.project.json` 原本的檔案權限；寫入中斷留下的 `.novel.project.json.author-sources-*.tmp` 暫存檔不會取代設定，`author-sources` 預覽（`stray_temp_files`）與 `status` 會以 `AUTHOR_SOURCES_TEMP_LEFTOVER` 列出，確認設定正確後可手動刪除。接入收據 `.studio/adoption.json` 與同意定位都是呼叫端記錄，有檔案權限的宿主仍可改寫這些檔案，不是獨立的人工驗證。
  - 專案備份（`checkpoint-create`）涵蓋 `novel.project.json`、設定的每個 `paths`（包括接入時沿用的作者 `STYLE_CONTRACT.md`）、`.studio`（含接入收據、狀態帳本與設定登錄）與 `.studio-work`；不含這些路徑以外的設定主檔、筆記等作者檔案。`checkpoint-restore` 只恢復到新的資料夾；恢復後請把設定主檔與作者排除的檔案複製回新資料夾，否則引用檢查會以 `MASTER_UNREADABLE`／`AUTHOR_SOURCES_INVALID` 拒絕（`status` 發現設定主檔不存在時也會這樣提示）。
- 接入後若有設定主檔，以 `runtime/studio/main.py setting-scan --project <目錄>` 唯讀讀入條目、分類列與問題；以 `setting-register --project <目錄> --round <AAA–BBB>`（或 `--key`、`--baseline`）預覽一次登錄，作者確認需確認的問題（`--acknowledge <issue_id>`）後，再加 `--write --source-ref <實際定位> --reason <理由> --expected-plan-sha256 <plan_sha256>` 寫入 `.studio/setting-registry/`；`setting-history`、`setting-search` 查詢歷程與重複標題。登錄不需要企劃任務，也不改寫主檔，規則見 [設定主檔](setting-master.md)。
- `planning-status --project <目錄>`：讀取目前版本、未決必要項與最多三題建議。助理以自然語言呈現；問題排序是候選，不是強制訪談順序。
- `planning-set --project <目錄> --base-version <目前版本> --key <設定鍵> --value <整理後文字> --status <狀態> --source-ref <來源> --reason <理由>`：每次保存新檔；陳舊版本拒絕，不覆寫已保存版本。核准／動態值必須非空且有真實來源；程式不宣稱能判斷語義確認真偽。此鍵已有不同的值時須加 `--replace` 才取代（舊值保留在先前版本，只改狀態不需要）；`source_ref` 經過引用檢查：指向作者排除的頁籤、檔案或資料夾，或在主檔含排除頁籤時以一般文字、網址或第二個定位提到主檔，一律拒絕（規則見 [設定主檔](setting-master.md)）。
- `planning-require --project <目錄> --base-version <目前版本> --key <本次必要鍵> ... --source-ref <確認定位> --reason <範圍說明>`：由使用者確認本次必需決策，不以全清單作一刀切門檻。首場至少確認 viewpoint、style、boundaries、near_goal；其他設定依本場需要加入。
- `planning-finalize --project <目錄> --source-ref <實際訊息定位>`：要完成企劃任務時，依目前企劃版本產生並登錄 `project-planning` 配方的三項必要交付；不呼叫模型、不記錄交接、不結案，也不提交 canon。`canon-snapshot.json` 由設定管理員（`canon-steward`）登錄，只綁定目前狀態帳本的 SHA-256 與版本，`facts` 為空：企劃決策不是正式設定。`planning-contract.json` 與可閱讀的企劃報告 `planning-report.md`（依已確認、試用中、候選、延後／未決、已撤回、已退回分節，列出值、授權定位與理由）由故事設計師（`story-architect`）登錄。
  - 內容只照企劃紀錄整理，不由 AI 補寫：`scope.summary` 取已批准或動態授權的 `scope`（篇幅與交付尺度）值，尚未決定時寫「作者保留」；每個企劃決策列為一筆 `candidates`，編號是設定鍵（底線改成連字號，例如 `near-goal`），`status_seen` 照記錄的狀態（`pending` 記為 `unresolved`，`rejected` 記為 `withdrawn`，報告保留原狀態），本場必要決策在 `role_in_scope` 另註明；狀態為 `pending` 或 `candidate` 的決策另列為 `pending_decisions`（選項是記錄的值，`blocks` 為空陣列，因為就緒時本場必要項都已決定）；企劃問題清單沒有對應項目的 `operating_engine`、`variable_state`、`follow_up_obligations` 一律寫「作者保留」；`affected_tabs` 為空陣列；`source_refs` 列出本次指示定位、企劃版本檔、啟動指示、必要清單確認定位與各核准／動態決策的授權定位。專案已宣告作者來源（`authorSources`）時，`candidates` 只收設定主檔條目並與主檔狀態核對，企劃決策不列入，結果的 `warnings` 與報告會說明。
  - 先前登錄的企劃契約（含 `--prior-contract` 引用的舊任務企劃契約）中保留的欄位：企劃記錄了作者決定的定位（核准／動態決策的授權定位，或保存該值時的 `--source-ref`）時記入 `author_resolutions`，否則照舊寫「作者保留」，並在結果的 `author_reserved.kept_from_earlier_records` 與 `warnings` 列出；無法延續的欄位（例如大綱單元的欄位）以 `PLANNING_BLOCKED` 拒絕，不寫入任何檔案。企劃契約的保留欄位只在場景明示引用該契約時阻擋生成，不影響企劃任務結案。
  - 須先通過 `planning-status` 的就緒判定（使用者已確認本場必要清單、必要項都已批准或動態授權、企劃處於 ACTIVE），否則以 `PLANNING_BLOCKED`「企劃尚未就緒，不產生結案交付」列出缺項拒絕；任一交付不能登錄時（例如同一個作者決定定位被用在不同的值，`AUTHOR_DECISION_CHANGED`），寫入前就整批拒絕。同一企劃版本與相同 `--source-ref` 重跑是冪等，不改檔案與帳本（記錄結案交接後或結案後重跑也一樣）；企劃更新或換用其他定位後重跑，交付各登錄新修訂（修訂號 `planning-v<企劃版本>-<內容 SHA-256 前 12 碼>`，內容不變的交付在同一企劃版本內維持原修訂），舊修訂的雜湊留在帳本歷程。交付路徑已有未登錄、內容不同的檔案時不覆寫，以 `PLANNING_BLOCKED` 拒絕；中斷遺留、內容相同的檔案會直接登錄。
  - 較早技能版本建立的企劃任務，簡報綁定舊版配方：`planning-finalize` 以 `INVALID_TASK_BRIEF` 說明須以新的任務代號重新規劃，不寫入任何檔案；企劃查詢、保存與首場交接照常。
- `pause-task --project <目錄> --task PLAN --mode setting-room --task-revision planning-1 --reason <原因>`；恢復用相同參數的 `resume-task`（不含 reason），再呼叫 planning-status。既有恢復 manifest 核對失敗時停止，不重建假歷史。
- `planning-scene --project <目錄> --scene-task <新任務> --notes <助理準備的檔案>`：只接受真正零章節／版本零專案；帳本不存在或不是 Studio 格式、帳本已有歷史、章回資料夾不存在、章回資料夾不是空的，會分別回報原因。notes 在專案內，含 `planning_version`、實際創作指示 `source_ref`、使用者看過並確認的既有 schema `story_contract`。契約由助理準備，包含時空、視角知識邊界、場景作用、起始條件、阻力、變化、結尾效果與禁區；不含正文。建立場景任務前先核對「作者保留」與作者排除的來源：場景契約或文風契約仍有作者保留欄位、文風契約的作者決定紀錄格式錯誤或不完整、核准決策的值是作者保留、任一企劃決策的值以其他寫法提到作者保留（格式不正確的標記）、明示引用的企劃契約仍有保留欄位或不符合所屬任務的作者保留紀錄，或引用了作者排除的來源時，直接拒絕且不建立任務，作者決定後重新交接即可。

所有命令的入口為 `python -B runtime/studio/main.py`，應用層有同名能力。首場交接會建立既有 scene-drafting 任務、空且綁定初始帳本的 canon 切片、generation-request，並真的呼叫 prepare-generation。使用者指示與必要設定未確認時，不可建立此交接。傳回 generation_request 可交給既有宿主；本工具不呼叫模型、不註冊 draft、不提交 canon、不產生真人案例。研究可為空，不假設研究庫已完成。

### 企劃任務何時完成

企劃任務可以長期保持進行中（ACTIVE）：企劃查詢、保存、必要清單與首場交接都不需要結案，`planning-finalize` 之後也能繼續修改企劃，再產生新修訂。要結案時依序執行：`planning-finalize`；由總導演（`director`）記錄 `status` 為 `completed`、`to_role` 為 `null` 的交接（`record-handoff`；MCP `register_handoff`）；`complete-task`。記錄結案交接後（READY_TO_COMPLETE）企劃不能再修改，要繼續修改先記錄一筆 `status` 為 `ready` 的新交接，讓任務回到 ACTIVE；結案（COMPLETED）後不能再修改，也不能交接首場，要繼續規劃請以新的任務代號重新規劃（可用 `--prior-contract` 引用本任務的企劃契約，帶入作者保留紀錄）。這些情形下 `planning-set` 與 `planning-status` 依實際狀態說明原因（暫停、阻塞、待結案或已結案）。

生成前再次核對企劃版本；後來撤回、修改或暫停企劃，舊場景請求會被阻擋。重新確認後使用新場景任務交接，保留原任務供追蹤，不覆寫。已有正文或狀態變更的專案使用既有場景／feedback／狀態流程，不可重置成零作品。中途失敗遺留未登錄檔案時先核對恢復，不自動刪除或掩蓋。

## 研究依據與適用限制

已核對本 repo 的 project-planning／scene-drafting 配方、專案摘要／世界／人物／大綱模板，以及 source-derived 的 reader-feedback-and-serial-planning、character-psychology-and-relationships、action-and-progression-systems。其來源定位記錄於同目錄 resource-library.manifest.json 與根目錄 SOURCE-PROVENANCE.json。這些既有材料標示 candidate-only：可支援提問，不能推導為全書實讀、獨立研究或真人成效。

本次只補一份作者的一手文章：[Sanderson’s First Law](https://www.brandonsanderson.com/blogs/blog/sandersons-first-law)，2026-10-14 查閱，定位 Introduction、The Law、Soft Magic、Hard Magic。**文本觀察：**作者把方法稱作個人有效的指南，並區分以神秘感及以可理解規則服務故事的方式。**本專案的設計建議：**力量／資源體系列為選用；當角色靠它解決問題時，討論讀者已知範圍與限制。這是由作者經驗推導的候選提問，不是普遍定律、平台要求或經實證的品質保證。不要求所有小說都有魔法、規則表或相同節奏。


## 入口版本與「接受」的區別

先確認宿主載入的是包含本文件與 planning-* 的新版 checkout／核心包。技能名稱相同不代表已同步；只有對話技能、既無本機 CLI 也未配置可用 MCP 服務的宿主，不得聲稱已保存或恢復實體帳本；已配置 MCP 服務者可透過對應工具保存與恢復帳本。規劃入口共用 CLI／StudioApplication／MCP；MCP 工具名稱與 CLI 的連字號形式不同，見下表。

使用者確認設定時，助理才將該值保存為 approved／dynamic；使用者修正時新增版本並核對受影響場景。這與「接受正文」不同：正文接受需要實際候選稿及宿主保存的真實回饋，走既有 host-execution 流程；由助理自己下指令的宿主沒有這一層紀錄，接受只體現在章節檔與收尾說明（見 [第一次使用與接續](first-session.md)）。沒有稿件時可完成企劃保存與修正，不能建立正文接受案例或品質證據。


## 最小可開寫設定與滾動深化

「先定」只指本場實際依賴的視角、文風、界線、目標及因果條件；不是先把全書人物表、世界百科與細綱填滿。已定用 approved，可調整且已獲授權的目前方向用 dynamic，尚待探索用 pending／candidate；選用項若不適用，保存「本階段不適用」及理由，保持 pending 且不列為本場必要項，不用虛構值填空。研究真實性、時間線與角色知情差按本場需要記在 world／viewpoint／foreshadowing 等欄位；未知就保留待查，不憑模型記憶補成事實。

不同作者有不同規劃方式；[Writing Excuses 的 pre-writing 討論](https://writingexcuses.com/writing-excuses-8-22-pre-writing-with-e-j-patten/)容許由人物與聲音探索逐步深化，[視角問答](https://writingexcuses.com/12-9-qa-on-viewpoint/)呈現多種視角選擇。這只支持方法可選，不構成本輪試寫、付費生成或固定改稿輪數的授權。改動已出現的設定先列出影響範圍，經確認後保留歷史並更新依賴；不要把新想法偷偷當成既有事實。


## MCP 企劃入口

啟動本機服務 `python -B runtime/mcp/server.py`，完成 MCP initialize／notifications/initialized 後使用 tools/list／tools/call。宿主需已配置此 stdio server；程式新增工具不等於任意雲端宿主已連上服務。

| MCP 工具 | 必要參數 | 對應 CLI |
| --- | --- | --- |
| `planning_start` | `project`、`source_ref` | `planning-start` |
| `planning_status` | `project` | `planning-status` |
| `planning_set` | `project`、`base_version`、`key`、`value`、`reason` | `planning-set` |
| `planning_require` | `project`、`base_version`、`keys`、`source_ref`、`reason` | `planning-require` |
| `planning_scene` | `project`、`scene_task`、`notes` | `planning-scene` |
| `planning_finalize` | `project`、`source_ref` | `planning-finalize` |

所有工具可選 task，預設 PLAN。start 可選 title／language 與 prior_contract（字串，重新規劃時引用舊任務的企劃契約，規則同 `--prior-contract`）；set 可選 status（預設 candidate）、source_ref 與 replace（以不同的值取代既有值時設為 true），approved／dynamic 仍須真實使用者確認定位。require 的 keys 是設定鍵陣列。scene 的 notes 是外部專案內助理準備的檔案路徑，沿用同一契約與路徑驗證，不接受任意外部檔案。finalize 的 source_ref 是產生結案交付的實際使用者指示定位，規則同 `planning-finalize`。

暫停與恢復沿用 pause_task／resume_task，企劃任務使用 mode=setting-room、task_revision=planning-1。planning_status 唯讀；set／require／scene 是寫入且不宣稱冪等，遇到斷線先讀狀態，不盲目重送；finalize 是寫入，同一企劃版本與相同 source_ref 重送是冪等。工具只操作本機資料，不呼叫付費模型；接受設定不等於接受正文、提交 canon 或簽發讀者驗收。


## 設定集欄位對照與最小保存方式

沿用既有企劃及外部專案模板，不建立第二套設定集權威。下表是可選填寫提示；目前企劃值為有界文字，細項不具有自動依賴解析能力。

| 設定集項目 | 既有企劃鍵／產物 | 保存與回訪 |
| --- | --- | --- |
| 專案識別、版本、批准日期 | 專案設定、企劃版本鏈、任務帳本 | 日期及批准來源保存於外部專案，不複製他作紀錄 |
| 讀者、閱讀期待、題材 | `positioning`、`genre`、`core_appeal` | 平台未定不阻擋私人規劃 |
| 起點、人物目標、利害、策略 | `protagonist`、`conflict`；人物模板 | 只補當前行動者，群像可用共同事件及首段焦點 |
| 雙向關係、聲音、知情、最後出場 | `relationships`、`viewpoint`；人物模板與正文定位 | 區分已知、誤信、隱瞞；人工回訪未出場人物 |
| 世界、制度、能力、成本、例外 | `world`、`resources`、`hard_settings`、`dynamic_settings`；世界模板 | 列成立條件、承擔者、恢復及累積；神祕不必補成硬規則 |
| 因果節點、選擇、後續依賴 | `main_arc`、`conflict`；全書／篇章模板 | 保存前因、後果與受影響節點；依賴由助理逐項核對 |
| 伏筆、意象、誤導與回應 | `foreshadowing`；伏筆模板 | 區分計畫與已寫證據；改作意象需記理由，不強迫所有細節回收 |
| 人稱、時態、距離、切換與聲音 | `viewpoint`、`style`；文風契約 | 來源風格只是參考，只有使用者採用才形成約定 |
| 節奏、停留、篇幅與內容界線 | `rhythm`、`scope`、`boundaries`；場景契約 | 篇幅按本次授權；固定爆點、短句等不是通用標準 |
| 近程、中程、遠程及未知 | `near_goal`、`main_arc`、`deferred`；篇章／全書模板 | 近期細化、遠期多案；延後項記回訪觸發點 |
| 正文批准、自由補充範圍 | 場景交接指示、任務權限、場景 `prose_constraints` | 設定批准不等於正文、公開或覆寫授權；沿用仍有效的明示指示 |
| 已寫事實及修訂影響 | 正文定位、正式狀態、版本鏈、既有回饋流程 | 列原值、新值、理由、正文／節點／伏筆影響與人工回訪結果 |
| 開寫檢查與待決清單 | `planning_status`、`planning_scene`、生成預檢 | 機器驗證結構及版本，助理仍須核對語義矛盾 |
| 平台及來源查核 | 下方可選查核卡 | 與創作設定分開，不把歷史要求套成現行限制 |

### 狀態與批准對照

| 使用者用語 | 既有狀態／紀錄 | 效力 |
| --- | --- | --- |
| 已批准 | `approved`＋實際來源 | 當前版本已確認；修改保留歷史並重新核對授權 |
| 暫定、已同意先試用 | `dynamic`＋實際來源 | 可調整方向，仍受授權範圍約束 |
| 暫定但尚未批准 | `candidate` | 不得當成已確認決策 |
| 待確認、待決、延後 | `pending`＋理由及回訪條件 | 列為本場必要項時阻擋；其餘可延後 |
| 可選、不適用 | 不列本場必要項；需要記錄時用 `pending`＋理由 | 「可選」是適用性，不另造批准狀態 |
| 退回、撤回 | `rejected`／`withdrawn` | 保留舊版，不再帶入生效設定 |
| 已寫入正文 | 另存接受正文位置及版本 | 連續性證據，不是永遠不可修改，也不是新批准狀態 |

### 就緒回報及安靜場景

`planning_status` 與首場交接共用同一必要清單判斷：四項既有最低欄位須由使用者確認列入，且所有本場必要值皆為 `approved`／`dynamic`，企劃處於有效狀態。系統不自動加入或批准任何項目。

`readiness_report` 回報「需確認」及具體缺項；必要項已就緒且仍有明列延後項時回報「部分可開寫」，其餘為「可開寫」。後兩者只表示目前必要清單的規劃就緒，仍須正文指示、有效場景契約及首場預檢。部分可開寫不表示可略過本場必要項，也不證明延後項與本場沒有語義依賴；助理須人工確認。它不要求其餘十九項或整部作品都填滿。

安靜、休息、氣氛與探索場景沿用既有契約，不要求反派、激烈衝突、反轉或不可逆變化。`obstacles` 記實際限制；沒有主動阻力時可明寫「無主動阻力，本場停留於已批准的觀察範圍」，不虛構事件。`expected_change` 可記注意力、情緒餘波、理解或待探索問題；若刻意維持狀態，明寫維持什麼及停留目的。`ending_effect` 可是餘韻、暫停或開放感，不必爆點。這些是欄位填寫方式，不放寬授權、知情或連續性驗證。

修訂時在既有新版本的理由記錄「受影響正文／節點／伏筆、需回訪項、處理決定」。未能判斷就列未知，不宣稱自動找齊矛盾。當前版本綁定採保守策略：企劃更新後舊首場交接失效，重新確認並交接；不在本輪新增依賴圖系統。

### 可選平台查核卡與來源分級

平台未定可整段省略。卡片保存在外部專案；未核實項不得變成硬限制。

| 欄位 | 填寫內容 |
| --- | --- |
| 平台／站點／活動 | 精確對象，不以集團名稱代替實際站點 |
| 主題 | 格式、分類、內容、字數、資格、權利或其他 |
| 官方定位 | 官方網址、頁面標題及段落定位 |
| 日期 | 頁面發布／更新日期、查核日期；未知明記待查 |
| 適用範圍 | 當年活動、現行站點、特定帳戶資格或不適用 |
| 本作影響與狀態 | 已確認／待核／不適用；採用與否及使用者決定 |

- A 類：已核對且目前適用的官方規則，只支持其明確範圍；保留日期與定位。
- B 類：作者本人或訪談的創作經驗，只支持可選方法，不是普遍文學定律。
- C 類：課程目錄、功能導覽、歷史活動或未完整核實內容，只支持已讀範圍；歷史規則不代表現行規則。
- 待核入口：只有網址或名稱，未核實內容，不授予規則效力。

設定集所述 Writing Excuses 訪談與 Sanderson 方法屬 B 類；番茄課程目錄、POPO 功能導覽與鏡文學 2019 年活動屬 C 類；閱文幫助中心屬待核入口。本次整合只沿用這些來源邊界，不宣稱重新查核網頁、觀看課程或確認現行投稿限制。既有作者文章引用也不能轉為強制章法。投稿前再核對最新且適用的官方條款；不因平台未知阻擋私人草稿。

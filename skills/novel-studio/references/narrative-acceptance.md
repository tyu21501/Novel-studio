# 敘事狀態、局部修訂與比較驗收

本機可選工程介面，不新增角色、技法或發布核准權。固定來源為 repository 的 `runtime/studio/`；精簡提示技能沒有 Python runtime 時，僅保留流程說明，不能宣稱已執行。十九個技法不會隨此功能自動啟用。

## 狀態與場景

沿用現有 project_state 的 canon、knowledge、deadlines、promises、foreshadowing domains，以 `narrative/<kind>/<stable-id>` 保存事件。人物用穩定 ID，不按顯示姓名合併。world_fact、desire、scene、knowledge、belief、utterance、reader_info、pending、timeline、promise、foreshadowing 分開；說話不推導信念，缺少認知是未知，不是 false。不確定的自然語言只保存 pending，等待設定管理員判斷，不由工具推成世界事實。

每筆有章序、故事邏輯時鐘、外部檔案 SHA-256 及行範圍；證據只證明位元組和定位，不證明語義正確、作者核准或來源可信。`narrative-plan` 驗證候選，輸出既有核心接受的 changes 和候選帳本，**不寫入正式設定**。director 依現有 task-brief 權限及 canon-steward 核准路由處理正式更新；CLI、角色欄位及自行填寫的 approval 不提供新權限。

事件 ID 不可就地改歷史，回退刪除後仍不得復用；事實、信念或欲望變化新增事件 ID。一般更新須對應本次章序，刪除只允許有精確版本證據的回退。同時點同主體／述詞世界事實及同人物／命題信念不得重複。承諾、伏筆可以後繼時點更新，但承諾內容、種植場景與承諾 ID 不可偷換，回收必須有實際場景；到期不會自動完成。scene 要有同人物欲望、選擇、代價與已有因果；時間檢查拒絕因果循環，線性敘事不是強制格式。

`narrative-query` 同時限制讀到的章序與事件時間；倒敘不引入後來認知，事實和信念按時點選最新事件。正文前置遇到 typed keys 時，請求需有 `narrative_context={chapter,story_time,actor}`；拒絕未來、他人的私有認知和讀者專屬資訊。世界事實是作者支援資訊，不表示人物知道它，揭露語義仍須遵守 story-contract。舊請求沒有 typed keys 時維持原介面。

`narrative-impact` 沿明示參照找跨章重審範圍，不自動修稿。`narrative-restore-plan` 以新版本恢復選定 typed 狀態，保留歷史；它不恢復正文。要連同正文、契約、完整帳本一起恢復，必須使用 checkpoint。

## 最小修訂與撤銷

自然度診斷維持 opt-in 與 advisory，不使用 AI 偵測分數、禁詞、固定外來文風或強制結局。`revision-stage` 只接受 ACTIVE、line-copy-edit 且 modify_prose=true 的既有任務；編輯報告必須登錄並綁定相同稿件 revision/hash。`novel.project.json` 的 `writingContract` 仍有「作者保留」欄位或作者決定紀錄不完整時，action=stage 以 `REVISION_CANDIDATE_REFUSED` 拒絕（veto 仍可用），規則見 [角色路由](routing.md)。每個補丁須位於 finding 的 `path:L起行-L末行` 內，互不重疊；保留未授權行及行界。source 不改寫，結果在任務內另存為候選。舊編輯／讀者證據不適用新 hash，仍須走現有審查。

action=veto 不夾帶補丁，保存 veto.json 並回傳 VETOED；同一任務內被否決的位元組不能藉換候選版號或巢狀 task ID 繞過，既有定稿 gate 也拒絕被否決的候選。重新授權需新的已授權任務／契約，不把否決誤標為測試失敗。相同候選版與同內容可重送，不同內容拒絕。中斷後可能留下完整但未登錄候選目錄；重送會核對全部位元組再登錄，不能把它當正式接受。正式原稿及 canon 不受候選 staging 影響。撤銷候選可回到原來源；完整作品回復用 checkpoint，禁止直接覆蓋目前作品。

## 私有備份與恢復

checkpoint-create 依 `novel.project.json`、project paths（包括接入時沿用的作者 `STYLE_CONTRACT.md`）、`.studio`、`.studio-work` 備份實際位元組，排除 checkpoints、操作鎖、Git 與快取；這些路徑以外的設定主檔與作者筆記不在備份內。拒絕連結、特殊檔案、超限、已知秘密格式、同 ID 衝突及來源漂移；上限單檔 32 MiB、總計 512 MiB、50000 檔。這是容量限制，不是已證明的整部 1100 萬字負載能力。備份沒有加密，留在外部專案的私人本機目錄，不上傳。

checkpoint-create 與任務寫入共用專案合作鎖，拒絕執行中寫入及殘留鎖，不自行接管。此為合作式 writer barrier，不是對惡意同 OS 行程的隔離。checkpoint-restore 以有界串流驗證 ZIP 成員集合、壓縮格式、大小、hash 和所有祖先路徑後，以原子 no-replace 公開至倉庫外的新目錄；平台能力不足即拒絕。拒絕既有目的地；損壞／越界不留下半套公開專案。恢復不授予 finalization，宿主仍需重新驗證 task/recovery/Reader QA 信任。綁定 state version/hash 的 canon-snapshot 在狀態變更後失效，需重新建立及驗收；未綁定的舊格式不冒充新增的保證。既有 finalized export 繼續使用原受信定稿匯出流程；本機 checkpoint 不代替發布驗收。

## 跨章比較

comparative-study schema 凍結基線 commit/config、單一候選 change_id、假設、同一原稿檔案、三版本完整故事弧正文／逐章狀態及人工修訂來源。每弧至少三章，包含欲望／選擇／代價、甲誤信乙知道讀者揭露、時間、先種植後回收的定位。完整弧是否在文學上成立仍需人判斷，不能靠 complete_arc=true 保證。

study-prepare 保存主持人 private 對照和獨立 reviewers 檔，按種子亂序，每組版本在評審間平衡左右。reviewers 不含已知版本標籤、來源路徑及證據 metadata；主持人須檢查正文／狀態是否仍洩露條件。不要將 private 檔交給評審。選擇含 left/right/tie/both_bad/abstain，評分保存五軸錨點、具體章／行問題、評審分歧。JSON 結構不是獨立人類身分證明。

主要指標是「各弧候選偏好比例的平均」：tie=0.5，both_bad=0，abstain 不計；先按弧平均，避免把同弧多位評審當更多獨立故事。分歧率是存在不一致選擇的弧比例，不冒充一致性統計推論。人工參照的三組比較與逐軸評分全部保留，不輸出品質總分。

thresholds=null 是合法的準備狀態；正式假設驗收須由主持人事先填明樣本、有效評審數、偏好、分歧、最大案例數、token 和耗時停止條件。report 必須符合已保存的 canonical prepared 全物件；pair ID 綁定 spec，跨規格票不可復用。各章驗完整 typed 歷史、同專案與歷史前綴，使用單次有界讀取的相同 bytes 驗 hash。不可看完結果再改門檻；同 ID 內容不符拒絕。測試裡的門檻只測分支，不是建議的文學門檻。無真人評分時 human_evaluation=NOT_RUN；工程 fixture 永不提供品質證據。真人紀錄也標為 caller-recorded，獨立身分與盲讀流程需另驗。

measure-revision 以 before/after 位元組 hash 綁定字元增刪量；只有 origin=human 才記 human_edit_codepoints，並非按鍵數。用量和耗時各分 observed/estimated/unavailable，未知為 null；每版本的實際 token、耗時、回退次數與證據收據不足，假設不能 PASS。費用沒有帳單不換算。超出預先成本上限可使本輪 FAIL 並停止，負結果可以拒絕候選，不無限重試。即使 supplied-sample hypothesis=PASS，quality_improvement_claimed 仍為 false，不自動訓練、採用或發布。

所有入口見 `python -B runtime/studio/main.py --help`。完整開發規格與測試命令在維護倉庫的開發文件（宿主安裝包與可攜核心不附）；可攜核心不保證包含開發測試與 2000 章負載腳本。

## 可選 delta 候選儲存（容量覆核增量）

`narrative-journal --project <external> --journal .studio-work/<private-path> --action init|append|query|impact|restore` 沿用同一 Studio 入口及 typed 驗證規則。這是私有候選儲存 codec；不修改正式 `stateLedger`、不自動遷移或授予 canon 核准權。沒有安全 no-follow／dir_fd 與 no-replace 目錄能力時明確拒絕；本輪實測平台為 Linux。

init 保存完整 canonical base JSON（含原始 metadata 與非 typed 資料），另綁定實際 config 與正式來源檔的原始 bytes SHA-256。兩種 hash 不混稱：base_sha256 驗保存的 canonical base；source_state_sha256 驗原始正式檔。create／reopen 都驗來源為 base 的完整歷史前綴；正式來源或 config 漂移便拒絕沿用舊候選。

每筆不可變增量包含 `version`、`chapter`、`parent_sha256`、`reason`、`changes`、`restore_version`；`changes` 僅有 `kind`、`id`、`value`，而 `value=null` 只限精確回退。`HEAD` 綁定標頭雜湊及最後一筆完整增量。

追加命令 `append` 的 JSON 欄位與 `narrative-plan` 相同，但 `base_sha256` 指向日誌目前的 **`HEAD` 雜湊**，不是舊版全帳本的 JSON 摘要。初始化與追加命令（`init`／`append`）回傳 `CANDIDATE_ONLY`、`version`、`head_sha256`；同請求在目前 `HEAD` 可冪等重送，其他過期版本與同版衝突均拒絕。

回復命令 `restore` 需明示 `--version`、`--chapter`、`--base-version`、`--base-sha256`、`--reason`，不接受額外條目。

共享 validate_entries 驗所有新事件及受 mutable promise／hook 影響的既存依賴；重開由完整 hash 鏈與來源重新建立索引，不信任持久化快取。所有歷史證據（包括已回退事件）繼續驗證。Linux kernel 通知只用於決定哪些已驗證檔案需重新 stat/hash；通知遺失、overflow、目錄移動等拒絕快取並要求完整重開，沒有通知能力則完整掃描 metadata。metadata 或身份改變時重新 hash，未知不推為事實。

候選寫入、原子 HEAD 切換及暫存清理使用已開啟的 no-follow dir_fd；不確定發布不清除可能已完整發布的資料，須重開核對。拒絕交易不污染已提交索引；失敗遺留的完整未引用 object 不當已提交狀態，且計入實際磁碟額度。穩定儲存（含 orphan）上限 16 MiB／8192 檔、每 delta 1 MiB；交易暫存最多另有一筆 delta 與 HEAD，仍受單筆與程序資源上限。未執行斷電／檔案系統持久性驗證，檔案 fsync、進程故障及重啟測試不是斷電保證。

詳細前後量測與負結果見維護倉庫的開發文件（宿主安裝包與可攜核心不附）。合成事件、私有候選容量或恢復均不代表真人、文學品質、真稿，亦不代表正式 legacy 格式已通過同負載。

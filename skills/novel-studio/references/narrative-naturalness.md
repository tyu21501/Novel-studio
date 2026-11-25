# 敘事自然度診斷

本參考只提供**候選、預設非阻塞的編輯診斷**。它不判定作者身分、不推測文字是否由模型產生，也不輸出 AI 機率、品質總分、漂移比例或自動重寫門檻。所有結論都必須回到目前專案／任務契約、已接受正文與可定位文本證據。任意 `--policy`、JSON 欄位、布林值或角色宣稱都不能提供阻擋權；只有宿主驗證並綁定目前 `task-brief.json` 的修訂版／SHA-256，且 `constraints.hard` 以 `blocking-rule:<rule-id>` 完全相符地明示採用時，對應 observed rule 才可能成為發布門檻。

本流程吸收 Sepia 的分層檢查構想，但已依 Novel Studio 的單一入口、授權、正式設定與研究完整性規則重新表述。整合來源固定在 Sepia PR #7 的 head commit（其後已合併），PR #8 只作已關閉、未合併的有界評估設計參考；PR #10 的操作 wrapper 只用於確認路由邊界，未被匯入。上游合併不代表這些機制已在本系統完成驗證或證明有效。Sepia 的啟動檔、工作流、模型指紋、英文禁詞、人工偵測分數與固定百分比門檻均未啟用。來源與轉換紀錄見 [整合 manifest](portable-evidence/sepia-integration.manifest.json)。

2026-08-31 再檢視 Sepia v0.4.0：PR #15 新增實驗性 voice-skill composition，PR #18 只改安裝文件，當時 PR #19 亦只新增簡中 README。PR #7 的十個核心 reference blob 均未改變，入口 `SKILL.md` 則因新介面與安裝說明改版。本倉庫保留原本固定來源與 clean-room 產物，不匯入 voice-skill、第二技能入口或通用安裝路徑；此決策與精確 commit／tree 見整合 manifest 的 `latestUpstreamReview`。

2026-10-21 的按需補充見 [Sepia 方法補充](optional/sepia/DIAGNOSTICS.md)。它僅對 v0.12.4 的五項方法及明列來源勘誤提供較新的採用判斷；不改下列工具、證據包或阻擋契約。原整合 manifest 與早期版本說明保留為歷史證據，不是最新版本宣稱。涉及 Echoes 指標、固定配額或自動作家風格時，以新補充的「不採用與勘誤」為準，不能從上游原文重新啟用這些推論。

## 何時載入

- 使用者明確要求檢查「模板腔」、「機械感」、「敘事自然度」、「去 AI 味」或同義問題。
- 編輯已找到具體閱讀功能損失，且需要區分它位於敘事架構、篇章推進或字句層。
- 劇情架構師收到已舉證的結構 finding，需要提出候選修復方案。

不得因一般寫作任務自動套用本流程，也不得把「不像統計上的常見人類文本」等同於作品有缺陷。

## 診斷順序

依問題深度由內向外檢查；「先看深層」是診斷順序，不是未經授權便重寫結構的許可。

1. **敘事架構**：檢查主題解釋、因果鏈、結局收束、揭露時機、情緒呈現與角色關係是否在目前故事功能中過度單一或整齊。
2. **篇章推進**：逐段記錄隱含問題（QUD），查看問題序列是否只按簡報、解釋、後果、反思前進；另檢查中段是否只執行開頭已能預測的結果。
3. **表層文字**：最後才檢查重複解釋、語域錯位、慣用句群與節奏；判準是作品聲音及文風契約，不是跨作品禁詞表。

若深層沒有具體功能損失，不得為了「更像人」刻意增加支線、時間跳接、第四牆、真實專名、開放式結局、瑕疵或不規則句法。

## 證據包

可在本機執行：

```bash
python -B scripts/anti_ai_style_validator.py /external/project/chapter.md --json
```

輸出的 `structural_discourse` 只整理：

- 具行號的段首短句，供編輯建立 outline／QUD；
- 開頭、中段、結尾三區的段落長度及對話分布觀察；
- 引語出現在整段、段尾或段中的位置資料；
- 最後三段中已存在的公式化收尾訊號；
- 必須由編輯逐項判斷的語義問題。

工具不會從上述資料自動推論作者身分或缺陷。為保留現有 API 語意，非空的正文行當作段落單位，Markdown 標題與分隔線不計；每份輸出以 `input_sha256` 綁定候選稿。少於三段時，結構軸標為 `NOT_APPLICABLE`；三區質地需至少九段，引語位置觀察需至少八筆，否則各自標為 `NOT_APPLICABLE`。數值只描述樣本，不產生 aggregate score。

即時證據包最多保留 24 個段首、每區 8 個行定位、8 個引語範例與 12 個結尾訊號，每段短引不超過 80 字；工具不持久化輸出。呼叫端不得把私人正文或完整診斷輸出提交到本 Agent 倉庫。若任務需要跨中斷保存結果，必須由編輯正規化為 `.studio-work/<task-id>/narrative-evidence.json`：持久化版本只保留候選稿 revision／SHA-256、editor context、行範圍、功能損失、限制與 policy binding，不保存短引或正文。使用 `runtime/studio/main.py validate-narrative-evidence` 驗證後，再以 `record-artifact --kind narrative-evidence --role editor --context-id <editor-context>` 登錄。

## 編輯協議

1. 先鎖定候選稿修訂版、專案契約、文風契約、故事契約與審稿授權。
2. 一次檢查一個語義軸；每個 observed finding 都要在即時審查脈絡中有行號或其他穩定定位、短引文及具體功能損失；持久化 `narrative-evidence.json` 只保存行定位與功能損失，不保存短引。
3. 無適用情境時記 `n/a`；證據不足時記 `insufficient-evidence`；不要把缺少某種「人類特徵」本身列為問題。
4. 將 finding 映射到既有 `editorial-report.json`：使用 `structure`、`pacing`、`prose` 或 `dialogue` 類別，並填寫原因、最小修復及重跑範圍。
5. 嚴重度由對目前契約與閱讀功能的影響決定，不由「像 AI」程度決定。預設為 `note`／`minor`；只有可證的實質功能損失才能提高。
6. `developmental-review` 僅產生診斷。局部文字修復需要 `line-copy-edit` 授權；改變事件、動機、揭露順序或結局效果時，退回總導演改走劇情架構師與場景寫手路由。
7. 修訂後只重跑受影響的語義軸與文本範圍，並檢查是否出現過度修正。

## 阻擋契約綁定

Standalone CLI 的 `--policy` 只調整診斷設定，輸出必須標為 `UNVERIFIED_POLICY_ADVISORY` 且離開碼不能因 finding 變成失敗。若宿主要讓特定 rule 成為門檻，必須先從可信任務帳本核對 `task-brief.json` 的路徑、目前修訂版與 SHA-256，再透過程式化 host verifier 建立綁定；policy 檔本身不得攜帶 `verified=true` 等自我授權欄位。

持久化時，`narrative-evidence.json` 的 `policy_binding.status` 只有 `UNVERIFIED_STANDALONE` 與 `VERIFIED_TASK_CONTRACT`。後者必須指向目前 canonical task brief，且每個 `blocking_rule_ids` 都要在 `constraints.hard` 找到精確的 `blocking-rule:<rule-id>`。Ledger 會重新計算 task brief 與候選稿雜湊；任一位元組、修訂版、editor context 或規則綁定漂移都會拒絕登錄。

## 白名單與過度修正

以下情況不能單獨成為 finding：正確文法、正式語氣、單一慣用詞、固定類型容器、引號內對白／文中檔案、使用者已接受的語言習慣、刻意封閉場景、線性敘事、完整結局或均勻段落。

若修復只是把觀察到的傾向機械地反轉，也要記為過度修正。例如無功能地打亂時間、強塞支線、刻意破壞文法、硬插真實品牌、把每個結局切成懸而未決，或要求所有段落長短不同。過度修正只能是 advisory，不能被新的公式合理化。

## 語言與證據限制

- Sepia 已有中文校準；這不等於其改寫規則已在臺灣繁中長篇驗證成效，也不能直接轉為禁詞或量化門檻。此為本輪已審核文獻修正，不更新上方固定版本的歷史上游盤點日期。
- 模型版本指紋會快速過期，只能作研究假說；不得從指紋反推某段正文的生成模型。
- 外部研究摘要先是候選支援。若要升格為通用知識，仍須依 [研究層級](portable-evidence/research-tiers.md) 與 [知識晉升](portable-evidence/knowledge-promotion.md) 完成原始來源、跨作品、反例與交易門檻。
- Google Drive 小說來源只可在受控研究流程中提供反例與適用範圍；原文、來源位元組與可逆摘錄不得進入 Git。
- 只有取得研究來源資料夾的正式作品 ID 與 R3 章節證據後，才能在有界樣本內檢驗某個敘事假說並形成描述；未通過 R4 的跨作品、反例與語義審查前，不得稱為已驗證的通用主張，一律保持候選。

## 角色分工

- `director`：決定是否載入本流程、主要模式與改寫權限。
- `research-analyst`：核驗外部研究、語言適用性及反例，不寫正文。
- `editor`：建立具證據的診斷並決定最小修復層級。
- `story-architect`：只處理已路由的結構候選，不把診斷偏好寫成硬性 story contract。
- `scene-writer`：只在明確授權及核准故事契約內執行結構性改寫。
- `canon-steward`：阻止為「自然度」改動正式設定、人物知識或已接受正文。
- `reader-qa`：只依隔離閱讀結果判定發布，不把本診斷包冒充真人盲讀。

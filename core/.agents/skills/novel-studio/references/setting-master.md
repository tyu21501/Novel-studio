# 設定主檔：讀入、登錄與查詢

作者自己的設定主檔（`novel.project.json` 的 `authorSources.settingMaster`）是唯一的主檔。系統只讀取、讀入與核對，不改寫、不移動、不刪除，也不在主檔以外另建一份「正式設定」去覆蓋它。讀入結果與登錄紀錄只含條目標題、主檔的狀態原文、行號與雜湊，不含其他正文；作者排除的頁籤只回報編號與行號。

這些指令需要 Repository Mode 或本機核心包；只有技能包或提示詞時沒有這些指令，不得假稱已讀入或已登錄（見 [可攜模式](portable-mode.md)）。專案接入與作者來源設定見 [零作品啟動與設定清單](zero-project-planning.md) 的接入段落。

## 作者來源設定

`authorSources` 由 `novel_agents.py adopt`（接入既有資料夾）或 `novel_agents.py author-sources`（更新）寫入，兩者都先預覽、經同意才寫入。以下是合成示例：

```json
"authorSources": {
  "readOnly": true,
  "settingMaster": "MASTER.md",
  "tabs": [{"code": "T1", "heading": "測試頁甲"}, {"code": "T2", "heading": "測試頁乙"}, {"code": "X9", "heading": "排除測試頁"}],
  "excluded": [{"path": "MASTER.md", "tab": "X9", "reason": "作者排除", "decisionRef": "<同意紀錄的定位>"}],
  "roundSize": 10,
  "statusNotes": []
}
```

- `readOnly` 必須是 `true`。每個頁籤的 `heading` 必須與主檔中唯一一行一級標題（`# ` 開頭）完全相同（原文沒有相符時，改比對兩邊去除粗體標記 `**` 與反斜線跳脫後的文字，所以 Google 文件匯出的 `# **01｜標題**` 可宣告為 `01｜標題`），並依主檔由上而下宣告；頁籤範圍從它的標題行到下一個頁籤標題的前一行，最後一個到檔尾。第一個頁籤之前是前言。沒有宣告頁籤時，整份主檔視為一個未命名頁籤（查詢時用 `_` 代表）。
- `excluded` 可排除整個檔案、整個資料夾或主檔的某個頁籤。系統不從排除範圍取任何設定：不讀條目內容、不讀表格，只記編號與行號，用於提醒與引用檢查。
- `roundSize` 是每輪預期的條目數（預設 10），只用於提醒，確認後即可登錄。
- `statusNotes` 只能延伸狀態備註清單；含狀態或決定用語的備註會被拒絕。
- 命令列以 `--setting-master <主檔>`、`--tab CODE@LINE`（存成該行一級標題的全文）或 `--tab CODE=HEADING`（依主檔順序重複）、`--exclude <檔案或資料夾>` 或 `--exclude <主檔#頁籤>` 宣告；`--exclude` 必須同時有 `--exclude-reason <理由>`（套用到本次每個排除項），缺少時以 `ADOPT_INPUT_INVALID：排除來源須以 --exclude-reason 說明理由` 拒絕且不寫入。MCP `project_adopt`／`project_author_sources` 對應 `tabs`、`excluded` 與 `exclude_reason`。
- 作者來源設定有任何問題時（例如設定主檔寫成絕對路徑、頁籤標題對不上主檔），`status` 列為警告，而引用檢查（包括沒有提到主檔的引用）、三種契約的登錄、工作台的 `project_text_read`、工作台帶檔案路徑的工具（`validate_artifact`、`start_task`、`register_handoff`、`verify_recovery`、`planning_scene`、`record_artifact` 等）與敘事證據一律拒絕（`AUTHOR_SOURCES_INVALID`），直到以 `author-sources` 修正。設定主檔與作者排除的來源本來就不交給工作台模型讀取；上述帶檔案路徑的工具指到這些檔案時同樣拒絕，因為驗證訊息可能帶出檔案的鍵名與值。

## 主檔寫法（合成示例）

```markdown
# 測試頁甲

## 901｜佔位甲子〔候選，尚未採用〕

合成內文。

| 項目 | 內容 | 採用狀態 |
| :--- | :--- | :--- |
| 項目甲／901 | 合成 | 候選901 |
| 項目乙 | 合成 | 試用中 |

# 合成索引｜901–910

901｜佔位甲子〔候選；詳見T1頁〕
```

- **條目**：二級標題 `## <編號>｜<標題>`，可在結尾加 `〔狀態〕` 標記。編號是數字、單一大寫字母，或 `ITEM-01` 這類「大寫字母-兩到三位數字」。另接受舊式一級標題 `# 候選 <單一大寫字母>｜<標題>`。`## ` 條目的內容區段從標題行到下一個條目標題、近似條目標題（見下一項）或下一個一級標題的前一行（中間的非編號二級小節也算在內）；舊式 `# 候選 X｜` 條目的內容區段則一律到下一個一級標題的前一行，其後的 `## ` 條目與近似條目標題都還在它的區段內（那些條目另有自己的區段）。讀入結果會列出行範圍，內容雜湊只涵蓋這個範圍。
- **近似條目標題**：看起來像條目標題、卻不符上述寫法的一、二級標題不讀成條目，而是需確認的 `ENTRY_HEADING_NEAR_MISS`（附行號），包括：編號後有直線字元但寫法不對（例如 `## 904|…`、`## 903 ｜…`、`##  902｜…`、`## ９０６｜…`、`## shop-07｜…`、`## ITEM-1｜…`、行首空白、`︱` 等形似直線或不可見字元）；舊式寫法的變形（`# 候選E｜…`、`# 候選 e｜…`、`# 候選　E｜…`、`# 候選 Ｅ｜…`、`## 候選 E｜…` 等，只限單一字母）；以及以編號開頭、編號後不是「｜」、行尾卻有可判定狀態標記的標題（例如 `## 905：…〔已確認〕`、`## 905、…〔已確認〕`、`## 905 …〔已確認〕`；`## 75–84 …` 這類範圍標題不算）。近似條目標題結束前一個 `## ` 條目的內容區段，不把它的內容或〔狀態〕併入；在舊式條目之後時，此行仍在舊式條目的區段內，訊息會說明。沒有宣告頁籤時，像 `# 01｜…` 這種一級標題也會列出，訊息提示若是頁籤請以 `novel_agents.py author-sources` 宣告。以編號開頭的三級以下標題（例如 `### 905｜…`）屬於所在條目的內容，只計數。宣告為頁籤的一級標題與作者排除的範圍不檢查。
- **狀態標記**：條目標題結尾只有最後一個〔…〕是標記；標題結尾若還留著另一個可判定的狀態標記（例如 `## 905｜…〔候選〕〔已確認〕`），兩者都算證據，不一致時是證據衝突（`STATUS_CONFLICT`）。
- **編號寫法**：比對編號時不計前導零：`0153` 與 `153`、`ITEM-001` 與 `ITEM-01` 是同一編號，兩種寫法同時出現是重複定義（`DUPLICATE_DEFINITION`）。分類列引用的編號與索引行也照這個規則對到條目：引用 `0153` 的分類列是條目 `153` 的證據；索引行寫 `0153｜…` 而條目寫 `## 153｜…` 時，照常核對標題與頁籤，寫法不同另列需確認的 `INDEX_TITLE_MISMATCH`（原始值第一項為 `id-spelling`），不是 `INDEX_WITHOUT_DETAIL`。`--key` 仍須寫主檔中的原寫法（找不到時會提示寫法不同的同一編號）；輪次以數值比對，條目與索引一致補零的 `0901–0910` 也能交叉核對，索引寫法與條目不同時另列在 `ROUND_MEMBERS_MISMATCH` 的 `index_spelling_differs`。
- **索引行與輪次**：標題恰好含一個 `AAA–BBB`（EN DASH）範圍、底下有 `<編號>｜<標題>〔…〕` 索引行的段落是一個輪次；沒有索引行的範圍標題只列為範圍段落，不當輪次。索引標題、頁籤指引（`詳見T1頁`、`框架見T1頁`）會與條目核對。
- **分類列**：頁籤內表頭有一欄恰好叫「採用狀態」的表格，每列成為一個分類列，鍵是 `<頁籤>/<第一欄>`。第一欄結尾的 `／<編號清單>` 與狀態欄內的 `候選<編號清單>` 會當成該列引用的條目。一列最多讀入 1,000 個不重複的引用編號（範圍展開後計算）；超過時其後的編號不讀入，另列需確認的 `ROW_SHAPE`（原始值第一項為 `citation-overflow`）。引用到沒有條目的編號時，`ROW_CITES_UNKNOWN_ID` 的原始值最多列 100 個編號，再附總數。

## 3.x 段落格式（合成示例）

3.0 起的主檔改成章節加段落、由 Google 文件匯出成 Markdown 的寫法。系統逐份判定格式，`setting-scan` 的 `format` 列出結果：`3.x-sections`（3.x 段落）、`2.x-entries`（上一節的編號條目）或 `mixed`（兩種混用）。

```markdown
# **《佔位書名》合成設定集（佔位版 3.0）**

# **00｜合成總覽表**

| 章節 | 摘要 | 狀態 |
| :---- | :---- | :---- |
| 01｜佔位甲章 | 合成 | 正式 |

# **01｜佔位甲章**

# **一、佔位甲一【正式】**

合成內文。

# **二、佔位甲二【正式／試用】**

合成內文。

# **二十、佔位補充（v9.1）**

合成補充內文。
```

- **判定**：比對前先去除標題的 Markdown 粗體與強調標記（未跳脫的 `*`、`**`，以及 `__`）與反斜線跳脫（`\*` 是字元 `*`）；刪除線 `~~` 不去除。作者排除的範圍以外有「中文數字、標題【正式】」（或【試用】、【正式／試用】）的一、二級標題，而且沒有任何 2.x 條目標題（`## 編號｜…`、`# 候選 X｜…`）時是 3.x 段落格式；範圍外兩種標題都沒有（例如排除了全部頁籤）時，依排除範圍內的標題判定，排除的項目照樣只記鍵與行號。兩種都有時是 `mixed`：整份主檔不讀入（`parsed: false`），列出全域錯誤 `MASTER_FORMAT_MIXED`，登錄與查詢一律拒絕，請作者統一成一種格式。其他主檔照 2.x 規則讀入，與先前相同。
- **章節與設定項目**：一級標題 `NN｜標題`（一到三位數字加最多一個英文字母，例如 `01`、`15B`）是章節。每個「中文數字、標題」的一、二級標題是一個設定項目：鍵是「章節代號/中文數字」（例如 `01/一`、`19/二十`），頁籤是所在章節的代號，標題是去除狀態標記後的文字；第一個章節標題之前的項目以 `_` 代表章節。內容區段從標題行到下一個同級或更高級標題的前一行，內容雜湊只涵蓋這個範圍（與 2.x 相同）。同一章節內的中文數字重複是 `DUPLICATE_DEFINITION`。總覽表的「狀態」欄不是「採用狀態」，不當成狀態證據；表頭有「採用狀態」的表格照樣讀成分類列，分類列鍵與設定項目的鍵相同時是 `ROW_KEY_DUPLICATE`。2.x 的索引行、輪次與範圍段落在 3.x 主檔不讀入。
- **狀態**：只看標題結尾最後一個【…】。這是 3.x 專用的對照，2.x 狀態文法不變；正式、試用不是 2.x 狀態詞。標題結尾若還有另一個可判定的標記（`…【試用】【正式】`），兩者不一致時是 `STATUS_CONFLICT`。

| 標記 | 系統狀態 | 問題 |
| --- | --- | --- |
| 【正式】 | `approved` | 無 |
| 【試用】 | `dynamic` | 無 |
| 【正式／試用】（分隔符號或順序不同也算） | 狀態為空（`status_state: mixed`） | 需確認 `SECTION_STATUS_MIXED`：由作者決定改成正式或試用，系統不猜測 |
| 沒有標記（例如 `二十、…（v9.1）` 的補充段落） | 狀態為空（`absent`） | 警告 `SECTION_ADDENDUM` |
| 【作者保留】 | 不判定（`reserved`） | 無 |
| 其他寫法 | 狀態為空（`ambiguous`） | 警告 `STATUS_AMBIGUOUS` |

- **補充段落**：主檔後面的補充（例如標著版本號的「二十、…（v9.1）」）比前面同主題的段落新。系統不自動合併，不以補充覆蓋前面的設定，也不替補充決定狀態；請作者核對後把結論寫回對應段落，或替補充加上狀態標記。
- **頁籤**：頁籤標題可宣告成去除粗體與跳脫後的文字（`--tab 01=01｜佔位甲章`），或用 `--tab 01@<行號>`。章節標題的 `NN` 就是自然的頁籤代號，請照章節代號宣告；有宣告頁籤時，設定項目的章節代號與所在頁籤代號不同（例如漏宣告一個章節）是需確認的 `TAB_SPAN_SUSPECT`。作者排除的頁籤照常運作：範圍內的設定項目只記鍵與行號，以 `--key` 選取時以 `EXCLUDED_SOURCE_REFERENCE` 拒絕。
- **近似標題**：像章節或設定項目、卻不符上述寫法的一、二級標題（例如 `# **01|…**`、`# **三，…【試用】**`、`# ~~三、…【試用】~~`、`# **…［試用］**`）不讀入，而是需確認的 `ENTRY_HEADING_NEAR_MISS`；它的鍵是本來會有的鍵與同一章節的全部設定項目（都沒有時是全域問題，每次登錄都要確認）。三級以下只計數。
- **登錄與查詢**：`setting-register` 用 `--key 01/一`（可重複）或 `--baseline`，收據、串鏈與計畫規則與 2.x 相同。3.x 沒有數字編號的輪次，`setting-register --round` 與 `setting-search --round` 都以 `SETTING_ROUND_NOT_APPLICABLE` 拒絕。`setting-history --key 01/一` 與 `setting-search`（`--tab 01`、`--status`、`--text`、`--similar-to`）照常；`setting-scan` 另列 `sections`（章節代號、行號與是否排除，不含標題）。

## 固定狀態對照

以下是 2.x 編號條目、索引行與分類列的狀態文法；3.x 段落格式的狀態見上一節。狀態文字去除頭尾空白後，必須符合「狀態詞＋（候選才可接的編號清單）＋（分隔符號＋固定備註）*」才會判定；分隔符號是 `／`、`，`、`；`、`、`，以及條目標記裡常用的全形直線 `｜`（例如〔試用中｜2.4拍板〕；半形 `|` 不算，因為它是表格欄位分隔）。

| 主檔寫法 | 系統狀態 | 說明 |
| --- | --- | --- |
| 已確認 | `approved` | 已確認的設定 |
| 沿用接受 | `approved`，`carried_over: true` | 視同已確認；主檔沒寫來源輪次時，預覽、登錄歷程與查詢列出 `carried_from: null` 與 `carried_note`「主檔未載明來源輪次」（只在輸出，不寫入收據） |
| 試用中 | `dynamic` | 符合且可調整 |
| 候選 | `candidate` | 尚未採用 |
| 已撤回 | `withdrawn` | 接「取代」時另標 `superseded: true` |
| 作者保留 | 不判定（`reserved`） | 等作者決定 |

固定備註只有：尚未採用、細項暫緩、取代（只接在已撤回後）、`詳見<頁籤>頁`、`框架見<頁籤>頁`、`<版本號>修訂`、`<版本號>拍板`／`<版本號>重規劃拍板`（作者版本紀錄的決定，只接在已確認、沿用接受、試用中或已撤回後；候選本來就未決定，〔候選｜2.4拍板〕仍是未判定），以及專案 `statusNotes`。其他寫法（例如待定、待選、未定或混合多個狀態的儲存格）一律是「未判定」，列為警告並附原文與行號，不會被對應成 `pending` 或任何狀態。

一個條目的證據包括它自己的標記、索引行標記與引用它的分類列：明確證據一致時採用該狀態；互相矛盾時是證據衝突（狀態為空，須作者決定）；有明確狀態但另有無法判定的分類列時保留明確狀態並提醒；只有無法判定的證據時為未判定；完全沒有時為缺狀態。

「作者保留」在主檔狀態只寫「作者保留」或「作者保留：說明」，系統視為尚未決定；契約的作者保留規則另見 [故事設計師](roles/story-architect.md) 與 [企劃契約](../contracts/planning-contract.schema.json)，文風契約的作者決定紀錄（`writingContract.authorResolutions`）見 [零作品啟動與設定清單](zero-project-planning.md)。

登錄的狀態目前不投入正文生成。`approved` 對應硬性設定、`dynamic` 對應可調整設定，只是文件上的對照；生成仍只依任務契約、企劃決策與正式狀態。

## 企劃契約的候選

企劃契約（`planning-contract.json`）登錄時會和主檔核對：

- `candidates[].id` 須用主檔的原寫法（與 `--key` 相同）；主檔沒有這個寫法、只有寫法不同的同一編號（例如主檔寫 `153`、候選寫 `0153`）時，以 `INVALID_PLANNING_CONTRACT`「候選編號在主檔沒有相同寫法的條目：<編號>；主檔有寫法不同的同一編號：<寫法>」拒絕。`status_seen` 須等於主檔目前的判定，照 `setting-search` 的 `results[].status` 或 `setting-history --key <編號>` 的 `current.record.status` 抄寫；`setting-scan` 只有計數，不列各鍵狀態。
- 以下情形寫 `unresolved`：狀態為空（未判定、證據衝突、缺狀態或作者保留）、`setting-search` 的 `issue_codes` 有 `DUPLICATE_DEFINITION`（`setting-history` 的 `current.state` 是 `duplicate`，例如 `0153` 與 `153` 並存）、鍵含 `/`，或主檔沒有這個編號。3.x 設定項目的鍵含 `/`（例如 `01/一`），目前不能寫成 `candidates[].id`。
- 不要抄登錄收據的舊值：主檔改過狀態後，舊值以 `INVALID_PLANNING_CONTRACT`「候選狀態與主檔不符：<編號> 主檔為 <目前狀態>」拒絕。也不要自行升格狀態。
- 只在作者排除的頁籤出現的寫法，不論 `status_seen` 寫什麼都以 `EXCLUDED_SOURCE_REFERENCE`「候選只在作者排除的頁籤，系統不從排除頁籤取設定：<編號>」拒絕（排除頁籤外另有不同寫法的同一編號時也一樣）；編號不計前導零，所以只在排除頁籤定義的 `904` 也擋下寫成 `0904` 的候選。
- 有宣告頁籤時，`affected_tabs` 只能列已宣告、未排除的頁籤代號。

## 引用定位與作者排除的來源

登錄的 `--source-ref`、`adopt`／`author-sources` 的同意定位、企劃決策與生成請求的授權定位、三種契約的來源欄位與作者決定、`writingContract.authorResolutions` 的 `source_ref` 與任務簡報的輸入參照都會經過同一個引用檢查。檢查前先做 NFKC 正規化，並移除零寬空格、BOM、軟連字號、組合字形連接符、異體字選擇符、韓文填充字等看不見的字元（Unicode Cf 類與其餘預設可忽略字元）；百分比編碼最多解開三層，解開後的寫法也一併檢查，解開三層後仍是編碼的引用以 `INVALID_SOURCE_REFERENCE`「引用的百分比編碼層數過多，無法核對」拒絕。任何兩個字母以上的前綴（`project:`、`artifact:`、`user:` …，連續多個也一樣）都先去掉，一個字母的前綴視為磁碟代號；前綴後接 `//` 的是網址（`file://` 除外，仍當成檔案路徑）。去掉前綴後，`#` 之前沒有空白的部分是一個「定位」，有空白就是一般文字。主檔或排除檔的檔名本身含空白或 `#`（例如 `Setting Bible.md`、`設定#2.md`，或專案資料夾路徑含空白時的絕對路徑）時，定位開頭的這個檔名整段算路徑，可加引號或括號：`project:Setting Bible.md#T1`、`"Setting Bible.md"#T1` 都是定位。比對檔名時 `。`、`｡` 當成 `.`（`MASTER。md` 就是 `MASTER.md`）。主檔含作者排除的頁籤時：

- 拒絕（作者排除）：`project:MASTER.md#X9`、`artifact:MASTER.md#X9`、`MASTER.md#X9頁`、`MASTER.md@<雜湊>#x9`、排除頁籤的一級標題文字、排除頁籤內的條目編號、與排除範圍重疊的行號（`MASTER.md:L52`、`MASTER.md#L50-L57`），以及全形、大小寫、百分比編碼、反斜線、`~/` 開頭或專案外絕對路徑的同義寫法。片段列出多項時每一項都檢查：以 `、，,；;+&#/\:|§` 或空白分項，每項結尾的「頁」與括號可省略，只要有一項落在排除範圍就拒絕（`MASTER.md#T1、X9`、`MASTER.md#901、904`、`MASTER.md#T1 L51-L57`、`MASTER.md#T1/904`）；整段與一級標題文字相同時也逐項檢查，標題文字不會遮蔽排除的代號或編號；標題文字的比對同樣去除粗體標記與反斜線跳脫（主檔的標題與引用裡的寫法兩邊都去除），所以未排除的頁面若與排除頁籤的標題去除粗體後同名（`# 附錄` 與 `# **附錄**`，不論哪一個被排除），只寫標題文字的引用（`附錄` 或 `**附錄**`）分不出指哪一頁，一律拒絕，請改用頁籤代號或行號引用未排除的那一頁；只以空白隔開的幾項連起來是排除的代號或編號時也拒絕（`MASTER.md#X 9`）。條目範圍寫成 `901–910`、`901-910`、`901~910` 或 `901至910`，範圍內任何條目（不計前導零）在排除範圍就拒絕（`MASTER.md#903–904`）；範圍的一端本身是排除的頁籤或條目時，不論範圍是否有效都拒絕。片段前沒有檔名、或只有括號引號的定位（`#X9`、`user:（#X9）`、`「#X9」`）指向排除範圍也拒絕。主檔或整檔排除的檔案放在子資料夾時，只寫檔名或路徑的結尾幾段（`MASTER.md#X9`；主檔在 `a/b/MASTER.md` 時的 `b/MASTER.md#X9`）也視同那個檔案；排除資料夾內的檔案只寫檔名或結尾幾段（`archive/old.md` 的 `old.md`）也一樣；除非專案中正好在那個路徑另有一般檔案（大小寫依檔案系統判斷：分大小寫的檔案系統上，根目錄的 `master.md` 不是 `MASTER.md`）。以硬連結或符號連結指向主檔或排除檔的其他路徑（`alias.md#X9`）視同那個檔案；工作台的 `project_text_read` 與敘事證據也依檔案身分拒絕這些路徑，工作台另拒絕與主檔位元組完全相同的複本。整檔排除的檔案或資料夾不論寫成定位或寫在文字裡（`user:見excluded-notes.md`）都拒絕；只要引用裡出現該名稱就算：前後緊接英文字母或數字、前面緊接 `.`，或後面接 `.` 再接其他字元的是另一個較長的名稱（`excluded-notes.md.bak`、`archived`）；`-`、`_`、`~` 與全形 `－`、`＿`、`～` 緊接名稱時仍算該名稱（`user:見excluded-notes.md－舊版`）。所以排除的資料夾若叫 `archive` 這類常見字，`user:see the archive notes` 也會被擋。
- 拒絕（無法判定）：只寫 `project:MASTER.md` 而沒有頁籤、條目或行號；片段中有任何一項對不到頁籤、條目、行號或一級標題（`MASTER.md#T1 決定`、`MASTER.md#T1、不存在`）；以及在一般文字、網址或第二個定位裡提到主檔，例如 `user:依 MASTER.md#901 決定`、`user:依MASTER.md#X9決定`、`https://example.invalid/MASTER.md#X9`、`MASTER.md/X9`、`MASTER.md（X9）`。主檔名稱前後緊接 `-`、`_`、`~`（含全形）也算提到主檔（`user:依MASTER.md－X9決定`、`project:MASTER.md-X9`），除非專案中正好有這個名稱的另一個檔案，而且寫成單一定位。這類引用請改寫成單一定位「主檔路徑#頁籤／條目／行號」，例如 `project:MASTER.md#T1`，不要把主檔寫在文字裡。條目範圍的兩端須是主檔中實際存在、同一種形式（數字、單一大寫字母或 `ITEM-01` 這類寫法）的條目編號，最多 1000 個；兩端不存在、形式不同、前大後小、超過 1000 個或用其他連接號的範圍（`MASTER.md#901–999`、`MASTER.md#901—903`）以「條目範圍請逐一列出（例如 #901、902、903）或改用行號」拒絕。
- 可用：`project:MASTER.md#T1`、`MASTER.md#901`、`MASTER.md#T1/901`、`MASTER.md#T1頁`、`MASTER.md#T1、T2`、`MASTER.md#901–903`、範圍外的行號、另一個資料夾下的同名檔（`sub/MASTER.md`）或更長的檔名（`MASTER.md.bak`），以及沒有提到主檔或排除檔案的引用（例如只描述對話紀錄的 `user:作者口頭確認`）與網址。主檔沒有排除頁籤時，引用主檔不受限制。
- 檢查不到的寫法（剩餘風險）：片段前接著其他文字（`user:見#X9`、`user:依 #X9 決定`）或不加 `#` 只寫頁籤代號（`user:依X9決定`）的一般文字只檢查檔名，不解讀片段；西里爾或希臘字母等外形相似的字（`МАSTER.md`）是另一個、不存在的檔名；主檔的另存複本不是同一個檔案，引用它不受限制（工作台只擋位元組完全相同的複本）；以其他檔名連結到主檔、又寫在一般文字裡的引用（`user:依 alias.md#X9 決定`）不檢查。排除資料夾最多核對 4096 個項目、16 層：超過時，只寫資料夾內檔名的引用只依已核對的部分判斷，有其他硬連結或經過連結的檔案則一律視為排除。

## 指令

以下命令從倉庫或本機核心包根目錄執行，`<專案>` 換成倉庫外的小說專案：

```bash
python -B runtime/studio/main.py --json setting-scan --project <專案>
python -B runtime/studio/main.py --json setting-register --project <專案> --round 901–910
python -B runtime/studio/main.py --json setting-register --project <專案> --round 901–910 --acknowledge <issue_id>
python -B runtime/studio/main.py --json setting-register --project <專案> --round 901–910 --acknowledge <issue_id> \
  --write --source-ref user:<實際指示的定位> --reason <理由> --expected-plan-sha256 <預覽的 plan_sha256>
python -B runtime/studio/main.py --json setting-history --project <專案> --key 905
python -B runtime/studio/main.py --json setting-search --project <專案> --status candidate --similar-to <標題>
```

- `setting-scan`（唯讀）：各家族、頁籤與狀態判定的計數、全部問題（含嚴重度與行號）、未讀入的寫法、頁籤與排除範圍，以及登錄摘要（序號與 HEAD 狀態；`project_write_lock_present` 表示專案寫入鎖 `.studio/operation-locks/project.lock` 是否存在，存在時另列警告 `PROJECT_WRITE_LOCK_PRESENT`）。計數 `entries_by_status`／`rows_by_status` 以狀態值為鍵，狀態未判定（null）的條目與分類列記在 `unresolved`（與 `setting-search --status unresolved` 相同）；`entries_by_state`／`rows_by_state` 以狀態判定為鍵（3.x 的【正式／試用】記在 `mixed`）。`format` 是主檔格式（`2.x-entries`、`3.x-sections` 或 `mixed`，見 3.x 段落格式一節）；`sections` 是 3.x 章節標題的代號與行號。
- `setting-register`：用 `--round AAA–BBB`、`--key`（可重複）或 `--baseline`（全部條目與分類列）三擇一。預設只預覽：列出要記錄的條目、每個鍵和上次登錄的差異（新登錄、無變更、變更欄位、狀態變更是否倒退）、相關問題、需確認的問題（`required_acknowledgements`，尚未確認的列在 `missing_acknowledgements`）與 `plan_sha256`。預覽成功不代表可以寫入：還有錯誤或未確認的問題時 `write_possible` 為 `false`，例如一輪的項數與 `roundSize` 不同時要先確認 `ROUND_SIZE`。`--round` 只選編號落在範圍內的條目，並與附索引的輪次標題交叉核對；3.x 段落格式的主檔沒有輪次，`--round` 以 `SETTING_ROUND_NOT_APPLICABLE` 拒絕。預覽也回報收據大小：`receipt_bytes_estimate` 是不含來源定位與理由的收據位元組數，`receipt_text_budget_bytes` 是 `--source-ref` 與 `--reason` 還能用的位元組數；收據會超過上限時 `write_possible` 為 `false`，請分成較小的選取範圍登錄。專案寫入鎖存在時，預覽同樣列出 `project_write_lock_present` 與 `PROJECT_WRITE_LOCK_PRESENT`（不計入 `plan_sha256`、不寫入收據，也不改變 `write_possible`，因為執行中的寫入也持有同一個鎖）；鎖還在時寫入會以 `PROJECT_WRITE_LOCKED` 拒絕。
- `setting-history`（唯讀）：一個鍵的每筆登錄（序號、主檔雜湊前綴、狀態、狀態原文、條目標題、頁籤、內容雜湊前綴、該鍵確認過的問題）、目前主檔狀態與自上次登錄後是否變更。
- `setting-search`（唯讀）：`--text`、`--tab`、`--status`（含 `unresolved`）、`--round` 可組合；`--similar-to` 列出正規化後相同或雙字組相近（Jaccard ≥ 0.5，前 5 名）的條目標題，只是提示；`--include-registered` 一併列出只存在於登錄紀錄、主檔已找不到的鍵。標題相似度（含掃描的 `NEAR_DUPLICATE_TITLE`）只看正規化後的前 200 個字；掃描的相近標題配對另有計算上限，超過時 `duplicate_check.near_duplicate_pairs_truncated` 為 `true`。

宿主 MCP 有同名的 `setting_scan`、`setting_register`（`write` 預設 `false`）、`setting_history` 與 `setting_search`。工作台（託管模型）只有三個唯讀工具與只能預覽的 `setting_register`，沒有寫入參數；確認與寫入只由宿主執行，作者的決定不由模型代為確認。

## 問題與確認

| 嚴重度 | 效果 | 代碼 |
| --- | --- | --- |
| 錯誤 `error` | 全域的錯誤阻擋所有登錄；其他錯誤阻擋選到相關鍵的登錄；不能以確認略過 | `TAB_HEADING_NOT_FOUND`、`TAB_ORDER`、`TAB_CODE_DUPLICATE`、`EXCLUDED_TAB_UNDECLARED`、`MASTER_UNREADABLE`、`AUTHOR_SOURCES_INVALID`（作者來源設定的其他問題，全域）、`DUPLICATE_DEFINITION`、`ROW_KEY_DUPLICATE`、`INDEX_WITHOUT_DETAIL`、`DETAIL_ONLY_IN_EXCLUDED`、`ROUND_HEADING_DUPLICATE`、`SETTING_REGISTRY_TAMPERED`、`MASTER_FORMAT_MIXED`（3.x 與 2.x 標題混用，全域） |
| 需確認 `ack` | 寫入前須以 `--acknowledge <issue_id>` 逐一確認；全域的每次登錄都要確認 | `STATUS_CONFLICT`、`DUPLICATE_TITLE`、`ENTRY_HEADING_NEAR_MISS`、`INDEX_TITLE_MISMATCH`、`INDEX_TAB_MISMATCH`、`ROW_SHAPE`、`TAB_SPAN_SUSPECT`、`STATUS_TABLE_HEADER`、`ROUND_SIZE`、`ROUND_INDEX_MISSING`、`ROUND_MEMBERS_MISMATCH`、`STATUS_TRANSITION`、`REGISTERED_IDENTITY_CHANGED`、`REGISTERED_KEY_MISSING`、`SECTION_STATUS_MIXED` |
| 警告 `warn` | 只列出，不決定任何事；狀態未判定的鍵以空狀態登錄 | `STATUS_AMBIGUOUS`、`STATUS_ABSENT`、`STATUS_MIXED_EVIDENCE`、`NEAR_DUPLICATE_TITLE`、`ROW_CITES_UNKNOWN_ID`、`NAV_CODE_UNDECLARED`、`REFERENCES_EXCLUDED_TAB`、`REGISTERED_BLOCK_CHANGED`、`EXCLUDED_SINCE_REGISTRATION`、`REGISTRY_HEAD_BEHIND`、`PROJECT_WRITE_LOCK_PRESENT`、`BOM_PRESENT`、`SECTION_ADDENDUM` |

- 一次登錄的相關問題是：全域問題、鍵與選取範圍有交集的問題，以及所選輪次的問題。近似條目標題（`ENTRY_HEADING_NEAR_MISS`）的鍵是它的編號與前一條目（3.x 主檔是它本來的鍵與同一章節的全部設定項目）；`--baseline` 一律列入，`--round` 也列入編號落在範圍內的。
- 問題代號 `issue_id` 是 `<代碼>:<範圍>:<雜湊前 8 碼>`，雜湊涵蓋代碼、鍵、行號與原始值；證據改變時代號也會改變，舊的確認不會沿用到新的證據。
- 和上次登錄比較：狀態改變是 `STATUS_TRANSITION`（由已確認退回候選、已撤回又恢復等標示為倒退），標題或頁籤改變是 `REGISTERED_IDENTITY_CHANGED`，基準登錄時已登錄的鍵在主檔消失是 `REGISTERED_KEY_MISSING`，只有內容區段改變是 `REGISTERED_BLOCK_CHANGED`（警告）。
- 每個選到的鍵的狀態、狀態判定、狀態原文、沿用與取代旗標、條目標題、頁籤與內容雜湊都和最近一次登錄相同時，回報「無變更」且不寫入；只有行號移動不算變更。

## 登錄紀錄

- 位置：專案的 `.studio/setting-registry/`，不在任何任務工作區，不經 `record-artifact` 或工作台保存。每次寫入一筆不可變收據 `NNNNNN.json`（自 `000001` 連號），再更新 `HEAD.json`（序號與最後一筆收據的 SHA-256）。
- 收據含主檔路徑、SHA-256 與位元組數、作者來源設定的雜湊、選取範圍、每個鍵的紀錄、確認與警告的問題代號、`plan_sha256`、`source_ref`、理由，以及 `acknowledgement_evidence: caller-recorded-not-independent-human-verification`。收據以精簡、鍵排序的 JSON 寫入，結尾一個換行，整份不得超過 1,900,000 位元組；超過時請分成較小的選取範圍登錄。
- `plan_sha256` 涵蓋主檔雜湊、作者來源設定雜湊、選取範圍、要記錄的紀錄、差異、全部相關問題、確認清單與登錄紀錄的最新序號；不含 `source_ref`、理由與寫入鎖提示 `PROJECT_WRITE_LOCK_PRESENT`。加入或移除 `--acknowledge` 會產生新的 `plan_sha256`，須重新預覽。寫入時在專案寫入鎖下重新計算，不一致就拒絕。
- 每次讀取與寫入前都驗證整條紀錄：檔名序號連續、位元組是系統寫入的精確格式、欄位符合封閉格式、每筆的 `previous_sha256` 等於前一筆收據的 SHA-256，且 HEAD 對到最後一筆。HEAD 只落後一筆、而那筆收據正確串鏈時，視為已登錄（`REGISTRY_HEAD_BEHIND`）；下次寫入會先修復 HEAD 再公開新收據，HEAD 無法修復時拒絕寫入（`SETTING_REGISTRY_IO`，不寫新收據），所以 HEAD 不會因系統自己的寫入落後兩筆。上次寫入若是被強制中斷（例如程序被結束），專案寫入鎖 `.studio/operation-locks/project.lock` 會留下，下次寫入以 `PROJECT_WRITE_LOCKED` 拒絕，系統不自行接管：`setting-scan` 與預覽會列出 `PROJECT_WRITE_LOCK_PRESENT`，請先確認沒有執行中的寫入，再依殘留鎖程序（倉庫的 `docs/PORTABLE-INSTALLATION.md`）處理：先備份並檢查帳本與最後收據，再由本機管理者移除該鎖。其他不符都是 `SETTING_REGISTRY_TAMPERED`，會點名出問題的檔案（`previous_sha256` 對不上時，前一筆與這一筆都點名，前一筆也不算已驗證），寫入一律拒絕，查詢只採用已驗證的前段紀錄。中斷寫入留下的暫存檔（`.NNNNNN.json.<亂數>.tmp` 與 `.HEAD.json.<亂數>.tmp`）不採用、只計數，不會讓紀錄被判為受損；作業系統的 `.DS_Store`、`Thumbs.db`、`desktop.ini` 會被忽略。
- 收據先寫入暫存檔並 fsync，再以不覆寫的 rename 公開；檔案系統不支援時改以硬連結公開同一個暫存檔（`publish_method` 為 `hard-link`），中斷時最多留下暫存檔。只有連硬連結也不支援時才直接以獨占建立寫入收據（`exclusive-create`）；這條路徑若在寫入中途被強制中斷，可能留下不完整的收據而被判為 `SETTING_REGISTRY_TAMPERED`，須從備份恢復。
- 紀錄受損時，可從專案備份取回原檔（checkpoint 涵蓋 `.studio`；`checkpoint-restore` 只恢復到新的資料夾）；系統不自動修復，也不覆寫既有收據。

## 不讀入的寫法

下列寫法只計數、不讀入，`setting-scan` 的 `not_imported` 會列出數量：試用編號行（`試用 01｜…`）、`C97｜`／`P98｜`／`W99｜`／`I96｜` 這類行、`1．` 開頭的替代方案行、以狀態詞開頭的散文段落、沒有「採用狀態」欄的表格（例如決策紀錄表）、表頭近似「採用狀態」的表格、複合狀態欄（例如「原狀態／補筆」）、前言表格、範圍段落外的編號行、排除範圍、近似條目標題的一、二級標題（`near_miss_entry_headings`，另列為需確認的問題，不再重複計入狀態詞段落）與以編號開頭的三級以下標題（`id_like_subheadings`）。需要讓系統讀入時，請作者改成上面的條目、索引或分類列寫法。

## 殘餘風險

- 有檔案權限的宿主仍可改寫收據、HEAD、`task-state.json`、`.studio/adoption.json` 或 `novel.project.json`；收據鏈只用來偵測意外損壞或改動，不是防竄改的證明。
- 同意定位、確認、來源定位、理由與作者決定都是呼叫端記錄，不是獨立的人工驗證。
- 以 `author-sources` 編輯 `novel.project.json` 會改變作者來源設定的雜湊與 `novel.project.json` 的 SHA-256：登錄計畫須重新預覽，綁定舊設定的交換封包與收據須重新建立。
- 登錄的狀態目前不投入正文生成；`approved`／`dynamic` 與硬性／可調整設定的對應只是文件說明。
- 沒有以 `prior-contract` 或其他輸入參照引用舊契約的新任務沒有作者保留的記憶；引用時只帶入同種契約的紀錄。企劃契約的保留欄位只在場景明示引用時阻擋生成。
- 技能更新後，宿主須重新建立工作台 profile。

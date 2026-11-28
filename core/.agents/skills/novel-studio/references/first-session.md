# 第一次使用與接續

本文件給助理照著做：帶還沒有專案的使用者走完第一次對話、接入已有的小說資料夾、寫下一場，以及隔天回來接續。全程由助理代為操作，使用者只用平常的話回答；不要求使用者閱讀或輸入指令、JSON 或雜湊。對使用者說話時，專案資料夾叫「小說資料夾」；每一章寫完後記下的那份記事叫「連續性紀錄」（做法見 [連續性紀錄](continuity-record.md)）。狀態帳本（`.studio/PROJECT_STATE.json`）是另一個東西：這份流程不更新它，對使用者不必提，使用者問起時叫它「正式狀態帳本」。設定欄位、狀態與企劃規則見 [零作品啟動與設定清單](zero-project-planning.md)，這裡不重述。

先依 [本機核心接入](local-core.md) 的「先判斷是哪一種情況」決定怎麼執行。本文件的步驟與順序在各種情況都相同，指令以接上本機核心時的寫法為準；沒有核心也沒有工具時，只在對話裡進行，並明說沒有保存。

先看使用者屬於哪一種，再跳到對應的小節：

| 使用者的情況 | 小節 |
| --- | --- |
| 還沒有專案（例如只說「我想寫小說」） | 第一次使用 |
| 已有自己的小說資料夾 | 已有小說資料夾 |
| 之前建過專案，回來說「繼續」 | 回來接續 |
| 專案的 `chapters/` 已有章節，要寫新的一場 | 下一場 |

以下指令裡，`<工作室>` 代表 `<Python> -X utf8 -B "<核心根目錄>/runtime/studio/main.py"`，`<專案工具>` 代表 `<Python> -X utf8 -B "<核心根目錄>/.agents/skills/novel-studio/scripts/novel_agents.py"`；`<專案資料夾>` 一律是絕對路徑。引號規則見本機核心接入的「指令怎麼寫」：預設用半形雙引號；文字含 `$`、反引號或反斜線時，那個參數改用單引號。

## 來源定位怎麼寫

每個 `--source-ref`、`--consent-ref`、`--decision-ref` 與筆記檔裡的 `source_ref` 都寫成一行：英文類別名、半形冒號、再接 1 到 480 字的定位文字（類別名與冒號不算在 480 字內），例如 `conversation:2026-11-14 使用者說「就用第一人稱」`。類別名後面那個冒號必須是半形；引用的原話裡有全形冒號時照抄。不可換行。日期用宿主提供的今天日期，不知道就不寫。內容必須是使用者真的說過的話，不得替使用者補寫；原話太長時只引其中一段，照抄不改寫。

## 第一次使用

1. **先聽，不發問卷。** 請使用者說說已有的想法；什麼都沒有也可以，助理提出少量方向供挑選。不先要求選類型、字數或章數。
2. **問一次要不要建立小說資料夾。** 好處是決定、草稿與章節檔會被保存，下次能接續。使用者只想先聊聊時，就只在對話裡進行，並明說沒有保存。
3. **問位置與暫定書名。** 位置限制見 [本機核心接入](local-core.md) 的「小說專案放在哪裡」。書名以 `--title` 帶入，之後沒有指令可以改名；使用者不想取名時才省略（預設「未命名企劃」）。小說資料夾是使用者選定的位置底下、以書名命名的新子資料夾（路徑是 `<位置>/<資料夾名稱>`），先把這一點告訴使用者。資料夾名稱用書名；書名裡有 `/ \ : * ? " < > |` 這些不能用在檔名的字元時，各換成同一個符號的全形（例如 `?` 換成 `？`、`:` 換成 `：`、`/` 換成 `／`）；沒有書名時用「未命名企劃」。組出路徑之前，確認位置與資料夾名稱都不是空的（只有空白也算空的）：`--project` 是空的時，專案會直接建在助理目前的工作資料夾。讓 `planning-start` 自己建立這個還不存在的資料夾；不要先手動建立，也不要直接用助理目前的工作資料夾。還不是專案的資料夾裡只要有任何檔案（隱藏檔也算）就會被拒絕，這時改用新的子資料夾；裡面是使用者自己的小說資料時，改走「已有小說資料夾」。`planning-start` 的 `--source-ref` 用使用者同意建立資料夾的那句話。
4. **保存決定。** `planning-start` 之後，每個決定用 `planning-set` 存一筆，`--base-version` 用上一個指令回傳的 `version`。先把使用者在第 1 步說的想法照原話存一筆（`--key main_arc`、`--status candidate`）。使用者明確確認的才用 `approved` 或 `dynamic`，其餘用 `candidate` 或 `pending`。候選不會交給寫手：第一場用得到的內容，要寫進第 7 步的場景計畫，由使用者確認。
5. **只定第一場需要的四件事，一次問完：** 視角與知識邊界（`viewpoint`）、文風與語言（`style`）、不可碰的界線（`boundaries`）、近期目標（`near_goal`）。助理依使用者已經說過的話，替四項各擬一句，放在同一則訊息裡給使用者看；使用者說過的照原意寫，沒說過的提一個最保守的寫法並標明是助理的提議。使用者一句「可以」就四項都算確認（各存一筆，來源定位都用這一句）；只想改其中一兩項時，改那幾項就好，其餘照樣算確認。不要一項一項分開問。使用者確認之後，用 `planning-require` 記錄「第一場只需要這四項」，這一點不必另外再問一次。回報裡的 `remaining_topics` 不是待辦清單，不必宣讀。
6. **說明標點是暫定值。** 併在第 5 步那一則訊息的最後說，不另外開一輪問答；使用者沒有回應標點就是沿用暫定寫法，繼續往下做。告訴使用者：「標點目前是系統暫定的寫法：對白用「」、刪節號用……，破折號還沒有固定寫法。想改的話，直接告訴我要怎麼寫。」再依下面「標點的決定」處理使用者的回答。
7. **準備第一場。** 使用者明確說要寫之後，先用白話把場景計畫說給使用者聽（誰的視角、時間地點、這一場的作用、開場狀態、阻力、結束時的改變、結尾效果）。使用者說可以，才把它寫成筆記檔（放在專案的 `.studio/notes/`），執行 `planning-scene`，接著執行 `prepare-generation`，照輸出的 `prompt` 寫：
   - `prompt` 是一個物件，不是一段文字：`story_contract` 是剛確認的場景計畫（這一場要寫什麼，在 `story_contract.scene.function`），`planning_decisions` 與 `planning_constraints` 是已核准的企劃決定，`project_writing_contract` 是文風設定（標點的值見「標點的決定」），連同 `task_constraints` 都要遵守。其餘的鍵（`authority`、`release_gate_claim`、`research_application`）是說明性質，不必另外處理。
   - `task` 是空字串，`current_state`、`research_rules` 與 `writer_handoff` 是空的：在這條路線都屬正常，不是漏了步驟。
   - 收據的 `workflow` 是 `legacy-unassessed`，也是預期結果：表示這一場沒有做研究評估，不稱為研究支援完成。對使用者怎麼說、什麼時候說，見 [本機核心接入](local-core.md)「對作者怎麼說」的表。
   - 這條路線不必另讀角色卡：照 `prompt` 寫出乾淨的正文（不夾雜說明或註解），不寫視角人物不知道的事，也不自行新增或更改設定；需要改設定時先問使用者。

   第一場之前不執行 `planning-finalize`，也不結束企劃任務。
8. **第一場交接完成前，`chapters/` 不放任何檔案。** 對話裡先寫出的文字要保留時，先走完第 4 到 7 步，再把它當草稿登錄。
9. **寫、校對、給使用者看、等明確答覆。** 草稿存成 `.studio-work/SCENE-001/draft.md`，先照下面「給使用者看之前先校對」做一遍，再以 `record-artifact` 登錄（修訂號 `draft-1`），並把全文呈現給使用者。給使用者看的時候**一次問完三件事**：這份草稿接不接受、章名要叫什麼（助理提一個）、這一章到這裡完整了還是後面還有別的場。使用者沒有明說接受，就不算接受。
   - 要修改：草稿永遠是 `draft.md` 這一個檔（任務摘要登記的交付檔）。改之前，先用「第一次使用的指令」裡 `draft-1.md` 那一行把目前的 `draft.md` 複製成留底檔（檔名是目前的修訂號加 `.md`：`draft-1.md`、`draft-2.md`…；留底檔不登錄，目的檔已存在時指令會失敗、不覆寫），再把新版本寫進 `draft.md`，以下一個修訂號登錄（`draft-2`、`draft-3`…；同一個修訂號不能登錄不同的內容），然後把全文給使用者看。使用者改選先前的版本也算一次修改：照同樣做法先留底，再把那一版留底檔的內容原樣放回 `draft.md`（用「存成章節」第三行比對這兩個檔案，雜湊相同才登錄）。要把回饋記成後續場景也適用的決定時，依核心根目錄下 `docs/NOVEL-WORKFLOW-QUICKSTART.md` 的「3. 套用使用者修正」一節。
   - 接受：依下面「存成章節」處理。在這類宿主上，助理不自行呼叫 Python 的接受函式（`capture_feedback`），也不自行建立真人接受紀錄；使用者的接受只體現在章節檔與收尾說明。
10. **收尾。** 依下面「收尾」處理。

### 第一次使用的指令

宿主接上本機 MCP 工具時，下面各節的指令大多可以改用同名的工具；哪些可以、參數怎麼換、同意的規矩，都照 [本機核心接入](local-core.md) 的「工具與指令」。沒接上就照這裡的指令。

```text
<工作室> --json planning-start --project "<專案資料夾>" --title "<暫定書名>" --source-ref "<來源定位>"
<工作室> --json planning-set --project "<專案資料夾>" --base-version <目前版本> --key viewpoint --value "<使用者確認的內容>" --status approved --source-ref "<來源定位>" --reason "<說明>"
<工作室> --json planning-require --project "<專案資料夾>" --base-version <目前版本> --key viewpoint --key style --key boundaries --key near_goal --source-ref "<來源定位>" --reason "<說明>"
<工作室> --json planning-status --project "<專案資料夾>"
<工作室> --json planning-scene --project "<專案資料夾>" --scene-task SCENE-001 --notes "<專案資料夾>/.studio/notes/scene-001.json"
<工作室> --json prepare-generation --project "<專案資料夾>" --task SCENE-001 --task-revision scene-1 --request ".studio-work/SCENE-001/generation-request.json"
<工作室> --json record-artifact --project "<專案資料夾>" --task SCENE-001 --mode drafting --task-revision scene-1 --path ".studio-work/SCENE-001/draft.md" --kind draft --role scene-writer --revision draft-1
<Python> -X utf8 -B -c "import sys; open(sys.argv[2],'xb').write(open(sys.argv[1],'rb').read())" "<專案資料夾>/.studio-work/SCENE-001/draft.md" "<專案資料夾>/.studio-work/SCENE-001/draft-1.md"
<工作室> --json pause-task --project "<專案資料夾>" --task SCENE-001 --mode drafting --task-revision scene-1 --reason "<暫停說明>"
<專案工具> export "<專案資料夾>" --json
```

- `planning-set` 那一行先用來存開場想法（改成 `--key main_arc`、`--status candidate`，`--value` 是使用者的原話），再對 `viewpoint`、`style`、`boundaries`、`near_goal` 各執行一次。
- `--reason` 的 `<說明>` 由助理自己寫一句（為什麼存這一筆），不是使用者的話，之後顯示在 `decision_notes`；例如 `作者開場說的想法，還沒逐項確認，先記為候選`、`作者在對話裡明確確認`。`pause-task` 的 `<暫停說明>` 照「存成章節」第 5 步與「收尾」的固定寫法。
- `prepare-generation` 這一行沒有 `--record`：`planning-scene` 已經做過同一項生成前檢查，這一行只是取出 `prompt`。「下一場」的那一行有 `--record`，會把那次準備的收據存進任務資料夾（`generation-preflight-<雜湊>.json`）並登錄。

筆記檔 `scene-001.json` 的骨架如下。`planning_version` 填 `planning-status` 回報的 `version`（骨架裡的 7 只是例子）；`source_ref` 是使用者說要寫這一場的那句話（對場景計畫說的「可以」沒有欄位可記）；`task_id` 必須與 `--scene-task` 相同；`continuity_refs` 必須是空的；`start_state`、`obstacles`、`expected_change` 至少各一項（沒有阻力就明寫沒有主動阻力）。`reveal_policy`、`research_refs` 與 `prose_constraints` 照骨架留空即可：使用者的界線（`boundaries`）已隨企劃決定交給寫手。只有這一場特有的限制才填，每項一句話，例如 `"forbidden": ["這一場不揭露信的內容"]`、`"hard": ["這一場不寫對白"]`。

```json
{
  "planning_version": 7,
  "source_ref": "<使用者說要寫這一場的來源定位>",
  "story_contract": {
    "schema_version": 1,
    "task_id": "SCENE-001",
    "revision": "story-1",
    "viewpoint": {"character": "<視角人物>", "person": "<人稱與距離>", "knowledge_boundary": ["<此刻知道與不知道的事>"]},
    "scene": {
      "time": "<時間>", "place": "<地點>", "function": "<這一場的作用>",
      "start_state": ["<開場狀態>"], "obstacles": ["<阻力>"],
      "expected_change": ["<結束時改變了什麼>"], "ending_effect": "<結尾效果>"
    },
    "reveal_policy": {"allowed": [], "forbidden": []},
    "continuity_refs": [],
    "research_refs": [],
    "prose_constraints": {"hard": [], "adaptive": []}
  }
}
```

### 標點的決定

三個標點欄位在 `novel.project.json` 的 `writingContract.punctuation`。新專案裡的值是系統暫定值，不是使用者的決定：

| 欄位 | 新專案的暫定值 | 意思 | `<值>` 舉例 |
| --- | --- | --- | --- |
| `dialogueQuotes` | `corner-brackets` | 對白用「」 | `對白用『』` |
| `emDash` | `project-defined` | 破折號沒有預設寫法 | `破折號用——` |
| `ellipsis` | `fullwidth-six-dot` | 刪節號用…… | `刪節號用三點…` |

`<值>` 是單行文字，照使用者說的寫法填，會原樣交給寫手；助理不替使用者想一個值。`emDash` 還是 `project-defined` 時（使用者還沒說破折號怎麼寫），草稿先不用破折號；非用不可時只用一種寫法，並在呈現草稿時告訴使用者破折號還沒決定。依使用者的回答處理：

- **說了某一項的寫法**（要改，或補上破折號）：只記錄使用者說到的欄位。
- **不改、照預設**（只答一聲「好」也算）：問一次：「要不要把這一組記成你自己的決定？」要：只記錄 `dialogueQuotes` 與 `ellipsis`，值照抄表中的暫定值；`emDash` 不記錄，並告訴使用者破折號還沒有決定。`--source-ref` 先引使用者說照預設的那句話，再接上同意記成自己決定的那一句（例如 `conversation:2026-11-14 使用者說「標點照預設就好」，問到要不要記成自己的決定時說「可以」`）。不要，或想之後再說：照下一項。
- **先不決定**：不執行指令，三個欄位維持暫定，並照實說：「標點先用系統暫定的寫法，還不算你的決定，之後隨時可以定。」新專案不會因此被擋住。
- **接入的資料夾**沒有暫定值可沿用：三個欄位都是「作者保留」，三項都要由使用者說出寫法並記錄，之後才能準備場景（見「已有小說資料夾」）。

```text
<工作室> --json style-decide --project "<專案資料夾>" --set "writingContract.punctuation.dialogueQuotes=<值>" --set "writingContract.punctuation.emDash=<值>" --set "writingContract.punctuation.ellipsis=<值>" --source-ref "<作者決定的來源定位>"
```

只留要記錄的欄位，其餘的 `--set` 拿掉。這一行是預覽，不寫入；輸出的 `fields` 列出每個欄位的 `action`、舊值（`old_value`）與新值（`new_value`）。預覽裡每個欄位的 `action` 都是 `record-only`（值不變，只補上「這是作者的決定」）時，不必再問，直接寫入並回報記錄了哪幾項；只要有欄位是 `set`（值會改變），先把那些欄位的舊值與新值告訴使用者，同意後才寫入。寫入用完全相同的參數，後面加上 `--write --expected-plan-sha256 <plan_sha256>`（取自預覽的輸出）。寫入之後：

- 輸出的 `contract_status.status` 仍是 `provisional`（暫定），是這一版的預期結果：它只是整份文風設定的標示，沒有指令會更改它，也不擋任何步驟。不必主動提；使用者問起，或之後的狀態回報出現這個標示時，這樣說：「整份文風設定在系統裡還標示為暫定，這在這一版是正常的：它只是一個標示，不會擋住準備場景、寫作、匯出或簽收；你已經決定的欄位另外有紀錄。」不要請使用者去改任何檔案。
- `style-decide` 要在準備場景**之前**完成。輸出裡「須重新建立」的提醒（`rebuild_required`）只針對先前已經準備好的東西：新專案，或剛接入、還沒準備過任何場景時，對使用者說「目前沒有東西需要重做」。已經準備過場景才決定或改動時，重新執行那一場的 `prepare-generation`，照新的 `prompt` 寫，並告訴使用者。

### 給使用者看之前先校對

草稿寫好、還沒給使用者看之前做，每一版草稿做一次。這是助理檢查自己的草稿，改的是還沒被接受的文字，不需要先問使用者。

1. 執行 `<工作室> --json proofread --project "<專案資料夾>" --path ".studio-work/<場景任務>/draft.md"`（唯讀）。它查半形標點、引號與刪節號和專案標點設定不一致、重複的標點、多餘的空白、簡體字。`findings` 每一項都看：確實是筆誤就改；刻意的寫法保留。
2. 再從頭到尾讀一遍，專找工具查不到的：同音或形近的錯字（「檯燈」寫成「擋燈」）、漏字與多字、人名地名和前文不一致、時間與數字前後對不上、同一個東西前後叫法不同。
3. 改完才登錄草稿。給使用者看的時候用一句話交代，例如「給你看之前我校對過一遍，改了 2 個錯字。」沒有改任何地方就說「校對過，沒有發現錯字。」不逐條列出改了什麼，使用者問才說。

校對只改錯字、標點與明顯的筆誤，不順手改寫句子或調整文風。工具回報 `clean` 是 `true` 只表示它查的那幾類沒有發現，不代表沒有錯字，不要對使用者說成「已通過校對」。使用者已經接受的章節檔不在這一步的範圍：要校對已存好的章節，先把發現的問題列給使用者，使用者同意才改。

### 存成章節

使用者接受草稿後照下面做；「第幾行」指本節最後那個指令區塊裡的第幾行。要存的一律是 `.studio-work/<場景任務>/draft.md` 最新登錄的那一版。

1. **確認這一場放在哪裡。** 使用者已經說過的（放在哪裡、章名、這一章完不完整）不重問，也不必複述請使用者再確認一次；只有還不知道的才問，而且併成一則訊息問完。還不知道時，`chapters/` 已有章節檔就先問：「這一場是新的一章，還是接在已經存好的某一章後面？」接在後面：照下面「同一章的下一場」。新的一章（或 `chapters/` 還是空的）：再問「這一章到這裡就完整了，還是後面還有別的場？」兩種回答都做第 2 到 5 步；這一章完不完整，記在第 5 步的暫停說明裡。
2. **決定檔名。** 章號與標題由使用者決定；使用者沒說章號時，助理提出接在最後一章之後的章號，請使用者確認。用第一行列出現有章節檔。`chapters/` 是空的：檔名寫成 `第一章 霧.md`（「第」、中文數字章號、「章」、一個半形空格、標題；沒有標題就是 `第一章.md`）。已有章節檔：沿用既有檔名的寫法，章號接在最後一章之後；最後一章是第五行輸出的 `data.chapters` 最後一項（第一行列出的是檔名的字元順序，不一定是章節順序）。混用兩種寫法時合併稿會出順序警告。不可與現有的檔名或章號重複。標題裡有 `/ \ : * ? " < > |` 時，各換成同一個符號的全形（例如 `?` 換成 `？`）。存之前告訴使用者：合併稿用檔名（不含 `.md`）當章節標題，例如「合併稿裡這一章的標題會是『第一章 霧』」。
3. **既有章節自己帶標題行時，先講好。** 第一行指令在每個檔名後面列出該檔開頭的文字。開頭是標題行（例如 `# 第一章 啟程`）時，告訴使用者：「你原有的章節檔開頭自己有一行標題，合併稿又會在每一章前面放一行檔名標題，所以這些章會出現兩行標題。」再問新的一章開頭要不要也加標題行（在場景計畫時已經問過、草稿已經帶標題行的，不必再問）。要加：標題行的寫法與既有章節檔相同（既有的是 `# 第一章 啟程`，新的就寫 `# 第四章 獨渡`），後面空一行；它算正文，加在 `draft.md` 最上面，照第 9 步「要修改」登錄成新的一版，使用者接受這一版之後才存；章節存好之後不再補。合併稿裡，檔名標題是第二層（`##`），章節檔自己的標題行照原樣放在它下面。其他情況跳過這一步：章節檔只放正文，標題在檔名。
4. **複製並比對。** 用第二行複製，不要重新輸出文字；目標檔已存在時會失敗（`FileExistsError`），這時停下來問使用者，不覆寫。再用第三行比對兩個檔案的 SHA-256，一致才告訴使用者已存入。之後未經使用者指示，不改動章節檔。
5. **暫停這一場的任務。** 章節存好（或接上）之後立刻執行 `pause-task`（「第一次使用的指令」裡那一行，任務代號換成這一場的），不等對話結束；場景任務不結案。`--reason` 用固定寫法，並在後面註明這一章的狀況：`已接受並存成 chapters/<章節檔名>（這一章還沒寫完）` 或 `已接受並存成 chapters/<章節檔名>（這一章到這裡結束）`；接在既有章節後面的，把「存成」換成「追加到」。之後用一句話告訴使用者這一場已經存好。
6. **這一章完整了，就記連續性紀錄。** 使用者說這一章到這裡結束時，照 [連續性紀錄](continuity-record.md) 做：讀存好的章節檔、整理清單、預覽、把清單用白話給使用者看，使用者說可以才寫入。這一章還沒寫完時先不記，等最後一場存好再一次記。使用者不想記就不記，照該文件的說法說明一次。沒有本機核心也沒有工具時跳過，並照實說這次沒有記下來。

**同一章的下一場。** 只在使用者明說要接在某一章後面時做，用第四行：它把 `draft.md` 接在章節檔最後面，中間空一行，不重寫原有的部分。先告訴使用者：同一章裡的各場之間只隔一個空行，沒有其他分隔記號。輸出三行：`追加前`、`追加後` 是章節檔前後的 SHA-256，`原有部分` 是追加後檔案前段（原來的長度）的 SHA-256 與比對結果。`原有部分` 顯示「相同」、雜湊也與 `追加前` 一樣，才告訴使用者已接上、原有的內容沒有變動。顯示「不同」、指令拒絕（草稿是空的，或章節檔裡已經有這份草稿）或失敗（章節檔不存在，`FileNotFoundError`）時，停下來告訴使用者，不改用別的方式寫入。接上之後問一次：「這一章到這裡就完整了，還是後面還有別的場？」（使用者說過就不重問），再做第 5 步。

```text
<Python> -X utf8 -B -c "import sys,pathlib; r=pathlib.Path(sys.argv[1]); [print(p.relative_to(r).as_posix(), '=>', next((l for l in p.read_text(encoding='utf-8-sig', errors='replace').splitlines() if l.strip()), '(空白)')) for p in sorted(r.rglob('*.md'))] or print('(沒有章節檔)')" "<專案資料夾>/chapters"
<Python> -X utf8 -B -c "import sys; open(sys.argv[2],'xb').write(open(sys.argv[1],'rb').read())" "<專案資料夾>/.studio-work/<場景任務>/draft.md" "<專案資料夾>/chapters/<章節檔名>"
<Python> -X utf8 -B -c "import sys,hashlib; [print(hashlib.sha256(open(p,'rb').read()).hexdigest(), p) for p in sys.argv[1:]]" "<專案資料夾>/.studio-work/<場景任務>/draft.md" "<專案資料夾>/chapters/<章節檔名>"
<Python> -X utf8 -B -c "import sys,hashlib; h=lambda b: hashlib.sha256(b).hexdigest(); d=open(sys.argv[1],'rb').read(); f=open(sys.argv[2],'r+b'); o=f.read(); (d.strip() and d.strip() not in o) or sys.exit('草稿是空的，或章節檔裡已經有這份草稿：沒有追加'); k=o[len(o.rstrip(bytes([13,10]))):].count(bytes([10])); f.seek(0,2); f.write(bytes([10])*max(0,2-k)+d); f.close(); a=open(sys.argv[2],'rb').read(); print('追加前', h(o)); print('追加後', h(a)); print('原有部分', h(a[:len(o)]), '相同' if a[:len(o)]==o else '不同')" "<專案資料夾>/.studio-work/<場景任務>/draft.md" "<專案資料夾>/chapters/<章節檔名>"
<專案工具> stats "<專案資料夾>" --json
```

### 收尾

每一場存好之後的暫停，在「存成章節」第 5 步就做了。下面是使用者說要結束時做的事，每段對話做一次；同一段對話裡已經說過的固定說明不必重複。

- 還有沒被接受的草稿時，那個場景任務也以 `pause-task` 暫停，`--reason` 寫 `草稿未定，暫停`；被新任務取代、不再使用的任務寫 `已改用 <新任務代號>，不再使用`。場景任務一律暫停、不結案；企劃任務保持進行中。
- 連續性紀錄：這段對話裡有章節已經完整、卻還沒記的，照 [連續性紀錄](continuity-record.md) 補做一次（使用者已經說過不記的不再問）。收尾時告訴使用者哪幾章記了、哪幾章還沒記：「第一章的連續性紀錄記好了（4 筆）；第二章還沒寫完，寫完再記。寫下一場之前我會先查紀錄，還沒記的章節我會重讀。」這份紀錄是使用者確認過的記事索引，不是正式設定；這份流程不更新正式狀態帳本（`.studio/PROJECT_STATE.json`），助理也不要去動它。完整的狀態帳本更新做法在核心根目錄下 `docs/NOVEL-WORKFLOW-QUICKSTART.md` 的「3. 套用使用者修正」一節，不屬於本文件的流程。
- （使用者問起，或打開那些檔案覺得奇怪時才說，不必每次收尾都講。）系統建立的範本檔，這一版的對話流程不會填寫。新建的專案：`STYLE_CONTRACT.md`，以及 `canon/` 與 `outlines/` 底下的檔案，都是空白範本。接入的資料夾：只有 `STYLE_CONTRACT.md` 是範本（原本沒有才會建立），`canon/` 與 `outlines/` 是空的，或是使用者原有的內容；使用者自己的檔案不算範本。告訴使用者：「這次對話裡定下的決定，存在小說資料夾的 `.studio-work` 資料夾（由系統管理，有些電腦預設不顯示）和 `novel.project.json`，不是寫在 `STYLE_CONTRACT.md` 這類範本文件上；系統建立的範本還是空白的，裡面的「待定」不代表決定沒有存。」新建的專案再補一句：「`canon` 和 `outlines` 底下那幾份也是空白範本。」助理日後讀到這些範本時，以 `planning-status` 的 `decisions` 與 `novel.project.json` 的 `writingContract.authorResolutions` 為準，不把範本裡的「待定」「無」或 `candidate` 當成使用者的決定。
- 使用者問資料夾裡有哪些東西時，照實說：`chapters/` 是章節，`exports/` 是合併稿，`novel.project.json` 是系統設定檔（標點的決定記在裡面），`.studio-work/` 是設定決定、場景計畫與草稿，`.studio/` 是系統紀錄（連續性紀錄與它的章節留底在 `.studio/continuity/`，另有正式狀態帳本、場景筆記、標點決定的收據、鎖定用的資料夾；不要手動修改），`reviews/` 目前是空的，`STYLE_CONTRACT.md`、`canon/` 與 `outlines/` 見上一點。
- 使用者想要合併稿時執行 `export`：它把 `chapters/` 合併成 `exports/` 裡同名的兩個檔（`<書名>.md` 與 `<書名>.txt`），是工作稿，不是經讀者驗收的定稿。兩個檔已存在時會拒絕（訊息只列出 `.md`）：先問使用者要不要取代，同意才執行 `<專案工具> export "<專案資料夾>" --force --json`，兩個檔都會換掉。書名含 `/` 或 `\` 時會拒絕（`output name must be a filename stem`）：改執行 `<專案工具> export "<專案資料夾>" --output-name "<檔名主幹>" --json`，`<檔名主幹>` 是書名把 `/` 與 `\` 換成全形（`／`、`＼`）的寫法；要取代時 `--force` 同樣加在 `--json` 前面。輸出的 `outputs` 是實際寫出的檔案，`chapters` 是實際採用的章節順序，有警告就轉述；`internalTagsRemoved` 是 `true` 只表示合併稿不帶正文裡的工作標記（`@hook{…}` 這類），沒有標記時內容與章節檔相同。這段對話裡存了或接了章節，而 `exports/` 裡已經有合併稿時，告訴使用者：「合併稿還是舊的，沒有今天存的內容。」問要不要重新匯出。
- 最後的交代不超過五行，只講使用者用得到的：這次存了哪些章節（哪一章還沒寫完）、連續性紀錄記了哪幾章與還有幾件事沒交代、有沒有還沒被接受的草稿、下一步是什麼。小說資料夾的完整路徑與「下次在這個資料夾或它的上一層啟動助理程式，說『繼續』就能接著做」只在新建或剛接入專案的那一段對話說一次（新建的專案要說明它是使用者選的位置底下、以書名命名的子資料夾），之後使用者問才說。下面這些都不主動講，使用者問到才照實回答：系統沒有記錄「這個章節檔就是你接受的那份草稿」；標點是不是暫定值（已經在第一次說明過）；範本檔是空白的；資料夾裡各有什麼。已接受的場景在系統裡也是暫停狀態，那只是保存的方式，不說成「暫停中」。

## 已有小說資料夾

「接入」是讓助理在使用者原有的資料夾裡開始工作；接入不搬動、也不修改原有的檔案。照下面的順序做；「第幾行」指本節最後的指令區塊。

1. **先看資料夾裡有什麼，把判斷告訴使用者。**
   - `chapters/` 裡已有章節檔：兩行 `adopt` 都保留 `--existing-folder chapters`，宣告沿用（接入過程不會建立、修改或刪除其中任何檔案；之後新的章節仍會存進這個資料夾）。
   - 沒有稿件，只有設定或筆記（沒有 `chapters/`，或它是空的）：兩行都拿掉 `--existing-folder chapters`。
   - 稿件放在別的資料夾名稱裡（例如 `正文/`）：工具只讀 `chapters/`，直接接入會把作品當成沒有稿件，匯出也找不到章節。先告訴使用者，由使用者決定要不要自己改名或複製成 `chapters/`；助理不擅自搬動，也不把它當成空白作品。
   - 資料夾裡另有不是空的 `canon`、`outlines`、`reviews` 或 `exports`：每一個在兩行 `adopt` 各加一個 `--existing-folder <名稱>`（沒加時預覽會回 `SYSTEM_PATH_CONFLICT`，訊息會指出是哪一個）。
2. **預覽，使用者同意後才接入。** 執行第一行（只預覽，不寫入），用白話告訴使用者：
   - 會新增什麼（`create`）：系統設定檔 `novel.project.json`、系統資料夾 `.studio`、原本沒有的 `canon`、`outlines`、`chapters`、`reviews`、`exports`（都是空的），以及 `STYLE_CONTRACT.md`（原本沒有才新增，是空白範本）。標著 `"transient": true` 的項目（`.studio/adoption-pending.json`）是寫入過程的暫存檔，接入完成就不存在，不必列給使用者。
   - 沿用哪些資料夾（`reuse`）。該提醒的事寫在 `existing_folder_notes` 與 `reserved_config_fields`，不在 `warnings`；不照唸，用這三句白話轉述：「宣告沿用的資料夾，接入時不會被改動。」「原有章節的故事狀態系統沒有紀錄，連續性紀錄從空白開始；我會在寫之前重讀章節。」「標點的三項寫法要等你決定。」使用者要求替原有章節整理連續性紀錄時，照 [連續性紀錄](continuity-record.md) 的「什麼時候記」補記：一次一章，每一章都先給使用者看清單、說可以才記；章節多時先說明這要花一些時間，並問從哪幾章開始。使用者沒要求就不主動補記，照樣靠寫之前重讀章節來核對。
   - `conflicts` 不是空的，或指令被拒絕：查「會遇到的拒絕」，不寫入。

   使用者同意後執行第二行：參數與第一行相同，再加上 `--write`、`--consent-ref`（使用者同意接入的那句話）與預覽回傳的 `plan_sha256`。作品名稱在這一步由 `--title` 定下，之後沒有指令可以改名。寫入之後，照 [本機核心接入](local-core.md)「對作者怎麼說」的表轉述 `consent_evidence`（同意是照使用者的話記下的，系統沒有另外查證）。
3. **確認接入結果。** 執行第三行 `status`。剛接入時有兩則警告，都是預期的：
   - 英文的 `foreshadowing registry is absent; validate-lore is unavailable until one is supplied.`：接入不會建立伏筆登記表（`canon/FORESHADOWING.md`），所以伏筆檢查（`validate-lore`）不能用。它不影響寫作、存成章節與匯出，這一版的對話流程也用不到，不必處理。這則警告之後每次執行 `status` 都會出現；每一段對話對使用者說一次：「系統提醒這個資料夾還沒有伏筆登記表，伏筆檢查暫時不能用；不影響寫作和匯出，現在不用處理。」
   - 「文風契約仍有作者保留欄位…」：標點還沒決定，做完第 5 步就會消失。
4. **讀使用者原有的設定與筆記。** 資料夾裡有使用者自己的設定或筆記檔時（預覽的 `author_files.top_level` 列出最上層有哪些項目），寫任何場景之前先讀，並告訴使用者：「你原有的設定和筆記，我會在寫之前先讀。系統的工具不會記錄它們，也不會自動交給寫作步驟；用得到的內容，我會放進每一場的場景計畫請你確認。」使用者有一份正式的設定主檔、要系統逐條登錄其中的條目時，那是另一條流程（專案工具的 `author-sources` 與 `setting-*` 指令），見 [設定主檔](setting-master.md)，不在本文件的步驟裡。分不出是哪一種時問使用者：「這份檔案是讓我寫之前先讀就好，還是要系統把裡面的條目逐條登錄？」沒有特別要求就照前者。
5. **決定標點。** 接入後三個標點欄位是「作者保留」，在使用者決定之前不能準備任何場景。請使用者說出三項的寫法，照「標點的決定」以 `style-decide` 記錄。
6. **建立企劃任務。** 接入不會建立企劃任務；這時執行 `planning-status` 或 `planning-set` 會得到 `TASK_STATE_NOT_FOUND`。用「第一次使用的指令」第一行執行 `planning-start`，並拿掉 `--title "<暫定書名>"`：它在已接入的資料夾可以直接執行（「資料夾裡有檔案就拒絕」只針對還不是專案的資料夾）；作品名稱已在接入時定下，這裡帶 `--title` 也不會改。`--source-ref` 用使用者同意接入的那句話。
7. **保存決定。** 做「第一次使用」第 4、5 步，但略過「開場想法」那一筆（`main_arc`）：接入的資料夾沒有開場想法可存，使用者主動說了故事方向才存。使用者的設定或筆記裡已經寫明的內容（例如視角、文風），念出來請使用者確認，不從頭重問；`--source-ref` 用使用者確認的那句話。
8. **接著寫。**
   - `chapters/` 沒有章節檔：從「第一次使用」第 7 步做到第 10 步（第 6 步跳過，標點已經決定）。
   - `chapters/` 已有章節檔：照實告訴使用者，較短的第一場路線不適用於已有章節的作品（`planning-scene` 會拒絕），接著走「下一場」。

```text
<專案工具> adopt "<既有資料夾>" --title "<作品名稱>" --existing-folder chapters --json
<專案工具> adopt "<既有資料夾>" --title "<作品名稱>" --existing-folder chapters --write --consent-ref "<同意的來源定位>" --expected-plan-sha256 <plan_sha256> --json
<專案工具> status "<既有資料夾>" --json
```

## 下一場

`planning-scene` 只處理全新專案。專案的 `chapters/` 已有章節檔時（第二場以後，或接入時已有章節的作品），照下面做。開始時告訴使用者一次。第二場以後：「第二場以後目前步驟比較多，我會代為處理。」接入的作品第一次寫：「已經有章節的作品，寫新的一場步驟比較多，我會代為處理。」

這條路線固定用 `scene-drafting` 配方，指令已經照配方寫好：不必先執行 `show-recipe`，也不使用 `continuation` 配方。它和第一場一樣不更新狀態帳本，助理也不要去動它；前後一致靠每一場開始前查閱連續性紀錄，加上重讀章節。同一段對話裡已經執行過的 `stats`、`planning-status` 與 `status`，在那之後沒有存過章節、也沒有改過企劃決定時，可以沿用上一次的結果，不必重跑。「第幾行」指本節的指令區塊。

1. **先查紀錄，再重讀。** 先照 [連續性紀錄](continuity-record.md) 的「寫下一場之前查閱」執行 `continuity-brief`（視角人物還沒定時先不帶 `--actor`，定了之後再查一次；使用者說了這一場要寫什麼、或選定方向之後，帶上 `--focus "<這一場的構想>"` 查）：把快到期、已過期，以及這一場會碰到的待交代事項用一兩句話告訴使用者，記下的事實與視角人物知道的事用來寫第 2 步的場景計畫。紀錄是空的（`recorded.sequence` 是 0）就只靠重讀。再執行第一行：輸出的 `data.chapters` 依合併稿採用的章節順序列出每一章，每一項的 `chapter` 是 `chapters/` 底下的檔名，最後一項是最後一章。這一場接在哪一章後面，那一章就是「上一章」（通常是最後一章）。上一章一定讀；這一場牽涉更早章節的人物或事件時，那幾章已有連續性紀錄的以紀錄為主、需要原文時再讀（帶 `--focus` 查到的 `reread` 會列出該讀哪幾章的哪幾行），還沒有紀錄的一定讀；全部章節在五章以內時全部讀。接入的資料夾另外重讀使用者原有的設定與筆記。寫作輸入不會自動帶入已存的正文與這些筆記，用得到的內容要放進第 2 步的場景計畫。
2. **說場景計畫，等使用者說可以。** 使用者還沒想好方向時，助理可以提兩三個方向供挑選，每個方向直接寫成一份簡短的場景計畫（誰的視角、什麼時候在哪裡、發生什麼、結尾停在哪裡）：使用者選了其中一個，就算這份場景計畫已經確認，不必再複述一次請使用者說可以；只有選的方向還缺項目，或使用者另外加了要求時，才補問那一點。使用者自己說了要寫什麼時，用白話說出這一場的場景計畫（誰的視角、時間地點、這一場的作用、開場狀態、阻力、結束時的改變、結尾效果），並一併確認這一場放在哪裡：新的一章，還是接在哪一章後面（使用者說過就複述，不重問）。是新的一章、而既有章節檔開頭自己帶標題行時，也在這裡問新的一章要不要加標題行（說明見「存成章節」第 3 步）；要加就直接寫進第一份草稿。使用者說可以，才做第 3 步；在那之前不建立任務，也不寫任何檔案。
3. **取得企劃與狀態。** 第二行 `planning-status` 輸出的 `plan_path`、`required_decisions`、`decisions`；第三行印出狀態帳本的雜湊與版本（依序）。
4. **建立任務。** 任務代號是 `SCENE-` 加三位數字，接在已有場景任務的最大號碼之後；還沒有任何場景任務時（接入的作品第一次寫）用 `SCENE-001`。已有的任務代號就是 `.studio-work/` 底下的資料夾名稱，「回來接續」第五行會列出。執行第四行 `build-task-brief` 與第五行 `start-task`。`--input` 這樣填：`user-instruction` 是使用者說要寫這一場的那句話的來源定位；`approved-outline` 與 `style-contract` 都填 `plan_path`（這條路線的大綱與文風決定都存在企劃檔裡）；`accepted-prose` 選填，填上一章的檔名。
5. **寫三個檔案並登錄。** 在 `.studio-work/<場景任務>/` 寫下面「三個檔案」，再用第六到第八行各登錄一個。
6. **準備並寫作。** 執行第九行 `prepare-generation --record`，照輸出的 `prompt` 寫（內容說明見「第一次使用」第 7 步）；草稿寫好後照「給使用者看之前先校對」做一遍再給使用者看。和第一場一樣，`prompt` 的 `task` 是空字串，輸出的 `writer_handoff` 是空的（`null`），收據（`receipt`）的 `workflow` 是 `legacy-unassessed`：都是這條路線的預期結果，不是失敗。它表示這一場沒有做研究評估，回報時照實告訴使用者，不稱為研究支援完成。之後的草稿、存成章節與收尾和第一場相同（「第一次使用」第 9、10 步），把指令裡的 `SCENE-001` 換成這個任務代號。

```text
<專案工具> stats "<專案資料夾>" --json
<工作室> --json planning-status --project "<專案資料夾>"
<Python> -X utf8 -B -c "import sys,json,hashlib; b=open(sys.argv[1],'rb').read(); print(hashlib.sha256(b).hexdigest(), json.loads(b)['version'])" "<專案資料夾>/.studio/PROJECT_STATE.json"
<工作室> --json build-task-brief --recipe scene-drafting --task <場景任務> --task-revision scene-1 --story-revision story-1 --input "user-instruction=<來源定位>" --input "canon-snapshot=project:.studio-work/<場景任務>/canon-snapshot.json" --input "approved-outline=project:<plan_path>" --input "style-contract=project:<plan_path>" --input "accepted-prose=project:chapters/<上一章檔名>" --write --project "<專案資料夾>"
<工作室> --json start-task --project "<專案資料夾>" --input "<專案資料夾>/.studio-work/<場景任務>/task-brief.json"
<工作室> --json record-artifact --project "<專案資料夾>" --task <場景任務> --mode drafting --task-revision scene-1 --path ".studio-work/<場景任務>/story-contract.json" --kind story-contract --role story-architect --revision story-1
<工作室> --json record-artifact --project "<專案資料夾>" --task <場景任務> --mode drafting --task-revision scene-1 --path ".studio-work/<場景任務>/canon-snapshot.json" --kind canon-snapshot --role canon-steward --revision canon-1
<工作室> --json record-artifact --project "<專案資料夾>" --task <場景任務> --mode drafting --task-revision scene-1 --path ".studio-work/<場景任務>/generation-request.json" --kind tool-report --role director --revision request-1
<工作室> --json prepare-generation --project "<專案資料夾>" --task <場景任務> --task-revision scene-1 --request ".studio-work/<場景任務>/generation-request.json" --record
```

三個檔案：

- `story-contract.json`：把第 2 步使用者確認過的場景計畫，寫成「第一次使用的指令」筆記檔骨架裡 `story_contract` 那個物件（只要那個物件，不含外層的 `planning_version` 與 `source_ref`）。`task_id` 是這個場景任務，`revision` 與 `--story-revision` 相同（`story-1`）。`reveal_policy`、`research_refs` 與 `prose_constraints` 沒有要加的就照骨架留空，已核准的界線不必重抄。`continuity_refs`：狀態帳本版本是 0 時留空陣列；不是 0 時，`canon-snapshot.json` 的 `facts` 每一筆在這裡各寫一項 `canon-snapshot.json#<domain>/<key>`。這個檔案登錄之後要改場景計畫時，取新的任務代號重做第 4 到 6 步；原來的任務照「收尾」暫停，說明寫 `已改用 <新任務代號>，不再使用`。
- `canon-snapshot.json`：`state_sha256` 與 `state_version` 填第 3 步的輸出。版本是 0 時 `facts` 是空陣列；這一版的對話流程不更新狀態帳本，所以通常都是 0。

  ```json
  {"state_sha256": "<第 3 步的雜湊>", "state_version": 0, "facts": []}
  ```

  版本不是 0（狀態帳本由別的流程更新過）時，`facts` 至少放一筆與本場有關的事實：讀 `.studio/PROJECT_STATE.json`，從最新快照（`snapshots` 最後一筆的 `state`）原樣抄出，每筆只有 `domain`（`state` 底下的分類名）、`key`（該分類底下的鍵）與 `value`（原值照抄）三個欄位。例如下面這一筆，對應的 `continuity_refs` 是 `["canon-snapshot.json#knowledge/阿海知道有信"]`：

  ```json
  {"state_sha256": "<第 3 步的雜湊>", "state_version": 1, "facts": [{"domain": "knowledge", "key": "阿海知道有信", "value": {"value": "阿海知道桌上有一封沒拆的信", "status": "established"}}]}
  ```

- `generation-request.json`：`required_decisions` 與 `decisions` 原樣抄自第 3 步 `planning-status` 的輸出，其餘照填。

  ```json
  {
    "schema_version": 1,
    "required_decisions": ["viewpoint", "style", "boundaries", "near_goal"],
    "decisions": [{"key": "viewpoint", "value": "<值>", "status": "approved", "approval_ref": "<來源定位>"}],
    "conflicts": [],
    "story_path": ".studio-work/<場景任務>/story-contract.json",
    "canon_path": ".studio-work/<場景任務>/canon-snapshot.json",
    "rules_path": null,
    "preferences": {},
    "preference_approval_ref": "",
    "recent_rule_ids": [],
    "rule_limit": 2,
    "rule_max_chars": 5000,
    "context_max_chars": 50000
  }
  ```

## 回來接續

使用者回來說「繼續」時，不重走第一次使用，也不另建新專案。「第幾行」指本節的指令區塊。

1. **接上核心。** 重做 [本機核心接入](local-core.md) 的接入步驟。這是一段新的對話：執行第一個指令之前，照該文件「對作者怎麼說」，把「助理程式會逐次請你同意指令」的那段說明再說一次。
2. **找專案。** 執行第一行：它在工作資料夾與底下兩層找 `novel.project.json`，每找到一個印一行「書名 => 資料夾」。
   - 只有一個，而且使用者沒有說書名、或說的就是這個書名：`<專案資料夾>` 就是那個資料夾，並把書名與資料夾告訴使用者。
   - 不只一個，或書名和使用者說的不一樣：把書名與路徑列給使用者，問是哪一個；不自己挑。
   - 找不到（印出「(找不到)」）：問使用者小說資料夾在哪裡，把 `<工作資料夾>` 換成那個位置再執行一次。
3. **看目前的狀況。** 依序執行第二到第六行：
   - 第二行 `status`：`ok` 是 `true` 表示專案可用。`writingContractStatus` 是 `provisional` 只是整份文風設定的標示，不表示使用者沒決定過標點（說法見「標點的決定」）。接入的資料夾會有一則伏筆登記表的英文警告，見「已有小說資料夾」第 3 步。
   - 第三行 `planning-status`：`decisions` 是已存的決定，`required_decisions` 是寫場景必要的項目。其他欄位這樣讀：`prose_authorized` 是 `false` 屬內部標示（企劃本身從不授權正文；使用者開口要寫某一場，就是授權），不要對使用者說「正文尚未授權」。`next_questions` 與 `remaining_topics` 只是還可以談的題目，不是待辦清單，不必宣讀。`readiness_report` 的結論只在使用者問「企劃夠不夠開始寫」時轉述。
   - 第四行：使用者決定過的文風欄位，一行一項，寫成「欄位 = 目前的值 <= 當時的來源定位」。列出來的就是使用者的決定；沒列出的標點欄位還是系統暫定值（接入的資料夾則是「作者保留」）。
   - 第五行：每個任務的代號、模式、修訂號、狀態與暫停說明。企劃任務 `PLAN` 是 `ACTIVE` 屬正常。場景任務的暫停說明以「已接受」開頭：這一場已經完成並存成章節，暫停只是保存的方式，不要恢復它；說明最後的括號記著那一章當時的狀況（「這一章還沒寫完」或「這一章到這裡結束」），同一章有好幾場時以代號最大的那一場為準，沒有括號就是沒有紀錄。暫停說明是「草稿未定，暫停」：這一場的草稿還沒被接受。以「已改用」開頭：這個任務已經被新的任務取代，不必理會。暫停說明是別的寫法（較早的對話留下的）：照字面告訴使用者，由使用者說這一場是不是已經完成。場景任務還是 `ACTIVE`：上一段對話沒有走到暫停就結束了；告訴使用者，問那一場的草稿是不是已經接受並存成章節。是：照「存成章節」第 5 步補上暫停。不是：照本節第 5 步「接著改還沒被接受的草稿」處理。
   - 第六行 `stats`：`data.chapters` 依合併稿採用的章節順序列出每一章，最後一項是最後一章；`data.chapters` 是空的表示還沒有存任何章節（這時會有一則英文警告 `No Markdown chapters were found`，屬正常，不必轉述）。再用第七行讀最後一章（也可以用宿主的讀檔工具）。
   - 連續性紀錄：照 [連續性紀錄](continuity-record.md) 的「回來接續時檢查」執行 `continuity-status`，只在有還沒記的章節、記錄後改過的章節或留底有問題時告訴使用者。
4. **告訴使用者目前進度。** 用白話說：存了哪些章節（哪一章記著還沒寫完；沒有紀錄的不要猜，需要時問使用者）、連續性紀錄記了哪幾章、還有幾件待交代的事（`continuity-brief` 的 `open_promises_total`；已過期的要提）、企劃定了什麼、標點哪幾項已經決定、有沒有還沒被接受的草稿。已經完成的場景不說成「暫停中」；使用者問起時說：「這一場已經存成章節；系統把它標成暫停，只是保存的方式。」
5. **依使用者要做的事接下去。**
   - 補企劃或改決定：`planning-set`，`--base-version` 用第三行輸出的 `version`；改已經存過的鍵要加 `--replace`。
   - 寫新的一場：`chapters/` 已有章節檔時走「下一場」。還沒有章節檔、也沒有場景任務時，回到「第一次使用」還沒做完的那一步：第三行的 `requirements_confirmed` 是 `false` 從第 5 步，是 `true` 從第 6 步（第四行已列出標點紀錄時從第 7 步）。
   - 接著改還沒被接受的草稿：只在暫停說明是「草稿未定，暫停」（或任務還是 `ACTIVE`、使用者說那份草稿還沒接受）、而且使用者說要接著改那一份時才做。暫停中的任務先執行第八行 `resume-task`（還是 `ACTIVE` 的不必），之後才新增或改動那個任務資料夾裡的檔案，從「第一次使用」第 9 步接下去；只是讀取不必恢復。暫停期間在任務資料夾裡新增或改動檔案，會讓恢復失敗。
6. **安裝包更新過之後**，舊任務可能回報角色卡已漂移：依訊息改用新的任務代號（照「下一場」建立），已存的章節不受影響。

```text
<Python> -X utf8 -B -c "import sys,json,pathlib; r=pathlib.Path(sys.argv[1]); f=sorted({p for g in ('novel.project.json','*/novel.project.json','*/*/novel.project.json') for p in r.glob(g)}); [print(json.loads(p.read_text(encoding='utf-8-sig')).get('title'), '=>', p.parent) for p in f] or print('(找不到)')" "<工作資料夾>"
<專案工具> status "<專案資料夾>" --json
<工作室> --json planning-status --project "<專案資料夾>"
<Python> -X utf8 -B -c "import sys,json,functools; c=json.load(open(sys.argv[1],encoding='utf-8')); [print(r['field'], '=', functools.reduce(lambda a,k: a[k], r['field'].split('.'), c), '<=', r['source_ref']) for r in c['writingContract'].get('authorResolutions', [])] or print('(沒有作者決定的紀錄)')" "<專案資料夾>/novel.project.json"
<Python> -X utf8 -B -c "import sys,json,pathlib; [print(d['task_id'], d['primary_mode'], d['task_revision'], d['status'], d.get('pause_reason') or '') for d in (json.loads(p.read_text(encoding='utf-8')) for p in sorted(pathlib.Path(sys.argv[1]).glob('.studio-work/*/task-state.json')))]" "<專案資料夾>"
<專案工具> stats "<專案資料夾>" --json
<Python> -X utf8 -B -c "import sys,pathlib; sys.stdout.write(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8-sig'))" "<專案資料夾>/chapters/<章節檔名>"
<工作室> --json resume-task --project "<專案資料夾>" --task <場景任務> --mode drafting --task-revision scene-1
```

## 會遇到的拒絕

| 訊息（節錄） | 意思 | 怎麼做 |
| --- | --- | --- |
| `project directory must be empty` | `planning-start` 要新建專案的資料夾裡已有檔案（隱藏檔也算），而它還不是專案（沒有 `novel.project.json`） | 改用新的子資料夾；是使用者的小說資料就走「已有小說資料夾」 |
| `must not overlap`、`PROJECT_REPOSITORY_OVERLAP`、`ADOPT_TARGET_INVALID` | 專案資料夾與安裝包資料夾重疊（就是它、在它裡面，或包住它）；每個指令都會拒絕，唯讀的也一樣 | 照 [本機核心接入](local-core.md) 的「小說專案放在哪裡」：新建或接入時請使用者另選資料夾；專案已經在安裝包裡時，把路徑與原因告訴使用者，請使用者搬出來，助理不自行搬動 |
| `DESCENDANT_PROJECT_MARKER` | 要接入的資料夾底下，有子資料夾已經是另一個專案（訊息最後是它的相對路徑；同一個專案最多列三則） | 把路徑告訴使用者，由使用者決定：接續那個專案、改接入不含它的資料夾，或自己把它移走；助理不搬動任何東西 |
| `SYSTEM_PATH_CONFLICT`、`ADOPT_INPUT_INVALID` | 前者：使用者的資料夾裡已有同名、不是空的資料夾（訊息指出是哪一個）。後者：宣告沿用的資料夾不存在 | 前者在兩行 `adopt` 加上 `--existing-folder <名稱>`，後者拿掉那個宣告；重新預覽 |
| `TASK_STATE_NOT_FOUND` | 「企劃任務尚未開始」：這個專案還沒執行過 `planning-start`（剛接入的資料夾都是這樣）。「任務尚未開始」：這個場景任務還沒建立，或代號打錯 | 前者執行 `planning-start`（「已有小說資料夾」第 6 步）；後者用「回來接續」第五行核對代號，還沒建立就照「下一場」第 4 步 |
| `TASK_BRIEF_CONFLICT` | `planning-start`：企劃任務早已建立。`build-task-brief`：這個任務代號用過了 | 前者不必再建立，改執行 `planning-status`；後者改用下一個沒用過的代號 |
| `must be a bounded scheme:reference` | `planning-start` 的 `--source-ref`、筆記檔的 `source_ref` 或 `--input` 裡的來源定位格式不對：類別名後面不是半形冒號、冒號後面超過 480 字，或有換行 | 依「來源定位怎麼寫」改正 |
| 「定位要寫成「種類:定位」的單行文字」 | `style-decide` 的 `--source-ref` 或 `author-signoff` 的 `--decision-ref` 格式不對（`STYLE_DECISION_SOURCE_REF_INVALID`、`AUTHOR_SIGNOFF_DECISION_REF_INVALID`）；訊息開頭會說哪裡不對，例如冒號用了全形 | 依「來源定位怎麼寫」改正後重送 |
| `usage:` 開頭，含 `unrecognized arguments`、`expected one argument` 或「只能給一次」（沒有 JSON，結束碼是 2） | 指令的寫法不對：`--json` 放錯位置、某一段文字以 `-` 開頭，或同一個選項給了兩次；指令沒有執行 | 照本機核心接入的「指令怎麼寫」：`<工作室>` 的 `--json` 放在子指令前面，`<專案工具>` 的放在最後；以 `-` 開頭的文字寫成 `--value="-…"`；重複的選項只留一個 |
| `PROJECT_WRITE_LOCKED`（「專案寫入鎖已存在」） | 有一個寫入正在進行，或先前的寫入在完成前被中止，留下了鎖定檔 `.studio/operation-locks/project.lock`。預覽或狀態查詢的 `project_write_lock_present` 是 `true` 時是同一件事 | 先等一下再試一次。仍被拒絕時，確認沒有其他指令在執行，把情況告訴使用者，由使用者刪除那個檔案；使用者明說要助理刪，助理才代為刪除。助理不可以自行刪除，也不改用別的方式寫入 |
| `UNSAFE_PATH` | `--path` 給了絕對路徑 | 改成相對於專案資料夾的路徑（以 `.studio-work/` 開頭） |
| 「輸入檔必須位於指定的外部小說專案內」 | `--notes` 或 `start-task` 的 `--input` 不在專案裡，或給了相對路徑 | 檔案放進專案，並給絕對路徑 |
| 「討論版本已更新」「討論版本已漂移」 | `--base-version` 或 `planning_version` 不是最新 | 執行 `planning-status`，用最新的 `version` 重送 |
| 「此鍵已有不同的值」 | 這個設定鍵已經存過別的值 | 使用者確實要改時，同一行加上 `--replace` 重送 |
| 「核准／動態設定須有…授權定位」 | `approved` 或 `dynamic` 沒附 `--source-ref` | 補上真實來源；沒有就用 `candidate` |
| 「首場契約無效」 | `task_id` 與 `--scene-task` 不同、`continuity_refs` 不是空的，或契約缺欄位 | 依筆記檔骨架改正 |
| 「章回資料夾不是空的」「狀態帳本已有歷史」 | 作品已有章節或狀態紀錄，`planning-scene` 不適用 | 改走「下一場」 |
| 「仍有作者保留欄位」 | 接入的資料夾還沒決定標點 | 請使用者決定，以 `style-decide` 記錄後重試 |
| 「長篇狀態已漂移」 | 狀態帳本在寫好 `canon-snapshot.json` 之後變動過 | 重做「下一場」第 3 步的第三行，改寫該檔，以新修訂號（`canon-2`）登錄，再執行 `prepare-generation` |
| 「已有長篇狀態時至少需一筆…」 | 狀態帳本版本不是 0，`facts` 卻是空的 | 照「下一場」`canon-snapshot.json` 的說明放一筆與本場有關的現有事實，以新修訂號登錄 |
| 「狀態切片 fact 格式錯誤」「狀態切片重複、矛盾或不符合目前帳本」 | `facts` 某一筆多了或少了欄位、重複，或 `value` 和狀態帳本裡的不一樣 | 每筆只留 `domain`、`key`、`value`，`value` 從最新快照原樣照抄；改寫後以新修訂號登錄 |
| 「場景 continuity_refs 未解析到本次狀態切片」 | `continuity_refs` 某一項寫法不對，或它指向的事實不在 `facts` 裡 | 缺的事實補進 `canon-snapshot.json`（以新修訂號登錄）；是 `continuity_refs` 寫錯時，取新的任務代號重做「下一場」第 4 到 6 步 |
| 「場景契約修訂未綁定目前任務」 | 已登錄的 `story-contract.json` 改了內容與修訂號 | 這個任務不能再準備場景：取新的任務代號，重做「下一場」第 4 到 6 步 |
| `TASK_PAUSED`、「任務不是 ACTIVE」 | 任務暫停中 | 先執行 `resume-task` |
| `TASK_NOT_PAUSED` | 對沒有暫停的任務執行了 `resume-task` | 不必恢復，直接繼續 |
| `RECOVERY_MANIFEST_MISMATCH` | 暫停期間任務資料夾被改動 | 把新增的檔案移出，執行 `resume-task`，再放回並登錄 |
| `ARTIFACT_REVISION_CONFLICT` | 已登錄的檔案改過內容，卻用同一個修訂號再登錄 | 用下一個修訂號登錄（草稿是 `draft-2`、`draft-3`…） |
| `ARTIFACT_LEDGER_DRIFT` | 暫停之前，某個已登錄的檔案改過內容卻沒有重新登錄 | 把改過的檔案以下一個修訂號登錄，再執行 `pause-task` |
| `TASK_NOT_READY_TO_COMPLETE` | 對場景任務執行了結案 | 不結案，改用 `pause-task` |
| `TASK_STATE_IDENTITY_MISMATCH`、`INVALID_MODE`、`STALE_TASK_REVISION` | `--mode` 或 `--task-revision` 不符 | 場景任務用 `drafting` 與 `scene-1`；企劃任務用 `setting-room` 與 `planning-1` |
| 「角色卡 SHA-256 已漂移」 | 任務建立後安裝包更新過 | 改用新的任務代號，照「下一場」建立 |
| `FileExistsError` | 複製章節或留底時，目的檔已經存在 | 停下來問使用者，不覆寫；檔名重複就另取檔名 |
| 「草稿是空的，或章節檔裡已經有這份草稿」 | 「同一章的下一場」那一行沒有追加：`draft.md` 是空的，或它的內容已經在章節檔裡 | 不重做；告訴使用者，並確認要接上的是不是這一份草稿 |
| `output already exists; pass --force` | 同名的匯出檔（`.md` 與 `.txt`）已存在 | 問過使用者，同意取代才照「收尾」的寫法加 `--force`，兩個檔都會換掉 |
| `CONTINUITY_` 開頭的代碼 | 連續性紀錄的預覽、寫入或查詢被拒絕 | 見 [連續性紀錄](continuity-record.md) 的「會遇到的拒絕」 |
| `output name must be a filename stem` | 書名含 `/` 或 `\`，不能直接當匯出檔名 | 照「收尾」的寫法加 `--output-name "<檔名主幹>"` |

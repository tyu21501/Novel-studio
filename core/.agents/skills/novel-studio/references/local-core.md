# 本機核心接入

安裝包若附帶「本機核心」（Studio 執行層、專案工具與唯讀引擎），技能資料夾內會有 `LOCAL-CORE.json`。接上核心後，助理能替作者建立專案、保存設定決定與稿件、準備場景和匯出。本文件說明怎麼判斷、怎麼接入、指令怎麼寫、對作者怎麼說，以及專案可以放在哪裡。逐步帶領作者的做法在 [第一次使用與接續](first-session.md)。

三個資料夾的名稱：

- **技能資料夾**：宿主載入技能入口 `SKILL.md` 時所在的資料夾，不是工作資料夾。
- **工作資料夾**：作者啟動助理程式時所在的資料夾。宿主的讀寫檔工具通常只碰得到這裡；讀不到核心不代表核心不存在，核心在不在以接入步驟的檢查指令為準。
- **安裝包資料夾**：核心根目錄（見接入步驟第 2 步）的上一層，裡面有 `README.md`、`core/` 與 `skills/`。

## 先判斷是哪一種情況

依序檢查，採用第一個成立的：

1. **技能資料夾內有 `LOCAL-CORE.json`**：做「接入步驟」，之後每一步用工具還是指令，照下面「工具與指令」決定。宿主同時接上了本機 MCP 工具，或核心資料夾看起來像一個完整倉庫，也照這一條。
2. **沒有 `LOCAL-CORE.json`，但身在完整倉庫或單獨的核心包，或宿主已接上本機 MCP 工具**：
   - 技能資料夾內有 `scripts/novel_agents.py`：這是完整倉庫或核心包。核心根目錄是技能資料夾往上三層；照「接入步驟」做，跳過第 2 步。
   - 宿主的工具清單裡有 `planning_start`、`project_status` 這類工具（名稱前面可能有宿主加的前綴）：本機 MCP 工具已接上，照下面「工具與指令」的對照用工具，順序照各文件。
3. **以上都沒有**：只能在對話裡企劃與寫作，不保存專案與紀錄；如實告訴作者，並依 [可攜模式](portable-mode.md) 工作。

只有工具、不知道核心在哪裡時（第 2 種情況的第二項），下面「工具與指令」表格以外的步驟做不了；如實告訴作者是哪一步。

接入要執行指令，宿主會逐次請作者同意，所以等到真的需要第一個指令時才做：作者說要建立或打開小說資料夾、要接續寫、要匯出或簽收的時候。作者只是想聊構想時先談，不為了判斷情況而執行指令。讀檔工具看不到技能資料夾時，也等到那時候，在接入步驟第 2 步用指令讀 `LOCAL-CORE.json`：讀得到就是第 1 種情況，Python 回報 `FileNotFoundError` 就是沒有這個檔案。

## 接入步驟

每一段新對話做一次，接續舊對話時也要重做：安裝包更新後，核心可能換到另一個資料夾，記在對話裡的舊路徑不能再用。路徑一律由技能資料夾與 `LOCAL-CORE.json` 推得，不要假設安裝包放在哪裡（有的宿主直接使用作者下載的那個資料夾）。

1. 找 Python，需要 3.10 以上。先用一行列出這台電腦上有哪些 Python 指令；這一行不論找到幾個都會正常結束，畫面上不會出現「失敗」：

   ```text
   for n in python3 python py python3.14 python3.13 python3.12 python3.11 python3.10; do command -v "$n"; done; true
   ```

   上面是 bash、zsh 這類殼層的寫法。Windows 的 PowerShell 用這一行：

   ```text
   'python','python3','py' | ForEach-Object { $c = Get-Command $_ -ErrorAction SilentlyContinue; if ($c) { "$_ => $($c.Source)" } }
   ```

   再對列出來的指令，依下面清單的順序逐一確認版本，採用第一個回報 3.10 以上版本的，以下稱 `<Python>`。**一行只放一個指令**，不要用 `;` 或 `&&` 把好幾個串在同一行：串在一起時只要其中一個指令不存在，整行就會被宿主標成失敗，作者會以為出了問題。沒有列出來的指令不必試。那一行本身執行不了（殼層不同）時，才照清單從頭逐一試；某一個回報找不到指令是預期中的結果，換下一個就好，不必告訴作者。


   ```text
   python3 --version
   python --version
   py -3 --version
   python3.14 --version
   python3.13 --version
   python3.12 --version
   python3.11 --version
   python3.10 --version
   ```

   有比 3.14 更新的版本時，照同樣的寫法試它的版本號名稱。都不行時，請作者安裝 Python 3.10 以上版本（python.org 的安裝程式，或系統的套件管理工具），裝好後**關掉助理程式再重新打開**，再回到這一步。這段期間只做對話內的討論，不宣稱已執行任何工具。
2. 讀技能資料夾內的 `LOCAL-CORE.json`；讀檔工具讀不到時，用「指令怎麼寫」裡顯示檔案內容的指令。裡面的路徑都相對於技能資料夾。

   | 欄位 | 意思 | 助理怎麼用 |
   | --- | --- | --- |
   | `core_root` | 核心的位置 | 接在技能資料夾的絕對路徑後面，得到「核心根目錄」 |
   | `project_cli`、`studio_cli` | 專案工具（`novel_agents.py`）、`runtime/studio/main.py` | 就是下面指令裡 `<核心根目錄>` 後面的那兩個檔案；照指令的寫法即可 |
   | `entry_skill` | 核心內的技能入口 | 任務需要完整規則時讀 |
   | `python_minimum` | 最低 Python 版本 | 目前是 3.10；和第 1 步不同時以這個值為準 |
   | `package_version` | 安裝包版本 | 作者問用的是哪一版時回答 |
   | `package_source` | 公開倉庫，寫成 GitHub 的「擁有者/名稱」；可能是 `null` | 見「只有技能、沒有核心」 |
   | `mcp_server` | 本機 MCP 工具的伺服器程式 | 不要自己啟動；要不要接上由作者在宿主設定 |
   | `core_install_manifest`、`core_install_manifest_sha256`、`schema_version` | 核心的檔案清單、清單的雜湊、本檔的格式版本 | 用不到 |

3. 執行兩個檢查指令，各自一行、分開執行（不要和找 Python 的指令串在一起，也不要接 `| head` 或 `Select-Object -First` 這類截斷輸出的寫法：截斷會讓指令以錯誤代碼結束）：

   ```text
   <Python> -X utf8 -B "<核心根目錄>/.agents/skills/novel-studio/scripts/novel_agents.py" system-check
   <Python> -X utf8 -B "<核心根目錄>/runtime/studio/main.py" --json adapter-status
   ```

   - 第一個指令的第一行是 `[PASS] system-check`，第二個指令印出的 JSON 裡 `ok` 是 `true`：核心可用。
   - 第一個指令就被 Python 回報找不到檔案（`can't open file`）：只裝了技能，沒有核心，見下一節；第二個不必執行。
   - 其他失敗：把訊息原樣告訴作者並建議重新安裝；不要自行修改核心裡的檔案。

   這兩個檢查只確認專案工具與 `main.py` 啟動得了，不會逐一核對核心的每個檔案。之後這兩支程式的任何指令印出 Python 的錯誤追蹤（開頭是 `Traceback`）時，也照「其他失敗」處理。

## 只有技能、沒有核心

如實告訴作者：目前只能在對話裡討論與寫作，不會建立小說資料夾，也不會保存任何紀錄；完整功能需要安裝完整的安裝包。

- `LOCAL-CORE.json` 的 `package_source` 有值時，它是 GitHub 上的「擁有者/名稱」，前面接上 `https://github.com/` 就是完整安裝包的網址。對作者說：「完整的安裝包在〈網址〉。請先移除現在這份單獨安裝的技能，再照那一頁的說明安裝；裝好後重新開一個對話。」先移除的原因：兩份同名的技能並存時，助理可能用到沒有核心的那一份。
- 沒有這個欄位或值為 `null` 時，說明來源不明，請作者從當初取得技能的地方安裝完整版本。

之後依 [可攜模式](portable-mode.md) 工作，不假裝已建立專案或執行過工具。

## 工具與指令

本機核心的同一個動作有兩種執行方式，結果相同：各文件裡寫的那一行指令，或宿主接上的本機 MCP 工具。安裝包預設會替宿主設定這組工具；作者的電腦沒有設定檔裡的那個 Python 指令、或作者沒有讓宿主啟用它時，工具不會出現，那就全部用指令。

1. **怎麼知道工具接上了**：宿主的工具清單裡有 `planning_start`、`project_status`、`prepare_generation` 這類名稱（前面可能有宿主加的前綴）。清單裡沒有，就是沒接上；不要為了確認而自己啟動伺服器程式。
2. **接上了**：下表有對應工具的步驟用工具，沒有的用指令。工具呼叫本身失敗時（連不上、逾時、宿主說找不到伺服器，而不是核心回報的拒絕），那一步改用指令，並在同一次對話裡繼續用指令。同一步不要兩種方式都做。
3. **沒接上**：全部用指令。接入步驟（找 Python、讀 `LOCAL-CORE.json`、兩個檢查）不論哪一種都照做，因為沒有對應工具的步驟仍然需要它。
4. **名稱與參數**：工具名稱是指令名稱把 `-` 換成 `_`；參數名稱是選項去掉開頭的 `--`、把 `-` 換成 `_`。只有開關、沒有值的選項（例如 `--write`、`--record`）給 `true`；數字（`--base-version`）給整數，不加引號。例外都列在下表。
5. **路徑**：與指令相同。專案資料夾與 `notes` 給絕對路徑；`path` 與 `request` 給相對於專案資料夾的路徑（以 `.studio-work/` 開頭）。
6. **結果怎麼讀**：工具回傳的 `data` 就是那一行指令加 `--json` 時印出的內容。`main.py` 的指令少一個 `ok` 欄位，其餘相同；專案工具的整份輸出（含它自己的 `ok`、`data`、`warnings`、`errors`）原樣放在 `data` 裡，所以各文件寫的 `data.xxx` 在工具結果裡是 `data.data.xxx`。被拒絕時工具回報錯誤：`main.py` 的拒絕以同一個代碼開頭，專案工具的拒絕是同一句文字，處理方式照各文件的「會遇到的拒絕」。
7. **作者同意的規矩不因為用工具而改變。** 會寫入的步驟一樣先預覽、把內容給作者看、等作者明確答覆，才帶著 `write: true` 與預覽回傳的雜湊再呼叫一次。`source_ref`、`decision_ref`、`consent_ref` 一樣只能填作者自己說過的話。宿主若讓作者對某個工具選了「一律允許」，那只代表宿主不再逐次詢問，不代表作者同意了下一次要寫入的內容。

| 文件裡的指令 | 工具 | 參數的例外 |
| --- | --- | --- |
| `planning-start` | `planning_start` | 無 |
| `planning-status` | `planning_status` | 無 |
| `planning-set` | `planning_set` | 無 |
| `planning-require` | `planning_require` | 多個 `--key` 合成清單 `keys` |
| `planning-scene` | `planning_scene` | 無 |
| `planning-finalize` | `planning_finalize` | 無 |
| `prepare-generation` | `prepare_generation` | 無 |
| `style-decide` | `style_decide` | 多個 `--set` 合成清單 `set` |
| `record-artifact` | `record_artifact` | 無 |
| `pause-task` | `pause_task` | 無 |
| `resume-task` | `resume_task` | 無 |
| `complete-task` | `complete_task` | 無 |
| `revalidate-task` | `revalidate_task` | 無 |
| `author-signoff` | `author_signoff` | 多個 `--chapter` 合成清單 `chapters` |
| `author-signoff-status` | `author_signoff_status` | 無 |
| `continuity-record` | `continuity_record` | 無（`input` 給筆記檔的絕對路徑） |
| `continuity-brief` | `continuity_brief` | 多個 `--about` 合成清單 `about`；`chapter`、`story_time`、`limit`、`max_chars` 給整數；`--focus` 是文字 `focus` |
| `continuity-status` | `continuity_status` | 工具沒有 `--repair-evidence`：補留底維持用指令 |
| `proofread` | `proofread` | 無 |
| 專案工具 `status` | `project_status` | 指令的第一個位置參數是 `project` |
| 專案工具 `adopt` | `project_adopt` | 指令的第一個位置參數是 `project`；多個 `--existing-folder` 合成清單 `existing_folders`。帶 `--tab`、`--status-note`，或 `--exclude` 與 `--exclude-reason` 的接入維持用指令 |
| 專案工具 `export` | `project_export` | 指令的第一個位置參數是 `project` |

表格以外的步驟一律用指令，包括：`build-task-brief`、`start-task`、`record-handoff`（這三個的工具收的是內容而不是檔案，寫法不同，不要照上面的規則硬換）、複製草稿留底檔的那一行、專案工具的 `stats` 與 `author-sources`、`checkpoint-create`，以及各文件裡以 `<Python> … -c` 開頭的指令。

## 指令怎麼寫

各參考文件裡的指令以核心根目錄為基準書寫，實際執行時這樣換：

| 文件裡的寫法 | 實際執行 |
| --- | --- |
| `python -B runtime/studio/main.py …` | `<Python> -X utf8 -B "<核心根目錄>/runtime/studio/main.py" …` |
| `novel_agents.py …`、`scripts/novel_agents.py …`、`python -B .agents/skills/novel-studio/scripts/novel_agents.py …`（專案工具） | `<Python> -X utf8 -B "<核心根目錄>/.agents/skills/novel-studio/scripts/novel_agents.py" …` |

- 每一個指令都加 `-X utf8 -B`。`-X utf8` 讓輸出與讀檔固定用 UTF-8，專案工具自己不會設定。`-B` 讓 Python 不在核心資料夾留下快取檔；兩支程式自己也會避免，這是第二道保險。
- 路徑用正斜線 `/`，結尾不留斜線。小說專案一律給絕對路徑；不要把工作資料夾切到核心資料夾裡。
- `--json` 的位置：`main.py` 放在子指令前面（`main.py --json planning-status …`），專案工具放在最後（`novel_agents.py status "<專案資料夾>" --json`）。
- 檔案參數：`--notes` 與 `start-task` 的 `--input` 給絕對路徑；`--path` 與 `--request` 給相對於專案資料夾的路徑（以 `.studio-work/` 開頭）。
- 讀檔工具讀不到 `LOCAL-CORE.json` 或核心裡的文件時，用下面的指令顯示內容：

  ```text
  <Python> -X utf8 -B -c "import sys,pathlib; sys.stdout.write(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))" "<檔案路徑>"
  ```

### 引號與特殊字元

下面的寫法都在 Linux 的 bash 實際執行過，並比對過存下的文字。

- 每個路徑、每段自由文字預設用半形雙引號包起來。助理自己擬的文字（理由、來源定位）不用半形引號，引用原話用「」。
- 引號裡的內容有 `$`、反引號或反斜線時，不可以原樣放進雙引號：終端機會改寫它，反引號之間的字還會被當成指令執行，而指令照樣回報成功。整段改用半形單引號包，例如 `--value '主角欠債$5000'`。內容有半形雙引號時也改用單引號包。
- 用單引號包的內容裡又有半形單引號時，把那個單引號寫成 `'\''`，例如 `--title 'It'\''s 老王的店'`。
- 文字以 `-` 開頭時，用等號把選項和文字連起來，例如 `--value="-不要太文藝"`、`--title='-$5 的夢'`；分開寫會得到 `error: argument --value: expected one argument`。
- 存下作者的文字之後要核對：指令的輸出會印出存下的文字（例如 `planning-set` 的 `decisions` 裡的 `value` 與 `decision_notes`、`style-decide` 的 `new_value` 與 `source_ref`、`adopt` 預覽的 `title`），把它和原意逐字比對；不同就改正引號再存一次（`planning-set` 重存同一個鍵要加 `--replace`）。`planning-set` 以 `candidate` 或 `pending` 存的那一筆，輸出不會印出來源定位（`approval_ref` 是空的），只核對 `value` 與 `decision_notes`。
- 不確定引號寫得對不對時，先用下面的指令看終端機實際交給程式的文字；最後一個參數照正式指令裡的寫法，連引號一起貼上。書名存下後沒有指令可以改，`planning-start` 的輸出也不會印出書名，所以書名含上面任何一種字元時，一定要先做這一步，結果和原意相同才執行 `planning-start`。

  ```text
  <Python> -X utf8 -B -c "import sys; print(sys.argv[1])" '<要確認的文字>'
  ```

### 還沒有驗證的環境

下面是依各家文件預期的做法；我們只在 Linux 上實際驗證過。在這些環境以實際結果為準，不符時照實告訴作者。

- macOS 的 zsh：預期和上面 bash 的寫法相同。
- 接入步驟第 1 步列出 Python 指令的那一行：bash 的寫法在 Linux 上執行過；PowerShell 的寫法沒有執行過，是照 PowerShell 的文件寫的，執行不了就照該步驟的說明改成逐一試。
- Windows：`py -3` 是 Python 啟動器；安裝 Python 時要勾選加入 PATH。路徑用正斜線也可以，宿主回報的反斜線路徑先改成正斜線。少了 `-X utf8`，中文輸出可能變成亂碼或直接當掉，而且寫入類指令是寫完才當掉，容易誤判為失敗。
- PowerShell：雙引號裡的 `$` 與反引號同樣會被改寫，所以同樣改用單引號包；單引號裡的單引號寫成兩個單引號（`''`），不是 `'\''`。內容有半形雙引號時，先用上面的確認指令試。找不到 Python 指令、但作者知道 Python 的完整路徑時，寫成 `& "<完整路徑>" -X utf8 -B …`：開頭的程式帶引號時，前面要加呼叫運算子 `&`。

### 核心文件裡的舊寫法

任務帳本、工作產物登錄、角色交接與結案的完整規則，在核心內的技能入口（`LOCAL-CORE.json` 的 `entry_skill`）與核心根目錄下的 `docs/NOVEL-WORKFLOW-QUICKSTART.md`；任務需要時再讀。這兩份文件與其他參考文件裡較早的範例是為完整倉庫寫的，除了照上表換掉開頭的程式，還要：

- 不執行 `NOVEL_PROJECT=…` 這類設定變數的行；把 `$NOVEL_PROJECT`、`/external/novel` 這類範例路徑換成專案的絕對路徑，`$NOVEL_TASK` 換成實際的任務代號。
- 把 `--task-revision t1` 換成該任務的修訂號（`task-state.json` 的 `task_revision`；依「第一次使用與接續」建立的場景任務是 `scene-1`，企劃任務是 `planning-1`），把 `user:…` 這類範例定位換成真實的來源定位。
- 行尾的 `\` 只是換行接續，合併成一行再執行。文件說「從倉庫根目錄執行」時，改照本節給完整路徑，不切換資料夾。
- 新專案怎麼建立、步驟的順序與 [第一次使用與接續](first-session.md) 不同時，以後者為準。
- 文件提到、核心根目錄下卻找不到的路徑（例如 `integrations/…`、`runtime/studio/workbench.py`），只存在於維護者的完整倉庫，這裡不能執行。

## 對作者怎麼說

- 每一段新對話第一次執行指令前，先說一次：「接下來助理程式會逐次請你同意幾個指令。這些指令只在你的電腦上執行，用來建立和讀寫小說資料夾；看不懂內容沒關係，可以問我每一個在做什麼。」
- 對作者說話時，專案資料夾叫「小說資料夾」；每一章寫完後記下的記事叫「連續性紀錄」（見 [連續性紀錄](continuity-record.md)）。正式狀態帳本是另一個東西，對話流程不更新它，作者沒問就不提。
- 指令輸出的 JSON、雜湊與版本號是助理自己處理的內部資料，不必唸給作者聽，也不要求作者輸入。
- 結果、警告與被拒絕的原因必須用白話轉述，不可省略。
- `--zh-tw` 輸出第一行的 `[通過] <指令名稱>` 只表示指令執行完成、沒有出錯，不是對稿子或簽收的評語；回答作者時看輸出的內容，不看這一行。
- 表示限制的標示照下表轉述，不可省略。同一種標示在同一段對話裡說一次就夠；作者問起、警告提到的檔案不同，或該步驟的文件要求每次都說時（作者簽收的每一次回報就是），再說一次。

  | 輸出裡的標示 | 對作者說 |
  | --- | --- |
  | `evidence`、`decision_evidence`、`consent_evidence`、`approval_evidence`，值含 `not-independent` | 「這是我照你說的話記下來的，系統沒有另外查證。」 |
  | `reader_qa` 的 `status` 是 `not-run` | 「這份稿子沒有經過獨立讀者的驗收。」這個專案的第一份草稿說一次；專案裡已經有存好的章節時（之前的對話說過了）不必每章再說，作者問起稿子有沒有人看過、算不算定稿時照實回答 |
  | `formal_finalization` 是 `false` | 「這是你自己的簽收，不是正式定稿。」 |
  | 準備場景的收據（`receipt`）裡 `workflow` 是 `legacy-unassessed` | 「這一場是照你確認的設定和場景計畫寫的，沒有另外查閱寫作技法的研究資料。」這個專案的第一份草稿說一次；專案裡已經有存好的章節時不必每章再說，作者問起時照實回答 |
  | `warnings` 裡談章節先後或章號的句子 | 「合併稿裡這幾章的先後，可能不是你要的順序。」說出是哪些檔案；要不要改檔名由作者決定 |

  表裡沒有的英文鍵與值是內部資料；哪些要另外告訴作者，照 [第一次使用與接續](first-session.md) 各步驟的說明。

- 本機核心的指令不連線、不上傳；但助理為了工作而讀取的稿件與設定，會送到該助理自己的模型服務，被問到時照實說。

### 作者問版本或重複的技能

- 「你用的小說工作室是哪一版？」：回答 `LOCAL-CORE.json` 的 `package_version`；作者可以拿它和安裝包 `README.md` 開頭的版本比對。
- 「我有沒有重複的 novel-studio 技能？」：看宿主列出的技能裡有幾個叫 `novel-studio`。只有一個時回答沒有重複。不只一個時，告訴作者各在哪個資料夾；資料夾內沒有 `LOCAL-CORE.json`、或檢查指令找不到核心的那一份，是單獨安裝、沒有本機核心的技能。作者明說要移除時才移除；看不到技能所在的資料夾時照實說，不要猜。

## 小說專案放在哪裡

- 位置由作者決定，助理只問一次，不自行選定。作品內容只存在專案資料夾，核心與技能資料夾不保存任何作品內容。
- 請作者在「要放小說的資料夾」或它的上一層啟動助理程式。專案若在工作資料夾之外，寫檔可能被拒絕：這時請作者改在該資料夾重新開啟助理程式，或用宿主自己的功能加入那個資料夾；不要改用終端機的輸出導向寫入中文內容。
- 專案不能是安裝包資料夾，不能放在它裡面，也不能是包住它的資料夾（例如整個使用者資料夾）；和安裝包並排的資料夾可以。原因：更新時整個安裝包資料夾可能被換掉。程式只擋得住它自己所在的這一份；作者另外下載的安裝包副本，那個資料夾同樣不要用。
- 位置重疊時，兩支程式裡每一個要給專案路徑的指令都會拒絕（唯讀的也一樣），什麼都不寫入。訊息含 `must not overlap`、`PROJECT_REPOSITORY_OVERLAP` 或 `ADOPT_TARGET_INVALID`；訊息裡的 `repository` 與「倉庫」指的就是安裝包資料夾：
  - `main.py`：`planning-start` 遇到還不是專案的資料夾，回 `PLANNING_BLOCKED`，訊息含 `must not overlap`；其他帶 `--project` 的指令回 `PROJECT_REPOSITORY_OVERLAP`。
  - 專案工具：`adopt` 與 `author-sources` 回 `ADOPT_TARGET_INVALID`，訊息含 `must not overlap`；`status`、`export` 沒有代碼，只印一句含 `must not overlap` 的英文。
- 新建或接入時被拒絕：向作者說明原因，請作者另選或新建一個不與安裝包重疊的資料夾（例如「文件／我的小說」這樣的子資料夾）；不要搬動作者的檔案。
- 要接入的資料夾裡面放著安裝包（作者把安裝包放進了自己的小說資料夾）：照樣會被拒絕。告訴作者有兩個做法，由作者選、由作者自己動手：把稿件與設定移進一個子資料夾，再接入那個子資料夾；或先移除安裝、把安裝包資料夾搬到小說資料夾以外，再重新安裝。助理不搬動任何東西。
- 既有的專案已經在安裝包資料夾裡：把它的路徑和原因告訴作者，請作者把整個資料夾搬到安裝包以外。由作者自己搬；作者明說要助理搬，而且指定了目的地時，助理才搬這一個資料夾，其他都不動，搬完對新位置執行專案工具的 `status` 確認。助理不可以自行決定搬動。

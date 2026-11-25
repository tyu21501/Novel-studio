# 受信讀者驗證與定稿匯出

本頁供定稿任務與宿主整合使用；它不是第二個角色入口。先依正式創作角色流程建立候選稿、正式設定切片、編輯報告及讀者發布判定，再由小說總導演完成任務；新增研究角色不取得小說發布核准權。

## 能力與信任邊界

- 預設沒有受信宿主。`independent=true`、不同角色名稱、任意收據、不同目錄或本機新產生一把金鑰，都不能自行證明獨立閱讀。
- 本機驗證器使用 OpenSSH 的 [SSHSIG 驗證](https://man.openbsd.org/ssh-keygen#Y~5) 與預先信任的 Ed25519 公鑰；Python 核心不需要供應商 SDK 或模型 API key。缺少 OpenSSH、信任根或有效收據時，定稿與正式匯出仍停止。
- 公鑰由使用者先核對宿主身分後設定；簽署私鑰只由真正掌管執行脈絡與稽核紀錄的宿主持有，不提供給寫手、編輯、Reader QA 模型、CLI 或 MCP 工具。不要使用 GitHub 登入金鑰兼作驗收簽署金鑰。
- 簽章證明受信宿主簽發的內容未被修改，不會自行證明模型真的讀過文章。宿主必須依實際執行紀錄保證新脈絡、不繼承創作／編輯歷史、只有候選稿可見，並保有 execution、trace、workspace 與模型版本的稽核對照。不能用任意命令或模型自己填寫的 JSON 代替這些紀錄。
- 本包提供驗章端，尚未內建 Codex、Claude、Antigravity 或 ChatGPT 原生的獨立模型執行／收據簽發器。沒有符合條件的宿主時，只能做模擬診斷，不能宣告真人盲測或正式 Reader QA E2E 完成。
- 同一 OS 使用者若能改信任設定、程式或環境變數，就能改信任邊界；本機合作式工作流不是安全沙箱。正式宿主應以不同帳號／唯讀掛載／程序權限隔離信任設定與簽署能力。

## 本機啟動設定

使用者在倉庫及所有小說專案之外建立 `reader-trust.json`，設定下列封閉欄位；值須取自真正受信的宿主與已安裝的 OpenSSH，不使用範例占位值執行。

```json
{
  "schema_version": 1,
  "issuer": "trusted-reader-host",
  "principal": "reader-qa",
  "public_key": "ssh-ed25519 BASE64_PUBLIC_KEY_FROM_HOST",
  "ssh_keygen": "/absolute/system/path/to/ssh-keygen",
  "max_age_seconds": 86400,
  "revoked_receipt_ids": []
}
```

在啟動 CLI／stdio MCP 的宿主環境設定 `NOVEL_STUDIO_READER_TRUST` 為此檔案的絕對路徑。Windows 的 `ssh_keygen` 也須使用真正的絕對路徑。工具參數、小說專案設定與檔案交換都不能提供信任根。設定不可經符號連結或接合點，每次驗章會重讀以支援撤銷；期限為 60 秒至 365 天，過期須由宿主重新驗收，不能手改日期續期。

## 宿主收據契約

原 `release-gate.schema.json` 保持唯一契約。SSHSIG 收據使用 `signature_algorithm=SSHSIG-ED25519`、含時區的 `issued_at` 及 `isolation_policy=fresh-context-candidate-only-v1`；原 HMAC 收據僅供既有同宿主驗證器使用，新的公鑰驗證器不接受它。

宿主先完成只見候選稿的獨立閱讀，再結合確定性契約／正式設定／編輯門檻組成完整發布判定；不得把編輯理由帶入盲讀脈絡。`observed_artifacts` 是該次盲讀真正可見的單一候選檔名，不是虛構的空白限制。

宿主必須從實際執行紀錄建立收據，而非替呼叫端提交的任意內容蓋章。簽署位元組由 `runtime.studio.reader_trust.attestation_message(receipt, expected)` 確定性產生，namespace 固定為 `novel-studio-reader-qa-v1`；排除 signature 本身及內部 `_project_root`，不排除其他簽章欄位。

`expected` 由相同模組的 `verification_scope` 依真正外部專案與帳本計算：專案設定 SHA-256、任務 ID／修訂版、候選路徑／修訂版／SHA-256、所有創作與編輯歷史脈絡、評估脈絡、實際可見檔名、完整發布判定 SHA-256 與目前輸入集合 SHA-256。輸入集合排除收據所在的 release-gate 以避免自我循環；判定雜湊只排除 host_attestation。宿主不能信任工具呼叫端提供的雜湊而不重讀或核對來源。

## 驗證、完成、匯出

在完整倉庫或核心包使用同一 CLI：

```bash
python -B runtime/studio/main.py --json verify-reader --project /external/novel --task TASK --mode finalization --task-revision t1
python -B runtime/studio/main.py --json complete-task --project /external/novel --task TASK --mode finalization --task-revision t1
python -B runtime/studio/main.py --json export-final --project /external/novel --task TASK --mode finalization --task-revision t1 --export-id DELIVERY-1
```

MCP 對應 `verify_reader`、`complete_task`、`export_final`，參數與驗證共用 `StudioApplication`。驗證不執行模型或核准設定；完成仍要求總導演最後交接、定稿授權、目前產物、獨立宿主收據及精確恢復快照。即使帳本已寫成 `COMPLETED`，重送完成或匯出仍會重新驗章。

`export-final` 的正式匯出固定寫入外部專案的 `.studio/exports/<task-id-sha256>/<export-id>/`，不接受任意目的地或覆寫旗標；工作稿匯出與作者簽收寫在 `exports/`，規則不同，見文末「三種匯出與作者簽收」。提交前在同磁碟暫存、再次核對來源與收據，最後原子公開目錄；相同識別且內容完全相同才冪等重播，不同內容拒絕覆寫。中斷若留下 `.export-stage-*`，先核對沒有執行中的匯出再人工處理，不當成已發布交付。

- `manuscript.md`：通過定稿的 UTF-8 正文原位元組。
- `manuscript.txt`：相同位元組的文字副本，`text_policy=lossless-utf8-copy-v1`；不自動移除 Markdown 標記、不轉標點或重排換行。若要轉換樣式，先另行核准轉換與驗收，不沿用原文雜湊冒稱同稿。
- `export-receipt.json`：精簡版本與雜湊，不包含簽署私鑰、完整收據、內部 trace、工作區或絕對路徑。
- `final.zip`：只含上述三個檔案，不是整個小說專案備份。

正文限非空 UTF-8、16 MiB；已知秘密格式命中時停止，不把匹配內容印入錯誤。這是有界秘密檢查，不能宣稱辨識所有私人資料。原稿、帳本與恢復快照不因匯出而被覆寫；ZIP 不帶研究原文、任意專案檔或服務憑證。

## 三種匯出與作者簽收

專案能產生三種合併稿，效力不同，回報時不可混稱：

- **工作稿匯出**：專案工具的 `export`，把 `chapters/` 合併成 `exports/<書名>.md` 與 `.txt`。它不記錄任何決定，也不是驗收。指令與檔案已存在時的處理，見 [第一次使用與接續](first-session.md)「收尾」談合併稿的那一點。章節與署名都相同時，工作稿的內文和簽收的合併稿一樣，差別只在有沒有收據：只有檔名帶 `author-signoff` 的檔案有收據為憑，`<書名>.md` 不能當成簽收的那一份交出去。
- **作者簽收**：作者本人宣告「這些章節就是我的定稿」。`author-signoff` 只記錄作者的決定與當時各章節檔的雜湊，並明載沒有讀者驗收（`reader_qa.status` 為 `not-run`、`formal_finalization` 為 `false`）；它不產生發布門檻，不能當作通過讀者驗收的證據。
- **正式定稿**：上面各節的 `verify-reader`、定稿任務的 `complete-task` 與 `export-final`，需要受信宿主簽發的獨立讀者收據。本包沒有內建能簽發這種收據的宿主程式，所以一般安裝下這條路走不到；這是刻意的設計，作者簽收不改變也不取代它的任何要求。

作者簽收只在作者自己提出時進行；使用者接受一場草稿不等於宣告定稿，助理不主動發起。任何角色（包括總導演）都不能替作者決定；程式無法辨識是誰在呼叫，只記錄呼叫端提供的定位，收據因此標示 `decision_evidence: "caller-recorded-not-independent-human-verification"`。

### 開始之前

新對話裡還沒接上本機核心、也還不知道專案在哪裡時，先做 [第一次使用與接續](first-session.md)「回來接續」的第 1 步與第 2 步：第 1 步重做 [本機核心接入](local-core.md) 的接入步驟，第 2 步找到專案資料夾（找不到就問作者）。簽收只需要這兩步；「回來接續」第 3 步以後（`planning-status`、列出任務、讀最後一章）不必做。

宿主接上本機 MCP 工具時，下面三行可以改用 `author_signoff` 與 `author_signoff_status` 兩個工具，規則照 [本機核心接入](local-core.md) 的「工具與指令」；預覽、給作者看、等作者答覆的順序不變。

下面的指令裡，`<工作室>` 代表 `<Python> -X utf8 -B "<核心根目錄>/runtime/studio/main.py"`，其中 `<Python>` 與 `<核心根目錄>` 來自接入步驟；在完整倉庫或核心包裡，`<工作室>` 就是 `python -B runtime/studio/main.py`。`<專案資料夾>` 是專案的絕對路徑。`--json` 放在子指令（`author-signoff`、`author-signoff-status`）前面。每個路徑與每段文字都用半形雙引號包起來，文字裡引用原話用「」；引號的細節見 [本機核心接入](local-core.md) 的「指令怎麼寫」。

### 簽收的步驟

1. **只確認範圍。** 問作者要簽全部章節，還是哪幾章。這一步還沒有可以記錄的決定，不要把這時候說的話當成決定定位。
2. **預覽。** 執行下面第一行；預覽不寫入任何檔案。預覽不可帶 `--decision-ref` 與 `--expected-plan-sha256`，帶了會被拒絕（`AUTHOR_SIGNOFF_INPUT_INVALID`）。需要時加上下列參數，之後寫入要帶完全相同的一組：
   - `--chapter "<章節檔名>"`：只簽部分章節時，每一章加一個。寫相對於 `chapters/` 的路徑，不含 `chapters/` 本身（例如 `--chapter "001-開端.md"`）。合併稿的章節順序依專案工具的排序，不依參數順序。
   - `--author "<名稱>"`：合併稿上的署名，寫在書名下面一行（`作者：<名稱>`）。不加就用專案設定裡的作者名。預覽輸出的 `author` 是 `null` 時，表示兩邊都沒有名字，合併稿不會有署名：問作者要不要署名、用什麼名字；作者要署名，就加上 `--author` 重新預覽。同一段對話裡作者已經回答過的，沿用那個回答，在預覽說明裡提一句（例如「一樣不署名」），不必再問。
   - `--output-name "<檔名主幹>"`：輸出檔名的開頭，不加就用書名。只寫主幹，不寫路徑與副檔名。實際檔名固定是 `<檔名主幹>.author-signoff-<六位序號>` 加副檔名，不會剛好是作者取的名字，要先告訴作者。
   - 章節多到收據放不下時（大約幾千章），預覽會以 `AUTHOR_SIGNOFF_CHAPTERS_INVALID` 拒絕，並說明每批最多幾章：告訴作者要分批簽收，每一批用 `--chapter` 列出那一批的章節，各自預覽、各自請作者確認、各自寫入。每批以幾百章為限，不要超過訊息給的章數：指令太長時作業系統會拒絕。
3. **把預覽用白話告訴作者，等作者明確答覆。** 沉默、轉移話題或助理自己的判斷都不算同意。要說到：
   - 簽收哪幾章（`scope.chapters` 的檔名與大小）、哪些章不在這次範圍內（`not_selected`）、會產生的檔名（`planned_exports`）、署名（`author`），以及 `warnings` 裡的每一則警告。
   - 合併稿不是把章節檔原樣接起來：最前面會加一行書名，每一章前面會加一行標題，標題就是章節檔名（不含副檔名）；內部標記（`@hook{…}`、`@resolve{…}`）不會出現在合併稿（輸出的 `internal_tags_removed` 是 `false`，表示這份稿子本來就沒有這類標記，不是標記被留下）。章節檔本身不會被改動。先用下面第四行列出每個章節檔的路徑（就是 `--chapter` 要寫的路徑）與第一行；這一行依檔名的字元順序列出，不一定是章節順序，對作者說章節先後時以預覽的 `scope.chapters` 為準：章節若以自己的標題開頭（例如 `# 第二章 渡口`），合併稿在那一章會連續出現兩個標題，檔名在上、作者自己的標題在下。這件事要在寫入之前告訴作者。
   - 這是作者自己的簽收聲明，由助理代為記錄；沒有獨立讀者檢查過這些章節，也不是正式定稿。合併稿的內文不會寫這件事，只有檔名與收據會標示；作者把合併稿交給別人時，要自己說明。
   - 預覽的 `already_signed` 不是空的時：這份內容已經簽收過，照下面「重播與新的一筆簽收」告訴作者。
4. **寫入。** 作者看過預覽、明確表示簽收之後，以和預覽相同的參數加上 `--write --decision-ref "<決定定位>" --expected-plan-sha256 <plan_sha256>` 執行（下面第二行）。`<plan_sha256>` 取自預覽輸出的 `plan_sha256`。
   - `<決定定位>` 記錄作者**看過預覽之後**表示簽收的那句話，不是第 1 步確認範圍時說的話。格式與其他來源定位相同（見 [第一次使用與接續](first-session.md) 的「來源定位怎麼寫」）：英文種類名、半形冒號 `:`、單行文字，冒號後面 1 到 480 字；不可換行，不可用全形冒號「：」。
   - 下面第二行已經把格式寫好，只要換掉兩處：`<作者的原話>` 換成作者看過預覽後實際說的那句話，照原話寫，不替作者補寫，也不照抄本文件的例句；`<今天日期>` 換成宿主提供的今天日期。例如作者在 2026-11-17 看過預覽後說「對，三章都簽」，決定定位就是 `conversation:2026-11-17 作者看過預覽後說「對，三章都簽」`。
   - 收據沒有時間欄位，日期只會出現在決定定位裡，所以知道今天的日期就要寫進去。不知道日期時，把 `<今天日期>` 和它後面的空格拿掉，並告訴作者這張收據沒有記下日期。
   - 預覽之後章節、書名、署名、檔名，或專案設定裡的章節資料夾、匯出資料夾若有變動，寫入會被拒絕（`AUTHOR_SIGNOFF_PLAN_CHANGED`）：重新預覽，把新的預覽給作者確認後再寫入。
5. **回報。** 依寫入的輸出告訴作者：簽收的序號（`sequence`）、涵蓋哪幾章、產生了哪些檔案（見下面「寫入後得到」）、記錄的決定定位；並再說一次這是作者自己的宣告，沒有獨立讀者檢查過，也不是正式定稿。

```text
<工作室> --json author-signoff --project "<專案資料夾>"
<工作室> --json author-signoff --project "<專案資料夾>" --write --decision-ref "conversation:<今天日期> 作者看過預覽後說「<作者的原話>」" --expected-plan-sha256 <plan_sha256>
<工作室> --json author-signoff-status --project "<專案資料夾>"
<Python> -X utf8 -B -c "import sys,pathlib; r=pathlib.Path(sys.argv[1]); [print(p.relative_to(r).as_posix(), '=>', next((l for l in p.read_text(encoding='utf-8-sig').splitlines() if l.strip()), '(空白)')) for p in sorted(r.rglob('*.md'))]" "<專案資料夾>/chapters"
```

### 寫入後得到

- 編號收據 `.studio/author-signoff/<六位序號>-<短雜湊>.json`。
- 合併稿 `exports/<檔名主幹>.author-signoff-<六位序號>.md` 與 `.txt`，以及同名的 `.json`（收據副本）。匯出狀態（輸出的 `status`）是 `AUTHOR_SIGNED_EXPORT`，不是 `FINALIZED_EXPORT`。
- 簽收不覆寫工作稿匯出，也不覆寫先前的簽收；它不寫入 `.studio/exports/`，也不產生 `release-gate.json`。
- 輸出裡 `exports` 各檔與 `sidecar` 的 `state`，是寫入之後把磁碟上的檔案與收據記錄的雜湊再比對一次的結果：`unchanged` 表示檔案與收據相符，`unreadable` 表示檔案在、但目前讀不到。剛寫好的新檔也是 `unchanged`，它不表示「沒有寫入」；這次有沒有寫入新檔看 `written`，是不是重播看 `replayed`。

### 重播與新的一筆簽收

- 新的一筆簽收一定用新的序號。但章節內容、書名、署名與檔名都和某一筆既有收據相同（預覽的 `already_signed` 會列出這些收據），而且 `--decision-ref` 也和那一筆記錄的一字不差時，寫入只是重播：輸出的 `replayed` 是 `true`、`written` 是 `false`，`sequence` 是原來那一筆的序號；不產生新序號，也不新增任何檔案。
- 同一份內容要再簽一份時，要用作者這次新說的決定作為 `--decision-ref`；定位不同才會建立新的一筆，序號預計是預覽的 `planned_sequence`，寫入時才確定。作者這次說的話和已記錄的那一句一字不差時（例如兩次都只說「對」），引號裡照樣照抄原話，在引號外面加一句助理自己的註記，讓定位不同（例如 `conversation:<今天日期> 作者看過預覽後說「對」（同一版本的第二次簽收）`）；寫入後確認 `replayed` 是 `false`。
- 所以預覽的 `already_signed` 不是空的時，不要照 `planned_sequence` 與 `planned_exports` 告訴作者「會多出一份新檔」。先說這個版本已經簽收過（第幾號），問作者是否還要再簽一份；作者要，才用新的決定定位寫入。

### 查詢簽收狀態

簽收之後章節若再改動，或作者問「現在簽收的狀態是什麼」，執行上面第三行 `author-signoff-status`（唯讀）。讀法：

- `chapter_coverage`：逐一列出目前的每個章節。`sequence` 是涵蓋這一章的最新一筆收據；`state` 是這一章現在的內容和那筆收據比對的結果：`unchanged` 表示沒有改動，`changed` 表示簽收之後改過，`unreadable` 表示檔案在、但目前讀不到（檔案權限，或被別的程式占用），無法確認有沒有改動，`not-covered` 表示沒有任何收據涵蓋。回答作者時以它為準。它是 `null` 時，表示目前的章節清單建立不起來，原因在 `chapter_listing_error`。
- `coverage_summary`：上面的彙總。`changed`、`unreadable` 與 `not_covered` 列出有出入或無法確認的章節；`missing` 列出簽收過、現在已不是章節檔的項目，每一項的 `state` 是 `missing`（檔案已不在章節資料夾）或 `not-a-chapter-file`（原來的路徑上還有東西，但不是章節檔，例如變成了資料夾）。
- `latest`：只描述最新一筆收據。最新一筆若只簽了部分章節（例如另外簽一份試閱），`latest.not_covered` 會列出其餘章節，`latest.matches_current_chapters` 會是 `false`；這不表示那些章節沒有簽收。這時看 `chapter_coverage`：其餘章節各由哪一筆涵蓋、是不是 `unchanged`，照實告訴作者。
- `receipts`：每一筆收據各自的章節與匯出檔狀態（`unchanged`、`changed`、`missing`、`unreadable`）。`readable` 是 `false` 的收據讀不出來，不算簽收。
- `project_write_lock_present`：`true` 表示專案寫入鎖的路徑上有東西，這時寫入會被拒絕；做法見 [第一次使用與接續](first-session.md)「會遇到的拒絕」的 `PROJECT_WRITE_LOCKED`。預覽的輸出也有這個欄位。
- `next_step`：依上面的結果寫成的說明，用白話轉述。

作者要知道哪一筆是「涵蓋全部章節、而且章節都沒有再改動」的簽收時，從 `receipts` 找：章節與目前的章節完全相同、每一章都是 `unchanged` 的那一筆。

要重新簽收就從第 1 步再做一次，舊收據保留；作者已經說了範圍時（例如「重新簽一次」指的是和上次相同的章節），第 1 步複述一次範圍請作者確認即可。

### 回報時

- 每次回報都要說明：這是作者自己的宣告，沒有獨立讀者檢查過，也不是正式定稿。
- 本節的指令一律用 `--json`，依輸出的欄位回報。改用 `--zh-tw` 顯示時，第一行的 `[通過]` 只表示指令執行完成，不是對稿子或簽收的判定：沒有簽任何東西的預覽、章節已經改動的狀態查詢，第一行同樣是 `[通過]`。

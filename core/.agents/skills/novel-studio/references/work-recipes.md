# 寫作工作配方

`work-recipes.json` 是機器權威；本頁只說明選擇與使用方式。配方不新增角色、不自動取得寫入授權，也不取代小說專案契約。

原有 11 組寫作配方保持相容（配方 ID 與數量不變；既有簡報要注意的事項見下方「技能更新後的既有任務」）；另有同一總導演調度的 [5 組研究配方](research-recipes.md)。`list-recipes --scope all` 列出合計 16 組，`--scope research` 只查研究。`list-roles`／`show-role --role <role-id>` 查正式角色與版本。

## 選擇表

| 配方 ID | 用途 | 主要模式 |
| --- | --- | --- |
| `project-planning` | 小說企劃與開放決策 | `setting-room` |
| `title-and-blurb` | 書名、短介與長介候選 | `drafting` |
| `outline-design` | 全書、單元、章節或場景大綱 | `setting-room` |
| `scene-drafting` | 新場景正文 | `drafting` |
| `continuation` | 從接受正文的精確邊界續寫 | `drafting` |
| `developmental-review` | 只審不改的發展審稿 | `developmental-review` |
| `zh-tw-proofreading` | 臺灣繁中校對與已授權文字編修 | `line-copy-edit` |
| `continuity-audit` | 時間、知識、資源、關係與伏筆稽核 | `developmental-review` |
| `finalization` | 編輯、獨立讀者與恢復門檻 | `finalization` |
| `submission-summary` | 投稿梗概、作者說明或企劃摘要 | `drafting` |
| `promotional-copy` | 平台適用宣傳文案候選 | `drafting` |

故事設計師交付的契約依配方而定：`project-planning` 與 `outline-design` 交付 `planning-contract.json`（企劃契約），`title-and-blurb`、`submission-summary` 與 `promotional-copy` 交付 `spoiler-boundary.json`（劇透邊界），`scene-drafting` 與 `continuation` 交付 `story-contract.json`（故事契約）。三種契約中作者尚未決定的欄位只寫「作者保留」或「作者保留：說明」，不得由 AI 代為填入；作者決定後在 `author_resolutions` 記錄 `field` 與 `source_ref` 再重新登錄。三個文案配方要求的 `editorial-report.json` 以 `mode` 為 `drafting` 登錄（只審不改，`mutation_performed=false`；這個模式只可在主要模式為 `drafting` 的任務登錄）。`scene-drafting` 與 `continuation` 的選填 `canon-delta.json` 依 `contracts/canon-delta.schema.json` 驗證，由設定管理員登錄判定。

## 執行規則

1. 先以 `list-recipes` 或 `show-recipe` 讀取配方，不憑記憶重建角色、權限或驗收條件。
2. 每個輸入只登錄來源參照、修訂版或雜湊定位；不得把小說正文放進 `task-brief.json`。
3. `user-instruction` 必須指向使用者本次明確要求。配方中的權限只是該要求成立時可建立的精確任務權限，不是長期授權。
4. `build-task-brief` 只接受完整必要輸入；缺少任何必填參照就停止。相同路徑、相同位元組可重播，不同位元組不得覆蓋。
5. 指派故事設計師的七個配方另有選填輸入 `prior-contract`（權威 `task-contract`），重新規劃時用來引用舊任務的契約（見下方「技能更新後的既有任務」）。只執行 `build-task-brief`（不加 `--write`）與 MCP `build_task_brief` 時不檢查它；`--write`、`planning-start` 與 `start-task`（含 MCP `start_task`，以及工作台暫存或手寫的簡報）才檢查：引用須是 `project:.studio-work/<另一任務>/<檔>`，該任務帳本把那個檔登錄為 `story-contract`、`planning-contract` 或 `spoiler-boundary`，目前位元組與登錄的 sha256 相符（`@版本` 須是目前登錄版本的前綴），而且是本配方會登錄的契約種類。不符時以 `INVALID_PRIOR_CONTRACT` 拒絕；種類不同時以 `PRIOR_CONTRACT_KIND_MISMATCH` 拒絕，並建議作者在新契約重新標記「作者保留」。作者排除的來源和其他輸入一樣以 `EXCLUDED_SOURCE_REFERENCE` 拒絕，`prepare-generation` 也會再檢查。這項引用檢查只在第一次建立簡報或任務時執行，重播不受舊任務之後的變動影響；登錄契約時帶入的作者保留紀錄則每次都讀取舊任務目前的帳本，帳本無法讀取時拒絕（`AUTHOR_RESERVED_MEMORY_UNREADABLE`）。
6. 會執行 `prepare-generation` 的任務（例如 `scene-drafting`、`continuation`），建立簡報時要用 `--story-revision`（MCP 為 `story_revision`）帶入本次 `story-contract.json` 的 `revision`：先決定標籤，例如 `story-1`，寫故事契約時填同一個值。生成前檢查會比對兩者，不一致就以「場景契約修訂未綁定目前任務」阻擋。簡報寫入後不能改成不同內容，漏填時要用新的任務 ID 重建。文案任務（`title-and-blurb`、`submission-summary`、`promotional-copy`）改以 `--story-revision` 帶入 `spoiler-boundary.json` 的 `revision`，生成請求的 `story_path` 指向已登錄的劇透邊界（鍵名不變）；不一致時以「劇透邊界修訂未綁定目前任務」阻擋。文案任務不使用 `rules_path`、`native_selection`、`semantic_assessment`、`narrative_context`、研究適用性、回饋或 `assist-scene`。
7. 外部能力全是可選；若需要研究或外部寫入，另依 [能力適配層](plugin-adapters.md)處理，不能靜默擴張 `task-brief.json` 權限。
8. 配方驗收條件是最低集合；專案與使用者可以增加更嚴格條件，不得刪除配方既有條件。
9. 生成前檢查不接受仍有「作者保留」的使用中契約、文風契約或核准決策，也不接受明示引用且仍有保留欄位、不符合所屬任務作者保留紀錄、未登錄或已漂移的企劃契約，以及作者排除的來源；簡報本身無效時，阻擋訊息會附上原因（例如角色卡漂移或配方更新）。

## 技能更新後的既有任務

這次更新改了五個配方的交付契約，在指派故事設計師的七個配方加入選填輸入 `prior-contract`，也改了 `story-architect.md` 角色卡：

- 既有任務的簡報不會被覆寫。這七個配方（企劃、大綱、書名簡介、場景、續寫、投稿摘要、宣傳文案）的既有簡報都會看到 `recipe definition hash drifted` 與另一段更新說明，也會因角色卡雜湊改變而顯示「角色契約版本、角色集合或角色卡 SHA-256 已漂移，須先重新規劃受影響任務；寫作任務以新的任務代號重新規劃，配方有 prior-contract 輸入時可用它引用舊任務的同種契約，以帶入其作者保留紀錄。」其餘四個配方不受影響。
- 更新說明依舊簡報與目前配方交付的契約種類而定：種類相同時（例如場景、續寫的 `story-contract`，或已交付 `planning-contract` 的企劃任務），寫出以舊交付路徑引用的寫法 `--input prior-contract=project:<舊契約>`（企劃任務為 `planning-start --task <新任務> --prior-contract project:<舊契約>`），但只有舊任務帳本已登錄該檔時才能照做：舊任務把同種契約登錄在其他檔名（例如之後另存的修訂檔）時改引用那個檔；舊任務從未開始（沒有帳本）或沒有登錄同種契約時沒有紀錄可帶入，請不加 `prior-contract` 直接以新的任務代號重新規劃，加了會以 `INVALID_PRIOR_CONTRACT` 拒絕。更新說明由不讀帳本的簡報檢查產生，所以只寫出這個條件，不替你判斷。種類改變時說明保留紀錄帶不過去，請作者重新標記「作者保留」；沒有契約的配方只說明以新的任務代號重新規劃。
- 已開始的舊任務帳本保留可查（從未開始的任務沒有帳本）；這些任務都要以新的任務代號依目前配方重新規劃才能生成正文或完成。必要輸入照常各自填入；舊任務帳本已登錄同種契約時，另以選填輸入 `--input prior-contract=project:.studio-work/<舊任務>/<契約檔>`（MCP `build_task_brief` 的 `input_refs` 鍵 `prior-contract`）引用舊任務的契約；企劃任務用 `planning-start --task <新任務> --prior-contract project:.studio-work/<舊任務>/<契約檔>`（MCP `planning_start` 的 `prior_contract`）。新任務登錄同種契約時，會帶入舊任務這一種契約的全部作者保留紀錄：舊任務每一份同種契約的紀錄（包括引用的交付檔之後另存的修訂檔），以及舊任務簡報再引用的舊契約。其他輸入引用另一任務的契約檔時也一樣。沒有引用舊契約的新任務沒有保留記憶。
- 作者保留紀錄只在同種契約之間帶入。交付契約改版前建立的企劃、大綱、書名簡介、投稿摘要與宣傳文案任務交付的是 `story-contract`，現在交付 `planning-contract`／`spoiler-boundary`，舊紀錄帶不過去，`prior-contract` 也拒絕不同種的契約（`PRIOR_CONTRACT_KIND_MISMATCH`）；作者須在新契約中把仍未決定的欄位重新標為「作者保留」，已開始的舊任務帳本保留可查。場景寫作與續寫（仍是 `story-contract`）可以用 `prior-contract` 帶入。
- 先前存下的企劃決策值、批准定位與契約內容，凡以其他寫法提到「作者保留」（例如「版權作者保留」「（作者保留）」），更新後都算格式不正確的標記：`planning-status` 列為阻擋，`planning-scene` 與 `prepare-generation` 拒絕，`revalidate-task`／`complete-task` 回報 `INVALID_REGISTERED_ARTIFACT`；請以 `planning-set --replace` 改寫（取代這類舊值須附作者決定的 `--source-ref`），或以新修訂版登錄改寫後的契約。`novel.project.json` 的 `writingContract`（例如 `hardRules` 的「版權聲明：作者保留所有權利」）同樣會阻擋正文生成，請改成一般措辭（例如「版權所有」）；「作者保留」只用於待作者決定的值。
- `project-planning` 的 PLAN 任務例外：企劃查詢、保存與首場交接照常，`planning-start` 會保留原版簡報並提示；只有完成該企劃任務需要以新任務代號重新規劃。`planning-start --prior-contract` 只能用在既有專案，引用在 PLAN 任務開始時固定（同一引用重跑是冪等，省略時沿用，改成其他引用以 `TASK_BRIEF_CONFLICT` 拒絕），細節見 [零作品啟動與設定清單](zero-project-planning.md)。
- 工作台 profile 綁定 `SKILL.md` 的 SHA-256；技能更新後舊 profile 會以「canonical 技能已變更；需由宿主重新核對 profile」拒絕載入，須由宿主重新建立 profile，工作台模型不能自行解除。

需要人類先整理資料時，可把 `assets/work-recipe-template/WORK_RECIPE_INTAKE.md` 複製到外部小說專案；不要寫回技能倉庫，也不要把表單當成已驗證的 task brief。

```bash
python -B runtime/studio/main.py --zh-tw list-recipes
python -B runtime/studio/main.py --json show-recipe --recipe continuation
python -B runtime/studio/main.py --json build-task-brief --recipe continuation --task TASK-001 --task-revision t1 --project-revision p3 --style-revision s2 --canon-revision c8 --story-revision story-1 --input user-instruction=conversation:current --input accepted-prose=artifact:chapters/chapter-010.md@sha256 --input canon-snapshot=artifact:canon-snapshot@c8 --input approved-outline=artifact:outline@o4 --input style-contract=artifact:STYLE_CONTRACT.md@s2
python -B runtime/studio/main.py --json build-task-brief --recipe continuation --task TASK-002 --task-revision t1 --project-revision p3 --style-revision s2 --canon-revision c8 --story-revision story-2 --input user-instruction=conversation:current --input accepted-prose=artifact:chapters/chapter-010.md@sha256 --input canon-snapshot=artifact:canon-snapshot@c8 --input approved-outline=artifact:outline@o4 --input style-contract=artifact:STYLE_CONTRACT.md@s2 --input prior-contract=project:.studio-work/TASK-001/story-contract.json --project /path/to/novel --write
```

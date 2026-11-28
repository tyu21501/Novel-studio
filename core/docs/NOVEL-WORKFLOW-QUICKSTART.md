# 啟動、回饋與繼續創作

目前可用的是本機企劃／場景契約、狀態切片、候選技法檢索、回饋修訂與生成前置檢查。這些操作不需要模型金鑰，不會自動生成正文、接受設定或發布小說。規則包可完全留在使用者本機；空技法選擇也是合法結果。

以下命令從倉庫或本機核心包根目錄執行。把專案路徑及 `user:`／`artifact:` 定位換成真實記錄，不能把範例識別字當核准證明。小說專案必須在程式倉庫外。

## 1. 建立專案及企劃

```bash
NOVEL_PROJECT=/absolute/path/outside-repository/my-novel
NOVEL_TASK=SCENE-001
python -B .agents/skills/novel-studio/scripts/novel_agents.py init "$NOVEL_PROJECT" --title '作品暫名'
python -B runtime/studio/main.py --json show-recipe --recipe project-planning
```

已有自己的作品資料夾（例如設定主檔與筆記）時，不用 init，改為就地接入。第一行只預覽；確認建立清單後，第二行才寫入。有設定主檔時在兩行都宣告主檔、頁籤與作者排除的來源，而且參數要完全相同（`plan_sha256` 涵蓋它們）：`--setting-master` 是主檔的專案相對路徑；`--tab CODE@LINE` 指向該頁籤一級標題的行號（存成那一行的標題全文；也可寫 `CODE=HEADING`），依主檔由上而下重複；`--exclude` 指向排除的檔案、資料夾或 `主檔#頁籤`，必須附 `--exclude-reason`，否則以 `ADOPT_INPUT_INVALID` 拒絕且不寫入。下例的檔名、代號與行號只是示意：

```bash
python -B .agents/skills/novel-studio/scripts/novel_agents.py adopt "$NOVEL_PROJECT" --title '作品暫名' \
  --setting-master MASTER.md --tab T1@9 --tab T2@35 --tab X9@51 \
  --exclude 'MASTER.md#X9' --exclude-reason '作者排除的頁籤'
python -B .agents/skills/novel-studio/scripts/novel_agents.py adopt "$NOVEL_PROJECT" --title '作品暫名' \
  --setting-master MASTER.md --tab T1@9 --tab T2@35 --tab X9@51 \
  --exclude 'MASTER.md#X9' --exclude-reason '作者排除的頁籤' \
  --write --consent-ref user:your-actual-consent --expected-plan-sha256 <預覽的 plan_sha256>
```

沒有設定主檔時省略這些參數；之後要加入主檔，用 `novel_agents.py author-sources` 預覽與寫入同樣的參數。沒有作者來源設定時，下面的 `setting-scan`／`setting-register` 會以 `SETTING_MASTER_NOT_CONFIGURED` 拒絕。

接入只新增系統設定、帳本與空資料夾，缺文風契約時另建中性模板；作者原檔唯讀。作品資料夾裡已有內容的 `chapters`（或其他系統名稱資料夾：`canon`、`outlines`、`reviews`、`exports`）要在兩行都加 `--existing-folder chapters` 宣告沿用，否則以 `SYSTEM_PATH_CONFLICT` 拒絕；宣告後內容維持唯讀。這些既有章節早於狀態帳本，敘事狀態沒有記錄，首場交接（`planning-scene`）不適用。文風契約的三個標點欄位為「作者保留」：作者決定後修改 `novel.project.json` 的值，並在 `writingContract.authorResolutions` 陣列加一筆 `{"field": "writingContract.punctuation.dialogueQuotes", "source_ref": "user:<作者決定的定位>"}`（只能有 `field`、`source_ref` 與選填 `note`；`field` 須以 `writingContract.` 開頭），記錄前不生成正文，編輯稿也不能登錄。`novel_agents.py status "$NOVEL_PROJECT"` 的 `writingContractReservations` 會列出仍保留、缺紀錄或決定來源被拒絕的欄位；接入中斷時用 `adopt "$NOVEL_PROJECT" --resume-cleanup` 預覽清理（規則見 [零作品啟動與設定清單](../.agents/skills/novel-studio/references/zero-project-planning.md)）。

有設定主檔時，先唯讀讀入並預覽一輪的登錄。預覽成功不代表可以寫入：`required_acknowledgements` 列出的需確認問題（例如一輪項數與 `roundSize`（預設 10）不同時的 `ROUND_SIZE`）由作者決定後，以 `--acknowledge` 列出並重新預覽，`write_possible` 為 `true` 才加上 `--write` 等參數寫入（主檔永不改寫，規則見 [設定主檔](../.agents/skills/novel-studio/references/setting-master.md)）：

```bash
python -B runtime/studio/main.py --json setting-scan --project "$NOVEL_PROJECT"
python -B runtime/studio/main.py --json setting-register --project "$NOVEL_PROJECT" --round 901–910
python -B runtime/studio/main.py --json setting-register --project "$NOVEL_PROJECT" --round 901–910 \
  --acknowledge <預覽列出的 issue_id> --write --source-ref user:your-actual-instruction --reason '登錄理由' \
  --expected-plan-sha256 <加入確認後重新預覽的 plan_sha256>
python -B runtime/studio/main.py --json setting-history --project "$NOVEL_PROJECT" --key 905
```

先與使用者確認本次目標、人物／世界必要設定、視角與知情範圍、語氣、目前場景功能；遠期情節可以待定。保存實際決策定位，準備 `STYLE_CONTRACT.md` 與目前需要的企劃／場景目標。系統的 provisional 預設不等於使用者已核准。

從零企劃的任務（預設 PLAN）要結案時，先執行 `python -B runtime/studio/main.py --json planning-finalize --project "$NOVEL_PROJECT" --source-ref user:your-actual-instruction`，由目前企劃版本產生並登錄企劃交付物（未決欄位一律寫「作者保留」，不由 AI 補寫），再照[零作品啟動與設定清單](../.agents/skills/novel-studio/references/zero-project-planning.md)記錄交接並結案；企劃不結案也能繼續使用。

場景契約就緒後建立生成任務；仍未核准時可建立待定的生成請求，前置檢查會保持阻擋。

```bash
python -B runtime/studio/main.py --json build-task-brief \
  --recipe scene-drafting --task "$NOVEL_TASK" --task-revision t1 \
  --project-revision p1 --style-revision s1 --canon-revision c1 --story-revision story-1 \
  --input user-instruction=user:your-actual-instruction \
  --input canon-snapshot=artifact:canon-snapshot-c1 \
  --input approved-outline=artifact:your-approved-scene-goal \
  --input style-contract=artifact:style-s1 \
  --project "$NOVEL_PROJECT" --write
python -B runtime/studio/main.py start-task --project "$NOVEL_PROJECT" \
  --input "$NOVEL_PROJECT/.studio-work/$NOVEL_TASK/task-brief.json"
```

## 2. 準備本場景，而非重讀全庫

由使用者或協助規劃的宿主，在 `.studio-work/SCENE-001/` 建立以下 JSON；應以實際討論填入，不能以空白占位冒充完成：

- `story-contract.json`：[場景契約](../.agents/skills/novel-studio/contracts/story-contract.schema.json)。填入視角、人物知情、時間、地點、場景功能、起始狀態、阻力、預期變化、結尾效果與揭露限制；`revision` 是 `story-1`，必須和建立任務時的 `--story-revision` 相同，否則生成前檢查會阻擋。
- `canon-snapshot.json`：[狀態切片](../.agents/skills/novel-studio/contracts/generation-canon-snapshot.schema.json)。從專案設定的 `paths.stateLedger` 取得目前版本、檔案 SHA-256 及本場相關 `facts`。既有 domains 包括 canon、knowledge、objects、resources、injuries、deadlines、foreshadowing、promises、payments 等；不用另建角色／事件帳本。既成事件可保存為有接受證據的 canon 事實。首場可使用真正空的初始帳本與空 facts，不必捏造過去章節。
- `generation-request.json`：[生成請求](../.agents/skills/novel-studio/contracts/generation-request.schema.json)。指定必要決策、狀態、規則路徑、偏好與預算。`story_path`／`canon_path` 用專案相對路徑；`rules_path:null` 表示暫不使用研究。

決策狀態含義：`candidate` 候選、`pending` 待定、`rejected` 否定、`withdrawn` 撤回、`approved` 已核准硬約束、`dynamic` 明示可調整的軟設定。只有後兩者進入生成 brief；必要項目若不是後兩者就阻擋。核准／動態項目必須有實際 `approval_ref`，並保留目前值。撤回場景提案不會刪除既有正式 canon。

場景的 `continuity_refs` 用 `canon-snapshot.json#domain/key` 指向所選 facts。規則及狀態不包含整本參考書。`limit` 是規則數；`max_chars` 是字元預算，不是已測量的 token 節省。

登錄三份產物：

```bash
python -B runtime/studio/main.py record-artifact --project "$NOVEL_PROJECT" --task "$NOVEL_TASK" --mode drafting --task-revision t1 --path ".studio-work/$NOVEL_TASK/story-contract.json" --kind story-contract --role story-architect --revision story-1
python -B runtime/studio/main.py record-artifact --project "$NOVEL_PROJECT" --task "$NOVEL_TASK" --mode drafting --task-revision t1 --path ".studio-work/$NOVEL_TASK/canon-snapshot.json" --kind canon-snapshot --role canon-steward --revision c1
python -B runtime/studio/main.py record-artifact --project "$NOVEL_PROJECT" --task "$NOVEL_TASK" --mode drafting --task-revision t1 --path ".studio-work/$NOVEL_TASK/generation-request.json" --kind tool-report --role director --revision r1
python -B runtime/studio/main.py --json prepare-generation --project "$NOVEL_PROJECT" --task "$NOVEL_TASK" --task-revision t1 --request ".studio-work/$NOVEL_TASK/generation-request.json" --record
```

前置檢查會拒絕未核准必要企劃、明列衝突、結構化狀態矛盾、漂移的切片、缺失引用及超額上下文。它無法保證偵測所有自然語言矛盾。

契約、`novel.project.json` 的 `writingContract` 或核准決策仍寫「作者保留」時也會阻擋，直到作者決定並在 `author_resolutions`（文風契約為 `writingContract.authorResolutions`）記錄 `field` 與 `source_ref`；文風契約的決定紀錄格式錯誤時，訊息會先指出錯在哪一筆。明示引用的企劃契約仍有保留欄位或不符合所屬任務的作者保留紀錄（同任務另一份企劃契約保留了某欄位，引用的版本卻已填寫且沒有作者決定），或引用作者排除的來源時同樣阻擋。重新規劃的任務建議以 `--input prior-contract=project:.studio-work/<舊任務>/<契約檔>` 引用舊任務的同種契約（會核對引用）；任何輸入引用另一任務的同種契約都會帶入其作者保留紀錄（規則見 [工作配方](../.agents/skills/novel-studio/references/work-recipes.md)）。

書名簡介、投稿摘要與宣傳文案改用 `title-and-blurb`、`submission-summary` 或 `promotional-copy` 配方：故事設計師登錄 `spoiler-boundary.json`（劇透邊界），`--story-revision` 帶入劇透邊界的 `revision`，生成請求的 `story_path` 指向它，`rules_path` 保持 `null`。文案任務直接執行 `prepare-generation`，不使用研究規則、語義選用、敘事切片、回饋或 `assist-scene`。

## 3. 套用使用者修正

建立專案內的 `feedback.json`，格式見 [回饋契約](../.agents/skills/novel-studio/contracts/scene-feedback.schema.json)。核心欄位如下：

```json
{
  "feedback_id": "F1",
  "expected_request_sha256": "填入目前 generation-request 檔案的 SHA-256",
  "user_reference": "user:實際回饋記錄定位",
  "reason": "本次修正理由",
  "scope": "current-and-following",
  "decisions": [{"key": "tone", "value": "實際偏好", "status": "dynamic"}],
  "preferences": {},
  "state_refs": null
}
```

上例為欄位說明，須換成真實雜湊及回饋後才能執行。`scope:current` 僅本場；`current-and-following` 容許後續場景明示承接。`preferences` 以規則 ID 對應 `{"action":"disable" 或 "replace" 或 "clear","guidance":"覆寫文字或空字串"}`；一般語氣／節奏偏好可放在動態決策。`state_refs:null` 重新讀取本場所選的當前狀態；要增減切片時提供 `[{"domain":"knowledge","key":"實際鍵"}, ...]`，仍須滿足場景連續性引用。

```bash
python -B runtime/studio/main.py --json apply-feedback --project "$NOVEL_PROJECT" \
  --task "$NOVEL_TASK" --task-revision t1 \
  --request ".studio-work/$NOVEL_TASK/generation-request.json" \
  --feedback "$NOVEL_PROJECT/feedback.json"
```

結果回傳 `successor_request_path`。舊請求、舊切片與回饋事件完整保留；舊請求再生成時會提示已被後繼版取代。相同 ID／相同內容重送是冪等，不同內容會拒絕。若中斷，保留現場並重送同一份回饋；既有不同位元組不會被覆蓋。

對回傳的後繼路徑重新執行 `prepare-generation --record`。候選／拒絕項仍會保持阻擋，不會因成功保存回饋就變成可生成。

正式 canon／人物事件狀態不由回饋命令默改。由設定管理流程核對已接受內容及使用者核准後，沿用現有狀態工具的版本檢查，例如先 `project_state.py apply --dry-run`，確認後才寫入外部專案狀態。不要為遷就工具捏造已完成章節；既有狀態工具按實際章序保存快照，不規定故事必須使用何種章節配方。更新後再以一個新回饋 ID 刷新場景切片。既有正文完全不在這些命令的寫入範圍。

## 4. 繼續下一個場景

先按前述流程建立下一場自己的契約、相關 facts 與生成請求。再明示承接前一場的最新後繼請求：

```bash
python -B runtime/studio/main.py --json inherit-feedback --project "$NOVEL_PROJECT" \
  --source-task SCENE-001 --source-revision t1 \
  --source-request .studio-work/SCENE-001/generation-request-F1.json \
  --task SCENE-002 --task-revision t1 \
  --request .studio-work/SCENE-002/generation-request.json \
  --feedback-id INHERIT-1 --user-reference user:實際續作授權
```

只承接標為後續適用的決策與偏好；不承接前場的故事內容、人物知情或事件切片。新場仍讀自身當前狀態。結果再次回傳後繼路徑，須重新準備生成 brief；不會暗中搜尋所有小說或改動其他專案。

## 5. 使用本機研究包

先核對使用者授權、包 manifest／SHA-256／schema，再將候選 JSON 留在外部專案任務工作區，以 `research-brief`／`research-analyst` 登錄，將其路徑填入生成請求。新的研究包不需要隨程式發布或上傳。

`research-rule-brief --catalog <本機候選JSON> --query <查詢JSON>` 同時支援通用候選格式與原生 Stage34 格式。原生 [選用契約](../.agents/skills/novel-studio/contracts/stage34-selection.schema.json) 保留來源、觀察／效果推論、限制、變體及校正。條件 unknown 就不選，空選擇合法，不自動升為 R3/R4。

回饋發生後，原生語義條件重設為 unknown；不是沿用上一場的判斷。需要重新選用時，以新的回饋 ID 提供 `native_selection`，逐條保存判斷理由並綁定目前場景／狀態雜湊。硬性設定、使用者偏好及現況始終優先，規則包不用重讀原書。`clear` 只撤銷偏好覆寫，不代表某候選效果已驗證。

## 6. 真實模型執行與限制

本機核心包只提供規劃、狀態與前置檢查，沒有付費模型依賴。完整 checkout 的可選託管入口為 `runtime/openai/main.py director`／`workflow`，另須指定 `--project`、`--task`、`--task-revision`、`--generation-request` 與任務輸入。宿主 Python API 對應 `OpenAIRuntimeAdapter(generation_request={project,task,task_revision,request})`。前置檢查必須在 SDK／供應端呼叫前通過。

實際使用還需要使用者另行授權模型執行及費用、可用 SDK／憑證、供應端連線和額度核實，以及宿主安全保存輸入／結果。這個入口只用離線替身驗證過呼叫邊界，未驗證真實模型、額度、創作品質或讀者效果。輸出仍是候選；接受正文、正式狀態變更與定稿各走原有審稿／設定／獨立讀者流程。

目前單一生成 JSON 讀取上限 2 MB、生成上下文上限 50,000 字元；超限須縮小任務或另行改善狀態讀取，不能默默裁切必要設定。原生條件仍需可追溯的語義判斷；使用者定位欄位是本機記錄，不是獨立身份認證。其他宿主須主動接入此流程；任意自行呼叫低階模型不在這個入口的控制範圍。

工程檢查通過不能當作小說品質或四平台實跑驗收。

宿主能力、token 預算、局部修訂與接受後敘事記憶見 [進階操作](HOST-MEMORY-WORKFLOW.md)。新 token 模式不改變既有企劃／canon／獨立讀者權威。

## 7. 作者的文風決定與作者簽收

兩組指令都先預覽、經作者同意才寫入；定位由呼叫端記錄，不是獨立的人工驗證。

```bash
python -B runtime/studio/main.py --json style-decide --project "$NOVEL_PROJECT" \
  --set 'writingContract.punctuation.dialogueQuotes=<作者決定的寫法>' --source-ref user:your-actual-decision
python -B runtime/studio/main.py --json author-signoff --project "$NOVEL_PROJECT"
python -B runtime/studio/main.py --json author-signoff-status --project "$NOVEL_PROJECT"
```

- `style-decide` 記錄作者對文風契約欄位的決定（三個標點欄位，以及目前或接入時為「作者保留」的欄位）。預覽列出每個欄位的舊值、新值與 `plan_sha256`；寫入時以相同參數加上 `--write --expected-plan-sha256 <plan_sha256>`，並在專案的 `.studio/style-decisions/` 留下編號收據。規則見 [零作品啟動與設定清單](../.agents/skills/novel-studio/references/zero-project-planning.md)。
- `author-signoff` 讓作者宣告選定的章節是自己的定稿。預覽列出章節與 `plan_sha256`；寫入時以相同參數加上 `--write --decision-ref <作者決定的定位> --expected-plan-sha256 <plan_sha256>`，產生合併稿與編號收據。收據明載沒有讀者驗收，也不是正式定稿；它不取代 `verify-reader` 與 `export-final`。三種匯出的差別見 [受信讀者驗證與定稿匯出](../.agents/skills/novel-studio/references/reader-finalization.md) 的「三種匯出與作者簽收」。

## 8. 連續性紀錄

每一章寫完後，把之後還用得到的事（誰知道什麼、發生了什麼、留下哪些待交代的事）記成作者確認過的記事索引。它存在專案的 `.studio/continuity/`，不是正式設定：不改狀態帳本與伏筆登記表，也不進 `prepare-generation` 的檢查。

```bash
python -B runtime/studio/main.py --json continuity-record --project "$NOVEL_PROJECT" --input "$NOVEL_PROJECT/.studio-work/continuity/chapter-001.json"
python -B runtime/studio/main.py --json continuity-brief --project "$NOVEL_PROJECT" --actor '<視角人物>' --focus '<這一場的構想>'
python -B runtime/studio/main.py --json continuity-status --project "$NOVEL_PROJECT"
```

- `continuity-record` 先預覽（不寫入），列出每筆紀錄的白話說明、要讓作者知道的事與 `plan_sha256`；寫入時以相同參數加上 `--write --source-ref <作者確認的定位> --expected-plan-sha256 <plan_sha256>`。每次寫入是一個只新增、以雜湊串接的紀錄檔，並留一份章節檔的副本當出處；定位由呼叫端記錄，不是獨立的人工驗證。
- `continuity-brief` 唯讀：寫下一場之前查閱已記下的事實、視角人物知道與相信的事、未交代與已過期限的事項。只有記下來的才查得到，沒有列出不代表沒有發生。加上 `--focus`（一兩句這一場的構想）時，和這一場對得上的舊紀錄排到前面，並列出會碰到的未交代事項（`related_open_items`）與建議重讀的章節行號（`reread`）；那是字面比對，換了說法就對不上。
- `continuity-status` 唯讀：檢查紀錄鏈、還沒記的章節檔、記錄後改過的章節與出處副本，並列出已經用過的人物名稱與事實主題（`roster`）；`--graph` 另外輸出人物與紀錄的關聯，`--repair-evidence` 補回遺失的副本（只在章節檔與記錄當時相同時）。
- 筆記檔格式、對作者的說法與各種拒絕見 [連續性紀錄](../.agents/skills/novel-studio/references/continuity-record.md)；設計與限制見完整倉庫的 `docs/architecture/CONTINUITY-RECORD.md`。系統只驗結構、出處與可判定的矛盾，不判斷內容是否符合正文。

## 9. 機械校對

```bash
python -B runtime/studio/main.py --json proofread --project "$NOVEL_PROJECT" --path '.studio-work/SCENE-002/draft.md'
```

唯讀，只列提醒，不改檔、不擋任何步驟。檢查半形標點夾在中文裡、引號與刪節號和專案標點設定（`writingContract.punctuation`）不一致、重複的標點、多餘的空白、常見的簡體字（只收在正體文字裡沒有其他用法的字，寧可漏報）。同音或形近的錯字、漏字、用詞與人名前後不一致查不到；對話流程裡助理在工具之後還要自己通讀一遍，見技能參考「第一次使用與接續」的「給使用者看之前先校對」。破折號的寫法由專案決定，不檢查。

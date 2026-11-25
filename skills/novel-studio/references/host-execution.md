# 宿主實際接入流程

這是既有 director／scene-writer／canon-steward 的操作補充，不新增角色或技能入口。使用者以自然語言提供目標與接受／退回；JSON、定位和 hash 是助理與宿主處理的內部產物，不要求使用者手填。

## 每次準備場景

本完整技能已附十九模組手冊及六方向候選資料；純提示詞或精簡包仍以實際存在的檔案為準。手冊是研究建議，六方向 `catalog.json` 仍沿用既有 `research-rule-brief`，不另建規則引擎。`rules_path=null` 只表示沒有掛接這份 catalog，不能由此推論沒研究可用或已查無適用方法。

1. director 先載入已登錄 task-brief、story-contract、狀態切片、候選規則，以及本專案相關任務；保持既有企劃與狀態門檻。
2. 寫前先說清本次要解決的具體問題，用 `research-support` 查既有模組／候選，或按需讀手冊。工具只讀選定分片；不整庫載入，也不重新核驗原小說。不能只靠標籤、排序或摘要省略的觀察判斷適用。
3. 助理在 notes 的 `research` 填問題、已查候選與結論。每個候選附本案理由、可解析的 `scene:`／`viewpoint:`／`state:` 依據、前提、失效限制；採用者再說明本作怎麼寫、預期文本徵象與編輯問題。可查後不採用，也可保留未知；不強制某種情節、文風或方法數。這是助理語義判斷，欄位齊全不證明判斷正確。
4. 六方向 catalog 的選用仍用 `judgments`，沿用既有 `rule_id`、語義理由與現有場景／狀態引用；原生候選仍走 `native_selection`。`research` 用既有模組資料提供完整閱讀材料，沒有把十九模組複製成新 catalog。
5. 助理選相關 `memory_tasks` 並填實際 `user_ref`／`reason`，把 notes 存在外部專案，再執行 `assist-scene`。新版預設要求 `research`，計算來源與上下文綁定，先檢查完整輸入預算，才沿既有回饋鏈建立後繼請求。來源文字不靜默截斷；若回饋提交後意外無法準備，返回阻塞原因及後繼路徑，不宣稱已備妥。使用者回饋後舊研究判斷失效，需按新情況重評，不改舊請求或原稿。
6. 使用返回的 `writer_handoff.input` 給 `scene-writer`：它包含實際機制、邊界、來源錨點、本作決策與文本徵象；不要縮成 ID 或「照研究寫」。再呼叫 `prepare-generation` 也會重驗來源與版本，並把同一研究內容放入 `prompt`。既有 OpenAI director 接收的即為這份預檢 `prompt`；是否進一步完整轉交專家，仍須宿主／總導演遵照本步並保留實際呼叫證據，工具不冒稱專家已執行。
7. 寫手完成候選後，編輯用真實稿件位置支持、反駁或標示未觀察到方法，說明對人物、因果、對白、節奏與語感的具體影響。`assist-scene` 與有記錄的 `prepare-generation` 會把實際準備內容存為既有任務的 tool-report；可用 `research-use-review` 核對已登錄稿件的位元組與行範圍。同請求有多份準備時須用 `--handoff` 明示 `artifact_path`，不猜測是哪次寫作。回饋後仍可讀原準備做歷史編修，但不能恢復舊請求的生成資格；稿件與準備的關聯仍由呼叫者指定，並非模型確實使用的證據。它不改稿、不核准發布，也不驗證「讀起來更好」的主張。

查詢範例只讀既有研究，沒有模型呼叫：

```bash
python -B runtime/studio/main.py --json research-support
python -B runtime/studio/main.py --json research-support --module viewpoint_voice --candidate viewpoint-functional-distance
python -B runtime/studio/main.py --json research-support --module continuity_causality --candidate learned_options:0
python -B runtime/studio/main.py --json research-support --module continuity_causality --candidate boundary_options:0
```

`guide` 代表該模組的既有手冊節。核心候選保留實際來源機制、邊界或單作品觀察及錨點；源資料中的 `validated_cross_work` 是歷史標籤，不是本次重新驗證，更不是本作有效或 R4 晉升。來源觀察不能當作待寫情節或照抄的語句。

## 版本與能力邊界

新版 `assist-scene` 缺判斷會拒絕；明示 `--legacy-unassessed` 才走舊版相容。直接讀舊 generation request 也可相容，但回報 `LEGACY_NOT_ASSESSED`，沒有新版 `writer_handoff`，不能稱為新版研究支援完成。沒有原始研究資料不妨礙讀包內方法；支援檔案全缺時明示 `SOURCE_UNAVAILABLE`，不捏造無匹配結論。

目前程式可驗證資源位元組、定位、上下文及輸入準備，不能證明語義適配、模型確實採用、讀感改善或真人接受。`dispatch_status=NOT_SENT`、`model_execution=NOT_RUN` 不得改口成已生成。編輯觀察與真人回饋分開；工程測試綠燈不能覆蓋實際退回。只有提示詞的宿主依相同順序由助理實作與回報能力；缺 runtime 不堵住一般聊天，也不假造執行收據。

## 真人接受後

宿主從實際使用者訊息取得 source_ref、原始回覆、明示 outcome、理由及修訂結果，呼叫 Python `runtime.studio.host_workflow.capture_feedback`；它自動綁定已登錄 draft 的 hash。這是宿主層操作，**不暴露為模型 tool**，也不是任意模型輸出可以申請的授權；由助理自己下指令的宿主（例如附本機核心的安裝包）沒有另外的宿主層程式，助理不得自行呼叫這個函式或代建真人接受紀錄，接受只體現在章節檔與收尾說明（見 [第一次使用與接續](first-session.md)）。來源必須確實是人類；不清楚是否接受就維持候選並向使用者確認語意，不能把沉默當接受。

scene-writer／canon-steward 僅整理有行定位的觀察 annotations，不決定接受狀態。宿主或助理用 `assist-experience` 引用已保存的真人記錄與正文；工具核對版本並自動建立不可覆寫事件。rejected 只能保存退回原因，不能提交聲音記憶。下一場 assist-scene 依相關任務自動選最新有效 head。資料留在外部小說專案；既有快照與恢復流程保留。

來源記錄是可追溯的宿主紀錄，並非密碼學身份認證；沒有真正使用者訊息時不要建立 human origin。案例不是模型權重訓練，亦不授予 Reader QA 或正式設定權限。

## 實際 SDK 預算與用量

可選 OpenAI SDK 預算模式要求 execution.dispatch。已離線核對 SDK 0.22.3 的 Responses serializer；未知版本／模型／推理參數須拒絕，不能默認回退。完整每回合的 instructions、input（含工具結果）、tools、output schema 都在 SDK 送出前計量。可用 tokenizer 優先，但序列化與服務端 framing 有差異，明示 estimate；不接受估算時阻擋，不能冒稱精確供應商計量。

max_tokens 映射到 Responses max_output_tokens；reasoning_effort 映射到 reasoning.effort。OpenAI 沒有獨立推理 token 硬上限，本入口要求 shared-output-cap：輸出與推理共用總上限，不保證可見正文長度。truncation=disabled，禁止為符合預算自動丟棄設定。逐回合及整次 requests/input/output 上限均檢查，缺 usage 或超限後不追加呼叫。

生成成功或失敗時自動把 metadata 用量收據存入既有任務 tool-report，僅含 hash、計量方式、參數與 usage，不存完整 messages 或正文。費用、快取節省仍需帳單證據。串流、遠端隱藏 context、不透明／多模態內容及 hosted tools 暫不支援此可計量入口，明示阻擋；既有未選用 dispatch 的呼叫介面相容，但不宣稱已取得上述預算保護。

尚無作品時先走 [零作品企劃](zero-project-planning.md) 的 planning-* 入口，再接首場 prepare-generation；不要用假稿件建立接受記憶。

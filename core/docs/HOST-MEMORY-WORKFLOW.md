> 以下 JSON 是宿主／助理的內部欄位說明，不要求使用者手填；優先使用 [助理與實際 SDK 接入](SDK-DISPATCH-INTEGRATION.md) 的 assist-* 與自動收據。

# 宿主預算、敘事記憶與案例續作

先依 [基本流程](NOVEL-WORKFLOW-QUICKSTART.md) 建立倉庫外專案、有效任務與已登錄場景請求。以下新增入口均為本機操作，不建立憑證、不呼叫付費模型。舊請求不必新增欄位，仍使用原有 50,000 字元防護。

## 能力與 token 計量

`generation-request.json` 可新增 `execution`；它只屬執行設定，不寫入人物、世界觀或偏好。能力欄位不可省略，但未知值使用 null／unknown：

```json
{
  "profile": {
    "host": "existing-host",
    "model": "actual-model-id",
    "model_version": "unknown",
    "profile_version": "local-1",
    "evidence_ref": "",
    "limits": {
      "input_tokens": null,
      "output_tokens": null,
      "thinking_tokens": null,
      "shared_context_tokens": null
    },
    "structured_output": null,
    "thinking_in_output": null,
    "cache": {"supported": null, "api": null}
  },
  "budget": {
    "output_tokens": 1000,
    "thinking_tokens": 0,
    "overhead_tokens": 0,
    "allow_estimate": false
  }
}
```

這是能力未知的欄位範例，**不能宣稱適合模型執行**。輸出 1000 僅示範任務預留，不是供應商預設或建議。以實際版本文件／宿主能力替換數值並填入 `evidence_ref`，再依本場需求設定 output、thinking 與宿主提示／工具額外預留。thinking_in_output 明示推理是否佔用 output 上限；未知而要求推理預留時阻擋。共享 context 與分立 input/output 上限同時存在時，各自檢查，不猜測所有模型相同。零 thinking 預留不等於已對某 API 關閉推理。

計量優先序為：綁定目前模型／上下文的 provider-count 或 tokenizer 收據 → 宿主 Python 提供的 tokenizer callback → 明標 UTF-8 位元組估算。估算不是實際 token 數或通用安全上界；`allow_estimate:false` 時阻擋估算放行。

可先建立 `{ "prompt": <目前場景 brief>, "execution": <上述執行設定> }` 檔案，取得 digest、計量方式與阻擋理由：

```bash
python -B runtime/studio/main.py --json execution-plan --input /absolute/path/plan.json
```

可信任宿主 Python 可呼叫 `plan_context(prompt, execution, tokenizer=host_count_tokens)`；callback 必須由宿主程式提供，不從請求字串載入任意模組。CLI 不自動連線計數服務。已有計量收據時，在 `execution.measurement` 填入：

```json
{
  "method": "provider-count",
  "tokens": 1234,
  "context_sha256": "由 execution-plan 回報並與實際序列化 prompt 相符的 SHA-256",
  "model": "actual-model-id",
  "model_version": "actual-version",
  "evidence_ref": "actual-count-response-location",
  "counter_version": "actual-counter-version"
}
```

1234 與定位均為欄位說明，不能當真實計量。程式核對 binding，並把傳入收據明示為 caller-recorded，不冒稱獨立認證。回饋會清除失效計量；以新 feedback ID 的 `execution_measurement` 可接入重計結果，生成前置會再次驗證。

設有 `execution` 的請求可將 `context_max_chars` 提高至 2,000,000，但必須通過 token 預算。這仍是記憶體／JSON 讀取防護，不是模型能力；沒有 execution 時仍最多 50,000。超限時拒絕，不裁切必要事實。先減少可選研究；需要拆場時，建立新的完整場景契約，保留目的、人物選擇與後果，再以既有狀態／記憶引用接續。不能任意截取固定字數來冒充自然場景結束。

**範圍更新：**execution-plan 仍是場景 brief 規劃；OpenAI 新增 execution.dispatch 後，已在 SDK 完整請求層執行參數映射、逐回合計量與累計 usage。支援範圍、阻擋條件及估算限制見 [實際 SDK 接入](SDK-DISPATCH-INTEGRATION.md)。

## 用量與修訂成本

OpenAI 正文入口保留既有 `usage`，另回傳 `usage_evidence`：從 SDK run context 讀取輸入／輸出／推理／快取計數；缺失為 null，不能把缺資料當零成本。數值來自 SDK 回傳，不等於獨立核對帳單。director／workflow 現在自動保存 metadata 用量收據並登錄既有 tool-report；不要把整段正文放入用量報告。

其他宿主可將 `{usage, profile, evidence_ref}` 保存為本機 JSON，使用：

```bash
python -B runtime/studio/main.py --json usage-report --input /absolute/path/usage.json
```

usage 可含 `input_tokens`、`output_tokens`、`thinking_tokens`、`cached_tokens`，未知可省略或 null。只有能力宣告支援對應 cache API 且回傳正數命中，才回報命中；缺少價格／帳單比較，`cost_savings` 一律 null。

建立修訂計畫的輸入為 `{task_kind, lead_voice_ref, defects, reasoning_need}`。task_kind 是 format/index/draft/revise；reasoning_need 是 routine/causal/complex，僅為任務需求，不直接當供應商參數。每項 defect 必須包含 location、reason、goal：

```bash
python -B runtime/studio/main.py --json revision-plan --input /absolute/path/revision.json
```

格式／索引回傳 deterministic，沿用現有 schema、索引與驗證工具；沒有可定位缺陷的 revise 保持 blocked。可把相同輸入放在 generation request 的 `revision_strategy`，正式生成前置會阻止不需要模型的格式／索引任務及無目標改寫。保留主筆聲音定位，只提供有界修補目標，不自動跑固定多輪、不默許整章重寫。

## 語義選用

現有原生條件判斷與通用精確標籤均保留。通用規則可新增 `semantic_assessment`：

```json
{
  "context_sha256": "目前 story_contract/current_state/planning_decisions 的 canonical JSON digest",
  "judgments": [{
    "rule_id": "已有候選規則 ID",
    "status": "applicable",
    "scene_label": "該規則既有 scenes 中的一個標籤",
    "reason": "本場具體作用與選擇理由",
    "evidence_refs": ["scene:function", "scene:decision", "state:knowledge/實際鍵"]
  }]
}
```

每個引用必須存在；刪掉不存在的範例鍵，換成實際場景依據。狀態也可 not-applicable 或 unknown。未判斷、不適用與未知均不選；語義映射不能繞過已知前提、失效條件、fixture 排除、偏好與預算。這是宿主／使用者有根據的判斷，不是內建語義模型或效果學習。回饋後原判斷清空；可由新 feedback 的 `semantic_assessment` 提供綁定新版 context 的判斷，正式生成再驗證。

## 真人案例與接受後記憶

正文版本先用既有 `record-artifact --kind draft --role scene-writer --revision <版本>` 登錄。保存接受稿不可原地改寫；後續改稿使用新檔名與版本。專案內建立案例輸入：

```json
{
  "event_id": "E1",
  "previous": null,
  "supersedes": null,
  "origin": "human-recorded",
  "outcome": "accepted",
  "user_ref": "真人回饋的實際定位",
  "reason": "接受或退回的實際原因",
  "source": {"path": ".studio-work/SCENE-001/draft-r1.md", "sha256": "實際正文 SHA-256"},
  "annotations": [{
    "key": "character-A-to-B-voice",
    "kind": "attitude",
    "actor": "人物 A",
    "audience": "人物 B",
    "note": "基於該段的說話／態度觀察",
    "line_start": 1,
    "line_end": 2
  }],
  "model_version": "實際模型版本或 unknown",
  "workflow_version": "本次流程版本",
  "revision_result": "實際局部修訂與結果"
}
```

所有範例定位須換成真實記錄。human-recorded 表示操作者記錄真人反饋，**不是獨立身份認證或 Reader QA**；不能拿模型自評填入。測試必須用 engineering-fixture，模型評語用 model-review，兩者都不計入真人案例。outcome 可 accepted/rejected/withdrawn；只有 accepted 能有記憶 annotations，退回只保存理由與修訂結果。kind 支援 voice、attitude、conflict-resolution、ending、purpose、choice、consequence。每項記憶須定位到當前已登錄正文行，不存原文摘錄到程式倉庫。

```bash
python -B runtime/studio/main.py --json record-experience --project "$NOVEL_PROJECT" --task SCENE-001 --task-revision t1 --input "$NOVEL_PROJECT/experience.json"
python -B runtime/studio/main.py --json experience-brief --project "$NOVEL_PROJECT" --ref .studio-work/SCENE-001/experience-E1.json
```

事件是既有任務的 tool-report，保存前版 hash、回復前檔案 manifest、來源 hash 與 user_ref；相同內容重送冪等，不同內容拒絕覆寫。每任務維持單一 head；下一事件的 previous 填目前 head。撤回需 outcome:withdrawn、supersedes 指原事件、annotations:[]；恢復以新 accepted 事件重新提交有證據的觀察，保留整條歷史，不刪舊檔。中斷留下不同位元組時保留現場並阻擋，使用既有 snapshot／verify-recovery 診斷，不宣稱有跨多檔自動交易回滾。

下一場 generation request 的 `memory_refs` 填需要的案例最新 head（同專案、最多 20 個 heads／100 事件）。前置檢查只取 human-recorded 且有效 accepted 的記憶；舊 head 已被取代或正文漂移會阻擋。記憶可包含說話習慣、對不同對象的態度、用過的衝突解法／結尾及人物選擇後果；全部 advisory，沒有禁用套路或自動覆寫 canon。相關 facts 仍走原長篇狀態切片。

版本改變時才列抽查候選，不會重跑生成：

```bash
python -B runtime/studio/main.py --json experience-brief --project "$NOVEL_PROJECT" --ref .studio-work/SCENE-001/experience-E1.json --model-version ACTUAL-NEW-VERSION --workflow-version ACTUAL-WORKFLOW-VERSION
```

版本相同不列抽查；沒有 ref 或沒有真人資料回傳 no-human-cases，不合成作品湊數。接受／退回與修訂結果是外部技能記憶，不是模型權重訓練；這次沒有新增真實真人案例。

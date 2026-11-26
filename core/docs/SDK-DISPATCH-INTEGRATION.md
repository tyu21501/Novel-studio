# SDK 實際送出與宿主接入

這份文件說明可選的託管入口怎麼在送出前檢查整個請求。`runtime/openai/` 只在維護者的完整倉庫裡，宿主安裝包與核心包都不附；沒有它不影響核心工作。`runtime/openai/budget_guard.py` 在真正 Responses serializer 完成後、送出前檢查整個請求；`host_workflow.py` 沿既有 Studio 帳本完成助理準備與自動收據。不新增憑證或模型呼叫權限。

## 已支援的執行範圍

離線核對 SDK `openai-agents==0.22.3`，CI 使用同版與 `tiktoken==0.14.0`。舊核心及未啟用 dispatch 的介面仍相容；其他 SDK 版本使用 guarded dispatch 時停止，待另行核對 serializer。API 僅 Responses、非串流、文字及本機 function tools。未知模型、串流、隱藏 previous_response_id／conversation／prompt、遠端檔案、多模態、不透明 reasoning payload 與 hosted tools 明示阻擋，不回退成未計量呼叫。

目前映射覆蓋 gpt-5.6、gpt-5.6-sol、gpt-5-2025-08-07、gpt-4.1-2025-04-14；這是有來源的相容範圍，不是推薦更換模型。模型別名不宣稱不可變 snapshot；舊模型是否仍可用需真實連線驗證。registry 使用 2026-10-14 查閱的模型文件，遇到新模型／版本應核對再擴充，不能推測。

在既有 execution 中增加 dispatch，由宿主／助理依有效任務需求準備，使用者不需手填：

```json
{
  "sdk_version": "0.22.3",
  "api": "responses",
  "reasoning_effort": "low",
  "thinking_policy": "shared-output-cap",
  "max_requests": 8,
  "max_run_input_tokens": 100000,
  "max_run_output_tokens": 15000
}
```

這些數字只是格式說明，不能變成全域成本預設。`profile` 必須與實際 host/model 相符，model_version 不可 unknown，structured_output 必須已知支援；有推理的模型要求 thinking_in_output=true。effort 必須在該模型與已安裝 SDK 支援的交集中。

映射實際建立 ModelSettings：`max_tokens=output_tokens+thinking_tokens`，送出時成為 `max_output_tokens`；`reasoning.effort` 使用已核對值；`truncation=disabled`、`store=false`。OpenAI 無獨立推理 token 硬上限，必須明示 shared-output-cap，不假裝 thinking_tokens 能單獨硬封頂。reasoning none 要求零推理預留；需要推理時必須正數預留。可見正文長度不保證達到預留值。

## 完整回合與累計帳本

每個 agent 呼叫，包括巢狀 agent-as-tool 與工具結果加入後的續回合，都使用同一受控 provider。SDK serializer 的完整 instructions、input、tools、output schema 與參數進入計量；不是只計初始場景 brief。共享鎖依序預留，避免平行呼叫各自吃掉同一份剩餘預算。transport 自動重試關閉；失敗後保留預留並標用量未知，停止追加呼叫。

優先使用可用 tiktoken；無相應 tokenizer 才用 UTF-8 位元組估算。即使有 tokenizer，本機 JSON 序列化與供應商 framing 仍有差異，明示 envelope-estimate，不稱實際 API 計量；`allow_estimate:false` 就拒絕。額外 overhead 由宿主依情境預留。沒有為計量偷偷呼叫另一個 API。

每回覆以 SDK 保存的原始 usage 記錄實際 input/output（reasoning 包含在 output 中，不重複加總）。下一回合用累計實際值加預留檢查。缺原始 usage、回報超額或失敗時停止後續模型請求；已發生的費用不可能回溯取消。這是 token 與呼叫次數邊界，不是精確帳單上限。

director、workflow 中的 reader 路徑自動保存 `usage-<run-id>.json` 並登錄 tool-report；成功與失敗都保存。只寫模型、映射、hash、計量方式、用量及狀態，不寫 messages、instructions 或正文。沒有價格／帳單比較就保持 cost_savings=null。對外輸出含 usage_receipt_path／dispatch_usage，方便下次查核。

## 不再要求使用者填 hash 的宿主流程

正式技能及 director、scene-writer、canon-steward 已連到 [宿主操作](../.agents/skills/novel-studio/references/host-execution.md)。

- `assist-scene`：助理填既有候選的判斷、理由與 scene:/state: 依據，並選本專案的 memory_tasks；工具計算 context hash、驗證條件並找最新有效記憶 head，建立後繼請求。空技法／空記憶合法。可使用 `runtime/openai/main.py director/workflow --assistant-notes <助理 notes>` 自動先跑這一步。
- 宿主 Python `capture_feedback`：只從真正使用者訊息保存 source_ref、verbatim、outcome、reason、revision_result，工具綁定已登錄 draft hash。此能力不在模型 tools 中；來源記錄不是獨立身份認證，不可將模型評語標為人類。
- `assist-experience`：助理給正文路徑、既存 feedback_path 與有行定位的 observations；工具核對該真人記錄與稿件版本，填好事件 ID／SHA 並入既有帳本。退回稿不能提交人物聲音記憶；沒有真人接受就保持候選。
- 下一場 `assist-scene` 依相關任務承接最新有效接受記憶，生成前置再次檢查。用量自動保存，不要求使用者搬 JSON。私人正文／回覆均留外部專案，不進技能 repo。

## 實際離線證據與剩餘界線

`runtime/openai/tests/test_budget_dispatch.py`（維護者倉庫裡的測試，宿主安裝包不附）使用真正 SDK serializer／Runner 與假 transport：檢查實際輸出／推理參數、三次巢狀／續回合、tool-result context、累計 usage、未知模型／SDK、額外隱藏 state、超額和缺 usage 的阻擋，以及成功／失敗的自動收據。沒有 HTTP 模型呼叫，沒有 API key。`tests/test_host_workflow.py`（同樣不附）驗證助理語義準備、真人證據拒絕分支、接受後記憶接至下一場、CLI 退回案例與不可覆寫收據；全是工程 fixture，不是新增真人案例。

尚需真實資料／授權的驗證：供應商帳號及指定模型可用性、實際回應品質、真人接受案例、精確服務端 token 計量與帳單／快取省費。這些不由 fixture 推導，未新增憑證、呼叫付費模型或生成示範小說。

設計依據：[SDK 模型與執行介面](https://openai.github.io/openai-agents-python/running_agents/)、[OpenAI 推理預算](https://developers.openai.com/api/docs/guides/reasoning)、[GPT-5.6 Sol](https://developers.openai.com/api/docs/models/gpt-5.6-sol)、[GPT-5](https://developers.openai.com/api/docs/models/gpt-5)、[GPT-4.1](https://developers.openai.com/api/docs/models/gpt-4.1)。SDK 實作另核對本機安裝的 0.22.3，未將外部程式碼或文件原文複製入庫。

### 舊請求相容性修復（2026-10-14）

`execution={profile,budget}` 仍只執行既有場景預算規劃，不要求新版 SDK dispatch 政策。只有 `execution` 明確含有 `dispatch` 鍵時才建立出站守門；`null`、空物件或其他無效值均拒絕，不退回舊模式。Director、workflow 與獨立 reader 使用相同判斷；workflow 的 reader 沿用 director 的守門與累計用量，不重置預算。獨立 reader 未提供 generation request 時仍維持既有診斷模式。

本次以離線 fixture 驗證三種入口的舊請求、明示無效政策，以及 workflow 共享守門；不代表供應端連線或創作品質驗收。

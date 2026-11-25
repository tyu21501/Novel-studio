# 跨平台可攜模式

本文件定義 `novel-studio` 離開完整 Git repository、只以 Agent Skill 資料夾安裝到 Codex、Claude Code、Antigravity、ChatGPT 或其他相容宿主時的最低完整行為。它不建立第二個技能入口。

## 執行模式

- **Repository Mode**：完整 repository 可用；可呼叫本機 CLI、stdio MCP、契約驗證、外部小說專案與核准的衍生研究索引。
- **Portable Skill Mode**：只有技能包；以對話與使用者上傳檔案工作，不假裝存在 repository、CLI、研究庫或實體任務帳本。
- **Prompt-only Mode**：宿主不支援 Agent Skills；使用建置器產生的提示入口，仍遵守相同權威、角色與 Reader QA 邊界。提示入口分完整版與精簡版（上限 100,000 字元，契約只收欄位摘要）；用精簡版時，標為「精簡版未內嵌」的資源沒有載入，需要時如實說明，不假稱已讀取。
- **附本機核心的安裝包**：技能資料夾內有 `LOCAL-CORE.json`，而且 [本機核心接入](local-core.md) 的檢查指令成功時，本機核心可用（CLI、契約驗證與外部小說專案），能力等同本機核心包；接入方式見該文件。檢查指令找不到核心時，仍屬 Portable Skill Mode。

就地接入既有資料夾（`adopt`、`author-sources`）與設定主檔的讀入、登錄與查詢（`setting-*`）需要 Repository Mode 或本機核心包；Portable Skill Mode 與 Prompt-only Mode 沒有這些指令，不得假稱已接入或已登錄。

## 共同不變條件

1. `novel-studio` 是唯一入口；角色卡只定義 specialist 職責，不是各自分離的技能。
2. 使用者最新明示、接受正文、正式設定、核准大綱與文風契約的優先序不因平台改變。
3. 提出正式設定變更的角色不得自行核准；寫手與編輯不得核准自己的發布門檻。
4. 沒有可稽核的不同 evaluator 脈絡時，Reader QA 只能是 `SELF_EVALUATED_SIMULATION` 或 `not-run`。
5. 沒有實際來源就不宣稱研究完成；沒有執行工具就不宣稱測試通過；沒有持久化就不虛構檔案已寫入。
6. 固定字數、章法、文風、平台策略與標點只來自有效專案／任務契約。

## 對話內狀態

宿主沒有可寫檔案系統時，至少在目前對話維持：

- 任務模式與使用者目標。
- 已接受正式設定與可撤回假設。
- 角色、時間、地點、能力、資源、傷勢、關係與伏筆狀態。
- 使用者明示的視角、語言、語氣、禁用項與篇幅限制。
- 真的會使下一步不安全或自相矛盾的阻塞項。

這些是工作狀態，不必逐項展示；只在能幫助使用者驗收時摘要。

## 新作、續寫與審稿

- 新作：先使用已明示內容建立核心；非關鍵缺口可作可逆假設。使用者要正文時優先交付正文，不用大量表格取代創作。
- 續寫：從使用者提供的最新接受正文精確邊界開始，核對正式設定、時間線、知識邊界與核准大綱。
- 只審不改：指出可定位的症狀、原因、證據與最小修復；沒有改寫授權就不修改正文。
- 定稿：只有真正通過契約、連續性、恢復與獨立 Reader QA 的 Repository Mode 才能宣告正式發布完成。

## 外部研究與資料

外部研究只在真實世界事實會改變決策或使用者明確要求時使用。區分事實、推論與創作轉譯；不得大量複製第三方小說原文。完整 repository 的研究資料只提供有證據範圍的支援資訊，不能覆蓋小說專案契約。

## 本機增強

完整 repository 可透過下列入口提供確定性能力，且不要求任何模型供應端 API key：

```bash
python -B runtime/studio/main.py --zh-tw list-recipes
python -B runtime/mcp/server.py
python -B scripts/install_novel_agents.py doctor --platform generic --scope project --target /path/to/workspace
```

MCP 只暴露本機工作流（含預設只預覽、經同意才寫入的 `project_adopt`、`project_author_sources` 與 `setting_register`）與核准衍生研究查詢；正文仍由使用者選擇的 AI 宿主處理，不傳送到本專案維護者的服務。

# 已驗證核心對照表

`engine/verified-core/` 是由已驗證 revision（記在 `novel-agents.config.json` 的 `engine.sourceRevision`）衍生出的唯讀支援函式庫。來源端的 `SKILL.md`、啟用中繼資料與獨立全域文風參考不會具現化。保留下來的重複政策段落與文風稽核介面，均已轉換成不帶專案契約偏向的形式；每個來源與具現化檔案的雜湊都分開記錄在 `novel-agents.config.json`，並對照未變更的來源 manifest 驗證。

## 依需求讀取參考資料

- 正文、對白、人物、場景移動：`engine/verified-core/references/prose-and-character.md`
- 連續性與因果：`engine/verified-core/references/continuity-and-causality.md`
- 專案狀態帳本模型：`engine/verified-core/references/project-state-ledger.md`
- 設定與正式設定：`engine/verified-core/references/settings-room.md`
- 編輯與評估：`engine/verified-core/references/editing-and-evaluation.md`
- 專業研究視角：`engine/verified-core/references/domain-research-lenses.md`
- 同意、能動性、暴力、脅迫與後果：`engine/verified-core/references/consent-safety-and-consequence.md`
- 安全文風學習：`engine/verified-core/references/style-learning.md`
- 創作技法分類體系：`engine/verified-core/references/fiction-craft-system.md`
- 證據與研究限制：`engine/verified-core/references/research-governance.md`

上述路徑一律以倉庫根目錄為基準解析，不要以本檔位置作相對路徑基準。

## 保持兩個支援層彼此分離

上方已驗證核心包含證據等級較高、已通過完整性檢查的研究層。`references/source-derived/` 下五份資料包則來自另一個來源倉庫的淨化構想視角，永遠維持 `candidate-only`。涉及創作技法證據、榜單涵蓋、研究治理、連續性或安全性的主張，優先使用已驗證核心；若要擴展設計問題，最多再載入與任務直接相關的補充資料包。任何支援層都不能覆蓋使用者指示、專案契約、已接受正文或正式設定。

在倉庫根目錄執行 `python .agents/skills/novel-studio/scripts/novel_agents.py resource-check`，可驗證補充資源 manifest 與每一個具現化資源的雜湊。

## 日常允許的命令

從 `engine/verified-core/` 使用目前的 Python 執行環境執行：

```powershell
python scripts/project_state.py init --project-id PROJECT_ID --title TITLE --output PROJECT_STATE.json
python scripts/project_state.py validate --ledger PROJECT_STATE.json
python scripts/project_state.py status --ledger PROJECT_STATE.json
python scripts/project_state.py overdue --ledger PROJECT_STATE.json --at-chapter 10
python scripts/chapter_audit.py CHAPTER.md --json
python scripts/craft_system.py brief --mode drafting --problem "PROBLEM" --format json
python scripts/craft_system.py status --json
python scripts/ranking_db.py coverage
python scripts/research_governance.py status --json
python scripts/research_integrity.py --strict --json
```

只有在設定管理員核准，而且通過 expected-version 檢查後，才能對使用者專案執行 `project_state.py apply`。`chapter_audit.py` 的 `style_signals` 預設只是建議訊號；只有專案契約明確採用對應 rule ID 作為阻擋規則時，才可視為阻塞門檻。

## 日常禁止的寫入操作

不得對此核心執行重建、資料新增／更新、未加 `--dry-run` 的同步、未加 `--dry-run` 的遷移、啟用、壓縮、持久化或備份命令。研究維護必須在獨立 staging repository 中進行，先完成來源權限審查、完整研究完整性驗證，再產生新的已驗證 release。

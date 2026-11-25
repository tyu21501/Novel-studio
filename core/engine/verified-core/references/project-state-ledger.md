# 專案狀態帳

此工具為每個小說專案維護獨立的章級快照。狀態帳只保存設定與狀態，不保存正文、章節原文或可替代原作的內容。

## 追蹤範圍

固定領域包括正典、角色知情、物件、資源、價格、傷勢、期限、伏筆、承諾與支付。每個鍵可保存結構化值、證據定位、到期章與處理狀態。

## 建立與更新

```bash
python3 scripts/project_state.py init --project-id PROJECT_ID --title '作品名' --output PROJECT_STATE.json
python3 scripts/project_state.py template > CHANGES.json
python3 scripts/project_state.py apply --ledger PROJECT_STATE.json --chapter 1 --expected-version 0 --changes CHANGES.json
python3 scripts/project_state.py validate --ledger PROJECT_STATE.json
```

每次更新必須指定目前版本。版本不符、章號重複或倒退時，更新會被拒絕。既有正典被更改或刪除時必須留下原因；新增正典可先記錄，不必虛構修訂理由。

變更檔使用 `domain`、`key`、`operation`、`value`、`evidence` 與 `reason`。`operation` 可為 `set` 或 `delete`。不要放入 `raw_text`、`chapter_text`、`full_text`、`正文` 或 `原文` 欄位。

## 差異與逾期

```bash
python3 scripts/project_state.py diff --ledger PROJECT_STATE.json --from-chapter 10 --to-chapter 12
python3 scripts/project_state.py overdue --ledger PROJECT_STATE.json --at-chapter 12
python3 scripts/project_state.py status --ledger PROJECT_STATE.json
```

差異依領域列出新增、移除與改變。逾期檢查會檢視期限、伏筆、承諾與支付中仍開放且已超過 `due_chapter` 或 `due_date` 的項目。

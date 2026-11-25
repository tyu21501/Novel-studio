# 外部能力適配層

Novel Studio 的企劃、寫作、契約驗證、恢復與定稿門檻不需要任何插件。外部服務只由宿主在執行時綁定到 `runtime/studio/capability_adapters.py` 的能力介面；核心不匯入插件套件，也不保存連線憑證。

## 能力邊界

| 能力 ID | 預設動作 | 按需使用的能力 | 不可取代的核心權威 |
| --- | --- | --- | --- |
| `source-control` | 讀／明確授權後寫 | 版本控制宿主 | `main` 正式來源與審查流程 |
| `drive-source-index` | 唯讀 | 來源索引 | 原始來源唯一位置與研究交易 |
| `evidence-research` | 唯讀 | 可追溯來源的查詢 | 來源評級、適用範圍與專案契約 |
| `quantitative-reasoning` | 唯讀 | 本機計算或已配置的計算工具 | 使用者指示與作品世界規則 |
| `project-tracking` | 讀／明確授權後寫 | 使用者另行要求的人類看板 | `.studio-work` 狀態帳本 |
| `visual-assets` | 讀／明確授權後寫 | 使用者另行要求的視覺工具 | 小說正文、正式設定與定稿狀態 |

這是能力介面，不是插件購物清單；沒有具體任務需要時，不推薦安裝額外服務。若沒有任何綁定，`adapter-status` 必須仍回報 `core_ready=true`。本倉庫維護使用 GitHub 管理版本、Google Drive 保存研究原始來源；一般小說專案不因此需要安裝這兩個插件。

## 安全規則

1. 所有 adapter descriptor 都必須是 `core_required=false`、`persists_private_content=false`，權威只能是候選支援、外部來源或展示層。
2. 讀取請求只傳查詢、中繼資料、來源 ID、路徑、修訂版或雜湊；`raw_text`、`manuscript`、`prose` 等正文欄位一律拒絕。
3. 寫入請求不能以 `authorized=true`、`grant` 或任何請求內欄位自行授權。宿主必須在請求之外解析一份使用者核准，並精確綁定任務、adapter、能力、動作、scope 與有效期限。
4. 外部結果一律標成 `ADAPTER_RESULT_CANDIDATE`，經權威與證據規則審查後才能成為工作產物。
5. adapter 未安裝、離線、額度不足或執行失敗時，回傳非阻塞狀態；不得讓核心寫作或發布驗證失敗。
6. 外部看板、資料表或視覺服務不能成為小說正式設定、正文、任務狀態或研究資料的唯一副本。

```bash
python -B runtime/studio/main.py --zh-tw adapter-status
```

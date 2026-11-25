# 六方向可選技法接入

本目錄提供資料層接入，沿用既有 `research_rules`，不新增引擎、不預設啟用、不鎖定劇情。六方向為人物變化、交付、拒絕、後果、分歧與知情。來源及作用仍是未獨立驗證的候選。

## 接收與映射

- 原 ZIP：7,086 bytes；SHA-256：`1a59ac318c0d692146d6c411d00fe413cc1ed9addd647bb2e0b268e93fd74c19`。下載位元組及原 manifest 的三個內容檔已在本輪核對。
- 原包未提供獨立 schema。`candidate.json`、`summary.txt`、`README.txt`、`manifest.json` 保留原位元組；原文的未安裝敘述是交付時狀態。
- `catalog.json` 遵循既有 `contracts/research-rules.schema.json`；原 manifest 不涵蓋新增 catalog。本接入不變更原包。
- 每個 `methods` 項目映射為 `generic-craft.<id>`；`scenes` 使用原 id，`applicable_when` 映射為必要條件，觀察、作用推論、失效條件與變體原樣保留。標題、問題、建議、未知與作品章序保留在 guidance。
- `sources.sha256` 是原 `candidate.json` 的 hash，locator 為該檔 JSON Pointer，**不是小說原文的 hash**。原包只有轉述及章序，未提供可獨立核對的原始證據、來源版本或反例全文；失效條件不等於已驗證反例。
- 所有項目為 `UNVERIFIED_CANDIDATE`，修訂版 `1`；後續修改須另存快照，更新 revision、change_reason 及 supersedes_sha256（前版規則的既有 digest），不可靜默替換已登錄資料。

## 可選使用

新版先按眼前寫作問題查相關方法，再由助理依目前場景判斷採用、不適用或未知；方法可不採用，但未查不能說「已查無適用」。`rules_path=null` 保留既有無 catalog 的相容意義，不代表已完成新版研究判斷。新版寫手接入依 [宿主流程](../../host-execution.md)，同時可用本目錄已附的 [十九模組手冊](RESEARCH-GUIDE.md)；不必把它重建成六方向 catalog。

唯讀檢索沿用：

```bash
python -B runtime/studio/main.py --json research-rule-brief \
  --catalog .agents/skills/novel-studio/references/optional/generic-craft/catalog.json \
  --query /absolute/path/to/query.json
```

查詢格式示意（只是選用介面，並非小說場景或驗收證據）：

```json
{"scene":"delivery","conditions":["交付成果有後續用途。"],"preferences":{},"recent_rule_ids":[],"limit":1,"max_chars":5000}
```

`conditions` 必須反映實際已知條件；未知前提不要填成成立，存在任何對應失效條件時將其加入 conditions 排除規則。基本檢索採精確標籤比對，不會自行理解場景。一般場景功能可由既有 `semantic_assessment` 映射至六個 scenes 標籤，判斷須綁定目前場景／狀態／決策與依據；它仍非獨立驗證。

`preferences` 可依規則 ID 設 `disable` 或 `replace`，包含 reason 與 guidance；例如 `{"generic-craft.delivery":{"action":"disable","reason":"使用者不採用","guidance":""}}`。使用者覆寫不改原 catalog；候選條件與來源仍保存。`recent_rule_ids` 降低近期使用項目的排序，`limit` 與 `max_chars` 限制載入量；字元預算不等於模型 token 計量。

需要帶入既有生成預檢時，由助理在外部小說專案的目前任務目錄放置 catalog 與來源快照，依既有產物登錄機制把 catalog 登錄為 `research-brief`，以新的 generation request 指向該相對 `rules_path`，再登錄請求為 `tool-report`。已有回饋後繼版本時不可改寫舊請求或繞過回饋鏈；現有回饋介面不提供 rules_path 切換，需在適當的新任務建立請求。偏好另須 `preference_approval_ref`。只執行 `prepare-generation` 即可檢視候選提示，不需要模型呼叫。

接入歷史：最初交付時，本輪只交付 repository 中的可選資料，當時未安裝至遠端技能、未加入精簡包預載清單，也未改 MCP 工具。此段是歷史狀態，不表示目前完整技能未附本目錄；原 `README.txt` 的未安裝敘述也保留作原始交付紀錄。

目前完整技能已附本資料與後續手冊；精簡包依實際清單載入，不預設預載所有候選。包內資料可供有界判斷，不能據此宣稱新一輪原始來源核對、模型取用、成稿改善或真人驗收已完成。

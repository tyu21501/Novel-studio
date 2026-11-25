# 小說研究完整性規則

本規則為小說研究系統最高資料可信度規則，永遠啟用。

## 1. 證據優先

任何作品、榜單、章節、技法或知識：

沒有可追蹤證據，不得標記：

- `VERIFIED`
- `COMPLETE`
- `R1`
- `R2`
- `R3`
- `R4`
- `VALIDATED`

模型既有知識、記憶、推測、搜尋摘要，都不等於證據。

## 2. 禁止偽造榜單驗證

榜單證據必須經過：

```text
搜尋
→ 開啟實際來源
→ 驗證書名
→ 驗證作者
→ 驗證榜單／名次
→ 保存精確來源 URL
```

禁止使用：

- `example.com`
- `example.org`
- placeholder
- dummy URL
- 網站首頁代替榜單頁
- 搜尋引擎排序代替榜單排名

無法打開實際來源時，標記：

`DISCOVERED_NOT_VERIFIED`

不得標為 `VERIFIED`。

## 3. 禁止模板化小說分析

不同小說不得只替換：

- 書名
- 作者
- 分類

之後產生相同分析。

若跨作品分析內容高度相似，標記 `SUSPECTED_TEMPLATE_ANALYSIS`，且不得晉升為知識。

## 4. 研究層級門檻

- **`R0_DISCOVERY`**：只有候選名稱或發現資料，中繼資料尚未完成證據驗證。
- **`R1_METADATA_VERIFIED`**：書名、作者、分類或榜單中繼資料有可追溯證據，但未建立章節來源目錄。
- **`R2_SOURCE_CATALOGED`**：來源定位、格式、SHA-256 與章節目錄已建立，尚無章節技法分析。
- **`R3_CHAPTER_ANALYZED`**：已有來源可追溯的逐章證據、量測與衍生分析；必須明列完成分子與可用／已建目錄分母。
- **`R4_KNOWLEDGE_PROMOTED`**：跨章節或跨作品驗證、反例／限制，以及人工或規則審查均已通過知識晉升門檻。

不得跳級。全文存在、95% 覆蓋、空殼 JSON 或占位欄位本身均不能成為 R2–R4 的證據。

## 5. 章節證據

每次正文分析至少保存：

- `work_id`
- `chapter_number`
- `chapter_title`
- `source_locator`
- `source_hash`
- `processed_at`

沒有正文來源，不得產生章節分析。

## 6. 榜單探索與研究狀態分離

`DISCOVERY_COMPLETE` 只代表找到作品。

它不代表作品已讀，不代表 R1–R4，也不代表知識已驗證。

## 7. 正式作品去重

同一本小說只允許一個 `canonical_work_id`。

去重依序使用：

1. 平台作品 ID（`platform_book_id`）
2. 正規化書名＋正規化作者（`normalized_title` + `normalized_author`）
3. 別名（`aliases`）
4. 繁簡名稱
5. 改名紀錄
6. 跨平台資訊

同一本書只能占一個主要分類的配額。

## 8. 30 本不是硬性績效指標

熱門分類目標為 30 部不重複且已驗證作品。

可靠作品不足 30 時允許：

`DISCOVERY_EXHAUSTED_UNDER_30`

禁止為湊數新增未驗證作品。

## 9. 知識晉升

```text
章節證據
→ 單一作品模式
→ 跨作品模式
→ 類型模式
→ 跨類型模式
→ 已驗證知識
```

任何層級證據不足，都不得越級。

## 10. 假說與已驗證結果必須分開

- 單本作品發現：`Observation`
- 少量作品：`Hypothesis`
- 多作品重複出現：`Pattern`
- 跨作品且完成反例檢查：`Validated Pattern`

上述英文值屬既有 machine vocabulary；人類文件以中文解釋其含義，不改其儲存值。

## 11. 禁止偽造統計

沒有真實樣本與評審資料，不得宣稱：

- 88% 追讀率
- 95% 真人感
- +196% 改善

同一模型自己評自己必須標為 `SELF_EVALUATED`，不得稱為盲測。

## 12. Agent 規則分級

所有寫作規則只能屬於下列層級：

- 硬性限制（`Hard Constraint`）
- 強預設（`Strong Default`）
- 啟發式規則（`Heuristic`）
- 類型限定（`Genre Specific`）
- 平台限定（`Platform Specific`）
- 專案限定（`Project Specific`）
- 可選技法（`Optional Technique`）
- 已淘汰（`Deprecated`）

4500 字、三波段、千字金手指不得作為全域硬性規則。

只有使用者專案明確要求時，才能升為專案限定規則。

## 13. 除錯

相同錯誤第二次發生時，停止相同重試，改為：

```text
根因分析
→ 修復
→ 最小重試
→ 驗證
```

## 14. 完成門檻

宣告任務完成以前，必須執行研究完整性驗證器。

關鍵錯誤數大於 0 時，禁止宣告完成。

寧可降低完成數量，也不准虛報研究進度。

# 榜單證據協議

榜單探索與正式榜單是不同資料層。找到作品、記得某榜單、看到搜尋摘要或取得平台首頁，只能產生探索主張。

## 正式紀錄

每筆正式榜單紀錄必須同時具備：

```json
{
  "work_id": "WORK-000001",
  "chart_name": "榜單正式名稱",
  "platform": "發布榜單的平台",
  "date": "YYYY-MM-DD",
  "rank": 1,
  "source_locator": "可重現的榜單頁或保存證據定位",
  "confidence": "HIGH",
  "verification_status": "VERIFIED"
}
```

- `work_id` 必須解析到正式作品目錄。
- `chart_name` 與 `platform` 不得用「全網熱門」等泛稱代替。
- `date` 是榜單日期或實際快照日期，不是報告產生日期。
- `rank` 必須是來源明示的正整數；只有入選而無順位者不能進正式榜單。
- `source_locator` 必須直達或能重現該榜單證據，不能是首頁、搜尋結果、placeholder、dummy 或模型記憶。
- `confidence` 說明來源與擷取品質，不可代替缺失欄位。

## 儲存規則

- 未驗證主張只留在 `.studio-work/<task-id>/` 的任務工作區，不提交長期快照。
- 已通過完整門檻的紀錄才寫入 `.agents/research/rankings/canonical-rankings.json`。
- 若正式來源失效，從正式榜單移除該紀錄，並在當次 transaction 或審計報告保存降級理由；Git 歷史保留舊狀態。

探索主張不得支持正式榜單、R1 中繼資料、平台公式或已晉升知識。搜尋摘要、平台首頁及模型記憶都不能取代可重現來源。

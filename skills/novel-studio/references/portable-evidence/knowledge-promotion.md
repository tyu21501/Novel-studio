# 知識晉升協議

知識以主張為單位晉升，不以檔案數、作品名氣、全文存在或模型判斷晉升。

## 證據階梯

1. 章節證據：來源、章節定位、雜湊、處理時間與可檢驗觀察。
2. 作品內觀察：同一作品內由有效證據支持的具體現象。
3. 跨章節／跨作品假說：說明適用範圍、共同機制與差異。
4. 反例審查：主動搜尋不符合主張的章節／作品，記錄限制。
5. 晉升審查：由未參與候選製作的覆核者核對實際來源及語義，並由確定性規則驗證收據、快照與交易；V3 的獨立性另須宿主來源鏈，不以角色自述或單純 schema 通過替代。
6. 已晉升知識：只保存通過門檻的主張、適用範圍與證據 ID。

正式 `PROMOTED` 記錄還必須把支持證據與反例證據的實際衍生欄位綁成 `evidence_snapshot_sha256`，再以 `review_subject_sha256` 綁定主張、標題、適用範圍、限制、反例語義、證據 ID 與證據快照。任一欄位改變時，舊審查立即失效，必須重新審查。反例證據不得與支持證據重複；否則不能證明有主動測試過度外推。

通過前四道證據與範圍門檻只代表 `evidence_eligible=true`，仍是候選；第五道版本化審查收據與語義快照未通過時，`promotion_eligible` 必須保持 `false`，不得寫成 R4。已標為 `PROMOTED` 的記錄還必須通過第六道正式交易收據；交易只允許單一具體主張路徑，記錄前後狀態、審查收據、交易 SHA-256、冪等重播與回復策略。

## 必要欄位

每份分類或通用知識文件至少要有：

- 分類定義與邊界
- 證據 ID 或來源定位
- 支持章節／作品範圍
- 可驗證技法主張
- 反例與限制
- 信心等級
- `CANDIDATE` 或 `PROMOTED`
- 晉升門檻與結果
- 更新時間與產生方式

沒有證據的內容只能是候選。單一本作品可支持作品內觀察或章節層級候選，不足以推出整個類型或全域規則。

V3 正式 R4 必須有跨作品 R3 支持與不同來源反例。同一作品多章只能支持作品內候選，不能以歷史 `CROSS_CHAPTER` 標記取得新版晉升資格。凍結登錄表只以 `PROMOTED`、`REJECTED` 或 `INSUFFICIENT_EVIDENCE` 結案，後兩者不計為 R4。

已晉升記錄使用 `.agents/research/knowledge/promotions/*.json`，交易收據使用 `.agents/research/registry/knowledge-promotion-transactions/*.json`，並由 `scripts/knowledge_promotion_engine.py --audit` 逐筆重新解析來源、語義審查與交易。`promotion_record.scope` 必須是 `SPECIFIC_CRAFT_CLAIM_ONLY`，且 `whole_genre_promoted=false`。分類 Markdown 可引用通過的主張，但不得因此把整份分類文件標為 R4。

## 規則適用範圍

已晉升主張仍須分類為：專案限制（project constraint）、強預設（strong default）、啟發式規則（heuristic）、類型限定（genre-specific）、平台限定（platform-specific）、可選（optional）或已淘汰（deprecated）。只有專案／任務契約能把啟發式規則提升成當次硬性門檻。

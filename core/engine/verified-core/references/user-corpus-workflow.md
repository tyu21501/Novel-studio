# 長篇語料研究管線

這條管線處理使用者直接提供，或依來源取得流程合法公開可讀、但不應把全文寫入技能的小說。它與排行榜五十章抽樣並存：排行榜資料回答市場樣本問題；長篇語料可支援超過五十章的完整作品研究。

## 兩個資料層

1. `user_corpus_index.py` 讀取當回合可用的原檔，產生不含正文的定位清單：作品身分、檔案標籤、雜湊、編碼、章號、章名、行號、邊界信心、原始分段單位（部／卷／集）與缺號／跳號。
2. `user_corpus_research.py` 只保存逐章原創分析、量測、讀者證據、來源定位與聚合技法；支援任意章數與稀疏更新。逐章分析和聚合剖面都使用內容指紋版本：相同資料重跑沿用，修訂則追加，舊判斷不被靜默覆寫。

正式研究庫的邏輯入口仍是 `references/user-corpus-research.json`，實體儲存為索引加 `user-corpus-research-works/` 內的作品資料。已成功保存且語義未變的舊作品分檔維持原位，不因其他作品更新而重寫；新增或變更的大型作品則以確定性 gzip 壓縮，再包入數個有獨立雜湊的小型 UTF-8 JSON 文字載體。索引同時保存載體、壓縮資料、解碼 JSON 與語義內容的大小和 SHA-256。查詢、寫入、驗證與技法編譯都透過同一邏輯資料庫介面，不得直接繞過索引修改分檔。

帳戶保存採兩階段啟用：先只保存尚未被索引引用的文字載體並完成遠端回讀，再以獨立的小型索引更新啟用。載體保存失敗時，正式索引仍指向上一個有效版本；索引啟用失敗時，已保存載體只是未作用資料，不會讓研究庫失效。舊分檔清理只能在新索引遠端讀回與完整驗證通過後另批進行。

## 標準順序

1. 先以官方作品頁或目錄核對作品名、作者、平台作品編號和總體章序。
   官方正文受限而改用公開替代來源時，索引必須明記 `source_basis=publicly_accessible_fallback_text`、實際分析來源網址與 `storage_rights=derivative_analysis_only`；官方網址仍只承擔身分與章目核驗，不得冒充正文來源。
2. 偵測原檔編碼；轉碼錯誤、重複章名、缺號、倒序與超出分卷範圍的標題都進異常報告。
3. 邊界不明的章不得假裝已獨立讀完；先用官方目錄或相鄰正文修復定位。
4. 用 `user_corpus_reader.py` 只讀當前要分析的章，並清除論壇匯出頁尾；它不保存正文。
5. 逐章分析沿用排行榜資料庫的完整欄位，並額外選擇真正相關的心理、交易、權力、犯罪、演出、鏡頭或傳統知識研究鏡頭。
6. 每章保存檔案標籤與行號，不保存正文或可重建正文的連續摘錄。
7. 完成一個連續範圍後，編製版本化聚合剖面；文風、寫作方式、用語、網路用語、對白表演、段行節奏、章首、章尾與跨章承接均為必填，不得只用泛稱取代。
8. 更新後先嚴格驗證語料庫，再以跨資料庫完整性閘門檢查實際章號範圍、不可變修訂、聚合範圍、來源定位與重複分析，最後重建內化技法體系。

## 研究里程碑與可復原備份

- 逐章研究持續前進，不因尚未到里程碑而跳章、合併章節或降低分析欄位。
- 每新增五十章通過嚴格驗證的逐章分析，建立一次章數里程碑。五十章只計入實際讀取正文、保存完整分析與來源定位，且通過驗證的章節。
- 重大技法更新可在未滿五十章時提前建立額外里程碑；它不重置章數里程碑的五十章計數。重大更新限於會改變後續研究或創作行為的技法分類、能力卡程序、驗證門檻、證據成熟度、資料結構或核心研究流程；單章新觀察、措辭微調與一般衍生快取重建不算重大更新。
- 每個里程碑都依序完成：追加版本化聚合剖面、嚴格驗證研究庫、重建並驗證內化技法體系、執行完整回歸測試、保存正式版本、建立已配置的可復原遠端備份、遠端回讀並演練復原。任一關卡未通過時不得把該里程碑標為完成，也不得把遠端版本宣稱為最新依據。
- 重大技法里程碑只追加新版本，不覆蓋既有逐章研究、聚合剖面或舊復原點；下一個章數里程碑仍按最近一次章數里程碑起算。

## 純技法分析模式

使用者要求只研究有助創作的內容時，切換為純技法分析：

- 只讀章界可信且正文可辨識的章節；低可信、缺號、錯版或污染嚴重的章直接跳過，不為了補齊數字勉強分析。
- 只萃取文風、敘事、場景、人物行為與心理、對白表演、句段節奏、章首章尾、跨章推進、交易、制度、戰鬥、鏡頭與其他可轉移機制。
- 不做錯字、缺字、版本、連續性或因果抓錯；必填的 `weaknesses` 欄在此模式改記技法的適用條件與使用邊界，不列正文缺陷。
- 被跳過的章只保留在來源佇列，不建立正文分析，也不利用其情節補推相鄰章；後續章的判斷限於當章可證內容。
- 研究結果仍須標明實際章號、來源定位與證據範圍，避免把未讀章節算入學習覆蓋。

## 章號、標題與版本分歧

- 以「部／卷／集」分段的作品若每一段都從「第一章」重新編號，使用 `--numbering occurrence --expected-range START-END` 依標題出現順序建立全書研究序號；索引同時保存 `source_section_type`、段名、段內章號與原始行號。不得把「集」顯示成「部」，不得把後一段的「第一章」誤當成前段重複章，也不得丟失原始分段位置。
- 原檔標題若只是可局部證明的字形損壞，例如「正文地七十一章」或漏寫「章」字，只有在前後章序連續、正文邊界清楚，且官方目錄或另一獨立目錄能核對章名時，才可修復解析；定位紀錄必須保存 `heading_repair`，不得靜默正常化。
- 若原檔、官方連載目錄、整理版或出版版的章號互不相同，保留實際分析來源的章號與行號，另記版本分歧；不得把相鄰章正文搬來補號，也不得憑章名推測不存在的內容。
- 缺號代表「這份來源沒有可獨立定位的該章」，不等於已讀、不等於空章，也不自動證明作品漏寫。修復前維持缺口，後續可用同作品的合法可讀版本補證。
- 同一人物、物件或招式在一章內無因換名時，先以名稱鎖和相鄰文本判斷是否為傳抄錯字；確能證明才列連續性問題。角色別名、假名、稱呼差或刻意隱瞞不得誤判。

## 正文、副文本與傳抄污染

- 作者更新說明、求票話、PS、論壇編輯紀錄、帖子資訊與轉載導航不計入小說段落、章尾或正文節奏；如其對連載史有研究價值，只能另列出版副文本。
- `***`、`**`、替換字元、不可辨擬聲、錯置標點與缺字均保留為來源損傷訊號，不猜補原詞，也不把損傷內化成作者語法或用語。
- 節奏量測必須在剝離副文本後進行；章尾分析以最後一個正文事件或句段為準。
- 副文本清理規則更新後，使用 `refresh-rhythm` 對已分析範圍重算；數值或標準說明有變時追加新的逐章修訂，不直接改寫舊版本。只有來源雜湊與索引行號均吻合時才能自動更新。

## 命令

```bash
python3 scripts/user_corpus_index.py \
  --title TITLE --author AUTHOR --encoding big5 \
  --official-url URL --official-source-id ID \
  --source FILE_A --source FILE_B --output /tmp/corpus-index.json

# 官方正文受限、以已和官方目錄逐章對齊的公開替代來源分析時
python3 scripts/user_corpus_index.py \
  --title TITLE --author AUTHOR --encoding utf-8 \
  --official-url OFFICIAL_URL --official-source-id ID \
  --source-basis publicly_accessible_fallback_text \
  --analysis-source-url PUBLIC_SOURCE_URL \
  --storage-rights derivative_analysis_only \
  --expected-range 1-500 --source TEMPORARY_TEXT.txt \
  --output /tmp/corpus-index.json

# 分部章號重置、單檔沒有範圍檔名時
python3 scripts/user_corpus_index.py \
  --title TITLE --author AUTHOR --encoding utf-16le \
  --official-url URL --official-source-id ID \
  --numbering occurrence --expected-range 1-1394 \
  --source FULL_WORK.txt --output /tmp/corpus-index.json

python3 scripts/user_corpus_research.py register \
  --manifest /tmp/corpus-index.json --platform qidian \
  --source-id ID --official-url URL --expected-chapters 1623

python3 scripts/user_corpus_research.py migrate-revisions
python3 scripts/user_corpus_research.py migrate-storage

python3 scripts/research_persistence.py prepare-work \
  --work-file /tmp/verified-work.json \
  --entry-output /tmp/verified-work-entry.json

# 原始候選檔不在目前工作階段時，直接從已回讀的未啟用載體恢復
python3 scripts/research_persistence.py recover-work \
  --carrier-dir references/user-corpus-research-works/WORK_ID \
  --work-output /tmp/recovered-work.json \
  --entry-output /tmp/recovered-work-entry.json

python3 scripts/research_persistence.py activate-work \
  --carrier-dir references/user-corpus-research-works/WORK_ID

python3 scripts/research_persistence.py verify \
  --work WORK_ID --expected-chapters 500

# 僅在完整復原快照已遠端驗證、且帳戶總體積阻止一般兩階段保存時
python3 scripts/research_persistence.py compact-work \
  --work WORK_ID --delete-obsolete
python3 scripts/research_persistence.py preflight --allow-atomic-compaction

python3 scripts/user_corpus_research.py refresh-rhythm \
  --work TITLE --source-dir SOURCE_DIRECTORY

python3 scripts/user_corpus_research.py upsert-chapter \
  --work TITLE --chapter 1 --analysis-file /tmp/chapter-1.json --strict

python3 scripts/user_corpus_research.py upsert-aggregate \
  --work TITLE --profile-file /tmp/chapter-1-50-aggregate.json

python3 scripts/user_corpus_research.py validate --strict
python3 scripts/user_corpus_research.py coverage
python3 scripts/research_integrity.py --strict \
  --source-dir SOURCE_DIRECTORY
```

`upsert-aggregate` 只接受已完成逐章分析的範圍。完全相同的剖面重跑時沿用原版本；範圍、量測、技法判斷、證據或備註改變時追加新版本，舊版本不得被覆寫。作用中的聚合欄位必須可回指其保存版本。聚合剖面要把可轉移機制與來源作品的弱點分開，不能因作品熱門就把所有做法編成正向技巧。

## 證據界線

已索引不等於已讀；已讀不等於已分析；章名與行號不能證明文風；單一作品即使全書讀完也仍是單一來源。只有填妥逐章分析並保留來源定位的章節，才進入正文技法學習。稀疏分析必須列出實際章號或範圍，不得用分析筆數冒充「第 1 至第 N 章」的連續覆蓋。

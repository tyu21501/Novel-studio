# 小說研究完整性與復原閘門

## 目的

單一資料庫驗證只能證明自身格式成立，不能證明兩套研究庫、來源索引、聚合剖面與內化技法彼此一致。`research_integrity.py` 是跨層控制面；它不讀取或保存不必要的正文，只驗證衍生資料是否可追溯、可重算、可誠實描述並可安全編譯。

## 必查層次

1. **研究庫自身：** 排行榜研究庫與使用者語料庫都須通過嚴格結構驗證。
2. **不可變修訂：** 每個已分析章節必須有內容指紋、作用中修訂與完整來源欄；作用中欄位須與保存修訂逐項一致。
3. **跨庫身分：** 平台與作品 ID 不得碰撞到不同書名；同名同作者重複研究要明示，不可默默計成兩部來源。
4. **章號範圍：** 連續研究、稀疏研究與目錄索引分開計數。稀疏的 282 章不能表述為「第 1 至 282 章」。
5. **重複分析：** 不同章節若有逐欄完全相同的完整分析，視為可能的複製錯誤並阻止通過。
6. **聚合範圍：** 作用中聚合版本須能回指保存修訂；其章號都必須已有完整逐章分析。新增逐章分析超出作用中聚合時，報告明列落後章數。
7. **來源索引：** 章號須唯一且排序，行號範圍有效，來源分檔存在，章名和逐章來源定位一致，分段單位只可為部、卷、集或明確缺省。
8. **原檔重算：** 有原檔時驗證 SHA-256、位元組、行數、解碼替換字元及清理副文本後的節奏數值。正文只在記憶體中短暫使用，不寫入報告。
9. **全作品治理：** 每一筆資料庫紀錄須落入唯一規範化標題列；同名候選不得自動合併；未分析作品須有身分狀態、研究優先序和下一步，但不得計為已學技法。
10. **編譯結果：** 內化技法的來源指紋、模組、作品證據範圍、身分狀態、總章數、有效證據密度、語義跨作品候選與讀者驗證狀態須和研究庫及治理檔一致。
11. **成長基準：** 回歸門檻使用單調下限，不把目前作品數、章數或修訂數寫成每次新增資料都要人工修改的精確常數。

## 錯誤與警告

- **錯誤**會阻止研究更新、技法重建、正式版本與遠端最新指標，包括指紋錯誤、作用中修訂失聯、來源定位錯位、完全重複分析、聚合引用錯書及可重算數值不一致。
- **警告**保留真實限制但不虛構阻塞，包括來源原檔本回合不可用、既有解碼替換字元、索引未覆蓋全書、稀疏章號與聚合剖面落後。
- 警告不能在對外摘要中消失；必須轉成準確的範圍描述。缺少原檔時可驗證保存索引與修訂，但不能宣稱已重算來源。

## 更新順序

```bash
python3 scripts/chapter_research_db.py migrate-revisions --dry-run
python3 scripts/chapter_research_db.py validate --strict
python3 scripts/user_corpus_research.py validate --strict
python3 scripts/research_governance.py rebuild
python3 scripts/research_governance.py validate
python3 scripts/research_governance.py status --expanded
python3 scripts/research_governance.py status --json
python3 scripts/research_integrity.py --strict
python3 scripts/craft_system.py rebuild
python3 scripts/craft_system.py validate
python3 scripts/craft_system.py status --expanded
python3 scripts/craft_system.py status --json
python3 scripts/research_integrity.py --strict
python3 scripts/research_selftest.py
python3 scripts/research_integrity_selftest.py
python3 scripts/chapter_audit_selftest.py
```

原檔可用時，兩次完整性稽核都加上：

```bash
python3 scripts/research_integrity.py --strict \
  --source-dir SOURCE_DIRECTORY \
  --output /tmp/research-integrity.json
```

更新排行榜快照前另跑 `chapter_research_db.py sync --dry-run`，確認研究修訂、聚合剖面和身分資料不會因同步而消失。

## 正式版本與備份

### 帳戶技能的有界兩階段保存

帳戶技能保存與私人復原備份是兩條獨立路徑。帳戶技能負責跨會話直接調用；私人備份負責空白環境獨立恢復。不得因其中一條成功就宣稱另一條也完成。

大型研究更新不得把整部作品的新 JSON、新 gzip、`.bin` 載體或 LFS 指標直接送入帳戶。已驗證的保存邊界採以下固定流程：

1. 先完成逐章、聚合、治理、技法編譯與全部本地驗證，凍結待保存作品的語義 SHA-256。
2. 以 `research_persistence.py prepare-work` 把大型作品轉成每檔不超過安全上限的 UTF-8 JSON 文字載體。載體只含壓縮後的衍生研究，不含小說正文或憑證。
3. 第一階段只保存未被正式索引引用的載體。每個載體各自形成一批，每批先執行 `research_persistence.py preflight`；新檔必須是 UTF-8 文字、單檔與整批新增文字都不超過 150,000 bytes，且不得混入刪除。不得因多個載體合計仍低於舊測試值就合併送出。
4. 等待帳戶整理後，從實際遠端版本逐檔回讀載體，核對路徑、大小及 SHA-256。未回讀不得進入啟用階段。若原始候選 JSON 已隨暫存工作階段消失，執行 `recover-work` 從載體重建並核對語義 SHA-256；不得重新研究或依賴未保存的暫存檔。
5. 第二階段執行 `activate-work --carrier-dir`，只讓小型索引引用已存在的載體；重新跑研究庫、治理、完整性、技法編譯及回歸驗證，再以 `preflight` 保存索引更新。
6. 治理檔、編譯摘要與十九個技法模組放在索引啟用後的獨立有界批次；每批保存後都從遠端回讀，不把所有衍生快取與新作品載體塞進同一更新。
7. 舊分檔或暫存載體只能在新索引與全部驗證已從遠端通過後，用獨立清理批次處理；清理批次需明確加上 `preflight --allow-deletes`。

若帳戶服務因既有技能總體積超過重新整理門檻，連新增一個最小載體或刪除未啟用載體都無法接受，才可使用原子壓縮修復。先建立並遠端驗證可獨立恢復的完整快照，再用 `compact-work --delete-obsolete` 把一個已啟用的舊式大型分檔改成小型文字載體；新索引、所有載體與舊分檔刪除必須同一提交，並以 `preflight --allow-atomic-compaction` 證明語義不變、所有新載體已被索引引用、刪除路徑已不再被引用，而且最終追蹤位元組嚴格下降。每次只壓縮一部作品，遠端回讀通過後才處理下一部。此路徑不得用於一般新增研究。

若任一步失敗，先讀取實際遠端狀態。遠端未前進時保留本地候選，停止重送相同載荷；改變載荷形狀或等待服務恢復後才可再試。遠端已前進但回應逾時時，以遠端內容樹與逐檔雜湊判定成功，不依錯誤訊息猜測。這套流程的核心是不讓未完成的作品成為正式索引依賴，因此中斷永遠可以從已通過的階段續做。

```bash
python3 scripts/research_persistence.py prepare-work \
  --work-file /tmp/verified-work.json \
  --entry-output /tmp/verified-work-entry.json

# 只加入載體檔後
python3 scripts/research_persistence.py preflight

# 僅限已確認的總體積阻塞，且完整私人快照已遠端驗證
python3 scripts/research_persistence.py compact-work \
  --work WORK_ID --delete-obsolete
git add references/user-corpus-research.json \
  references/user-corpus-research-works/WORK_ID \
  references/user-corpus-research-works/WORK_ID.json
python3 scripts/research_persistence.py preflight --allow-atomic-compaction

# 遠端載體回讀通過後
python3 scripts/research_persistence.py recover-work \
  --carrier-dir references/user-corpus-research-works/WORK_ID \
  --work-output /tmp/recovered-work.json \
  --entry-output /tmp/recovered-work-entry.json
python3 scripts/research_persistence.py activate-work \
  --carrier-dir references/user-corpus-research-works/WORK_ID
python3 scripts/user_corpus_research.py validate --strict
python3 scripts/research_persistence.py verify \
  --work WORK_ID --expected-chapters EXPECTED
python3 scripts/research_persistence.py preflight
```

### 目前版本解析

「最新」是驗證狀態與修訂鏈概念，不是日期排序。不得依建立日期、提交日期、檔名中的日期、目錄名稱、檔案修改時間或遠端上傳時間選擇目前版本。

- 研究治理與衍生編譯檔以作用中研究庫的內容指紋為準；指紋不符就是過期，即使檔案日期較新也不能採用。
- 專案狀態帳以通過驗證的單調版本號與父版本鏈為準。
- 完整技能備份以技能專屬 latest 指標指向的已驗證內容修訂為準；候選版本比較時，只接受唯一的已驗證後繼修訂。若出現互不為祖先的多個有效分支，停止自動選擇並要求明確合併或指定，不得用日期打破平手。
- 建立時間、來源存取日、排行榜快照日與驗證時間繼續保存，但只作證據與稽核資訊，不參與版本權威判定。

只有以下條件全部成立，才能把重大更新或章數里程碑標成正式：

- 兩個研究庫、全作品治理、跨庫完整性、技法編譯和回歸測試全部通過；
- 對可用原檔完成來源重算，對不可用原檔明列限制；
- 備份不含小說正文、憑證或可重組全文的連續摘錄；
- 若宣稱「可獨立恢復」，清單必須明示 `predecessor_required_for_restore: false` 與空白基底，不得依賴未隨包提供的前版、個人技能來源遠端或隱藏本機檔；
- 完整快照須保存正式提交、正式內容樹、每個分片與解碼封存檔雜湊、全部追蹤檔案雜湊、恢復程式與驗證命令；
- 從空目錄只使用恢復包重建後，追蹤路徑集合、逐檔雜湊及 Git tree 必須精確等於正式版本；
- 遠端最新指標和所有新檔案都經回讀，未完成回讀時不得宣稱已保存。

差異包仍可作為節省空間的內部載荷，但必須標為「需要前版」，不能稱為 GitHub 可獨立恢復。建立完整技能快照與本地空目錄演練：

```bash
python3 scripts/standalone_backup.py create \
  --source-ref VERIFIED_REMOTE_REF \
  --output-dir EMPTY_PACKAGE_DIRECTORY
python3 scripts/standalone_backup.py verify \
  --package-dir EMPTY_PACKAGE_DIRECTORY
```

未指定 `--backup-id` 時，工具以正式內容修訂產生不含日期的識別碼。上傳後逐檔從 GitHub 回讀並核對內容；最後才更新作品或技能專屬的最新指標。latest 指標只在目標版本通過全部閘門後移動，不能由日期較新或上傳較晚自動取代。根目錄通用指標不得覆蓋另一部作品或另一種備份類型的入口。

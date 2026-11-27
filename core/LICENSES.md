# 倉庫授權與使用聲明

本專案的原創程式碼與技能以 Apache License 2.0 公開；第三方來源、衍生研究資料與外部小說材料仍遵守下列個別邊界。

## 1. 原創程式碼與工具

- **範圍**：`.agents/skills/novel-studio/` 角色定義與契約、`scripts/` 稽核與管線工具、初始化範本與配置文件；完整倉庫另有 `tests/` 測試套件（宿主安裝包不附這套測試，只附已驗核心自帶的 5 支自我檢查程式與一份觸發測試用的資料檔）。
- **授權**：Apache License 2.0，完整條款見根目錄 `LICENSE`。此授權不自動涵蓋第三方小說正文、小說原始檔或另列授權的整合材料。

## 2. 結構化衍生研究資料

- **範圍**：完整倉庫（維護者的倉庫，公開版不附）的 `.agents/research/`，與宿主安裝包引擎 `references/` 內的結構化研究資料：正式作品目錄、章級分析證據（`evidence_id`、敘事視角、情節起伏、人物慾望、節奏轉折、伏筆與可轉移技法）、分類知識（`knowledge/genres/`，同樣只在完整倉庫）及研究報告。
- **性質**：依據文字結構提煉之客觀量測與質性轉化分析，不包含任何小說原文長篇引文、全文切片或可逆還原之文字。

## 3. 第三方來源小說材料

- **範圍**：研究所參照的原始小說文字檔與電子書檔案；這些檔案不隨本軟體散布。
- **權利與邊界**：
  - 原始小說之著作權均屬各原作者與相應出版平台所有。
  - 本倉庫不保存任何第三方小說正文、電子書檔案或可還原的全文切片；保存的是原創的結構分析、量測與來源定位。
  - **嚴禁**將任何第三方小說正文、電子書二進位檔案或原始全文提交至 Git 歷史中。

## 4. Sepia（MIT）

本倉庫的可選、非阻塞敘事自然度診斷，採納了 [Sepia](https://github.com/Nanako0129/sepia) 的部分概念，並依本倉庫契約與證據規則重新撰寫。整合依據固定於 commit `b5a70677e8cd2ef6eaff828d12ad5ade9eaedc68`（PR #7 head，後由 merge commit `fbeaa77fe79d295a5288cfe9b91aa8bcc296b1da` 合併）；評估設計另參考 commit `4b110a638febb5b0ef0b6520d42254ab185c08e8`（PR #8 已關閉且未合併）。PR #10 的操作入口 head `206f765adae5cb8907f9bcd619c5c3ba2c95c07a` 雖已合併，只用於確認路由與單一入口邊界；本倉庫仍未內嵌 Sepia 的 Skill 入口、操作 wrapper、plugin manifest、安裝程式或啟動 metadata。

<!-- THIRD-PARTY-LEGAL-TEXT-BEGIN: Sepia MIT License -->
Sepia is Copyright (c) 2026 Nanako Tsai and is licensed under the MIT License. The following notice applies only to material originating from or adapted from Sepia; the repository's original material remains Apache-2.0.

MIT License

Copyright (c) 2026 Nanako Tsai

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
<!-- THIRD-PARTY-LEGAL-TEXT-END: Sepia MIT License -->

## 5. 已驗核心附帶的第三方授權原文（MIT）

已驗核心（`engine/verified-core/`）隨附一份第三方 MIT 授權原文：`references/stop-slop-license.txt`（Copyright (c) 2025 Hardik Pandya）。它隨核心的上游來源一併帶入；本倉庫沒有逐檔記錄核心的哪些內容源自或改寫自該專案。凡屬該專案的部分適用這份 MIT 授權，授權原文必須與核心一起保留，不得移除或改寫。

## 單一宿主整合候選的外部相依

本節只適用於完整倉庫裡的單一宿主整合來源；宿主安裝包、核心包與可攜技能都不含這些整合來源，也不含下列任何上游內容。

本次 Hermes／ainovel 整合部分只分發自行撰寫的協定、薄橋與文件，未內附 Hermes／ainovel 的上游原始碼、提示詞、小說或 binary，亦未內附其第三方依賴套件或 Go 工具鏈。Google client libraries 為宿主按需安裝的外部相依；憑證不隨本候選分發。

- **Hermes Agent**：NousResearch/hermes-agent，固定 commit `8fc0374447313e276f6b9a2764bfc750190c966a`。[根目錄 LICENSE](https://github.com/NousResearch/hermes-agent/blob/8fc0374447313e276f6b9a2764bfc750190c966a/LICENSE) 是 MIT 全文，載有 `Copyright (c) 2025 Nous Research`。上游另有個別插件與技能的授權及 notices；未來若分發那些內容，須按實際範圍保留。
- **ainovel-cli**：voocel/ainovel-cli，固定 commit `e05771e136ea32363ca073f88281f46abb8373c0`。[根目錄 LICENSE](https://github.com/voocel/ainovel-cli/blob/e05771e136ea32363ca073f88281f46abb8373c0/LICENSE) 是 Apache License 2.0 全文，但同一版本的 [README License 段](https://github.com/voocel/ainovel-cli/blob/e05771e136ea32363ca073f88281f46abb8373c0/README.md#license) 標示 MIT。根目錄未見 NOTICE，LICENSE 附錄仍含版權範本文字。此處如實記錄原檔差異，不改寫或取代上游原檔的授權聲明；適用授權待上游釐清，不據此推定雙重授權、權利人或新的授權聲明。

未來若分發以 ainovel 原始碼建置的橋接 binary，分發準備須先處理上述來源授權差異，再依最終產物實際連結／內含範圍隨附原授權文字、必要著作權歸屬及適用 notices。目前已核橋接產物的 Go buildinfo 列出 `github.com/voocel/agentcore v1.8.3`、`github.com/voocel/litellm v1.8.11`（兩者各有 Apache License 2.0 全文）及 `golang.org/x/text v0.41.0`（BSD 3-Clause，`Copyright 2009 The Go Authors`，另有 PATENTS）；Go 1.25.5 的 runtime／標準函式庫亦有其適用授權。這是外部來源與後續分發文件盤點，不是 binary 分發包或授權清關結論；本候選的來源分發未包含這些 binary 或依賴套件。

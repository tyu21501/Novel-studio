#!/usr/bin/env python3
"""CLI for Repository V2.9 Studio Core recipes, adapters and task recovery."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.studio.studio_core import StudioCoreError  # noqa: E402
from runtime.studio.application import StudioApplication  # noqa: E402
from runtime.studio.reader_trust import verifier_from_environment  # noqa: E402
from runtime.studio.capability_adapters import default_adapter_status  # noqa: E402
from runtime.studio.zh_tw import render_payload  # noqa: E402

SETTING_COMMANDS = ('setting-scan', 'setting-register', 'setting-history', 'setting-search')


def emit(payload: dict[str, Any], as_json: bool, zh_tw: bool = False, command: str | None = None) -> None:
    if as_json or not zh_tw:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(render_payload(payload, command=command))


def parse_input_bindings(values: list[str]) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise StudioCoreError(
                f"Recipe input must use input-id=scheme:reference: {value}",
                code="INVALID_RECIPE_INPUT_REFERENCE",
            )
        input_id, reference = value.split("=", 1)
        if not input_id or not reference:
            raise StudioCoreError(
                f"Recipe input must use input-id=scheme:reference: {value}",
                code="INVALID_RECIPE_INPUT_REFERENCE",
            )
        if input_id in bindings:
            raise StudioCoreError(f"Duplicate recipe input: {input_id}", code="DUPLICATE_RECIPE_INPUT")
        bindings[input_id] = reference
    return bindings


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Novel Studio 工作室核心：任務、產物交接與恢復操作。")
    root.add_argument("--json", action="store_true", help="輸出原始 machine JSON；不做中文顯示轉換")
    root.add_argument("--zh-tw", action="store_true", help="使用繁體中文人類可讀顯示；machine ID 保持不變")
    sub = root.add_subparsers(dest="command", required=True)
    from runtime.studio.upgrade_cli import add_parsers
    add_parsers(sub)

    planning_help = {'planning-finalize': '零作品企劃：依目前企劃版本產生並登錄結案交付（canon-snapshot、planning-contract、'
                                          '企劃報告），不記錄交接、不結案，無模型呼叫'}
    for name in ('planning-start', 'planning-status', 'planning-set', 'planning-require', 'planning-scene', 'planning-finalize'):
        plan = sub.add_parser(name, help=planning_help.get(name, '零作品企劃：助理保存討論與設定，無模型呼叫'))
        plan.add_argument('--project', type=Path, required=True)
        plan.add_argument('--task', default='PLAN')
        if name == 'planning-start':
            plan.add_argument('--title', default='未命名企劃')
            plan.add_argument('--language', default='zh-Hant-TW')
            plan.add_argument('--prior-contract', metavar='REFERENCE',
                              help='重新規劃時引用舊任務的企劃契約（project:.studio-work/<舊任務>/<契約檔>），新任務會帶入其作者保留紀錄；'
                                   '只接受另一個任務已登錄且未漂移的 planning-contract（作者保留紀錄只在同種契約之間帶入），任務開始後不可更改')
        if name in ('planning-start', 'planning-set', 'planning-require', 'planning-finalize'):
            plan.add_argument('--source-ref', required=name != 'planning-set', default='')
        if name in ('planning-set', 'planning-require'):
            plan.add_argument('--base-version', type=int, required=True)
            plan.add_argument('--reason', required=True)
        if name == 'planning-set':
            plan.add_argument('--key', required=True)
            plan.add_argument('--value', required=True)
            plan.add_argument('--status', default='candidate', choices=('candidate', 'pending', 'approved', 'dynamic', 'withdrawn', 'rejected'))
            plan.add_argument('--replace', action='store_true',
                              help='確認以不同的值取代此鍵既有的值；舊值保留在先前版本（未加時拒絕取代，只改狀態不需要）')
        if name == 'planning-require': plan.add_argument('--key', action='append', required=True)
        if name == 'planning-scene':
            plan.add_argument('--scene-task', required=True)
            plan.add_argument('--notes', type=Path, required=True)

    # 設定主檔（authorSources.settingMaster）的唯讀讀入、登錄與查詢；主檔永不改寫。
    setting_scan = sub.add_parser('setting-scan', help='唯讀掃描設定主檔：條目、分類列、狀態判定、問題、未讀入計數與設定登錄摘要；不改寫主檔')
    setting_scan.add_argument('--project', type=Path, required=True)
    setting_register = sub.add_parser(
        'setting-register',
        help='登錄設定主檔條目與分類列的狀態（預設只預覽）；寫入需 --write、--source-ref、--reason 與預覽的 --expected-plan-sha256',
    )
    setting_register.add_argument('--project', type=Path, required=True)
    selection = setting_register.add_mutually_exclusive_group(required=True)
    selection.add_argument('--round', dest='round_label', metavar='AAA–BBB', help='選取編號在此範圍內的條目，並核對附索引的輪次標題（例如 901–910）')
    selection.add_argument('--key', action='append', metavar='KEY', help='條目編號、「頁籤/第一欄」分類列鍵，或 3.x 主檔的「章節代號/中文數字」設定項鍵（例如 01/一）；可重複')
    selection.add_argument('--baseline', action='store_true', help='選取主檔全部條目與分類列（基準登錄）')
    setting_register.add_argument('--acknowledge', action='append', default=[], metavar='ISSUE_ID',
                                  help='作者已決定的需確認問題代號（issue_id）；可重複；確認清單也計入 plan_sha256')
    setting_register.add_argument('--write', action='store_true', help='依預覽計畫寫入一筆不可變收據')
    setting_register.add_argument('--source-ref', help='使用者實際指示或作者決定的定位（呼叫端記錄，不是獨立人工驗證）')
    setting_register.add_argument('--reason', help='登錄理由')
    setting_register.add_argument('--expected-plan-sha256', help='預覽輸出的 plan_sha256')
    setting_history = sub.add_parser('setting-history', help='查詢一個鍵的每筆登錄、目前主檔狀態與自上次登錄後的變更')
    setting_history.add_argument('--project', type=Path, required=True)
    setting_history.add_argument('--key', required=True)
    setting_search = sub.add_parser('setting-search', help='唯讀查詢條目與分類列；--similar-to 只提供重複／相近標題提示')
    setting_search.add_argument('--project', type=Path, required=True)
    setting_search.add_argument('--text', help='比對鍵、條目標題與狀態原文（不分大小寫、全半形）')
    setting_search.add_argument('--tab', help='頁籤代號；未宣告頁籤的主檔用 _')
    setting_search.add_argument('--status', choices=('approved', 'dynamic', 'candidate', 'withdrawn', 'unresolved'),
                                help='目前狀態；unresolved 表示未判定、缺狀態、作者保留或證據衝突')
    setting_search.add_argument('--round', dest='round_label', metavar='AAA–BBB', help='只列編號在此範圍內的條目')
    setting_search.add_argument('--similar-to', action='append', default=[], metavar='TITLE', help='列出正規化後相同或相近的條目標題；可重複')
    setting_search.add_argument('--include-registered', action='store_true', help='一併列出只存在於登錄紀錄、主檔已找不到的鍵')

    class GivenOnce(argparse.Action):
        """style-decide、author-signoff 與 author-signoff-status 裡只收一個值的選項。同一個選項給第二次時，以 argparse 的
        錯誤結束（離開代碼 2，訊息寫出選項名稱），不默默採用最後一個值；兩次給的值相同也一樣。--set 與 --chapter 仍可重複。
        「給過了」以目前的值不是 None 判斷（空字串也算給過），所以只用在預設值是 None 的選項上。"""

        def __call__(self, parser, namespace, values, option_string=None):
            if getattr(namespace, self.dest, None) is not None:
                name = self.option_strings[0]  # 完整的選項名稱；實際打的可能是縮寫
                parser.error(f'{name} 只能給一次，這裡給了不只一次；沒有採用其中任何一個值，指令沒有執行。'
                             f'請只留一個 {name} 再執行一次')
            setattr(namespace, self.dest, values)

    # 文風作者決定：只記錄作者已說出的決定（預設只預覽）；writingContract.status／source 與非字串欄位不在範圍內。
    style_decide = sub.add_parser(
        'style-decide',
        help='記錄作者的文風決定（預設只預覽）：改寫 novel.project.json 的 writingContract 欄位並留下作者決定紀錄與收據；'
             '寫入需 --write 與預覽的 --expected-plan-sha256',
    )
    style_decide.add_argument('--project', type=Path, required=True, action=GivenOnce)
    style_decide.add_argument('--set', dest='sets', action='append', required=True, metavar='FIELD=VALUE',
                              help='欄位路徑與作者決定的值，例如 writingContract.punctuation.dialogueQuotes=corner-brackets；可重複。'
                                   '只接受三個標點欄位，以及目前是作者保留或接入時保留的字串欄位')
    style_decide.add_argument('--source-ref', required=True, action=GivenOnce,
                              help='作者決定的定位，寫成「種類:定位」的單行文字：英文種類名、半形冒號、冒號後 1 到 480 字，'
                                   '例如 conversation:<今天日期> 作者說「……」（呼叫端記錄，不是獨立人工驗證）')
    style_decide.add_argument('--note', action=GivenOnce, help='備註（單行），寫進作者決定紀錄')
    style_decide.add_argument('--write', action='store_true',
                              help='依預覽計畫寫入設定與一筆不可變收據；整份 novel.project.json 會以工具的格式重寫（內容不變）')
    style_decide.add_argument('--expected-plan-sha256', action=GivenOnce, help='預覽輸出的 plan_sha256')

    # 作者簽收定稿：作者自己的聲明，不是讀者驗收也不是正式定稿；沒有 role／independent／reader／host_attestation 參數。
    author_signoff = sub.add_parser(
        'author-signoff',
        help='作者簽收定稿（預設只預覽）：記錄作者把 chapters/ 的指定章節當作定稿，並匯出只含這些章節的合併稿；'
             '不是讀者驗收、不是正式定稿。寫入需 --write、--decision-ref 與預覽的 --expected-plan-sha256',
    )
    author_signoff.add_argument('--project', type=Path, required=True, action=GivenOnce)
    author_signoff.add_argument('--chapter', dest='chapters', action='append', default=[], metavar='PATH',
                                help='要簽收的章節，寫相對於章節資料夾的路徑（例如 001-第一章.md）；可重複，不給就是全部章節')
    author_signoff.add_argument('--author', action=GivenOnce,
                                help='合併稿上的作者名（書名下方的「作者：」行）；不給就用專案設定的 author，'
                                     '兩者都沒有時合併稿不署名')
    author_signoff.add_argument('--output-name', metavar='STEM', action=GivenOnce,
                                help='輸出檔名主幹（預設為書名）；實際檔名會加上 .author-signoff-<序號>，不會覆寫任何檔案')
    author_signoff.add_argument('--write', action='store_true',
                                help='依預覽計畫寫入收據並匯出合併稿；內容與 --decision-ref 都和既有收據相同時只重播，不產生新序號')
    author_signoff.add_argument('--decision-ref', action=GivenOnce,
                                help='作者看過預覽後表示簽收的定位，只用於 --write（預覽不可帶）；寫成「種類:定位」的單行文字：'
                                     '英文種類名、半形冒號、冒號後 1 到 480 字，例如 conversation:<今天日期> 作者看過預覽後說「……」'
                                     '（呼叫端記錄，不是獨立人工驗證）')
    author_signoff.add_argument('--expected-plan-sha256', action=GivenOnce, help='預覽輸出的 plan_sha256')
    author_signoff_status = sub.add_parser(
        'author-signoff-status',
        help='唯讀：列出每一筆作者簽收與其章節是否改動、不見、最新簽收沒有涵蓋的章節，'
             '以及逐章檢視（每個目前的章節由哪一筆簽收涵蓋、是否仍相同）')
    author_signoff_status.add_argument('--project', type=Path, required=True, action=GivenOnce)

    # 連續性紀錄：作者確認過的記事索引，存在專案的 .studio/continuity/；不是正式設定，不改狀態帳本，也不送進 prepare-generation。
    continuity_record = sub.add_parser(
        'continuity-record',
        help='把一章的連續性筆記記下來（預設只預覽）：誰知道什麼、發生了什麼、留下哪些待交代的事；'
             '寫入需 --write、--source-ref 與預覽的 --expected-plan-sha256。這是作者確認過的記事索引，不是正式設定')
    continuity_record.add_argument('--project', type=Path, required=True, action=GivenOnce)
    continuity_record.add_argument('--input', dest='input_path', type=Path, required=True, action=GivenOnce, metavar='NOTES.json',
                                   help='連續性筆記檔（JSON）；格式見技能參考 continuity-record.md')
    continuity_record.add_argument('--write', action='store_true', help='依預覽計畫寫入一筆不可變的紀錄與章節留底；內容相同的重複寫入只重播')
    continuity_record.add_argument('--source-ref', action=GivenOnce,
                                   help='作者看過清單後表示同意的定位，只用於 --write（預覽不可帶）；寫成「種類:定位」的單行文字，'
                                        '例如 conversation:<今天日期> 作者看過這一章的連續性清單後說「可以，記下來」（呼叫端記錄，不是獨立人工驗證）')
    continuity_record.add_argument('--expected-plan-sha256', action=GivenOnce, help='預覽輸出的 plan_sha256')
    continuity_brief = sub.add_parser(
        'continuity-brief',
        help='唯讀：寫下一場之前要看的連續性摘要——已記下的事實、視角人物知道與相信的事、還沒交代與已過期限的事項；'
             '沒有列出的事不代表沒有發生')
    continuity_brief.add_argument('--project', type=Path, required=True, action=GivenOnce)
    continuity_brief.add_argument('--chapter', type=int, action=GivenOnce, help='要寫的章序；不給就是已記錄的最後一章的下一章')
    continuity_brief.add_argument('--story-time', type=int, action=GivenOnce, help='故事時間（整數刻度）；倒敘時填較早的時間，不給就是已記錄的最晚時間')
    continuity_brief.add_argument('--actor', action=GivenOnce, help='視角人物；給了才列出這個人物知道、相信、聽過與想要的事')
    continuity_brief.add_argument('--about', action='append', default=None, metavar='KEYWORD', help='只列出文字裡含這個關鍵字的紀錄；可重複（任一符合即列出）')
    continuity_brief.add_argument('--focus', action=GivenOnce, metavar='TEXT',
                                  help='這一場的構想（一兩句話）；給了就依相關程度排列，並列出建議重讀的章節與行號。字面比對，不懂語意')
    continuity_brief.add_argument('--limit', type=int, action=GivenOnce, help='最多列出幾筆（預設 60）；被省略的筆數會在 truncated 裡回報')
    continuity_brief.add_argument('--max-chars', type=int, action=GivenOnce, help='列出的文字總長上限（預設 20000）')
    continuity_status = sub.add_parser(
        'continuity-status',
        help='唯讀：連續性紀錄的檢查——紀錄鏈是否完整、每章記了幾筆、哪些章節檔還沒記、哪些章節記錄後被改過、章節留底是否齊全')
    continuity_status.add_argument('--project', type=Path, required=True, action=GivenOnce)
    continuity_status.add_argument('--graph', action='store_true', help='另外輸出人物與紀錄的關聯（nodes／edges），給畫圖用')
    continuity_status.add_argument('--repair-evidence', action='store_true',
                                   help='章節留底不見、而章節檔與記錄時完全相同的，重新補上留底（會寫入 .studio/continuity/evidence/）')

    proofread_parser = sub.add_parser(
        'proofread',
        help='唯讀：替專案裡的草稿或章節檔做機械校對（半形標點、引號與刪節號和標點設定不一致、重複標點、多餘空白、簡體字）；'
             '只列提醒、不改檔、不擋任何步驟，同音或形近的錯字查不到')
    proofread_parser.add_argument('--project', type=Path, required=True, action=GivenOnce)
    proofread_parser.add_argument('--path', required=True, action=GivenOnce, metavar='RELATIVE',
                                  help='相對於專案資料夾的路徑，例如 .studio-work/SCENE-002/draft.md 或 chapters/第二章.md')

    rules = sub.add_parser("research-rule-brief", help="唯讀候選技法檢索；不執行研究或晉升")
    rules.add_argument("--catalog", type=Path, required=True)
    rules.add_argument("--query", type=Path, required=True)
    rules.add_argument("--include-fixtures", action="store_true")

    support = sub.add_parser('research-support', help='唯讀查既有模組／手冊；不以檢索結果宣稱適用或有效')
    support.add_argument('--module')
    support.add_argument('--candidate', default='guide')
    review = sub.add_parser('research-use-review', help='核對研究與既有草稿行定位；不改稿、不核准發布')
    review.add_argument('--project', type=Path, required=True)
    review.add_argument('--task', required=True)
    review.add_argument('--task-revision', required=True)
    review.add_argument('--request', required=True)
    review.add_argument('--draft', required=True)
    review.add_argument('--notes', type=Path, required=True)
    review.add_argument('--handoff', help='同請求有多個寫手準備快照時明示其相對路徑')

    generation = sub.add_parser("prepare-generation", help="核對必要企劃與目前狀態，不呼叫模型；文案任務的生成請求以 story_path 指向已登錄的 spoiler-boundary.json，不使用研究規則、語義選用、敘事切片或回饋")
    generation.add_argument("--project", type=Path, required=True)
    generation.add_argument("--task", required=True)
    generation.add_argument("--task-revision", required=True)
    generation.add_argument("--request", type=Path, required=True)
    generation.add_argument("--record", action="store_true")

    manual = sub.add_parser('import-manual-research', help='宿主將私人手動候選的寫手投影接入既有任務；不授予研究資格或正文權限')
    manual.add_argument('--project', type=Path, required=True)
    manual.add_argument('--task', required=True)
    manual.add_argument('--task-revision', required=True)
    manual.add_argument('--packet-directory', type=Path, required=True)

    for name in ('assist-scene', 'assist-experience'):
        helper = sub.add_parser(name, help="宿主／助理準備語義及接受後記憶，使用者不用計算 hash")
        helper.add_argument('--project', type=Path, required=True)
        helper.add_argument('--task', required=True)
        helper.add_argument('--task-revision', required=True)
        helper.add_argument('--notes', type=Path, required=True)
        if name == 'assist-scene':
            helper.add_argument('--request', required=True)
            helper.add_argument('--legacy-unassessed', action='store_true', help='明示舊版相容；不產生新版研究寫手交接')

    for name in ('execution-plan', 'revision-plan', 'usage-report'):
        planner = sub.add_parser(name, help="本機能力／預算／修訂／用量檢查，不呼叫供應商")
        planner.add_argument('--input', type=Path, required=True)
    experience = sub.add_parser('record-experience', help="保存真人回饋案例及接受後的 advisory 記憶")
    experience.add_argument('--project', type=Path, required=True)
    experience.add_argument('--task', required=True)
    experience.add_argument('--task-revision', required=True)
    experience.add_argument('--input', type=Path, required=True)
    memory = sub.add_parser('experience-brief', help="查詢既有真人案例；空庫不補造")
    memory.add_argument('--project', type=Path, required=True)
    memory.add_argument('--ref', action='append', default=[])
    memory.add_argument('--model-version')
    memory.add_argument('--workflow-version')

    feedback = sub.add_parser("apply-feedback", help="保存使用者回饋與後繼場景請求，不改正式正文或 canon")
    inherit = sub.add_parser("inherit-feedback", help="明示承接另一任務適用後續場景的回饋")
    for command in (feedback, inherit):
        command.add_argument("--project", type=Path, required=True)
        command.add_argument("--task", required=True)
        command.add_argument("--task-revision", required=True)
        command.add_argument("--request", required=True)
    feedback.add_argument("--feedback", type=Path, required=True)
    inherit.add_argument("--source-task", required=True)
    inherit.add_argument("--source-revision", required=True)
    inherit.add_argument("--source-request", required=True)
    inherit.add_argument("--feedback-id", required=True)
    inherit.add_argument("--user-reference", required=True)

    labels = {
        "validate-task": "驗證 task-brief.json",
        "validate-story": "驗證 story-contract.json",
        "validate-planning-contract": "驗證 planning-contract.json（企劃／大綱契約）",
        "validate-spoiler-boundary": "驗證 spoiler-boundary.json（書名簡介、投稿摘要與宣傳文案的劇透邊界）",
        "validate-editorial": "驗證 editorial-report.json",
        "validate-narrative-evidence": "驗證 narrative-evidence.json",
        "validate-release": "驗證 release-gate.json",
    }
    for name in (
        "validate-task",
        "validate-story",
        "validate-planning-contract",
        "validate-spoiler-boundary",
        "validate-editorial",
        "validate-narrative-evidence",
        "validate-release",
    ):
        p = sub.add_parser(name, help=labels[name])
        p.add_argument("input", type=Path)

    list_roles = sub.add_parser("list-roles", help="列出正式角色、專門工作模式及產物責任")
    list_roles.add_argument("--group", choices=["all", "creative", "research"], default="all")
    show_role = sub.add_parser("show-role", help="檢視正式角色與版本／雜湊綁定")
    show_role.add_argument("--role", required=True)

    recipes = sub.add_parser("list-recipes", help="列出寫作／研究配方；預設保留原有 11 組寫作查詢")
    recipes.add_argument("--scope", choices=["writing", "research", "all"], default="writing")

    research_task = sub.add_parser("build-research-task", help="建立有界研究契約，不讀來源、不執行模型或入庫")
    research_task.add_argument("--recipe", required=True)
    research_task.add_argument("--task", required=True)
    research_task.add_argument("--task-revision", required=True)
    research_task.add_argument("--input", action="append", default=[], metavar="ID=REFERENCE")

    research_init = sub.add_parser("init-research-workspace", help="初始化倉庫外的空研究工作區，不建立小說專案")
    research_init.add_argument("--workspace", required=True, type=Path)
    research_start = sub.add_parser("start-research-task", help="核對外部研究契約與來源雜湊，建立可恢復帳本；不啟動模型")
    research_start.add_argument("--workspace", required=True, type=Path)
    research_start.add_argument("--task", required=True)
    research_start.add_argument("--contract", required=True, type=Path)
    research_start.add_argument("--sources", required=True, type=Path)
    research_start.add_argument("--idempotency-key", required=True)
    research_status = sub.add_parser("get-research-task", help="重驗研究來源及成果雜湊，讀取中繼資料狀態")
    research_status.add_argument("--workspace", required=True, type=Path)
    research_status.add_argument("--task", required=True)
    research_authorize = sub.add_parser("authorize-research-commit", help="保存精確資料包的宿主核准收據，不執行提交；不可自填批准")
    research_authorize.add_argument("--workspace", required=True, type=Path)
    research_authorize.add_argument("--task", required=True)
    research_authorize.add_argument("--bundle", required=True, type=Path)
    research_authorize.add_argument("--expected-manifest-sha256", required=True)
    research_authorize.add_argument("--idempotency-key", required=True)
    research_authorize.add_argument("--expected-revision", required=True, type=int)
    for action in ("run", "review", "adjudicate", "pause", "resume", "commit", "reconcile"):
        operation = sub.add_parser(f"{action}-research-task", help=f"研究任務 {action}；執行、覆核及提交須由宿主接線，缺少時阻塞")
        operation.add_argument("--workspace", required=True, type=Path)
        operation.add_argument("--task", required=True)
        operation.add_argument("--idempotency-key", required=True)
        operation.add_argument("--expected-revision", required=True, type=int)

    show_recipe = sub.add_parser("show-recipe", help="顯示單一工作配方的輸入、權限、產物與驗收條件")
    show_recipe.add_argument("--recipe", required=True)

    build_recipe = sub.add_parser("build-task-brief", help="從工作配方建立不含正文的 task-brief.json")
    build_recipe.add_argument("--recipe", required=True)
    build_recipe.add_argument("--task", required=True)
    build_recipe.add_argument("--task-revision", required=True)
    build_recipe.add_argument("--project-revision")
    build_recipe.add_argument("--style-revision")
    build_recipe.add_argument("--canon-revision")
    build_recipe.add_argument(
        "--story-revision",
        help="本次 story-contract.json 的 revision；會執行 prepare-generation 的任務必須提供，且兩者要相同。文案任務（title-and-blurb、submission-summary、promotional-copy）改填 spoiler-boundary.json（劇透邊界）的 revision",
    )
    build_recipe.add_argument("--input", action="append", default=[], metavar="ID=REFERENCE")
    build_recipe.add_argument("--hard", action="append", default=[], help="增加專案或使用者硬性限制")
    build_recipe.add_argument("--soft", action="append", default=[], help="增加可調整限制")
    build_recipe.add_argument("--write", action="store_true", help="以不覆寫方式寫入外部專案工作區")
    build_recipe.add_argument("--project", type=Path, help="搭配 --write 使用的外部小說專案")

    sub.add_parser("adapter-status", help="顯示零插件也可運作的外部能力狀態")

    start = sub.add_parser("start-task", help="驗證任務摘要並建立狀態帳本")
    start.add_argument("--project", type=Path, required=True)
    start.add_argument("--input", type=Path, required=True)
    start.add_argument("--context-id")

    snapshot = sub.add_parser("snapshot", help="建立任務工作區恢復快照")
    snapshot.add_argument("--project", type=Path, required=True)
    snapshot.add_argument("--task", required=True)
    snapshot.add_argument("--write", action="store_true")

    verify = sub.add_parser("verify-recovery", help="驗證 recovery-manifest.json")
    verify.add_argument("--project", type=Path, required=True)
    verify.add_argument("--task", required=True)
    verify.add_argument("--manifest", type=Path)

    resume = sub.add_parser("resume-plan", help="依 ledger 與快照產生最小續作計畫")
    resume.add_argument("--project", type=Path, required=True)
    resume.add_argument("--task", required=True)
    resume.add_argument("--mode", required=True)
    resume.add_argument("--task-revision", required=True)

    artifact = sub.add_parser("record-artifact", help="登錄工作產物 revision/hash；故事契約、企劃契約、劇透邊界、編輯報告與發布門檻另以 validate-story／validate-planning-contract／validate-spoiler-boundary／validate-editorial／validate-release 的驗證器檢查內容，設定變更（canon-delta）在登錄與結案時依 canon-delta 契約檢查，三種契約另核對作者保留紀錄；task-state.json 與 recovery-manifest.json 由系統產生，不可登錄")
    artifact.add_argument("--project", type=Path, required=True)
    artifact.add_argument("--task", required=True)
    artifact.add_argument("--mode", required=True)
    artifact.add_argument("--task-revision", required=True)
    artifact.add_argument("--path", required=True)
    artifact.add_argument("--kind", required=True)
    artifact.add_argument("--role", required=True)
    artifact.add_argument("--revision", required=True)
    artifact.add_argument("--context-id")

    handoff = sub.add_parser("record-handoff", help="依 handoff 契約驗證並登錄角色交接")
    handoff.add_argument("--project", type=Path, required=True)
    handoff.add_argument("--task", required=True)
    handoff.add_argument("--mode", required=True)
    handoff.add_argument("--task-revision", required=True)
    handoff.add_argument("--input", type=Path, required=True)

    for name, help_text in (
        ("revalidate-task", "重新驗證任務帳本、工作產物與恢復快照"),
        ("resume-task", "驗證後恢復已暫停任務"),
        ("complete-task", "通過完成門檻後結束任務"),
        ("verify-reader", "驗證受信宿主的獨立 Reader QA 收據"),
        ("export-final", "匯出已完成定稿的 Markdown、TXT 與 ZIP"),
    ):
        lifecycle = sub.add_parser(name, help=help_text)
        lifecycle.add_argument("--project", type=Path, required=True)
        lifecycle.add_argument("--task", required=True)
        lifecycle.add_argument("--mode", required=True)
        lifecycle.add_argument("--task-revision", required=True)
        if name == "export-final":
            lifecycle.add_argument("--export-id", required=True)

    pause = sub.add_parser("pause-task", help="以明確原因暫停任務")
    pause.add_argument("--project", type=Path, required=True)
    pause.add_argument("--task", required=True)
    pause.add_argument("--mode", required=True)
    pause.add_argument("--task-revision", required=True)
    pause.add_argument("--reason", required=True)

    prepare = sub.add_parser("prepare-exchange", help="唯讀準備綁定身分與雜湊的受限交換封包")
    prepare.add_argument("--project", type=Path, required=True)
    prepare.add_argument("--task", required=True)
    prepare.add_argument("--mode", required=True)
    prepare.add_argument("--task-revision", required=True)
    prepare.add_argument("--exchange-id", required=True)
    prepare.add_argument("--operation", choices=["record_artifact", "register_handoff"], required=True)
    prepare.add_argument("--arguments", type=Path, required=True)

    apply = sub.add_parser("apply-exchange", help="套用外部專案中的受限交換檔；不執行定稿或任意命令")
    apply.add_argument("--project", type=Path, required=True)
    apply.add_argument("--input", type=Path, required=True)
    return root


def main() -> int:
    # 機器 JSON 與繁中顯示均固定為 UTF-8，不依賴 Windows 碼頁。
    sys.stdout.reconfigure(encoding="utf-8", errors="strict", newline="\n")
    # 用法錯誤的說明（例如重複給同一個選項）寫在標準錯誤，同樣固定為 UTF-8；寫不出的字元以跳脫表示，不中斷。
    reconfigure_stderr = getattr(sys.stderr, "reconfigure", None)
    if callable(reconfigure_stderr):
        reconfigure_stderr(encoding="utf-8", errors="backslashreplace")
    args = parser().parse_args()
    application = StudioApplication(reader_attestation_verifier=verifier_from_environment())
    try:
        from runtime.studio.upgrade_cli import COMMANDS, dispatch
        if args.command in COMMANDS:
            payload = dispatch(args)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in SETTING_COMMANDS:
            # Explicit dispatch (never through the planning-* branch); registry writes need --write and the plan digest.
            if args.command == 'setting-scan':
                payload = application.setting_scan(args.project)
            elif args.command == 'setting-register':
                payload = application.setting_register(
                    args.project, round_label=args.round_label, keys=args.key, baseline=args.baseline,
                    acknowledge=args.acknowledge, write=args.write, source_ref=args.source_ref, reason=args.reason,
                    expected_plan_sha256=args.expected_plan_sha256)
            elif args.command == 'setting-history':
                payload = application.setting_history(args.project, args.key)
            else:
                payload = application.setting_search(
                    args.project, text=args.text, tab=args.tab, status=args.status, round_label=args.round_label,
                    similar_to=args.similar_to, include_registered=args.include_registered)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'style-decide':
            from runtime.studio import style_decisions
            payload = style_decisions.decide(
                args.project, sets=args.sets, source_ref=args.source_ref, note=args.note, write=args.write,
                expected_plan_sha256=args.expected_plan_sha256)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'proofread':
            from runtime.studio import proofread
            emit({'ok': True, **proofread.proofread(args.project, path=args.path)}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in ('continuity-record', 'continuity-brief', 'continuity-status'):
            from runtime.studio import continuity
            if args.command == 'continuity-record':
                payload = continuity.record(args.project, input_path=args.input_path, write=args.write, source_ref=args.source_ref,
                                            expected_plan_sha256=args.expected_plan_sha256)
            elif args.command == 'continuity-brief':
                payload = continuity.brief(args.project, chapter=args.chapter, story_time=args.story_time, actor=args.actor,
                                           about=args.about, limit=args.limit, max_chars=args.max_chars, focus=args.focus)
            else:
                payload = continuity.status(args.project, repair_evidence=args.repair_evidence, graph=args.graph)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in ('author-signoff', 'author-signoff-status'):
            from runtime.studio import author_signoff
            if args.command == 'author-signoff':
                payload = author_signoff.signoff(
                    args.project, chapters=args.chapters, author=args.author, output_name=args.output_name,
                    write=args.write, decision_ref=args.decision_ref, expected_plan_sha256=args.expected_plan_sha256)
            else:
                payload = author_signoff.status(args.project)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command.startswith('planning-'):
            if args.command == 'planning-start':
                payload = application.start_planning(args.project, task=args.task, title=args.title, language=args.language,
                                                     source_ref=args.source_ref, prior_contract=args.prior_contract)
            elif args.command == 'planning-status':
                payload = application.planning_status(args.project, args.task)
            elif args.command == 'planning-scene':
                payload = application.prepare_first_scene(args.project, args.task, args.scene_task, args.notes)
            elif args.command == 'planning-finalize':
                payload = application.finalize_planning(args.project, args.task, source_ref=args.source_ref)
            else:
                changes = {'required': args.key} if args.command == 'planning-require' else {'key': args.key, 'value': args.value, 'decision_status': args.status, 'replace': args.replace}
                payload = application.update_planning(args.project, args.task, base_version=args.base_version, source_ref=args.source_ref, reason=args.reason, **changes)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in ('assist-scene', 'assist-experience'):
            if args.command == 'assist-scene':
                payload = application.assist_scene(args.project, args.task, args.task_revision, args.request, args.notes,
                                                   legacy_unassessed=args.legacy_unassessed)
            else:
                payload = application.assist_experience(args.project, args.task, args.task_revision, args.notes)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0 if payload.get('ok') is not False else 1
        if args.command == 'import-manual-research':
            payload = application.import_manual_research(args.project, args.task, args.task_revision, args.packet_directory)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in ('execution-plan', 'revision-plan', 'usage-report'):
            from runtime.studio.execution_policy import plan_context, revision_plan, usage_report
            from runtime.studio.generation_preflight import read_object
            data = read_object(args.input)
            if args.command == 'execution-plan':
                payload = plan_context(data['prompt'], data['execution'])
            elif args.command == 'revision-plan':
                payload = revision_plan(data)
            else:
                payload = usage_report(data['usage'], data['profile'], evidence_ref=data['evidence_ref'])
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'record-experience':
            payload = application.record_experience(args.project, args.task, args.task_revision, args.input)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'experience-brief':
            payload = application.experience_brief(args.project, args.ref, model_version=args.model_version, workflow_version=args.workflow_version)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == "apply-feedback":
            payload = application.apply_scene_feedback(args.project, args.task, args.task_revision, args.request, args.feedback)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == "inherit-feedback":
            payload = application.inherit_scene_feedback(args.project, args.source_task, args.source_revision, args.source_request,
                args.task, args.task_revision, args.request, args.feedback_id, args.user_reference)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == "prepare-generation":
            payload = application.prepare_generation(args.project, args.task, args.task_revision, args.request, record=args.record)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == "research-rule-brief":
            payload = application.research_rule_brief(args.catalog, args.query, include_fixtures=args.include_fixtures)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'research-support':
            from runtime.studio.research_application import index, inspect_method
            payload = inspect_method(args.module, args.candidate) if args.module else {'status': 'INDEX_ONLY_NOT_ASSESSED', 'modules': index()}
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == 'research-use-review':
            from runtime.studio.research_application import review_draft
            from runtime.studio.generation_preflight import read_object
            payload = review_draft(args.project, args.task, args.task_revision, args.request, args.draft,
                                   read_object(args.notes)['observations'], handoff_path=args.handoff)
            emit({'ok': True, **payload}, args.json, args.zh_tw, args.command)
            return 0
        if args.command in {"list-roles", "show-role"}:
            payload = application.list_roles(args.group) if args.command == "list-roles" else application.show_role(args.role)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "verify-reader":
            payload = application.verify_reader(args.project, args.task, args.mode, args.task_revision)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "export-final":
            payload = application.export_final(args.project, args.task, args.mode, args.task_revision, args.export_id)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "prepare-exchange":
            packet = application.prepare_exchange(args.project, args.task, args.mode, args.task_revision,
                                                  args.exchange_id, args.operation, args.arguments)
            emit({"ok": True, "packet": packet}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "apply-exchange":
            result = application.apply_exchange(args.project, args.input)
            emit({"ok": True, **result}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "list-recipes":
            payload = {"ok": True, **application.list_recipes(args.scope)}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "build-research-task":
            payload = application.build_research_task(args.recipe, task_id=args.task, revision=args.task_revision, input_refs=parse_input_bindings(args.input))
            emit({"ok": True, "research_task": payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "init-research-workspace":
            emit({"ok": True, "workspace": application.init_research_workspace(args.workspace)}, args.json, args.zh_tw, args.command)
            return 0
        if args.command == "start-research-task":
            result = application.start_research_task(args.workspace, args.task, args.contract, args.sources, args.idempotency_key)
        elif args.command == "get-research-task":
            result = application.get_research_task(args.workspace, args.task)
        elif args.command == "authorize-research-commit":
            result = application.authorize_research_commit(args.workspace, args.task, args.bundle,
                args.expected_manifest_sha256, args.idempotency_key, args.expected_revision)
        elif args.command in {f"{action}-research-task" for action in ("run", "review", "adjudicate", "pause", "resume", "commit", "reconcile")}:
            result = application.research_operation(args.workspace, args.task, args.command.split("-", 1)[0], args.idempotency_key, args.expected_revision)
        else:
            result = None
        if result is not None:
            ok = result["status"] != "BLOCKED"
            emit({"ok": ok, **result}, args.json, args.zh_tw, args.command)
            return 0 if ok else 2

        if args.command == "show-recipe":
            payload = {"ok": True, **application.show_recipe(args.recipe)}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "build-task-brief":
            if args.write and args.project is None:
                raise StudioCoreError("--write requires --project", code="PROJECT_REQUIRED")
            if args.project is not None and not args.write:
                raise StudioCoreError("--project is only accepted with --write", code="UNUSED_PROJECT_ARGUMENT")
            brief = application.build_task_brief(
                args.recipe,
                task_id=args.task,
                task_revision=args.task_revision,
                input_refs=parse_input_bindings(args.input),
                project_revision=args.project_revision,
                style_revision=args.style_revision,
                canon_revision=args.canon_revision,
                story_revision=args.story_revision,
                hard_constraints=args.hard,
                soft_constraints=args.soft,
            )
            written = application.write_task_brief(args.project, brief) if args.write else None
            payload = {"ok": True, "task_brief": brief, "write": written}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "adapter-status":
            emit(default_adapter_status(), args.json, args.zh_tw, args.command)
            return 0

        validation_commands = {
            "validate-task": "task-brief", "validate-story": "story-contract",
            "validate-planning-contract": "planning-contract", "validate-spoiler-boundary": "spoiler-boundary",
            "validate-editorial": "editorial-report", "validate-narrative-evidence": "narrative-evidence",
            "validate-release": "release-gate",
        }
        if args.command in validation_commands:
            kind = validation_commands[args.command]
            result = application.validate_artifact(kind, args.input)
            payload = {"ok": result.ok, "contract": kind, "errors": list(result.errors)}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0 if result.ok else 1

        if args.command == "start-task":
            payload = application.start_task(args.project, args.input, context_id=args.context_id)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "snapshot":
            payload = {"ok": True, **application.snapshot(args.project, args.task, write=args.write)}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "verify-recovery":
            payload = application.verify_recovery(args.project, args.task, args.manifest)
            emit(payload, args.json, args.zh_tw, args.command)
            return 0 if payload["ok"] else 1

        if args.command == "resume-plan":
            payload = {"ok": True, **application.resume_plan(args.project, args.task, args.mode, args.task_revision)}
            emit(payload, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "record-artifact":
            payload = application.record_artifact(
                args.project, args.task, args.mode, args.task_revision,
                args.path,
                kind=args.kind,
                role=args.role,
                revision=args.revision,
                context_id=args.context_id,
            )
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "record-handoff":
            payload = application.register_handoff(args.project, args.task, args.mode, args.task_revision, args.input)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "revalidate-task":
            payload = application.revalidate_task(args.project, args.task, args.mode, args.task_revision)
            emit({"ok": payload["artifact_ledger"]["ok"], **payload}, args.json, args.zh_tw, args.command)
            return 0 if payload["artifact_ledger"]["ok"] else 1

        if args.command == "pause-task":
            payload = application.pause_task(args.project, args.task, args.mode, args.task_revision, args.reason)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "resume-task":
            payload = application.resume_task(args.project, args.task, args.mode, args.task_revision)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        if args.command == "complete-task":
            payload = application.complete_task(args.project, args.task, args.mode, args.task_revision)
            emit({"ok": True, **payload}, args.json, args.zh_tw, args.command)
            return 0

        raise StudioCoreError(f"Unknown command: {args.command}", code="UNKNOWN_COMMAND")
    except StudioCoreError as exc:
        emit({"ok": False, "error": {"code": exc.code, "message": str(exc)}}, args.json, args.zh_tw, args.command)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""作者簽收定稿（author-signoff）與簽收狀態（author-signoff-status）。

作者簽收是作者自己的聲明：「chapters/ 裡這幾個檔案、這些位元組，我當作定稿」。它不是讀者驗收，也不是正式定稿：
不建立 release-gate.json，不經過任務帳本，不寫入 .studio/exports/，不產生 FINALIZED_EXPORT。正式定稿
（verify-reader、定稿任務的 complete-task、export-final）的程式與門檻完全沒有被本模組改動或呼叫。

用法只有這三種：
- 預覽：``author-signoff --project <dir> [--chapter <chapters/ 內的相對路徑> ...] [--author <name>] [--output-name <stem>]``
- 寫入：同樣的參數加上 ``--write --decision-ref <locator> --expected-plan-sha256 <plan_sha256>``
- 狀態：``author-signoff-status --project <dir>``

沒有 role、independent、reader、host_attestation 這類參數：本指令不能宣稱任何人讀過或核准過稿子。

章節：以專案工具（novel_agents.py）自己的章節清單 project_chapters 找出並排序（與一般匯出 export 相同的順序），載入方式
與 planning.py 相同（runpy，不修改該檔）。清單會跟著連結走，所以本模組先自行檢查章節資料夾：連結的資料夾、連結的
.md 與不是一般檔案的 .md 一律拒絕。--chapter 以相對於章節資料夾的路徑選出子集，不給就是全部章節；選不到任何章節即拒絕。

合併稿由本模組自己從「簽收的那些檔案、雜湊過的那些位元組」組成，不呼叫一般匯出：
- Markdown：``# 書名``、選填的 ``作者：`` 行、每章 ``## <檔名（不含副檔名）>`` 加正文，與一般匯出相同的標題格式。
- 純文字：同樣的內容不加 ``#``；作者行獨立一行。
- 每章讀入時去掉檔頭 BOM、把 CRLF／CR 換成 LF、移除內部標記 ``@hook{...}``／``@resolve{...}``、去掉前後空白；
  是否真的移除過內部標記記在 exports[].internal_tags_removed。這些規則的名稱記在 exports[].text_policy。
- 正式匯出使用的秘密格式檢查（scripts/package_safety.SECRET_PATTERNS）同樣套用在合併稿與收據上。

輸出檔名帶簽收序號，永遠不會和一般匯出或先前的簽收同名，所以沒有覆寫參數：
``<exports>/<stem>.author-signoff-<六位序號>.md``、``.txt``，以及收據的副本 ``.json``。

plan_sha256 涵蓋專案識別碼、書名、章節資料夾與匯出資料夾（相對於專案資料夾的路徑）、選出的章節（路徑、大小、SHA-256）、
實際使用的作者與檔名、合併規則名稱。專案設定檔的雜湊只記在收據裡供參考：之後的文風決定不會讓同一份稿子看起來不同；
但預覽之後把章節資料夾或匯出資料夾改到別處，寫入會以計畫不符拒絕。

收據 ``.studio/author-signoff/<六位序號>-<plan_sha256 前 12 位>.json`` 由本指令以不覆寫的方式公開、之後不再改寫。
previous_receipt_sha256 只是方便對照上一筆收據的連結，不是防竄改證據：有檔案權限的人可以改寫或刪除任何收據。
decision_ref 與整筆簽收都是呼叫端記錄（caller-recorded-not-independent-human-verification），本程式無法驗證作者身分。
scope.content_sha256 是章節清單（路徑、大小、SHA-256）正規化 JSON 的 SHA-256。

寫入在共用的專案寫入鎖（task_lock.project_write_lock）之下重新計算整份計畫；plan_sha256 不符（例如預覽後章節被改動）
即拒絕。先公開兩份合併稿，再公開收據，最後才公開收據副本：匯出資料夾裡的收據副本一定有對應的收據。中途失敗會撤回本次
已公開的檔案；行程若被強制中止，可能留下沒有收據的合併稿（狀態查詢列在 orphan_exports）、少了副本的收據（狀態查詢的
sidecar 為 missing），或暫存檔（狀態查詢列在 stray_temp_files）。相同參數、相同 plan_sha256 與相同 decision_ref 重跑時，
由既有收據認出是重播，不寫入任何檔案，也不產生新序號；同一份內容換一個 decision_ref 才是新的一筆簽收。預覽的 already_signed
不是空的時，next_step 會說明這份內容已經簽收過（列出收據）以及這兩種結果。

寫入輸出裡 exports[].state 與 sidecar.state 是寫入之後把磁碟上的檔案與收據記錄的雜湊再比對一次的結果：unchanged 表示檔案
與收據相符（剛寫好的檔案也是 unchanged），changed 表示內容已不同，missing 表示檔案不存在，unreadable 表示檔案在、但
作業系統不讓讀（沒有權限或被別的程式獨占開啟），內容有沒有改動無從得知。狀態查詢裡章節、匯出檔與收據副本的 state 也是
這四種；讀不到的章節另列在 latest.unreadable 與 coverage_summary.unreadable，不算改動。讀不到章節檔或章節資料夾時，
預覽與寫入的拒絕訊息會說出是哪一個；磁碟既不支援不覆寫的更名、也不能建立硬連結時，寫入會照實說明並拒絕。

收據算不算「可讀」由 _receipt_ok 判定：欄位齊全、固定標示一字不差，而且內容和它自己記錄的雜湊相符（章節清單對得上
scope.content_sha256，plan_sha256 可由收據內容重新算出），也不含本工具會拒絕寫入的文字。對不上的檔案（例如事後被人增刪
章節）只占用序號，狀態查詢以「讀不出來」回報，不轉述它的內容；含有無法以 UTF-8 寫出的文字的收據同樣當成讀不出來，
所以收據的內容不會讓任何指令以 Python 例外結束。

狀態查詢除了每一筆收據（receipts）與最新一筆可讀收據的摘要（latest）之外，另有逐章檢視 chapter_coverage：對每個目前的
章節，列出涵蓋它的最新一筆可讀收據，以及該章現在是否仍與那筆收據相同；coverage_summary 是它的彙總。next_step 依逐章檢視
判斷：最新一筆只簽部分章節、其餘章節由較早的收據涵蓋且沒有改動時，不把那些章節說成尚未簽收。

除 StudioCoreError 外不丟出其他例外。
"""
from __future__ import annotations

from functools import wraps
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import stat
import unicodedata
from typing import Any, Callable

from runtime.studio import author_sources
from runtime.studio import style_decisions as shared
from runtime.studio.studio_core import StudioCoreError
from runtime.studio.task_lock import project_write_lock, regular_project_path
from scripts.package_safety import SECRET_PATTERNS

ROOT = Path(__file__).resolve().parents[2]
PROJECT_TOOL = ROOT / ".agents" / "skills" / "novel-studio" / "scripts" / "novel_agents.py"

SCHEMA_VERSION = 2
# 第 1 版收據的 plan_sha256 不含章節資料夾與匯出資料夾。讀取時仍接受第 1 版（已經簽下的不會因為更新而變成讀不出來），
# 新寫入的一律是第 2 版；兩版的雜湊不同，所以第 1 版收據不會被第 2 版的計畫當成重播的對象。
READABLE_SCHEMA_VERSIONS = (1, 2)
COMMAND = "author-signoff"
STATUS_COMMAND = "author-signoff-status"
RECEIPT_KIND = "author-signoff-receipt"
PLAN_KIND = "author-signoff-plan"
RECEIPT_DIR = ".studio/author-signoff"
CONFIG_NAME = "novel.project.json"
EXPORT_STATUS = "AUTHOR_SIGNED_EXPORT"
PREVIEW_STATUS = "PREVIEW_ONLY"
DECISION_EVIDENCE = shared.DECISION_EVIDENCE
DECLARED_BY = "author-as-recorded-by-caller"
READER_QA = {"status": "not-run", "independent": False, "release_gate": None, "host_attestation": None}
NOTICE = "這份紀錄是作者自己的簽收聲明，由呼叫端代為記錄；沒有獨立讀者檢查過這些章節，這也不是正式定稿。"
CHAIN_NOTE = (
    "previous_receipt_sha256 只是方便對照上一筆收據的連結，不是防竄改證據；有檔案權限的人可以改寫或刪除收據，"
    "本程式也無法驗證作者身分"
)
# 本指令每一則定位訊息用的範例：簽收的決定是作者看過預覽之後才說的。日期是待填的位置，不寫死任何一天。
REFERENCE_EXAMPLE = "conversation:<今天日期> 作者看過預覽後說「……」"
REFERENCE_RULE = shared.reference_rule(REFERENCE_EXAMPLE)
MARKDOWN_POLICY = "author-signoff-merged-markdown-v1"
TEXT_POLICY = "author-signoff-merged-text-v1"
EXPORT_SUFFIXES = (("md", MARKDOWN_POLICY), ("txt", TEXT_POLICY))
NAME_INFIX = ".author-signoff-"

MAX_CHAPTER_BYTES = 16 * 1024 * 1024  # 與正式匯出單一正文的上限相同
MAX_EXPORT_BYTES = 64 * 1024 * 1024
MAX_CHAPTERS = 10_000
MAX_SELECTION = 10_000
MAX_DIRECTORY_ENTRIES = 200_000
MAX_STEM_BYTES = 180
# 收據讀取端（shared._read_receipt）只接受 shared.RECEIPT_MAX_BYTES 以內的收據。收據的大小在計畫階段就檢查（預覽與
# 寫入的結果一致），這是為寫入時才知道的決定定位保留的位元組數：冒號後 480 字、每字最多 4 個 UTF-8 位元組，加上冒號
# 與 79 字以內的種類名稱。定位比這個長、收據因此放不下時，寫入另以 AUTHOR_SIGNOFF_DECISION_REF_INVALID 拒絕。
DECISION_REF_RESERVED_BYTES = 4 * shared.REFERENCE_MAX_CHARS + 80
RECEIPT_ESTIMATE_MARGIN_BYTES = 64  # 估算「每批幾章以內」時多留的餘裕（不同批次的匯出檔大小位數、布林值寫法略有出入）
LIMITS = {"author_chars": 200, "chapter_chars": 1_000, "title_chars": 500}
SYSTEM_FOLDERS = (".studio", ".studio-work")

STATE_UNCHANGED = "unchanged"
STATE_CHANGED = "changed"
STATE_MISSING = "missing"
# 檔案在，但作業系統不讓讀（沒有讀取權限，或被別的程式獨占開啟）：內容有沒有改動無從得知，所以不算 changed。
STATE_UNREADABLE = "unreadable"
STATE_NOT_COVERED = "not-covered"  # 只用在狀態查詢的逐章檢視：沒有任何可讀收據涵蓋這個章節
# 只用在 coverage_summary.missing：簽收過的路徑上還有東西，但已不是目前的章節檔（例如變成了資料夾）；與檔案不見（missing）分開。
STATE_NOT_A_CHAPTER = "not-a-chapter-file"
COVERAGE_NOTE = (
    "chapter_coverage 逐一列出目前的章節：sequence 與 receipt_path 是涵蓋該章的最新一筆可讀收據，state 是該章現在的內容與那筆收據"
    "記錄的雜湊比對的結果（unchanged 相同、changed 已不同、unreadable 檔案在但目前讀不到所以無法比對）；"
    "沒有任何可讀收據涵蓋的章節，covered 為 false、state 為 not-covered。"
    "coverage_summary 是彙總：missing 列出上述各筆收據與最新一筆收據裡，已經不是目前章節的項目，每筆收據各列一項；"
    "其中 state 為 missing 表示檔案已不在章節資料夾，not-a-chapter-file 表示原來的路徑上還有東西、但已不是章節檔（例如變成了資料夾）。"
    "latest 只描述最新一筆可讀收據；最新一筆只簽部分章節時，其餘章節是否已簽收要看 chapter_coverage"
)
ALREADY_SHOWN = 5  # 預覽的 next_step 最多點名幾筆已簽收的收據
GROUPS_SHOWN = 8   # 狀態查詢的 next_step 最多列出幾筆收據各涵蓋幾章
NUMBERS_SHOWN = 5  # 狀態查詢的 next_step 最多點名幾筆收據（讀不出來的、簽收稿被改動或不見的）

_EXPORT_NAME_RE = re.compile(r".+\.author-signoff-([0-9]{6})\.(?:md|txt|json)", re.IGNORECASE | re.DOTALL)
# 公開前的暫存檔名（style_decisions._stage）：.<目的檔名>.author-signoff-<16 位十六進位>.tmp；可能含合併稿正文。
_TEMP_NAME_RE = re.compile(r"\..+\.author-signoff-[0-9a-f]{16}\.tmp", re.DOTALL)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_RECEIPT_KEYS = frozenset({
    "schema_version", "kind", "sequence", "previous_receipt_sha256", "plan_sha256", "project", "scope", "author",
    "output_stem", "export_status", "exports", "sidecar", "decision_ref", "decision_evidence", "declared_by", "reader_qa",
    "formal_finalization", "notice_zh_tw", "skill_version",
})
_TOOL: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# containment and small helpers


def _fail(message: str, code: str = "AUTHOR_SIGNOFF_INPUT_INVALID") -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _contained(function: Callable[..., Any]) -> Callable[..., Any]:
    """專案內容、收據或檔案系統狀態都不能讓宿主崩潰：其他例外一律轉成 StudioCoreError，且不回顯正文。"""

    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except StudioCoreError:
            raise
        except RecursionError:
            raise _fail("作者簽收資料結構過深，無法處理", "AUTHOR_SIGNOFF_INTERNAL") from None
        except OSError as exc:
            raise _fail(f"作者簽收讀寫失敗（{type(exc).__name__}）；沒有覆寫任何既有檔案", "AUTHOR_SIGNOFF_IO") from None
        except Exception as exc:  # fail closed without echoing manuscript text
            raise _fail(f"作者簽收處理失敗：{type(exc).__name__}", "AUTHOR_SIGNOFF_INTERNAL") from None

    return wrapper


def _project_tool() -> dict[str, Any]:
    """專案工具的函式（與 planning.py 相同，以 runpy 載入；不修改該檔，也不經過它的命令列）。"""
    global _TOOL
    if _TOOL is None:
        _TOOL = runpy.run_path(str(PROJECT_TOOL), run_name="_author_signoff_project_tool")
    return _TOOL


def _printable(name: str) -> str:
    return _project_tool()["printable_name"](name)


def _unsafe_text(value: str) -> bool:
    """控制字元、代理字元、行分隔字元，或無法以 UTF-8 寫出的文字。"""
    if shared._bad_characters(value):
        return True
    try:
        value.encode("utf-8")
    except UnicodeError:
        return True
    return False


def _has_secret(*payloads: bytes) -> bool:
    return any(pattern.search(payload) for payload in payloads for pattern in SECRET_PATTERNS)


def _skill_version() -> str | None:
    try:
        value = json.loads((ROOT / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


# ---------------------------------------------------------------------------
# input bounds (checked before any file access)


def _chapter_inputs(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise _fail("--chapter 必須是章節資料夾內的相對路徑；可重複指定")
    if len(values) > MAX_SELECTION:
        raise _fail(f"--chapter 最多 {MAX_SELECTION} 項")
    result: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip() or len(item) > LIMITS["chapter_chars"] or _unsafe_text(item):
            raise _fail("--chapter 必須是章節資料夾內的相對路徑（單行文字），例如 001-第一章.md")
        result.append(item)
    return result


def _author_input(value: Any) -> str | None:
    """None：沒有給 --author（改用專案設定的 author）；空白字串：明確不加作者行，與一般匯出相同。"""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > LIMITS["author_chars"] or _unsafe_text(value):
        raise _fail(f"--author 必須是 {LIMITS['author_chars']} 字以內的單行文字")
    return value.strip()


def _stem_input(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or _unsafe_text(value):
        raise _fail("--output-name 必須是檔名主幹（單行文字，不含路徑）")
    return value


def _decision_ref_input(value: Any) -> str:
    reference = shared._source_ref_input(value, label="--decision-ref（作者簽收決定的定位）",
                                         code="AUTHOR_SIGNOFF_DECISION_REF_INVALID", rule=REFERENCE_RULE)
    # 計畫只為決定定位保留 DECISION_REF_RESERVED_BYTES，而定位的種類名稱沒有長度上限：放不進保留空間的定位在這裡就擋下，
    # 不論章節多少。這樣預覽通過的計畫，寫入時不會因為定位太長而被拒絕。
    if len(json.dumps(reference, ensure_ascii=False)[1:-1].encode("utf-8")) > DECISION_REF_RESERVED_BYTES:
        raise _fail("--decision-ref（作者簽收決定的定位）太長，超過收據為它保留的空間；沒有寫入任何檔案。"
                    "請把定位寫短一點（種類用一般的英文名稱，例如 conversation）再寫入",
                    "AUTHOR_SIGNOFF_DECISION_REF_INVALID")
    return reference


# ---------------------------------------------------------------------------
# reading the project


def _read_config(root: Path) -> tuple[bytes, dict[str, Any]]:
    path = regular_project_path(root, CONFIG_NAME)
    info = os.lstat(path)
    if shared._is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        raise StudioCoreError(f"{CONFIG_NAME} 必須是一般檔案，不能是連結", code="INVALID_EXTERNAL_PROJECT")
    raw = path.read_bytes()
    try:
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise StudioCoreError(f"專案設定不是可解析的 JSON：{type(exc).__name__}", code="INVALID_EXTERNAL_PROJECT") from exc
    if not isinstance(config, dict):
        raise StudioCoreError("專案設定的根節點必須是物件", code="INVALID_EXTERNAL_PROJECT")
    return raw, config


def _layout(root: Path) -> dict[str, Any]:
    """專案工具讀到的設定與資料夾；章節與匯出資料夾都不得經過連結，匯出資料夾不得落在系統資料夾或章節資料夾裡。"""
    tool = _project_tool()
    raw, config = _read_config(root)
    try:
        project_root, _project, paths = tool["load_project"](str(root))
    except tool["CommandFailure"]:
        raise _fail(
            f"專案設定無法使用：專案工具讀不了 {CONFIG_NAME}（須是 UTF-8 的 JSON 物件，paths 須是物件，"
            "其中每個路徑都是專案資料夾內的相對路徑）；請作者先修正", "AUTHOR_SIGNOFF_PROJECT_INVALID") from None
    if Path(project_root) != root:
        raise _fail("專案路徑解析結果不一致", "AUTHOR_SIGNOFF_PROJECT_INVALID")
    relatives: dict[str, str] = {}
    for key, label in (("chapters", "章節資料夾"), ("exports", "匯出資料夾")):
        try:
            relative = Path(paths[key]).relative_to(root)
        except ValueError:
            raise _fail(f"{label}（paths.{key}）必須在專案資料夾內", "AUTHOR_SIGNOFF_PROJECT_INVALID") from None
        if not relative.parts:
            raise _fail(f"{label}（paths.{key}）不能是專案資料夾本身", "AUTHOR_SIGNOFF_PROJECT_INVALID")
        configured = config.get("paths", {}).get(key, relative.as_posix())
        try:
            # 設定值若經過連結，解析後的位置會和字面位置不同：兩者都要是同一個不含連結的路徑。
            lexical = regular_project_path(root, configured if isinstance(configured, str) else relative.as_posix())
        except StudioCoreError:
            raise _fail(f"{label}（paths.{key}）經過連結或接合點；不讀取也不寫入", "AUTHOR_SIGNOFF_LINK_REFUSED") from None
        if lexical != Path(paths[key]):
            raise _fail(f"{label}（paths.{key}）解析結果不一致", "AUTHOR_SIGNOFF_PROJECT_INVALID")
        relatives[key] = relative.as_posix()
    chapters, exports = PurePosixPath(relatives["chapters"]), PurePosixPath(relatives["exports"])
    if exports.parts[0].casefold() in SYSTEM_FOLDERS:
        raise _fail(
            f"匯出資料夾（paths.exports）設定在系統資料夾 {exports.parts[0]} 裡；作者簽收不寫入系統資料夾"
            "（.studio/exports 是正式定稿匯出專用），請作者改用一般的匯出資料夾",
            "AUTHOR_SIGNOFF_EXPORTS_PATH_REFUSED",
        )
    if chapters == exports or chapters in exports.parents or exports in chapters.parents:
        raise _fail("匯出資料夾與章節資料夾重疊；簽收稿會被當成章節，請作者先分開這兩個資料夾",
                    "AUTHOR_SIGNOFF_EXPORTS_PATH_REFUSED")
    return {"config_raw": raw, "config": config, "paths": paths, "chapters": relatives["chapters"],
            "exports": relatives["exports"]}


def _refuse_links(chapters_root: Path) -> None:
    """專案工具的章節清單會跟著連結走：連結的資料夾、連結的 .md、不是一般檔案的 .md 一律拒絕。"""
    pending = [chapters_root]
    count = 0
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    count += 1
                    if count > MAX_DIRECTORY_ENTRIES:
                        raise _fail("章節資料夾的項目過多，無法檢查", "AUTHOR_SIGNOFF_CHAPTERS_INVALID")
                    info = entry.stat(follow_symlinks=False)
                    markdown = Path(entry.name).suffix.casefold() == ".md"
                    shown = _printable(Path(entry.path).relative_to(chapters_root).as_posix())
                    if shared._is_link_or_reparse(info):
                        try:
                            folder = entry.is_dir(follow_symlinks=True)
                        except OSError:
                            folder = False
                        if markdown or folder:
                            raise _fail(f"章節資料夾裡有連結或接合點：{shown}。作者簽收只處理一般檔案，請作者換成實際的檔案後再簽收",
                                        "AUTHOR_SIGNOFF_LINK_REFUSED")
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(Path(entry.path))
                    elif markdown and not stat.S_ISREG(info.st_mode):
                        raise _fail(f"章節不是一般檔案：{shown}", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
        except OSError as exc:
            # 資料夾在，但作業系統不讓列出內容：說出是哪個資料夾（狀態查詢因此仍能列出收據，只是章節清單無法建立）。
            inner = directory.relative_to(chapters_root).as_posix()
            shown = _printable(chapters_root.name if inner == "." else f"{chapters_root.name}/{inner}")
            raise _fail(f"章節資料夾讀不到（{type(exc).__name__}）：{shown}。請確認這個資料夾可以讀取（資料夾權限）後再試；"
                        "沒有寫入任何檔案", "AUTHOR_SIGNOFF_IO") from None


def _listing(layout: dict[str, Any]) -> list[str]:
    """專案工具的章節清單（已排序），以相對於章節資料夾的路徑表示；資料夾不存在時是空清單。"""
    tool = _project_tool()
    chapters_root = Path(layout["paths"]["chapters"])
    try:
        info = os.lstat(chapters_root)
    except FileNotFoundError:
        return []
    if shared._is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise _fail("章節資料夾不是一般資料夾", "AUTHOR_SIGNOFF_LINK_REFUSED")
    _refuse_links(chapters_root)
    try:
        chapters = tool["project_chapters"](layout["paths"])
    except tool["CommandFailure"]:
        raise _fail("章節清單無法建立：章節資料夾裡有連結指向資料夾之外，或同一個章節可以由不同的路徑到達；"
                    "請作者換成實際的檔案後再簽收", "AUTHOR_SIGNOFF_CHAPTERS_INVALID") from None
    if len(chapters) > MAX_CHAPTERS:
        raise _fail(f"章節超過 {MAX_CHAPTERS} 個，無法一次簽收", "AUTHOR_SIGNOFF_CHAPTERS_INVALID")
    resolved_root = chapters_root.resolve()
    return [Path(chapter).relative_to(resolved_root).as_posix() for chapter in chapters]


def _normalized(value: str) -> str:
    text = unicodedata.normalize("NFC", value.strip().replace("\\", "/"))
    while text.startswith("./"):
        text = text[2:]
    return text


def _select(listing: list[str], wanted: list[str], chapters_dir: str) -> list[str]:
    """--chapter 選出的章節，依專案工具的章節順序（不是參數順序）。"""
    if not listing:
        raise _fail(f"{chapters_dir}/ 裡沒有任何 Markdown 章節，沒有可以簽收的內容", "AUTHOR_SIGNOFF_NO_CHAPTERS")
    if not wanted:
        return list(listing)
    known = set(listing)
    loose: dict[str, list[str]] = {}
    for path in listing:
        loose.setdefault(_normalized(path), []).append(path)
    chosen: set[str] = set()
    for item in wanted:
        matches = [item] if item in known else loose.get(_normalized(item), [])
        if len(matches) != 1:
            available = "、".join(_printable(path) for path in listing[:8]) + ("…" if len(listing) > 8 else "")
            raise _fail(
                f"--chapter 找不到這個章節：{_printable(item)[:200]}。請寫相對於 {chapters_dir}/ 的路徑（不含 {chapters_dir}/），"
                f"目前的章節：{available}",
                "AUTHOR_SIGNOFF_CHAPTER_NOT_FOUND",
            )
        if matches[0] in chosen:
            raise _fail(f"--chapter 重複指定同一個章節：{_printable(matches[0])[:200]}")
        chosen.add(matches[0])
    return [path for path in listing if path in chosen]


def _read_regular(path: Path, limit: int | None) -> bytes | None:
    """不跟隨連結地讀取一般檔案；不存在回傳 None，連結或非一般檔案以 StudioCoreError 拒絕。"""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):  # 上層已不是資料夾時，這個路徑同樣不存在
        return None
    if shared._is_link_or_reparse(info):
        raise _fail("檔案是連結或接合點", "AUTHOR_SIGNOFF_LINK_REFUSED")
    if not stat.S_ISREG(info.st_mode):
        raise _fail("不是一般檔案", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
    if limit is not None and info.st_size > limit:
        raise _fail("檔案超過大小上限", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise _fail("不是一般檔案", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if limit is not None and total > limit:
                raise _fail("檔案超過大小上限", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
            chunks.append(chunk)
    finally:
        os.close(descriptor)
    return b"".join(chunks)


def _chapter(chapters_root: Path, relative: str) -> tuple[dict[str, Any], str, str, int]:
    """讀一個章節一次：回傳（收據用的紀錄、標題、清理後的正文、移除的內部標記數）。雜湊與合併稿用的是同一份位元組。"""
    shown = _printable(relative)[:200]
    if _unsafe_text(relative):
        raise _fail(f"章節檔名含控制字元或無法以 UTF-8 表示：{shown}；請作者先改名", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
    try:
        raw = _read_regular(chapters_root / relative, MAX_CHAPTER_BYTES)
    except StudioCoreError as exc:
        raise _fail(f"章節無法簽收（{exc}）：{shown}", exc.code) from None
    except OSError as exc:
        # 檔案在，但作業系統不讓讀：說出是哪一章，作者才知道要處理哪個檔案。
        raise _fail(f"章節讀不到（{type(exc).__name__}）：{shown}。請確認這個檔案可以讀取（檔案權限），"
                    "並關掉正在使用它的其他程式後再試；沒有寫入任何檔案", "AUTHOR_SIGNOFF_IO") from None
    if raw is None:
        raise _fail(f"章節在讀取時已不存在：{shown}；請重新預覽", "AUTHOR_SIGNOFF_PLAN_CHANGED")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _fail(f"章節不是 UTF-8 文字：{shown}", "AUTHOR_SIGNOFF_CHAPTER_INVALID") from None
    if "\x00" in text:
        raise _fail(f"章節含 NUL 字元，不是文字檔：{shown}", "AUTHOR_SIGNOFF_CHAPTER_INVALID")
    text = text.replace("\r\n", "\n").replace("\r", "\n")  # 與 read_text 的通用換行相同
    cleaned, removed = _project_tool()["INTERNAL_TAG_PATTERN"].subn("", text)
    record = {"path": relative, "size_bytes": len(raw), "sha256": shared._sha256(raw)}
    return record, PurePosixPath(relative).stem, cleaned.strip(), removed


def _merged(title: str, author: str | None, chapters: list[tuple[str, str]]) -> dict[str, bytes]:
    """與一般匯出相同的標題格式；純文字版的作者行獨立一行。"""
    markdown_parts = [f"# {title}"]
    text_parts = [title]
    if author:
        markdown_parts.append(f"\n作者：{author}")
        text_parts.append(f"\n作者：{author}")
    for heading, text in chapters:
        markdown_parts.append(f"\n\n## {heading}\n\n{text}")
        text_parts.append(f"\n\n{heading}\n\n{text}")
    return {
        "md": ("".join(markdown_parts).rstrip() + "\n").encode("utf-8"),
        "txt": ("".join(text_parts).rstrip() + "\n").encode("utf-8"),
    }


# ---------------------------------------------------------------------------
# receipts and numbering


def _receipt_ok(payload: dict[str, Any], sequence: int, short: str) -> bool:
    """可讀的簽收收據：欄位齊全，而且固定標示（呼叫端記錄、讀者驗收未執行、不是正式定稿）一字不差。
    標示被改成別的說法（例如宣稱讀者通過）的檔案不算簽收收據，狀態查詢不會轉述它的內容。

    收據的內容還要和它自己記錄的雜湊相符：scope.content_sha256 是章節清單的雜湊，plan_sha256 可以由收據裡的專案識別碼、
    書名、章節清單、作者、檔名主幹與合併規則名稱重新算出。事後被人增刪章節或改過這些欄位的檔案，兩個雜湊對不上，
    不算簽收收據。本工具會拒絕寫入的文字（控制字元、換行、無法以 UTF-8 寫出的字元）出現在書名、作者、檔名、章節路徑
    或決定定位裡時也一樣。這只擋得住無心的修改與壞掉的檔案；刻意重算雜湊的偽造不在防範之列（見 CHAIN_NOTE）。"""
    if set(payload) != _RECEIPT_KEYS or payload["kind"] != RECEIPT_KIND or payload["sequence"] != sequence:
        return False
    if any(payload[key] != value for key, value in _labels().items()) or payload["export_status"] != EXPORT_STATUS \
            or payload["formal_finalization"] is not False or type(payload["schema_version"]) is not int \
            or payload["schema_version"] not in READABLE_SCHEMA_VERSIONS:
        return False
    plan, scope, exports, project = payload["plan_sha256"], payload["scope"], payload["exports"], payload["project"]
    if not isinstance(plan, str) or _SHA256_RE.fullmatch(plan) is None or plan[:shared.SHORT_HASH] != short:
        return False
    if not isinstance(payload["decision_ref"], str) or not isinstance(project, dict) or not isinstance(payload["sidecar"], str):
        return False
    if not isinstance(scope, dict) or not isinstance(scope.get("chapters_dir"), str) or not isinstance(scope.get("chapters"), list):
        return False
    for chapter in scope["chapters"]:
        if not isinstance(chapter, dict) or not isinstance(chapter.get("path"), str) or not isinstance(chapter.get("sha256"), str):
            return False
    if not isinstance(exports, list):
        return False
    if not all(isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str)
               for item in exports):
        return False
    title, author, stem = project.get("title"), payload["author"], payload["output_stem"]
    texts = [title, stem, payload["decision_ref"], *(chapter["path"] for chapter in scope["chapters"]),
             *(PurePosixPath(path).name for path in (payload["sidecar"], *(item["path"] for item in exports)))]
    if author is not None:
        texts.append(author)
    if not all(isinstance(text, str) and not _unsafe_text(text) for text in texts):
        return False
    try:
        if shared._digest(scope["chapters"]) != scope.get("content_sha256"):
            return False
        # 匯出資料夾取收據自己記錄的路徑：合併稿與收據副本都要在同一個資料夾裡（第 2 版的雜湊涵蓋它）。
        export_dirs = {PurePosixPath(path).parent.as_posix() for path in (payload["sidecar"], *(item["path"] for item in exports))}
        if payload["schema_version"] >= 2 and len(export_dirs) != 1:
            return False
        rebuilt = _plan_digest(
            schema_version=payload["schema_version"], project_id=project.get("project_id"), title=title,
            chapters=scope["chapters"], author=author, output_stem=stem,
            # 合併規則名稱取收據自己記錄的值（每個匯出檔一個），所以匯出檔的種類與規則也在核對範圍內。
            text_policy={PurePosixPath(item["path"]).suffix.lstrip("."): item.get("text_policy") for item in exports},
            chapters_dir=scope["chapters_dir"], exports_dir=next(iter(export_dirs)) if len(export_dirs) == 1 else None)
    except (ValueError, TypeError, RecursionError):
        return False
    return rebuilt == plan


def _plan_digest(*, schema_version: int, project_id: Any, title: Any, chapters: Any, author: Any, output_stem: Any,
                 text_policy: Any, chapters_dir: Any, exports_dir: Any) -> str:
    """計畫的雜湊。第 2 版起也涵蓋章節資料夾與匯出資料夾（都是相對於專案資料夾的路徑）：預覽之後設定檔若把其中一個
    改到別處，寫入會以計畫不符拒絕，不會寫進作者沒看過的資料夾；整批章節搬到另一個資料夾之後再簽，也不會被當成
    舊收據的重播。第 1 版的算法只留給讀取既有收據用。"""
    body = {"kind": PLAN_KIND, "schema_version": schema_version, "project_id": project_id, "title": title,
            "chapters": chapters, "author": author, "output_stem": output_stem, "text_policy": text_policy}
    if schema_version >= 2:
        body["chapters_dir"] = chapters_dir
        body["exports_dir"] = exports_dir
    return shared._digest(body)


def _receipts(root: Path) -> list[tuple[int, str, dict[str, Any] | None, str | None]]:
    """既有簽收收據（序號、檔名、內容或 None、sha256 或 None）；編號與讀取沿用文風決定收據的同一套實作。"""
    return shared._receipts(root, relative=RECEIPT_DIR, code="AUTHOR_SIGNOFF_RECEIPTS_INVALID", valid=_receipt_ok)


def _export_names(root: Path, exports_dir: str) -> dict[str, int]:
    """匯出資料夾裡帶簽收序號的檔名（檔名 -> 序號）；資料夾不存在時是空的。預覽不建立資料夾。"""
    directory = shared._receipt_directory(root, exports_dir, "AUTHOR_SIGNOFF_EXPORTS_INVALID")
    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        return {}
    if shared._is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise _fail(f"{exports_dir} 不是一般資料夾；不讀取也不寫入", "AUTHOR_SIGNOFF_EXPORTS_INVALID")
    found: dict[str, int] = {}
    try:
        iterator = os.scandir(directory)
    except OSError as exc:
        raise _fail(f"{exports_dir} 資料夾讀不到（{type(exc).__name__}）；請確認這個資料夾可以讀取（資料夾權限）後再試；"
                    "沒有寫入任何檔案", "AUTHOR_SIGNOFF_IO") from None
    with iterator:
        for count, entry in enumerate(iterator):
            if count >= MAX_DIRECTORY_ENTRIES:
                raise _fail(f"{exports_dir} 的檔案過多，無法檢查", "AUTHOR_SIGNOFF_EXPORTS_INVALID")
            match = _EXPORT_NAME_RE.fullmatch(entry.name)
            if match is not None:
                found[entry.name] = int(match.group(1))
    return found


def _next_sequence(receipts: list[tuple[int, str, Any, Any]], export_names: dict[str, int]) -> int:
    """下一個序號：大於所有收據的序號，也大於匯出資料夾裡任何帶簽收序號的檔名（包含中斷後留下、沒有收據的檔案），
    所以新的簽收永遠不會和既有檔案同名。"""
    return max([0, *(item[0] for item in receipts), *export_names.values()]) + 1


def _output_names(stem: str, sequence: int) -> dict[str, str]:
    return {suffix: f"{stem}{NAME_INFIX}{sequence:06d}.{suffix}" for suffix in ("md", "txt", "json")}


def _file_state(root: Path, relative: str, sha256: str,
                cache: dict[str, tuple[str, str | None]] | None = None) -> str:
    """unchanged／changed／missing／unreadable。連結、非一般檔案與指向專案外的路徑一律算 changed（已不是當時簽收的那個檔案）；
    檔案在、但作業系統不讓讀時是 unreadable（內容有沒有改動無從得知，不算 changed）。cache 以路徑記住（狀態, 雜湊）：
    狀態是空字串時表示讀到了內容，要和收據記錄的雜湊比對。"""
    found = cache.get(relative) if cache is not None else None
    if found is None:
        try:
            raw = _read_regular(regular_project_path(root, relative), None)
            found = (STATE_MISSING, None) if raw is None else ("", shared._sha256(raw))
        except (StudioCoreError, ValueError):
            found = (STATE_CHANGED, None)
        except OSError:
            found = (STATE_UNREADABLE, None)
        if cache is not None:
            cache[relative] = found
    state, digest = found
    return state or (STATE_UNCHANGED if digest == sha256 else STATE_CHANGED)


# ---------------------------------------------------------------------------
# the plan


def _plan(root: Path, selection: list[str], author_input: str | None, stem_input: str | None) -> dict[str, Any]:
    tool = _project_tool()
    layout = _layout(root)
    config = layout["config"]
    project_id, title = config.get("projectId"), config.get("title")
    if not isinstance(project_id, str) or not isinstance(title, str) or not title.strip():
        raise _fail("專案設定缺少 projectId 或 title", "AUTHOR_SIGNOFF_PROJECT_INVALID")
    if len(title) > LIMITS["title_chars"] or _unsafe_text(title):
        raise _fail(f"專案的 title 必須是 {LIMITS['title_chars']} 字以內的單行文字；請作者先修正 {CONFIG_NAME}",
                    "AUTHOR_SIGNOFF_PROJECT_INVALID")
    if author_input is not None:
        author = author_input or None
    else:
        stored = config.get("author")
        author = stored.strip() if isinstance(stored, str) and stored.strip() else None
        if author is not None and (len(author) > LIMITS["author_chars"] or _unsafe_text(author)):
            raise _fail(f"專案設定的 author 不是 {LIMITS['author_chars']} 字以內的單行文字；請以 --author 指定作者名",
                        "AUTHOR_SIGNOFF_PROJECT_INVALID")
    try:
        stem = tool["safe_output_stem"](stem_input if stem_input is not None else title)
    except tool["CommandFailure"]:
        raise _fail("書名或 --output-name 無法作為輸出檔名：檔名主幹不可是路徑（不含 /、\\、磁碟機代號或 file:），"
                    "去掉不能用於檔名的字元後也不可為空；請以 --output-name 指定檔名主幹") from None
    if len(stem.encode("utf-8")) > MAX_STEM_BYTES or _unsafe_text(stem):
        raise _fail(f"輸出檔名主幹過長（UTF-8 超過 {MAX_STEM_BYTES} 位元組）；請以 --output-name 指定較短的檔名主幹")

    listing = _listing(layout)
    selected = _select(listing, selection, layout["chapters"])
    chapters_root = Path(layout["paths"]["chapters"])
    records: list[dict[str, Any]] = []
    pieces: list[tuple[str, str]] = []
    warnings: list[str] = []
    removed_tags = 0
    total = 0
    for relative in selected:
        record, heading, text, removed = _chapter(chapters_root, relative)
        total += record["size_bytes"]
        if total > MAX_EXPORT_BYTES:
            raise _fail("選出的章節合計超過 64 MiB，無法一次簽收；請分批以 --chapter 簽收", "AUTHOR_SIGNOFF_CHAPTERS_INVALID")
        if not text:
            warnings.append(f"章節沒有正文（空白檔案）：{_printable(relative)}")
        records.append(record)
        pieces.append((heading, text))
        removed_tags += removed
    payloads = _merged(title, author, pieces)
    if _has_secret(*payloads.values()):
        raise _fail("合併稿命中已知秘密格式（金鑰或權杖）；未建立簽收。請作者先從章節移除該內容", "EXPORT_SECRET_DETECTED")

    selected_set = set(selected)
    not_selected = [_printable(path) for path in listing if path not in selected_set]
    if not_selected:
        warnings.append(f"本次只簽收 {len(selected)} 章；另有 {len(not_selected)} 章不在簽收範圍內，合併稿不含那些章節")
    warnings.extend(tool["chapter_order_warnings"]([chapters_root.resolve() / path for path in selected],
                                                   chapters_root.resolve()))
    plan_sha256 = _plan_digest(
        schema_version=SCHEMA_VERSION, project_id=project_id, title=title, chapters=records, author=author,
        output_stem=stem, text_policy={suffix: policy for suffix, policy in EXPORT_SUFFIXES},
        chapters_dir=layout["chapters"], exports_dir=layout["exports"])
    plan = {
        "layout": layout, "config": config, "plan_sha256": plan_sha256,
        "project": {"project_id": project_id, "title": title, "config_sha256": shared._sha256(layout["config_raw"])},
        "scope": {"chapters_dir": layout["chapters"], "chapters": records, "content_sha256": shared._digest(records)},
        "not_selected": not_selected, "author": author, "output_stem": stem, "payloads": payloads,
        "internal_tags_removed": removed_tags > 0, "warnings": warnings,
    }
    _require_receipt_fits(plan)
    return plan


def _exports(plan: dict[str, Any], sequence: int) -> tuple[list[dict[str, Any]], str]:
    names = _output_names(plan["output_stem"], sequence)
    folder = plan["layout"]["exports"]
    exports = [{
        "path": f"{folder}/{names[suffix]}", "sha256": shared._sha256(plan["payloads"][suffix]),
        "size_bytes": len(plan["payloads"][suffix]), "text_policy": policy,
        "internal_tags_removed": plan["internal_tags_removed"],
    } for suffix, policy in EXPORT_SUFFIXES]
    return exports, f"{folder}/{names['json']}"


def _labels() -> dict[str, Any]:
    return {
        "decision_evidence": DECISION_EVIDENCE, "declared_by": DECLARED_BY, "reader_qa": dict(READER_QA),
        "formal_finalization": False, "notice_zh_tw": NOTICE,
    }


def _public(root: Path, plan: dict[str, Any], *, mode: str) -> dict[str, Any]:
    return {
        "mode": mode, "project_root": str(root), "project": plan["project"], "scope": plan["scope"],
        "not_selected": plan["not_selected"], "author": plan["author"], "output_stem": plan["output_stem"],
        "plan_sha256": plan["plan_sha256"], **_labels(),
    }


def _receipt(plan: dict[str, Any], *, sequence: int, previous: str | None, decision_ref: str) -> dict[str, Any]:
    exports, sidecar = _exports(plan, sequence)
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": RECEIPT_KIND,
        "sequence": sequence,
        "previous_receipt_sha256": previous,
        "plan_sha256": plan["plan_sha256"],
        "project": plan["project"],
        "scope": plan["scope"],
        "author": plan["author"],
        "output_stem": plan["output_stem"],
        "export_status": EXPORT_STATUS,
        "exports": exports,
        "sidecar": sidecar,
        "decision_ref": decision_ref,
        **_labels(),
        "skill_version": _skill_version(),
    }


def _receipt_bytes(plan: dict[str, Any], records: list[dict[str, Any]] | None = None) -> int:
    """這份計畫的收據最多會有多大：序號取最多位數、上一筆收據的雜湊取有值、決定定位留 DECISION_REF_RESERVED_BYTES。
    records 用來試算「同一份計畫換成別的章節清單」的大小。"""
    if records is not None:
        plan = {**plan, "scope": {**plan["scope"], "chapters": records}}
    worst = _receipt(plan, sequence=shared.MAX_SEQUENCE, previous="0" * 64, decision_ref="")
    return len(shared._json_text(worst)) + DECISION_REF_RESERVED_BYTES


def _require_receipt_fits(plan: dict[str, Any]) -> None:
    """寫得出來的收據一定要讀得回來：收據讀取端只接受 shared.RECEIPT_MAX_BYTES 以內的檔案，超過的收據會被當成讀不出來，
    等於沒有簽收。收據的大小幾乎全由章節清單決定，所以在計畫階段檢查；預覽與寫入都經過這裡，同一份計畫的結果相同。"""
    limit = shared.RECEIPT_MAX_BYTES
    if _receipt_bytes(plan) <= limit:
        return
    records = plan["scope"]["chapters"]
    message = (f"這次要簽收 {len(records)} 章，簽收收據會超過讀取上限（{limit} 位元組），寫了也讀不回來，所以不能一次簽收；"
               "沒有寫入任何檔案。請分批以 --chapter 簽收")
    largest = max(records, key=lambda record: len(shared._json_text(record)))
    one, two = _receipt_bytes(plan, [largest]), _receipt_bytes(plan, [largest, largest])
    batch = 1 + (limit - RECEIPT_ESTIMATE_MARGIN_BYTES - one) // (two - one) if one <= limit else 0
    if batch >= 1:
        message += f"；依這些章節的路徑長度估算，每批 {batch} 章以內放得下"
    raise _fail(message, "AUTHOR_SIGNOFF_CHAPTERS_INVALID")


def _receipt_summary(root: Path, sequence: int, name: str, payload: dict[str, Any], digest: str) -> dict[str, Any]:
    """寫入與重播共用的輸出：收據位置、匯出檔與收據副本目前的狀態。"""
    exports = [{**item, "state": _file_state(root, item["path"], item["sha256"])} for item in payload["exports"]]
    return {
        "status": EXPORT_STATUS, "sequence": sequence, "receipt_path": f"{RECEIPT_DIR}/{name}", "receipt_sha256": digest,
        "previous_receipt_sha256": payload["previous_receipt_sha256"], "exports": exports,
        "sidecar": {"path": payload["sidecar"], "state": _file_state(root, payload["sidecar"], digest)},
        "decision_ref": payload["decision_ref"], "skill_version": payload["skill_version"],
    }


def _write(root: Path, selection: list[str], author: str | None, stem: str | None, decision_ref: str,
           expected: str) -> dict[str, Any]:
    with project_write_lock(root) as locked:
        plan = _plan(locked, selection, author, stem)
        author_sources.check_reference(locked, plan["config"], decision_ref, use=f"{COMMAND} --decision-ref")
        if plan["plan_sha256"] != expected:
            raise _fail(
                "計畫已改變（章節內容、章節清單、書名、作者或檔名與預覽時不同）；請重新預覽，把新的預覽給作者確認後再寫入",
                "AUTHOR_SIGNOFF_PLAN_CHANGED",
            )
        public = _public(locked, plan, mode="write")
        receipts = _receipts(locked)
        for sequence, name, payload, digest in reversed(receipts):
            if payload is not None and digest is not None and payload["plan_sha256"] == expected \
                    and payload["decision_ref"] == decision_ref:
                summary = _receipt_summary(locked, sequence, name, payload, digest)
                intact = all(item["state"] == STATE_UNCHANGED for item in [*summary["exports"], summary["sidecar"]])
                return {
                    **public, **summary, "written": False, "replayed": True, "warnings": plan["warnings"],
                    "next_step": (
                        f"這是同一筆簽收的重播（第 {sequence} 號）：內容與 --decision-ref 都和這筆收據相同，先前已寫入，"
                        "這次沒有產生新的序號，也沒有新增或改動任何檔案") + (
                        "；作者要另外再簽一份時，以作者新說的決定作為 --decision-ref 重新預覽並寫入，才會得到新的序號"
                        if intact else "；當時的匯出檔或收據副本已不存在、被改動或讀不到（見 exports 與 sidecar 的 state），"
                        "本指令不會重寫它們。需要新的一組簽收稿時，請作者重新確認後以新的 --decision-ref 簽收，會得到新的序號"),
                }
        export_names = _export_names(locked, plan["layout"]["exports"])
        sequence = _next_sequence(receipts, export_names)
        if sequence > shared.MAX_SEQUENCE:
            raise _fail("作者簽收收據已達序號上限", "AUTHOR_SIGNOFF_RECEIPTS_FULL")
        previous = receipts[-1][3] if receipts else None
        receipt = _receipt(plan, sequence=sequence, previous=previous, decision_ref=decision_ref)
        receipt_raw = shared._json_text(receipt)
        if len(receipt_raw) > shared.RECEIPT_MAX_BYTES:
            # 計畫階段已為決定定位保留 DECISION_REF_RESERVED_BYTES；會到這裡，只可能是定位本身比保留的空間還長。
            raise _fail("--decision-ref（作者簽收決定的定位）太長：加上它，簽收收據會超過讀取上限、寫了也讀不回來；"
                        "沒有寫入任何檔案。請把定位寫短一點（種類用一般的英文名稱，例如 conversation）再寫入",
                        "AUTHOR_SIGNOFF_DECISION_REF_INVALID")
        if _has_secret(receipt_raw):
            raise _fail("簽收收據命中已知秘密格式（金鑰或權杖）；未建立簽收。請檢查 --decision-ref、作者名與檔名",
                        "EXPORT_SECRET_DETECTED")
        names = _output_names(plan["output_stem"], sequence)
        receipt_name = f"{sequence:06d}-{expected[:shared.SHORT_HASH]}.json"
        exports_directory = shared._ensure_receipt_directory(locked, plan["layout"]["exports"],
                                                             "AUTHOR_SIGNOFF_EXPORTS_INVALID")
        receipt_directory = shared._ensure_receipt_directory(locked, RECEIPT_DIR, "AUTHOR_SIGNOFF_RECEIPTS_INVALID")
        outputs = [
            (exports_directory, names["md"], plan["payloads"]["md"]),
            (exports_directory, names["txt"], plan["payloads"]["txt"]),
            (receipt_directory, receipt_name, receipt_raw),  # 有收據就表示兩份合併稿都已公開
            (exports_directory, names["json"], receipt_raw),  # 收據副本最後公開：副本不會在沒有收據時存在
        ]
        created: list[tuple[Path, tuple[int, int]]] = []
        try:
            for directory, name, raw in outputs:
                conflict = _fail(f"檔案已存在，禁止覆寫：{name}；沒有改動它，請重新執行", "AUTHOR_SIGNOFF_OUTPUT_CONFLICT")
                shared._publish_receipt(directory, name, raw, label=COMMAND, conflict=conflict, io_code="AUTHOR_SIGNOFF_IO")
                info = os.lstat(directory / name)
                created.append((directory / name, (info.st_dev, info.st_ino)))
        except BaseException:
            for path, identity in reversed(created):
                shared._remove_own_receipt(path, identity)
            raise
        digest = shared._sha256(receipt_raw)
        summary = _receipt_summary(locked, sequence, receipt_name, receipt, digest)
        written = all(item["state"] == STATE_UNCHANGED for item in [*summary["exports"], summary["sidecar"]]) \
            and _file_state(locked, f"{RECEIPT_DIR}/{receipt_name}", digest) == STATE_UNCHANGED
        return {
            **public, **summary, "written": written, "replayed": False, "warnings": plan["warnings"],
            "next_step": (
                "已記錄作者簽收，並匯出這次簽收的合併稿（AUTHOR_SIGNED_EXPORT）。請告訴作者：這是作者自己的簽收聲明，"
                "沒有獨立讀者驗收，也不是正式定稿；之後章節若有改動，以 author-signoff-status 查看，需要時重新簽收，舊收據會保留"
            ),
        }


@_contained
def signoff(project: Any, *, chapters: Any = None, author: Any = None, output_name: Any = None, write: Any = False,
            decision_ref: Any = None, expected_plan_sha256: Any = None) -> dict[str, Any]:
    """author-signoff：預設只預覽；寫入需要作者看過預覽之後的決定定位，以及預覽的 plan_sha256。"""
    selection = _chapter_inputs(chapters)
    author_input = _author_input(author)
    stem_input = _stem_input(output_name)
    if type(write) is not bool:
        raise _fail("write 必須是布林值")
    if write:
        if decision_ref is None:
            raise _fail("--write 需要 --decision-ref：作者看過預覽之後表示簽收的那句話的定位；沒有作者明確的決定就不能簽收。"
                        + REFERENCE_RULE, "AUTHOR_SIGNOFF_DECISION_REF_INVALID")
        reference = _decision_ref_input(decision_ref)
        if expected_plan_sha256 is None:
            raise _fail("--write 需要 --expected-plan-sha256（預覽輸出的 plan_sha256）；請先不加 --write 預覽，"
                        "把預覽內容給作者確認後再寫入")
        expected = shared._sha_input(expected_plan_sha256, code="AUTHOR_SIGNOFF_INPUT_INVALID")
    elif decision_ref is not None or expected_plan_sha256 is not None:
        raise _fail("--decision-ref 與 --expected-plan-sha256 只用於 --write：先預覽，作者看過預覽並明確表示簽收之後，"
                    "才有可以記錄的決定")
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = shared._project_root(project)
    if write:
        return _write(root, selection, author_input, stem_input, reference, expected)
    plan = _plan(root, selection, author_input, stem_input)
    receipts = _receipts(root)
    sequence = _next_sequence(receipts, _export_names(root, plan["layout"]["exports"]))
    exports, sidecar = _exports(plan, sequence)
    already = [{"sequence": number, "receipt_path": f"{RECEIPT_DIR}/{name}", "decision_ref": payload["decision_ref"]}
               for number, name, payload, _digest in receipts
               if payload is not None and payload["plan_sha256"] == plan["plan_sha256"]]
    show = ("把上列章節（路徑、大小）與輸出檔名給作者看，並說明這是作者自己的簽收聲明、沒有獨立讀者驗收、不是正式定稿；")
    write_hint = (
        "以同樣的參數加上 --write --decision-ref <作者這次決定的定位> "
        f"--expected-plan-sha256 {plan['plan_sha256']} 寫入。{REFERENCE_RULE}；"
        "它記錄的是作者看過這份預覽之後說的話，所以預覽不可帶 --decision-ref。序號在寫入時才確定"
    )
    if already:
        # 同一份內容已有收據：照實說明「同一個定位只會重播、不同的定位才是新的一筆」，不讓預覽的 planned_* 被當成一定會發生。
        named = "、".join(f"第 {item['sequence']} 號（{item['receipt_path']}）" for item in already[:ALREADY_SHOWN])
        if len(already) > ALREADY_SHOWN:
            named += f"等 {len(already)} 筆"
        next_step = (
            "預覽模式：沒有寫入任何檔案。這份內容（同樣的章節、書名、作者名與檔名）已經簽收過：" + named + "。" + show
            + "並告訴作者這個版本已經簽收過，問作者是否還要再簽一份。寫入時 --decision-ref 若與 already_signed 裡某一筆的 "
            "decision_ref 完全相同，只會重播那一筆：不產生新序號，也不新增任何檔案（上面的 planned_sequence、planned_exports、"
            "planned_sidecar 與 planned_receipt 不會出現）；--decision-ref 不同（作者這次新說的決定）才會建立新的一筆簽收，"
            "使用新的序號。作者明確表示要再簽一份之後，" + write_hint
        )
    else:
        next_step = "預覽模式：沒有寫入任何檔案。" + show + "作者明確表示簽收之後，" + write_hint
    lock_present = shared._write_lock_present(root)  # 預覽不取得鎖，只回報它在不在：鎖在的時候寫入會被拒絕
    return {
        **_public(root, plan, mode="preview"), "status": PREVIEW_STATUS, "planned_sequence": sequence,
        "planned_exports": exports, "planned_sidecar": sidecar,
        "planned_receipt": f"{RECEIPT_DIR}/{sequence:06d}-{plan['plan_sha256'][:shared.SHORT_HASH]}.json",
        "already_signed": already, "project_write_lock_present": lock_present, "warnings": plan["warnings"],
        "next_step": next_step + shared._lock_hint(lock_present),
    }


# ---------------------------------------------------------------------------
# status (read-only)


def _numbered(sequences: list[int]) -> str:
    """「第 1 號、第 3 號」；超過 NUMBERS_SHOWN 筆時只點名前幾筆，後面加「等 N 筆」。"""
    text = "、".join(f"第 {number} 號" for number in sequences[:NUMBERS_SHOWN])
    return text + (f"等 {len(sequences)} 筆" if len(sequences) > NUMBERS_SHOWN else "")


def _chapter_states(root: Path, payload: dict[str, Any],
                    cache: dict[str, tuple[str, str | None]]) -> list[dict[str, str]]:
    folder = payload["scope"]["chapters_dir"]
    return [{"path": chapter["path"], "state": _file_state(root, f"{folder}/{chapter['path']}", chapter["sha256"], cache)}
            for chapter in payload["scope"]["chapters"]]


def _coverage(readable: list[tuple[dict[str, Any], dict[str, Any]]], current: list[str] | None,
              chapters_dir: str | None) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None, set[str]]:
    """逐章檢視：每個目前的章節，涵蓋它的最新一筆可讀收據，以及它現在是否仍與那筆收據相同。

    readable 是（狀態查詢的收據項目、收據內容），由舊到新。只看簽收時的章節資料夾與目前相同的收據：另一個資料夾裡同名的
    檔案不是同一個章節。目前的章節清單無法建立時，前兩個回傳值是 None。彙總的 missing 取自「被採用的收據」（某個目前章節的
    最新涵蓋收據）與最新一筆可讀收據：那些收據記錄過、現在已不是目前章節的項目，state 為 missing（檔案不見）或
    not-a-chapter-file（同一個章節資料夾裡，原路徑上還有東西但已不在章節清單中，例如變成了資料夾）。較早、已被後來的簽收
    整個取代的收據不列入，它們各自的狀態仍在 receipts。第三個回傳值是被採用的收據（receipt_path）；章節清單無法建立時
    只有最新一筆可讀收據。"""
    used: set[str] = {readable[-1][0]["receipt_path"]} if readable else set()
    if current is None:
        return None, None, used
    newest: dict[str, tuple[dict[str, Any], str]] = {}
    for entry, payload in readable:  # 由舊到新：後面的收據蓋過前面的
        if payload["scope"]["chapters_dir"] != chapters_dir:
            continue
        for item in entry["chapters"]:
            newest[item["path"]] = (entry, item["state"])
    coverage: list[dict[str, Any]] = []
    for path in current:
        found = newest.get(path)
        if found is None:
            coverage.append({"path": _printable(path), "covered": False, "sequence": None, "receipt_path": None,
                             "state": STATE_NOT_COVERED})
            continue
        entry, state = found
        used.add(entry["receipt_path"])
        coverage.append({"path": _printable(path), "covered": True, "sequence": entry["sequence"],
                         "receipt_path": entry["receipt_path"], "state": state})
    listed = set(current)
    missing: list[dict[str, Any]] = []
    for entry, payload in readable:
        if entry["receipt_path"] not in used:
            continue
        same_folder = payload["scope"]["chapters_dir"] == chapters_dir
        for item in entry["chapters"]:
            if item["state"] == STATE_MISSING:
                state = STATE_MISSING
            elif same_folder and item["path"] not in listed:
                state = STATE_NOT_A_CHAPTER  # 路徑還在，但章節清單裡已經沒有它：不是不見，也不是目前章節的改動
            else:
                continue
            missing.append({"sequence": entry["sequence"], "receipt_path": entry["receipt_path"], "path": item["path"],
                            "state": state})
    unreadable = [item["path"] for item in coverage if item["covered"] and item["state"] == STATE_UNREADABLE]
    changed = [item["path"] for item in coverage
               if item["covered"] and item["state"] not in (STATE_UNCHANGED, STATE_UNREADABLE)]
    not_covered = [item["path"] for item in coverage if not item["covered"]]
    return coverage, {
        "unchanged_count": sum(1 for item in coverage if item["state"] == STATE_UNCHANGED),
        "changed": changed, "unreadable": unreadable, "not_covered": not_covered, "missing": missing,
        "all_current_chapters_signed_unchanged": bool(coverage) and not changed and not unreadable and not not_covered,
    }, used


@_contained
def status(project: Any) -> dict[str, Any]:
    """author-signoff-status：唯讀。列出每一筆簽收收據與其章節、匯出檔目前的狀態、最新收據沒有涵蓋的章節（latest），
    以及跨所有可讀收據的逐章檢視（chapter_coverage、coverage_summary）；next_step 依逐章檢視判斷。"""
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = shared._project_root(project)
    receipts = _receipts(root)
    cache: dict[str, tuple[str, str | None]] = {}
    listed: set[str] = set()
    entries: list[dict[str, Any]] = []
    previous_digest: str | None = None
    for index, (sequence, name, payload, digest) in enumerate(receipts):
        entry: dict[str, Any] = {"sequence": sequence, "receipt_path": f"{RECEIPT_DIR}/{name}", "readable": payload is not None}
        if payload is None or digest is None:
            entry["note"] = "收據讀不出來、格式不符或固定標示被改動；只占用序號，不列入簽收範圍"
        else:
            chapters = _chapter_states(root, payload, cache)
            exports = [{"path": item["path"], "state": _file_state(root, item["path"], item["sha256"], cache)}
                       for item in payload["exports"]]
            listed.update(item["path"] for item in payload["exports"])
            listed.add(payload["sidecar"])
            recorded = payload["previous_receipt_sha256"]
            if index == 0:
                link = "first" if recorded is None else "previous-missing"
            elif previous_digest is None:
                link = "previous-unreadable"
            else:
                link = "matches" if recorded == previous_digest else "differs"
            entry.update({
                "receipt_sha256": digest, "plan_sha256": payload["plan_sha256"], "decision_ref": payload["decision_ref"],
                "decision_evidence": payload["decision_evidence"], "declared_by": payload["declared_by"],
                "reader_qa": payload["reader_qa"], "formal_finalization": payload["formal_finalization"],
                "export_status": payload["export_status"], "project_title": payload["project"].get("title"),
                "chapters_dir": payload["scope"]["chapters_dir"], "chapters": chapters,
                "chapter_counts": {state: sum(1 for item in chapters if item["state"] == state)
                                   for state in (STATE_UNCHANGED, STATE_CHANGED, STATE_MISSING, STATE_UNREADABLE)},
                "exports": exports,
                "sidecar": {"path": payload["sidecar"], "state": _file_state(root, payload["sidecar"], digest, cache)},
                "previous_link": link,
            })
        entries.append(entry)
        previous_digest = digest

    layout_error: str | None = None
    current: list[str] | None = None
    chapters_dir: str | None = None
    orphans: list[str] = []
    stray: list[str] = shared._stray_temp_files(root, (RECEIPT_DIR,), _TEMP_NAME_RE, _printable)
    try:
        layout = _layout(root)
        chapters_dir = layout["chapters"]
        stray = sorted(stray + shared._stray_temp_files(root, (layout["exports"],), _TEMP_NAME_RE, _printable))
        orphans = sorted(_printable(f"{layout['exports']}/{name}")
                         for name in _export_names(root, layout["exports"]) if f"{layout['exports']}/{name}" not in listed)
        current = _listing(layout)
    except StudioCoreError as exc:
        layout_error = f"{exc.code}：{exc}"

    readable = [(entry, payload) for entry, (_number, _name, payload, _digest) in zip(entries, receipts) if payload is not None]
    latest: dict[str, Any] | None = None
    if readable:
        entry, payload = readable[-1]
        covered = {chapter["path"] for chapter in payload["scope"]["chapters"]}
        same_folder = chapters_dir is not None and payload["scope"]["chapters_dir"] == chapters_dir
        not_covered = None if current is None else [
            _printable(path) for path in current if not same_folder or path not in covered]
        changed, missing, unreadable = ([item["path"] for item in entry["chapters"] if item["state"] == state]
                                        for state in (STATE_CHANGED, STATE_MISSING, STATE_UNREADABLE))
        latest = {
            "sequence": entry["sequence"], "receipt_path": entry["receipt_path"], "changed": changed, "missing": missing,
            "unreadable": unreadable, "not_covered": not_covered,
            # 一個目前的章節都沒有時不算相符：章節資料夾是空的或設定指錯了地方，不能說成「全部章節都已簽收」。
            # 讀不到的章節無從比對，也不算相符。
            "matches_current_chapters": (
                None if not_covered is None
                else bool(current) and not (changed or missing or unreadable or not_covered)),
        }
    coverage, summary, used = _coverage(readable, current, chapters_dir)
    if not entries:
        next_step = "還沒有任何作者簽收。要簽收時先執行 author-signoff 預覽，作者確認後再寫入"
    elif latest is None:
        next_step = "既有的簽收收據都讀不出來；請作者檢查 " + RECEIPT_DIR
    elif current is None or coverage is None or summary is None:
        next_step = "目前的章節清單無法建立（見 chapter_listing_error）；已簽收章節的狀態仍列在 receipts"
    elif not current:
        # 設定的章節資料夾裡一個章節檔都沒有（資料夾是空的、不存在，或 paths.chapters 寫錯）：沒有可以比對的章節。
        signed_dir = readable[-1][1]["scope"]["chapters_dir"]
        if signed_dir != chapters_dir:
            detail = f"。最新一筆簽收（第 {latest['sequence']} 號）簽的是 {_printable(signed_dir)} 資料夾裡的章節"
        elif latest["missing"]:
            detail = f"。最新一筆簽收（第 {latest['sequence']} 號）的 {len(latest['missing'])} 個章節已不在這個資料夾裡"
        else:
            detail = ""
        next_step = (
            f"設定的章節資料夾（{CONFIG_NAME} 的 paths.chapters：{_printable(str(chapters_dir))}）裡沒有任何章節檔（.md），"
            "無法和簽收紀錄比對；請先檢查 paths.chapters 是否寫錯，或章節資料夾是否被搬走、改名" + detail
            + "。已簽收章節各自的狀態仍列在 receipts"
        )
    elif latest["matches_current_chapters"]:
        next_step = "最新的簽收涵蓋目前全部章節，而且章節都沒有改動"
    elif summary["all_current_chapters_signed_unchanged"] and not summary["missing"] and latest["not_covered"] \
            and not latest["changed"] and not latest["unreadable"]:
        # 最新一筆只簽了部分章節（例如另外簽一份試閱），其餘章節由較早的收據涵蓋且沒有改動：不是尚未簽收。
        # 這一句說的是「最新一筆沒有涵蓋全部章節」，所以只在 latest.not_covered 真的有章節、最新一筆自己的章節也沒有改動時使用。
        counts: dict[int, int] = {}
        for item in coverage:
            counts[item["sequence"]] = counts.get(item["sequence"], 0) + 1
        groups = "、".join(f"以第 {number} 號為準的有 {count} 章" for number, count in sorted(counts.items())[:GROUPS_SHOWN])
        if len(counts) > GROUPS_SHOWN:
            groups += "等"
        next_step = (
            f"最新的一筆簽收（第 {latest['sequence']} 號）沒有涵蓋目前全部章節，但目前每一個章節都有簽收涵蓋，"
            f"而且內容和涵蓋它的最新一筆收據相同（{groups}；逐章見 chapter_coverage）。latest.not_covered 列出的章節"
            f"只是不在第 {latest['sequence']} 號的範圍裡，不是沒有簽收；向作者回報時，照 chapter_coverage 說明各章由哪一筆簽收涵蓋"
        )
    else:
        # coverage_summary.missing 每筆收據各列一項；同一個章節被兩筆收據列出時只算一個章節（不同資料夾的同名檔案不是同一個）。
        folders = {entry["receipt_path"]: entry["chapters_dir"] for entry, _payload in readable}
        gone, replaced = ({(folders[item["receipt_path"]], item["path"]) for item in summary["missing"] if item["state"] == state}
                          for state in (STATE_MISSING, STATE_NOT_A_CHAPTER))
        parts = [text for present, text in (
            (summary["changed"], f"{len(summary['changed'])} 章在涵蓋它的最新一筆簽收之後被改動"),
            (summary["unreadable"], f"{len(summary['unreadable'])} 章目前讀不到，無法確認有沒有改動"),
            (summary["not_covered"], f"{len(summary['not_covered'])} 章沒有任何簽收涵蓋"),
            (gone, f"{len(gone)} 個簽收過的章節已不在章節資料夾裡"),
            (replaced, f"{len(replaced)} 個簽收過的章節，原來的路徑上現在不是章節檔，例如變成了資料夾"),
        ) if present]
        next_step = (
            "目前的章節與簽收紀錄有出入：" + ("；".join(parts) or "最新的簽收與目前的章節不一致")
            + "（逐章見 chapter_coverage，彙總見 coverage_summary，最新一筆見 latest）。把這些差異告訴作者；"
            "作者要更新簽收時，重新執行 author-signoff 預覽並確認，舊收據會保留"
            + ("。讀不到的章節請先確認檔案可以讀取（檔案權限），並關掉正在使用它的其他程式，再查詢一次"
               if summary["unreadable"] else "")
        )
    if latest is not None:
        # next_step 前半只談章節；讀不出來的收據、被改動或不見的簽收稿也是作者該知道的事，接在後面說。
        unreadable = [entry["sequence"] for entry in entries if not entry["readable"]]
        if unreadable:
            next_step += (
                f"；另有 {len(unreadable)} 筆收據讀不出來（{_numbered(unreadable)}；receipts 裡 readable 為 false 的項目），"
                f"它們不算簽收；latest 與上面說的「最新」都是指讀得出來的收據裡最新的一筆（第 {latest['sequence']} 號）")
        altered = [entry["sequence"] for entry, _payload in readable if entry["receipt_path"] in used
                   and any(item["state"] != STATE_UNCHANGED for item in (*entry["exports"], entry["sidecar"]))]
        if altered:
            next_step += (
                f"；{_numbered(altered)}簽收當時匯出的合併稿或收據副本，現在已被改動、不存在或讀不到（見該筆 receipts 的 "
                "exports 與 sidecar）。本指令不會重寫它們；需要一份新的合併稿時，請作者確認後重新簽收，會得到新的序號")
    lock_present = shared._write_lock_present(root)  # 唯讀：只回報專案寫入鎖在不在
    return {
        "project_root": str(root), "receipt_count": len(entries), "receipts": entries, "latest": latest,
        "chapter_coverage": coverage, "chapter_coverage_note": COVERAGE_NOTE, "coverage_summary": summary,
        "current_chapter_count": None if current is None else len(current), "chapter_listing_error": layout_error,
        "orphan_exports": orphans,
        "orphan_exports_note": "匯出資料夾裡檔名帶簽收序號、但沒有任何可讀收據列出的檔案；它們不是有效的簽收稿" if orphans else None,
        "stray_temp_files": stray,
        "stray_temp_files_note": (
            "匯出資料夾或收據資料夾裡，簽收被強制中止時留下的暫存檔；可能含合併稿正文，不是簽收稿也不是收據。"
            "本指令不會刪除，確認沒有執行中的簽收後可由作者刪除") if stray else None,
        "project_write_lock_present": lock_present,
        **_labels(), "chain_note_zh_tw": CHAIN_NOTE, "next_step": next_step + shared._lock_hint(lock_present),
    }

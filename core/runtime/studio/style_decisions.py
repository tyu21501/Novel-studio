"""記錄作者的文風決定（style-decide）：把 novel.project.json writingContract 的待決定欄位改成作者說出的值，
並在 writingContract.authorResolutions 留下恰好一筆作者決定紀錄。

用法只有一種：
- 預覽：``style-decide --project <dir> --set <field>=<value> [--set ...] --source-ref <locator> [--note <text>]``
- 寫入：同樣的參數加上 ``--write --expected-plan-sha256 <plan_sha256>``

可處理的欄位只有三個標點欄位（writingContract.punctuation.dialogueQuotes／emDash／ellipsis），以及目前仍是
作者保留、或接入收據（.studio/adoption.json reserved_config_fields）列為保留的其他 writingContract 欄位；欄位必須
已存在且目前是字串。writingContract.authorResolutions、writingContract.status、writingContract.source、非字串欄位、
不存在的鍵與 writingContract 以外的路徑一律拒絕。

writingContract.status 與 writingContract.source 是整份契約的標示，不是單一欄位的決定：這一版沒有任何指令會更改它，
也沒有任何檢查讀它（生成前檢查、作者簽收與正式定稿都不看），它只原樣出現在 status、stats、audit 的輸出，以及交給寫手的
文風契約裡。輸出的 contract_status.note 照這個事實說明，不要求作者修改檔案。

重建提示（rebuild_required 與寫入後的 next_step）一律寫成條件句：只有這次決定之前就已建立或準備好的東西需要重做；
新專案或剛接入、還沒準備過任何場景的資料夾沒有東西要重做。本指令不偵測專案裡是否真的有那些產物，rebuild_required.applies
只表示 novel.project.json 的 SHA-256 會改變。

來源定位的形狀檢查（_source_ref_input）由 author-signoff 沿用：英文種類名、半形冒號、冒號後 1 到 480 字的單行文字。
兩個指令的訊息共用同一句格式說明（reference_rule），各自只用一個範例（REFERENCE_EXAMPLE；author-signoff 的範例寫的是
作者看過預覽之後說的話）。範例裡的日期是待填的位置 <今天日期>，不寫死任何一天：照抄範例的人不會因此記下錯的日期。
第一個冒號寫成全形時，訊息直接說出來。

預覽不寫入任何檔案，也不取得寫入鎖。它先算出寫入後的專案設定，再以生成前檢查使用的同一份報告
（TaskStateLedger.writing_contract_reservations，不需要任務帳本）核對：本次處理的欄位不得再被回報為作者保留、
標記格式不正確、沒有作者決定紀錄或引用了作者排除的來源，否則拒絕。其他欄位尚未解決的項目列在
reservations_after，不阻擋本次寫入。

寫入在共用的專案寫入鎖（task_lock.project_write_lock）之下重新計算整份計畫，plan_sha256 不符即拒絕；先以不覆寫
的方式公開一筆不可變收據 ``.studio/style-decisions/<序號>-<plan_sha256 前 12 位>.json``（保留每個欄位的舊值、新值、
被取代的紀錄與新紀錄），再以暫存檔原子取代 novel.project.json（json.dumps indent=2、ensure_ascii=False、結尾換行，
與 init／adopt／author-sources 相同）。以相同參數與相同 plan_sha256 重跑時，由收據認出是重播，不再寫入。

整份 novel.project.json 會以上述格式重寫：作者原本用別的縮排、CRLF 換行或跳脫非 ASCII 時，寫入後格式會改變、內容不變；
預覽以 format_will_change 先說明。

收據單獨存在不代表決定已生效：收據先公開、設定後取代，行程若在兩者之間被強制中止，會留下一筆沒有生效的收據，
也可能留下暫存檔。預覽與寫入的輸出因此都帶兩份唯讀清單：unapplied_receipts（收據記錄的決定在目前的設定裡看不到，
也沒有被後來的收據接續或取代）與 stray_temp_files（專案根目錄、.studio/ 與收據資料夾裡本指令留下的暫存檔）。
本指令只列出，不刪除；設定沒有其他變動時，以同樣的參數重新預覽並寫入會沿用那筆收據完成寫入。收據資料夾無法讀取
（例如是連結）時，預覽與寫入一樣拒絕。unapplied_receipts 的每一項另有 later_receipts：它處理的每個欄位後來都由序號
較大的可讀收據重新決定過時，列出那些序號，表示這一項不需要處理（照舊收據的參數重寫，不是被拒絕就是把較新的決定改回去）；
每一項都是這樣、也沒有暫存檔時，next_step 不再提醒去看 leftovers_note。

被外力中止的寫入還會留下共用的專案寫入鎖（.studio/operation-locks/project.lock）。預覽不取得鎖，只以
project_write_lock_present 回報它在不在；鎖在的時候 next_step 結尾說明該怎麼辦，未生效收據的說明也不建議直接重寫。

收據的內容不會讓指令以 Python 例外結束：含有無法以 UTF-8 寫出的文字（JSON 跳脫寫成的不成對代理字元）的收據當成讀不出來，
只占用序號。磁碟既不支援不覆寫的更名、也不能建立硬連結時，寫入以 STYLE_DECISION_IO 拒絕並照實說明原因。

來源定位與作者決定都是呼叫端記錄（caller-recorded-not-independent-human-verification），不是獨立的人工驗證；
本指令只代為記錄作者已說出的決定，不代作者決定。除 StudioCoreError 外不丟出其他例外。
"""
from __future__ import annotations

import copy
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import unicodedata
from typing import Any, Callable

from runtime.studio import author_reserved, author_sources
from runtime.studio.studio_core import (
    CONTRACT_ARTIFACT_MAX_BYTES,
    StudioCoreError,
    TaskStateLedger,
    canonical_json_bytes,
    read_contract_bytes,
    validate_external_project_root,
)
from runtime.studio.task_lock import project_write_lock, publish_new_directory, regular_project_path

SCHEMA_VERSION = 1
COMMAND = "style-decide"
RECEIPT_KIND = "style-decision"
PLAN_KIND = "style-decision-plan"
RECEIPT_DIR = ".studio/style-decisions"
CONFIG_NAME = "novel.project.json"
DECISION_EVIDENCE = "caller-recorded-not-independent-human-verification"

WRITING = author_reserved.WRITING_CONTRACT
RESOLUTIONS_KEY = author_reserved.CONFIG_RESOLUTIONS_KEY
RESOLUTIONS_PATH = f"{WRITING}.{RESOLUTIONS_KEY}"
PUNCTUATION_FIELDS = (
    f"{WRITING}.punctuation.dialogueQuotes",
    f"{WRITING}.punctuation.emDash",
    f"{WRITING}.punctuation.ellipsis",
)
# 整份文風契約是否已由作者確認、來自何處：不是單一欄位的文風決定，本指令不改。
STATUS_FIELDS = (f"{WRITING}.status", f"{WRITING}.source")

ALLOWED_PUNCTUATION = "punctuation"
ALLOWED_RESERVED_NOW = "reserved-now"
ALLOWED_ADOPTION = "reserved-at-adoption"
ACTION_SET = "set"
ACTION_RECORD_ONLY = "record-only"
ACTION_UNCHANGED = "unchanged"
RECORD_ADD = "add"
RECORD_REPLACE = "replace"
RECORD_KEEP = "keep"

# 來源定位：英文種類名、半形冒號、冒號後 1 到 REFERENCE_MAX_CHARS 字的單行文字（種類名不計入字數）。
REFERENCE_MAX_CHARS = 480
REFERENCE_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\r\n]{1,%d}" % REFERENCE_MAX_CHARS)
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*")
# 看起來像冒號、但不是半形「:」的字元：全形冒號 U+FF1A，以及較少見的 U+FE55、U+FE13。
_WIDE_COLONS = "：﹕︓"
# 每一則定位訊息都用同一句格式說明；style-decide 用這個範例，author-signoff 用它自己的（author_signoff.REFERENCE_EXAMPLE）。
# 範例不帶寫死的日期：<今天日期> 是待填的位置，與技能文件裡的現成寫法一致。
REFERENCE_EXAMPLE = "conversation:<今天日期> 作者說「……」"


def reference_rule(example: str) -> str:
    """定位的格式說明，以指定的範例結尾。"""
    return ("定位要寫成「種類:定位」的單行文字：種類是英文名稱（英文字母開頭，之後可用英文字母、數字與 + . -），冒號是半形「:」，"
            f"冒號後面是 1 到 {REFERENCE_MAX_CHARS} 字的定位文字，例如 {example}")


REFERENCE_RULE = reference_rule(REFERENCE_EXAMPLE)
LIMITS = {"fields": 20, "set_chars": 1_000, "value_chars": 500, "note_chars": 500}
RECEIPT_MAX_BYTES = 1_000_000
MAX_SEQUENCE = 999_999
MAX_DIRECTORY_ENTRIES = MAX_SEQUENCE + 10_000
SHORT_HASH = 12

# 綁定 novel.project.json SHA-256 的產物（與 adopt／author-sources 的提示相同），以及在準備當下複製 writingContract
# 的寫手輸入（prepare-generation）。本指令不偵測專案裡有沒有這些東西，所以每一句都寫成條件句：只有「這次決定之前」
# 就已建立或準備好的才需要重做；什麼都還沒準備的專案沒有東西要重做。
BOUND_ARTIFACTS = ("檔案交換封包", "敘事候選 journal", "讀者驗證", "定稿匯出收據")
WRITER_INPUT_NOTE = "先前若已用 prepare-generation 準備過寫手輸入，那份輸入用的是舊的文風契約，要重新執行 prepare-generation 之後再寫"
NOTHING_PREPARED_NOTE = "專案裡還沒有建立或準備過這些東西時（例如新專案，或剛接入、還沒準備過任何場景的資料夾），沒有任何東西需要重做"
REBUILD_CONSEQUENCE = (
    "需要重做的只有這次決定之前就已經建立或準備好的東西：先前若已建立" + "、".join(BOUND_ARTIFACTS)
    + "，它們綁定的是舊設定，須重新建立；" + WRITER_INPUT_NOTE + "；" + NOTHING_PREPARED_NOTE
)
REBUILD_MESSAGES = {
    "preview": f"寫入後 {CONFIG_NAME} 的 SHA-256 會改變；" + REBUILD_CONSEQUENCE,
    "write": f"{CONFIG_NAME} 的 SHA-256 已改變；" + REBUILD_CONSEQUENCE,
}
APPLIES_NOTE = "applies 為 true 只表示設定檔的 SHA-256 改變，不表示現在一定有東西要重做"
# 整份契約的標示（status、source）：沒有指令會改它，也沒有任何檢查讀它；只原樣顯示，並連同整份契約交給寫手。
STATUS_NOTE = (
    "本指令只記錄作者對個別欄位的決定；整份文風契約的標示（writingContract.status 與 writingContract.source）維持原樣，"
    "這一版沒有任何指令會更改它，寫入後仍是原來的值屬於預期結果。這個標示不擋任何步驟："
    "生成前檢查（prepare-generation、planning-scene）、作者簽收與正式定稿都不檢查它；"
    "它只原樣出現在 status、stats、audit 的輸出，以及交給寫手的文風契約裡。"
    "哪些欄位已由作者決定，以 writingContract.authorResolutions 的紀錄為準"
)
STATUS_FIELD_REFUSAL = (
    "這是整份文風契約的標示，不是單一欄位的文風決定，本指令不改它；這一版沒有指令會更改這個標示，"
    "它也不擋任何步驟，不需要為它做任何事"
)
AUTHOR_EDITS_HINT = f"這類欄位請由作者直接修改 {CONFIG_NAME}"
FORMAT_NOTES = {
    "preview": f"寫入時整份 {CONFIG_NAME} 會改用本工具的格式（兩格縮排、LF 換行、不跳脫非 ASCII），內容不變",
    "write": f"整份 {CONFIG_NAME} 已改用本工具的格式（兩格縮排、LF 換行、不跳脫非 ASCII），內容不變",
}
# 共用的專案寫入鎖（task_lock.project_write_lock 建立的同一個檔案）。預覽與狀態查詢不取得鎖，只回報它在不在
# （project_write_lock_present）：鎖可能屬於執行中的寫入，也可能是被中止的寫入留下的，本工具分不出來，也從不移除它。
PROJECT_LOCK = ".studio/operation-locks/project.lock"
LOCK_PRESENT_NOTE = (
    f"專案寫入鎖 {PROJECT_LOCK} 目前存在：可能有寫入正在進行，也可能是先前的寫入在完成前被中止而留了下來。"
    "鎖還在時寫入會被拒絕（PROJECT_WRITE_LOCKED），本工具不會自行移除它：請稍等一下再試；如果仍被拒絕，"
    "而且確定沒有任何指令正在執行，請作者刪除這個檔案後再寫入（助理只有在作者明確說可以時才代為刪除）"
)
UNAPPLIED_NOTE = (
    "unapplied_receipts 列出的收據所記錄的決定，在目前的設定裡看不到：可能是寫入被中斷而沒有生效，"
    "也可能是之後被直接改掉。收據單獨存在不代表決定已生效"
)
# 每一項的 later_receipts 是空的：這筆決定沒有被後來的決定蓋過，要不要讓它生效由作者決定。
UNAPPLIED_ACTION = "later_receipts 是空的項目：要讓它生效，請向作者確認後以同樣的參數重新預覽並寫入"
# 預覽看到專案寫入鎖時不建議直接重寫（那一步會被拒絕）：先處理鎖。
UNAPPLIED_ACTION_LOCKED = (
    f"later_receipts 是空的項目：要讓它生效，得先等專案寫入鎖（{PROJECT_LOCK}）解除，做法見 next_step；鎖還在時不要重試寫入。"
    "鎖解除之後，再向作者確認並以同樣的參數重新預覽、寫入"
)
# later_receipts 不是空的：它處理的每個欄位，後來都有可讀的收據重新決定過（同樣的值換一個定位，或另一個值）。
# 照舊收據的參數重寫不是被拒絕（值沒變），就是把較新的決定改回去，所以明說不需要處理。
UNAPPLIED_SUPERSEDED = (
    "later_receipts 不是空的項目不需要處理：它的每個欄位後來都已由 later_receipts 所列序號的收據重新決定，"
    "以較新的決定為準，不要照這筆舊收據的參數再寫一次"
)
# 不覆寫的更名與硬連結都不能用的檔案系統：無法保證不覆寫，所以不寫。
PUBLISH_UNSUPPORTED = (
    "無法在 {folder} 資料夾建立檔案：這個資料夾所在的磁碟不支援不覆寫的更名，改用硬連結也失敗（{error}）。"
    "部分隨身碟、外接硬碟與網路磁碟的格式會這樣；沒有覆寫任何既有檔案，這次的寫入沒有完成。"
    "請把專案資料夾搬到電腦本機的磁碟後再執行"
)
STRAY_NOTE = (
    "stray_temp_files 是寫入被強制中止時留下的暫存檔，內容是當時準備寫入的設定或收據，不是生效中的資料；"
    "本指令不會刪除，確認沒有執行中的寫入後可由作者刪除"
)

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_RECEIPT_NAME_RE = re.compile(r"([0-9]{6})-([0-9a-f]{12})\.json")
# _stage 的暫存檔名：.<目的檔名>.<指令名>-<16 位十六進位>.tmp
_TEMP_NAME_RE = re.compile(r"\.(?:novel\.project\.json|[0-9]{6}-[0-9a-f]{12}\.json)\.style-decide-[0-9a-f]{16}\.tmp")
_TEMP_FOLDERS = ("", ".studio", RECEIPT_DIR)
_RECEIPT_KEYS = frozenset({
    "schema_version", "kind", "sequence", "plan_sha256", "source_ref", "note", "fields", "config_sha256_before",
    "config_sha256_after", "decision_evidence",
})
_REPORT_KEYS = ("reserved", "unrecorded_adoption_fields", "marker_errors", "errors", "blocking")
# 只用來呼叫帳本上不讀任務狀態的兩個方法（接入收據與文風契約報告）；不建立、不讀取任何任務。
_REPORT_TASK = "style-decide-report"
_REPORT_MODE = "drafting"


# ---------------------------------------------------------------------------
# containment and small helpers


def _contained(function: Callable[..., Any]) -> Callable[..., Any]:
    """專案設定、收據或檔案系統狀態都不能讓宿主崩潰：其他例外一律轉成 StudioCoreError。"""

    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except StudioCoreError:
            raise
        except RecursionError:
            raise StudioCoreError("文風決定資料結構過深，無法處理", code="STYLE_DECISION_INTERNAL") from None
        except OSError as exc:
            raise StudioCoreError(f"文風決定讀寫失敗（{type(exc).__name__}）；未覆寫既有收據", code="STYLE_DECISION_IO") from None
        except Exception as exc:  # fail closed without echoing project text
            raise StudioCoreError(f"文風決定處理失敗：{type(exc).__name__}", code="STYLE_DECISION_INTERNAL") from None

    return wrapper


def _fail(message: str, code: str = "STYLE_DECISION_INPUT_INVALID") -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _bad_characters(value: str) -> bool:
    """控制字元（含換行）、代理字元與 U+2028／U+2029 不進入設定與收據：值、定位與備註都是單行文字。"""
    for character in value:
        if character in ("\u2028", "\u2029") or unicodedata.category(character) in ("Cc", "Cs"):
            return True
    return False


def _shown(text: str, limit: int = 120) -> str:
    """放進訊息裡的檔名或資料夾名：控制字元與代理字元換成 ?，並截短。"""
    return "".join("?" if _bad_characters(character) else character for character in text)[:limit]


def _is_link_or_reparse(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _json_text(value: Any) -> bytes:
    """與 init／adopt／author-sources 寫 novel.project.json 相同的格式：indent=2、不跳脫非 ASCII、結尾一個換行。"""
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """重複鍵的 JSON 物件在重寫時會無聲地少掉一個值：拒絕，請作者先整理設定。"""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _fail(f"{CONFIG_NAME} 含重複的鍵（{key[:60]}）；重寫會遺失其中一個值，請作者先直接整理設定",
                        code="STYLE_DECISION_CONFIG_UNSAFE")
        result[key] = value
    return result


# 共用的外部專案檢查（validate_external_project_root）以英文說明拒絕原因；本模組保留它的代碼，換成中文說明。
_GUARD_FIXED = (
    # 安裝成宿主套件時，受保護的範圍是整個安裝資料夾；作者沒有「倉庫」，所以兩種擺法都說得通的句子。
    ("Project path must not overlap",
     "專案資料夾不可放在 Novel Studio 的安裝資料夾（或倉庫）裡面，也不可包住它；請改用它以外的資料夾"),
    ("External project directory does not exist", "專案資料夾不存在；請確認 --project 的路徑"),
    ("External project must contain a regular novel.project.json",
     f"專案資料夾裡沒有 {CONFIG_NAME}，或它不是一般檔案（不接受連結）；請先以 init 或 adopt 建立專案"),
    ("External project config is unreadable", f"{CONFIG_NAME} 讀不出來或不是 JSON；請作者先修正"),
    ("External project config root must be an object", f"{CONFIG_NAME} 的根節點必須是物件"),
    ("External project config schemaVersion must be 1", f"{CONFIG_NAME} 的 schemaVersion 必須是 1"),
    ("External project config paths must be a non-empty object", f"{CONFIG_NAME} 的 paths 必須是非空的物件"),
)
_GUARD_KEYED = (
    (re.compile(r"External project config (projectId|title) must be a non-empty string"),
     f"{CONFIG_NAME} 的 {{}} 必須是非空白的文字"),
    (re.compile(r"External project config path is unsafe: (.*)", re.DOTALL),
     f"{CONFIG_NAME} 的 paths.{{}} 不是專案資料夾內的安全相對路徑"),
    (re.compile(r"(?:Unsafe relative path|Path escapes project root): (.*)", re.DOTALL),
     f"{CONFIG_NAME} 的 paths 有路徑指向專案資料夾之外（可能經過連結）：{{}}"),
)
_GUARD_FALLBACK = {
    "PROJECT_REPOSITORY_OVERLAP": _GUARD_FIXED[0][1],
    "INVALID_EXTERNAL_PROJECT": f"這個資料夾不是可用的小說專案（{CONFIG_NAME} 不存在或內容不合格）；請先以 init 或 adopt 建立專案",
    "UNSAFE_PATH": f"{CONFIG_NAME} 的 paths 有路徑不安全或指向專案資料夾之外",
}


def _project_root(project: Any) -> Path:
    """validate_external_project_root，拒絕時代碼不變、說明改為中文（author-signoff 沿用）。"""
    try:
        return validate_external_project_root(Path(project))
    except StudioCoreError as exc:
        if exc.code not in _GUARD_FALLBACK:
            raise
        text = str(exc)
        message = next((chinese for english, chinese in _GUARD_FIXED if text.startswith(english)), None)
        if message is None:
            for pattern, template in _GUARD_KEYED:
                match = pattern.fullmatch(text)
                if match is not None:
                    shown = "".join("?" if _bad_characters(character) else character for character in match.group(1))
                    message = template.format(shown[:120])
                    break
        raise StudioCoreError(message or _GUARD_FALLBACK[exc.code], code=exc.code) from None


# ---------------------------------------------------------------------------
# input bounds (checked before any file access)


def _line(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or _bad_characters(value):
        raise _fail(f"{label}必須是 1 到 {limit} 字的單行文字（不含換行與控制字元）")
    return value.strip()


def _set_inputs(values: Any) -> list[tuple[str, str]]:
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)) or not values:
        raise _fail("至少要有一個 --set <欄位>=<值>")
    if len(values) > LIMITS["fields"]:
        raise _fail(f"--set 最多 {LIMITS['fields']} 項")
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str) or "=" not in item or len(item) > LIMITS["set_chars"]:
            raise _fail("--set 必須寫成 <欄位>=<值>，例如 writingContract.punctuation.dialogueQuotes=corner-brackets")
        field, value = item.split("=", 1)
        field = field.strip()
        if not field:
            raise _fail("--set 必須寫成 <欄位>=<值>：缺少欄位路徑")
        if field in seen:
            raise _fail(f"--set 重複指定同一個欄位：{field[:200]}")
        seen.add(field)
        if not value.strip():
            raise _fail(f"--set 的值不可空白：{field[:200]}；尚未決定的欄位請維持作者保留，不要寫入空值",
                        code="STYLE_DECISION_VALUE_INVALID")
        if len(value) > LIMITS["value_chars"] or _bad_characters(value):
            raise _fail(f"--set 的值必須是 1 到 {LIMITS['value_chars']} 字的單行文字（不含換行與控制字元）：{field[:200]}",
                        code="STYLE_DECISION_VALUE_INVALID")
        if author_reserved.mentions(value):
            raise _fail(
                f"--set 的值不可是或包含作者保留標記：{field[:200]}。作者保留表示尚未決定；本指令只記錄作者已說出的決定",
                code="STYLE_DECISION_VALUE_INVALID",
            )
        pairs.append((field, value.strip()))
    return pairs


def _reference_problem(ref: str) -> str:
    """形狀不合格的定位錯在哪裡：接在參數名稱後面的半句話。只說得出的第一個原因；完整規則由格式說明（reference_rule）補上。"""
    if _bad_characters(ref) or "\r" in ref or "\n" in ref:
        return "不可換行，也不可含控制字元"
    head, colon, rest = ref.partition(":")
    wide = next((character for character in (head if colon else ref) if character in _WIDE_COLONS), None)
    if wide is not None:
        # 沒有半形冒號，或第一個半形冒號之前就出現全形冒號：中文輸入時最常見的寫錯方式，直接說出來。
        return f"的冒號必須是半形「:」，這裡用的是全形「{wide}」"
    if not colon:
        return "沒有半形冒號「:」，也就沒有種類"
    if _SCHEME_RE.fullmatch(head) is None:
        return "在冒號前面的種類不是英文名稱"
    if not rest:
        return "在冒號後面沒有定位文字"
    if len(rest) > REFERENCE_MAX_CHARS:
        return f"在冒號後面有 {len(rest)} 字，超過 {REFERENCE_MAX_CHARS} 字的上限"
    return "的格式不對"


def _source_ref_input(value: Any, *, label: str = "--source-ref（作者決定的定位）",
                      code: str = "STYLE_DECISION_SOURCE_REF_INVALID", rule: str = REFERENCE_RULE) -> str:
    """定位的形狀檢查；label、code 與 rule 讓其他「先預覽、再帶作者決定定位寫入」的指令（author-signoff）沿用同一套規則。

    實際的規則就是 REFERENCE_PATTERN：英文種類名、半形冒號、冒號後 1 到 480 字，全部在同一行，而且不含控制字元。
    每一則拒絕訊息都以同一句格式說明 rule（含該指令的範例）結尾。"""
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"缺少{label}；{rule}", code=code)
    ref = value.strip()
    if REFERENCE_PATTERN.fullmatch(ref) is None or _bad_characters(ref):
        raise _fail(f"{label}{_reference_problem(ref)}；{rule}", code=code)
    if author_reserved.mentions(ref):
        raise _fail(f"{label}不可含作者保留標記", code=code)
    return ref


def _note_input(value: Any) -> str | None:
    if value is None:
        return None
    note = _line(value, "--note（備註）", LIMITS["note_chars"])
    if author_reserved.mentions(note):
        raise _fail("--note（備註）不可含作者保留標記")
    return note


def _sha_input(value: Any, *, code: str = "STYLE_DECISION_INPUT_INVALID") -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value.strip().lower()) is None:
        raise _fail("--expected-plan-sha256 必須是預覽輸出的 64 位十六進位 plan_sha256", code=code)
    return value.strip().lower()


# ---------------------------------------------------------------------------
# reading the project


def _read_config(root: Path) -> tuple[bytes, dict[str, Any]]:
    path = regular_project_path(root, CONFIG_NAME)
    info = os.lstat(path)
    if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        raise StudioCoreError(f"{CONFIG_NAME} 必須是一般檔案，不能是連結", code="INVALID_EXTERNAL_PROJECT")
    raw = read_contract_bytes(path)
    if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES:
        raise StudioCoreError("專案設定超過讀取上限", code="INVALID_EXTERNAL_PROJECT")
    try:
        config = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise StudioCoreError(f"專案設定不是可解析的 JSON：{type(exc).__name__}", code="INVALID_EXTERNAL_PROJECT") from exc
    if not isinstance(config, dict):
        raise StudioCoreError("專案設定的根節點必須是物件", code="INVALID_EXTERNAL_PROJECT")
    return raw, config


def _report_ledger(root: Path) -> TaskStateLedger:
    """只為了沿用帳本上的 adoption_reserved_config_fields 與 writing_contract_reservations（兩者只讀專案根目錄與
    傳入的設定物件），建構時不建立任務工作區，也不讀任何任務狀態。"""
    return TaskStateLedger(root, _REPORT_TASK, _REPORT_MODE, COMMAND)


def reservation_report(root: Path, config: dict[str, Any]) -> dict[str, Any]:
    """生成前檢查所用的文風契約報告（TaskStateLedger.writing_contract_reservations），套在傳入的設定物件上；
    不需要任務。回傳 reserved、unrecorded_adoption_fields、marker_errors、errors 與 blocking。"""
    report = _report_ledger(root).writing_contract_reservations(config)
    return {key: report[key] for key in _REPORT_KEYS}


def _named_field(entry: Any) -> str | None:
    """一筆作者決定紀錄所指的 writingContract 欄位，寬鬆讀法（與 status 相同）：前後空白或少了 writingContract. 前綴
    的寫法仍指同一個欄位，這種紀錄本身不合格，會被本次的新紀錄取代。"""
    field = entry.get("field") if isinstance(entry, dict) else None
    if not isinstance(field, str):
        return None
    field = field.strip()
    return field if field.startswith(WRITING + ".") else f"{WRITING}.{field}"


def _usable_record(root: Path, config: dict[str, Any], writing: dict[str, Any], field: str, records: list[Any]) -> bool:
    """欄位目前恰有一筆可用的作者決定紀錄：路徑寫法正確、單獨通過 validate_resolutions，且定位通過作者來源引用檢查。"""
    if len(records) != 1 or not isinstance(records[0], dict) or records[0].get("field") != field:
        return False
    single = {**writing, RESOLUTIONS_KEY: [records[0]]}
    if author_reserved.validate_resolutions(WRITING, single):
        return False
    try:
        author_sources.check_reference(root, config, records[0].get("source_ref"), use=f"{RESOLUTIONS_PATH} source_ref")
    except StudioCoreError:
        return False
    return True


# ---------------------------------------------------------------------------
# the plan


def _field_refusal(field: str, reason: str) -> StudioCoreError:
    return _fail(f"不能用 {COMMAND} 處理這個欄位：{field[:200]}（{reason}）", code="STYLE_DECISION_FIELD_NOT_ALLOWED")


def _check_field(field: str, writing: dict[str, Any], adoption: list[str] | None,
                 adoption_error: StudioCoreError | None) -> tuple[str, str]:
    """回傳 (目前的值, 允許的理由)；不允許時以 STYLE_DECISION_FIELD_NOT_ALLOWED 拒絕。"""
    if not field.startswith(WRITING + "."):
        raise _field_refusal(field, f"欄位路徑須以 {WRITING}. 開頭；本指令只處理文風契約")
    if field == RESOLUTIONS_PATH or field.startswith((RESOLUTIONS_PATH + ".", RESOLUTIONS_PATH + "[")):
        raise _field_refusal(field, "作者決定紀錄由本指令依 --source-ref 產生，不能直接指定")
    if "[" in field or not author_reserved.is_reservable_field(WRITING, field):
        raise _field_refusal(field, "不是有效的 writingContract 欄位路徑；請寫成以「.」相連的鍵名")
    if field in STATUS_FIELDS:
        raise _field_refusal(field, STATUS_FIELD_REFUSAL)
    current = author_reserved.config_field_value(writing, field)
    if current is author_reserved.ABSENT:
        raise _field_refusal(field, f"{CONFIG_NAME} 沒有這個欄位；本指令不新增鍵")
    if not isinstance(current, str):
        raise _field_refusal(field, f"目前的值不是字串（布林、數字、null、陣列或物件），本指令只寫入文字；{AUTHOR_EDITS_HINT}")
    if author_reserved.mentions(current):
        return current, ALLOWED_RESERVED_NOW
    if adoption and field in adoption:
        return current, ALLOWED_ADOPTION
    if field in PUNCTUATION_FIELDS:
        return current, ALLOWED_PUNCTUATION
    if adoption_error is not None:
        raise _field_refusal(field, f"接入收據無法讀取（{adoption_error.code}），無法確認此欄位是否在接入時保留")
    raise _field_refusal(
        field, f"只處理三個標點欄位，以及目前是作者保留或接入時保留的欄位；{AUTHOR_EDITS_HINT}")


def _plan(root: Path, pairs: list[tuple[str, str]], source_ref: str, note: str | None) -> dict[str, Any]:
    raw, config = _read_config(root)
    config_sha256 = _sha256(raw)
    writing = config.get(WRITING)
    if not isinstance(writing, dict):
        raise _fail(f"{CONFIG_NAME} 沒有 writingContract 物件；請先以 init 或 adopt 建立專案設定",
                    code="STYLE_DECISION_CONTRACT_MISSING")
    entries = writing.get(RESOLUTIONS_KEY, [])
    if not isinstance(entries, list):
        raise _fail(f"{RESOLUTIONS_PATH} 必須是陣列；請作者先直接修正 {CONFIG_NAME}", code="STYLE_DECISION_RECORDS_INVALID")
    ledger = _report_ledger(root)
    adoption: list[str] | None = None
    adoption_error: StudioCoreError | None = None
    try:
        adoption = ledger.adoption_reserved_config_fields()
    except StudioCoreError as exc:
        adoption_error = exc

    new_record: dict[str, Any] = {"field": "", "source_ref": source_ref}
    if note is not None:
        new_record["note"] = note
    fields: list[dict[str, Any]] = []
    replaced: dict[int, str] = {}  # index in the stored list -> the field whose new record takes its place
    for field, value in pairs:
        current, allowed_as = _check_field(field, writing, adoption, adoption_error)
        indexes = [index for index, entry in enumerate(entries) if _named_field(entry) == field]
        existing = [entries[index] for index in indexes]
        record = {**new_record, "field": field}
        if value != current:
            action = ACTION_SET
        elif existing == [record]:
            action = ACTION_UNCHANGED
        elif _usable_record(root, config, writing, field, existing):
            raise _fail(
                f"{field} 已經是這個值，而且已有可用的作者決定紀錄；要更換決定請給不同的值，只是重複記錄則不需要再執行",
                code="STYLE_DECISION_VALUE_UNCHANGED",
            )
        else:
            # 值不變、也沒有可用的紀錄：只補上作者決定紀錄，或取代不合格的舊紀錄。
            # 新專案的作者確認沿用系統暫定值也走這裡：那是作者的決定，應該留下紀錄。
            action = ACTION_RECORD_ONLY
        unchanged = action == ACTION_UNCHANGED
        if not unchanged:
            replaced.update({index: field for index in indexes})
        fields.append({
            "field": field,
            "action": action,
            "allowed_as": allowed_as,
            "old_value": current,
            "new_value": value,
            "record_action": RECORD_KEEP if unchanged else RECORD_REPLACE if existing else RECORD_ADD,
            "superseded_records": [] if unchanged else copy.deepcopy(existing),
            "new_record": None if unchanged else record,
        })

    changes = [item for item in fields if item["action"] != ACTION_UNCHANGED]
    predicted = copy.deepcopy(config)
    predicted_writing = predicted[WRITING]
    for item in changes:
        _set_leaf(predicted_writing, item["field"], item["new_value"])
    if changes:
        records_by_field = {item["field"]: item["new_record"] for item in changes}
        rebuilt: list[Any] = []
        placed: set[str] = set()
        for index, entry in enumerate(entries):
            field = replaced.get(index)
            if field is None:
                rebuilt.append(copy.deepcopy(entry))
            elif field not in placed:  # 新紀錄放在第一筆被取代紀錄的位置，其餘同欄位的舊紀錄移除
                rebuilt.append(dict(records_by_field[field]))
                placed.add(field)
        rebuilt.extend(dict(item["new_record"]) for item in changes if item["field"] not in placed)
        predicted_writing[RESOLUTIONS_KEY] = rebuilt
    predicted_raw = _json_text(predicted) if changes else raw
    if changes and json.loads(predicted_raw.decode("utf-8")) != predicted:
        raise _fail("寫入後的專案設定無法原樣讀回；未寫入", code="STYLE_DECISION_INTERNAL")

    # 定位先單獨核對（作者排除的來源、主檔引用不明或作者來源設定有問題時，以引用檢查自己的代碼拒絕），
    # 再用生成前檢查的同一份報告核對本次處理的欄位。
    author_sources.check_reference(root, predicted, source_ref, use=f"{COMMAND} --source-ref")
    report = ledger.writing_contract_reservations(predicted)
    _require_fields_cleared(predicted_writing, changes, adoption, report)

    plan_sha256 = None
    if changes:
        plan_sha256 = _digest({
            "kind": PLAN_KIND, "schema_version": SCHEMA_VERSION, "config_sha256_before": config_sha256,
            "config_sha256_after": _sha256(predicted_raw), "source_ref": source_ref, "note": note,
            "fields": [_receipt_field(item) for item in fields],
        })
    return {
        "config_sha256": config_sha256, "predicted_raw": predicted_raw, "predicted_sha256": _sha256(predicted_raw),
        "fields": fields, "changed": bool(changes), "plan_sha256": plan_sha256, "writing": writing,
        # 重寫用的是本工具的格式：原檔不是這個格式時，整份檔案的縮排、換行或跳脫方式會跟著改變（內容不變）。
        "format_will_change": bool(changes) and _json_text(config) != raw,
        "report": {key: report[key] for key in _REPORT_KEYS},
    }


def _set_leaf(writing: dict[str, Any], field: str, value: str) -> None:
    node: Any = writing
    names = field.split(".")[1:]
    for name in names[:-1]:
        node = node[name]
    if not isinstance(node, dict) or not isinstance(node.get(names[-1]), str):
        raise _fail(f"欄位不是既有的字串欄位：{field[:200]}", code="STYLE_DECISION_INTERNAL")
    node[names[-1]] = value


def _require_fields_cleared(writing: dict[str, Any], changes: list[dict[str, Any]], adoption: list[str] | None,
                            report: dict[str, Any]) -> None:
    """寫入後，本次處理的欄位不得再被回報為作者保留、標記格式不正確、紀錄不合格或沒有作者決定紀錄。"""
    if not changes:
        return
    reserved = set(report["reserved"]) | set(author_reserved.reserved_config_fields(writing))
    malformed = set(author_reserved.malformed_fields(WRITING, writing))
    unrecorded = set(report["unrecorded_adoption_fields"])
    if adoption:
        unrecorded |= set(author_reserved.unresolved_config_fields(writing, adoption))
    records = writing.get(RESOLUTIONS_KEY, [])
    record_errors = author_reserved.validate_resolutions(WRITING, writing)
    problems: list[str] = []
    for item in changes:
        field = item["field"]
        if field in reserved:
            problems.append(f"{field} 仍是作者保留")
        if field in malformed:
            problems.append(f"{field} 的作者保留標記格式不正確")
        if field in unrecorded:
            problems.append(f"{field} 沒有可用的作者決定紀錄")
        positions = [index for index, entry in enumerate(records) if _named_field(entry) == field]
        if len(positions) != 1 or records[positions[0]] != item["new_record"]:
            problems.append(f"{field} 的作者決定紀錄不是恰好一筆")
            continue
        prefix = f"{RESOLUTIONS_PATH}[{positions[0]}]"
        problems.extend(message for message in record_errors if message.startswith((prefix + ".", prefix + " ")))
    if problems:
        raise _fail("寫入後這些欄位仍會被生成前檢查擋下，未寫入：" + "；".join(problems[:6]), code="STYLE_DECISION_BLOCKED")


def _receipt_field(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item[key] for key in ("field", "action", "old_value", "new_value", "superseded_records", "new_record")}


def _public(root: Path, plan: dict[str, Any], *, mode: str, source_ref: str, note: str | None) -> dict[str, Any]:
    changed = plan["changed"]
    writing = plan["writing"]
    return {
        "mode": mode,
        "project_root": str(root),
        "source_ref": source_ref,
        "note": note,
        "decision_evidence": DECISION_EVIDENCE,
        "fields": plan["fields"],
        "changed": changed,
        "config_sha256_before": plan["config_sha256"],
        "config_sha256_after": plan["predicted_sha256"],
        "format_will_change": plan["format_will_change"],
        "plan_sha256": plan["plan_sha256"],
        "contract_status": {"status": writing.get("status"), "source": writing.get("source"), "note": STATUS_NOTE},
        "reservations_after": plan["report"],
        "rebuild_required": {
            "applies": changed,
            "bound_artifacts": list(BOUND_ARTIFACTS),
            "writer_input": WRITER_INPUT_NOTE,
            "message": (REBUILD_MESSAGES[mode] + "。" + APPLIES_NOTE) if changed else "沒有變更，不需要重新建立任何產物",
        },
    }


def _values_change(plan: dict[str, Any]) -> bool:
    """這份計畫是否會改動任何欄位的值；全部是 record-only（值不變，只補上或換掉作者決定紀錄）時為 False。"""
    return any(item["action"] == ACTION_SET for item in plan["fields"])


def _has_record_only(plan: dict[str, Any]) -> bool:
    return any(item["action"] == ACTION_RECORD_ONLY for item in plan["fields"])


def _remaining_note(report: dict[str, Any]) -> str:
    if not report["blocking"]:
        return ""
    return "；文風契約另有尚未解決、仍會阻擋正文生成的項目，見 reservations_after"


def _format_note(plan: dict[str, Any], mode: str) -> str:
    return "；" + FORMAT_NOTES[mode] if plan["format_will_change"] else ""


# ---------------------------------------------------------------------------
# receipts


_RECEIPTS_INVALID = "STYLE_DECISION_RECEIPTS_INVALID"


def _receipt_directory(root: Path, relative: str = RECEIPT_DIR, code: str = _RECEIPTS_INVALID) -> Path:
    try:
        return regular_project_path(root, relative)
    except StudioCoreError:
        raise StudioCoreError(f"{relative} 經過連結或接合點，或指向專案之外；不讀取也不寫入", code=code) from None


def _receipts(root: Path, *, relative: str = RECEIPT_DIR, code: str = _RECEIPTS_INVALID,
              valid: Callable[[dict[str, Any], int, str], bool] | None = None,
              ) -> list[tuple[int, str, dict[str, Any] | None, str | None]]:
    """既有收據 (序號, 檔名, 內容或 None, sha256 或 None)，依序號排序；讀不出或格式不符的收據內容為 None，
    只占用序號，不會被當成重播依據。資料夾不存在時回傳空清單（預覽不建立資料夾）。

    relative、code 與 valid 讓使用同一種編號收據（<六位序號>-<plan_sha256 前 12 位>.json）的其他指令沿用這份清單；
    不給時就是文風決定收據。"""
    directory = _receipt_directory(root, relative, code)
    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        return []
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise StudioCoreError(f"{relative} 不是一般資料夾；不讀取也不寫入", code=code)
    found: list[tuple[int, str, dict[str, Any] | None, str | None]] = []
    try:
        iterator = os.scandir(directory)
    except OSError as exc:
        raise StudioCoreError(f"{relative} 資料夾讀不到（{type(exc).__name__}）；請確認這個資料夾可以讀取（資料夾權限）後再試；"
                              "沒有寫入任何檔案", code=code) from None
    with iterator:
        for count, entry in enumerate(iterator):
            if count >= MAX_DIRECTORY_ENTRIES:
                raise StudioCoreError(f"{relative} 的檔案過多，無法檢查", code=code)
            match = _RECEIPT_NAME_RE.fullmatch(entry.name)
            if match is None:
                continue
            payload, digest = _read_receipt(Path(entry.path), int(match.group(1)), match.group(2), valid)
            found.append((int(match.group(1)), entry.name, payload, digest))
    return sorted(found, key=lambda item: (item[0], item[1]))


def _style_receipt(payload: dict[str, Any], sequence: int, short: str) -> bool:
    return (
        set(payload) == _RECEIPT_KEYS and payload["kind"] == RECEIPT_KIND
        and payload["sequence"] == sequence and isinstance(payload["plan_sha256"], str)
        and payload["plan_sha256"][:SHORT_HASH] == short and isinstance(payload["fields"], list)
    )


def _read_receipt(path: Path, sequence: int, short: str,
                  valid: Callable[[dict[str, Any], int, str], bool] | None = None,
                  ) -> tuple[dict[str, Any] | None, str | None]:
    try:
        info = os.lstat(path)
        if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_size > RECEIPT_MAX_BYTES:
            return None, None
        with path.open("rb") as stream:
            raw = stream.read(RECEIPT_MAX_BYTES + 1)
        payload = json.loads(raw.decode("utf-8"))
        # 收據裡的文字會原樣出現在輸出。JSON 的跳脫寫法可以帶進不成對的代理字元（例如 \ud83d），那種文字無法以 UTF-8 寫出，
        # 本工具自己也寫不出這樣的收據：整個檔案當成讀不出來，不讓它的內容弄壞任何指令的輸出。
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if not isinstance(payload, dict) or not (valid or _style_receipt)(payload, sequence, short):
            return None, None
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None, None
    return payload, _sha256(raw)


def _receipt(plan: dict[str, Any], *, sequence: int, source_ref: str, note: str | None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": RECEIPT_KIND,
        "sequence": sequence,
        "plan_sha256": plan["plan_sha256"],
        "source_ref": source_ref,
        "note": note,
        "fields": [_receipt_field(item) for item in plan["fields"]],
        "config_sha256_before": plan["config_sha256"],
        "config_sha256_after": plan["predicted_sha256"],
        "decision_evidence": DECISION_EVIDENCE,
    }


def _replayed(receipts: list[tuple[int, str, dict[str, Any] | None, str | None]], plan: dict[str, Any], *,
              expected: str, source_ref: str, note: str | None) -> tuple[int, str, str] | None:
    """重播：收據的 plan_sha256 就是這次帶來的雜湊，記錄的定位、備註、欄位與新值都和這次的參數相同，而且每個欄位
    目前的值與作者決定紀錄仍是該收據寫下的樣子（計畫中全部是 unchanged）。"""
    wanted = sorted((item["field"], item["new_value"]) for item in plan["fields"])
    for sequence, name, payload, digest in reversed(receipts):
        if payload is None or digest is None or payload["plan_sha256"] != expected:
            continue
        recorded = [(item.get("field"), item.get("new_value")) for item in payload["fields"] if isinstance(item, dict)]
        if not all(isinstance(field, str) and isinstance(value, str) for field, value in recorded):
            continue
        if payload["source_ref"] == source_ref and payload["note"] == note and sorted(recorded) == wanted:
            return sequence, name, digest
    return None


def _unapplied_receipts(config_sha256: str, config: dict[str, Any],
                        receipts: list[tuple[int, str, dict[str, Any] | None, str | None]]) -> list[dict[str, Any]]:
    """收據單獨存在不代表決定已生效（收據先公開、設定後取代）。一筆可讀的收據算「看得到生效」的條件是下列之一：
    它寫下的設定雜湊就是目前的設定；後來某筆收據是從它寫下的設定開始的；或它處理的每個欄位，目前的值與作者決定紀錄
    仍是它寫下的，或那筆紀錄被後來的收據列為被取代的紀錄。其餘的列出來，由作者確認。唯讀。

    每一項的 later_receipts：它處理的每個欄位，後來都被序號較大的可讀收據重新決定過時，列出那些收據的序號（這一項
    不需要處理）；只要有一個欄位沒有被重新決定，就是空清單。"""
    writing = config.get(WRITING)
    records = writing.get(RESOLUTIONS_KEY) if isinstance(writing, dict) else None
    if not isinstance(records, list):
        records = []

    def visible(item: dict[str, Any], superseded: dict[str, list[Any]]) -> bool:
        field, record = item.get("field"), item.get("new_record")
        if not isinstance(field, str):
            return False
        if record in superseded.get(field, []):
            return True
        try:
            current = author_reserved.config_field_value(writing, field)
        except StudioCoreError:
            return False
        return record in records and current == item.get("new_value")

    later_before: set[str] = set()
    later_superseded: dict[str, list[Any]] = {}
    later_changes: dict[str, list[int]] = {}  # 欄位 -> 序號較大的可讀收據中，重新決定過這個欄位的那些序號
    unapplied: list[dict[str, Any]] = []
    for sequence, name, payload, _digest in reversed(receipts):
        if payload is None:
            continue
        before, after = payload["config_sha256_before"], payload["config_sha256_after"]
        items = payload["fields"]
        well_formed = all(isinstance(item, dict) for item in items)
        changed = [item for item in items if isinstance(item, dict) and item.get("action") != ACTION_UNCHANGED]
        decided = [item.get("field") for item in changed]
        applied = isinstance(after, str) and (after == config_sha256 or after in later_before)
        if not applied and not (well_formed and all(visible(item, later_superseded) for item in changed)):
            redecided = well_formed and bool(decided) and all(
                isinstance(field, str) and later_changes.get(field) for field in decided)
            unapplied.append({
                "sequence": sequence, "receipt_path": f"{RECEIPT_DIR}/{name}", "plan_sha256": payload["plan_sha256"],
                "fields": [field[:200] for field in decided if isinstance(field, str)][:LIMITS["fields"]],
                "later_receipts": sorted({number for field in decided for number in later_changes[field]}) if redecided else [],
            })
        if isinstance(before, str):
            later_before.add(before)
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("field"), str) and isinstance(item.get("superseded_records"), list):
                later_superseded.setdefault(item["field"], []).extend(item["superseded_records"])
        for field in decided:
            if isinstance(field, str):
                later_changes.setdefault(field, []).append(sequence)
    return list(reversed(unapplied))


def _stray_temp_files(root: Path, folders: tuple[str, ...], pattern: re.Pattern[str],
                      shown: Callable[[str], str] = str) -> list[str]:
    """被強制中止的寫入留下的暫存檔（_stage 的檔名），以專案相對路徑列出；經過連結的資料夾不看。唯讀，不刪除。"""
    found: list[str] = []
    for relative in folders:
        try:
            directory = regular_project_path(root, relative) if relative else root
            info = os.lstat(directory)
            if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
                continue
            with os.scandir(directory) as iterator:
                for count, entry in enumerate(iterator):
                    if count >= MAX_DIRECTORY_ENTRIES:
                        break
                    if pattern.fullmatch(entry.name) is not None:
                        found.append(shown(f"{relative}/{entry.name}" if relative else entry.name))
        except (OSError, StudioCoreError):
            continue
    return sorted(found)


def _write_lock_present(root: Path) -> bool:
    """專案寫入鎖的路徑上目前是否有東西（唯讀；不取得、不移除）。那裡是連結時也回報 True：寫入同樣會被拒絕
    （代碼不同），不能回報成沒有鎖。只有路徑無法檢查時回報 False。"""
    try:
        return os.path.lexists(Path(root).joinpath(*PROJECT_LOCK.split("/")))
    except (OSError, ValueError):
        return False


def _lock_hint(lock_present: bool) -> str:
    """預覽與狀態查詢的 next_step 結尾：鎖在的時候，下一步的寫入會被拒絕，先說清楚該怎麼辦。"""
    return "；另：" + LOCK_PRESENT_NOTE if lock_present else ""


def _leftovers(root: Path, *, lock_present: bool = False) -> dict[str, Any]:
    """預覽與寫入輸出共用的兩份唯讀清單；兩者都空時 leftovers_note 是 None。lock_present 只由預覽傳入：
    預覽看到專案寫入鎖時，未生效收據的說明不建議直接重寫。"""
    raw, config = _read_config(root)
    unapplied = _unapplied_receipts(_sha256(raw), config, _receipts(root))
    stray = _stray_temp_files(root, _TEMP_FOLDERS, _TEMP_NAME_RE)
    notes: list[str] = []
    if unapplied:
        advice: list[str] = []
        if any(not entry["later_receipts"] for entry in unapplied):
            advice.append(UNAPPLIED_ACTION_LOCKED if lock_present else UNAPPLIED_ACTION)
        if any(entry["later_receipts"] for entry in unapplied):
            advice.append(UNAPPLIED_SUPERSEDED)
        notes.append(UNAPPLIED_NOTE + "；" + "；".join(advice))
    if stray:
        notes.append(STRAY_NOTE)
    return {"unapplied_receipts": unapplied, "stray_temp_files": stray, "leftovers_note": "；".join(notes) or None}


def _leftover_hint(leftovers: dict[str, Any]) -> str:
    """next_step 結尾提醒去看 leftovers_note。每一筆未生效收據都已被後來的收據重新決定（later_receipts 不是空的）、
    也沒有殘留暫存檔時，沒有需要處理的事，不提醒；那些項目仍列在 unapplied_receipts，說明仍在 leftovers_note。"""
    pending = any(not entry["later_receipts"] for entry in leftovers["unapplied_receipts"]) or leftovers["stray_temp_files"]
    return "；另有未看到生效的收據或中斷留下的暫存檔，見 leftovers_note" if pending else ""


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return  # Windows cannot open directories; the rename itself is durable enough there
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _stage(directory: Path, name: str, raw: bytes, *, label: str = COMMAND) -> Path:
    temporary = directory / f".{name}.{label}-{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o644)
    try:
        view = memoryview(raw)
        while view:
            view = view[os.write(descriptor, view):]
        os.fsync(descriptor)
    except BaseException:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    os.close(descriptor)
    return temporary


def _publish_receipt(directory: Path, name: str, raw: bytes, *, label: str = COMMAND,
                     conflict: StudioCoreError | None = None, io_code: str = "STYLE_DECISION_IO") -> None:
    """暫存檔 fsync 後以不覆寫的方式公開：不覆寫的 rename，平台不支援時改用硬連結（同樣原子、不覆寫）。
    不使用 os.replace；目的檔已存在時以 STYLE_DECISION_RECEIPT_CONFLICT（或呼叫端給的 conflict）拒絕。
    兩種方式都不能用的檔案系統（部分隨身碟、外接硬碟與網路磁碟的格式）以 io_code 拒絕，並照實說明原因。"""
    temporary = _stage(directory, name, raw, label=label)
    if conflict is None:
        conflict = StudioCoreError(f"收據已存在，禁止覆寫：{name}", code="STYLE_DECISION_RECEIPT_CONFLICT")
    try:
        try:
            publish_new_directory(temporary, directory / name)
        except StudioCoreError as exc:
            if exc.code == "PUBLICATION_CONFLICT":
                raise conflict from None
            if exc.code != "ATOMIC_PUBLISH_UNAVAILABLE":
                raise
            try:
                os.link(temporary, directory / name)
            except FileExistsError:
                raise conflict from None
            except OSError as error:
                raise StudioCoreError(PUBLISH_UNSUPPORTED.format(folder=_shown(directory.name), error=type(error).__name__),
                                      code=io_code) from None
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(directory)


def _ensure_receipt_directory(root: Path, relative: str = RECEIPT_DIR, code: str = _RECEIPTS_INVALID) -> Path:
    directory = _receipt_directory(root, relative, code)
    directory.mkdir(parents=True, exist_ok=True)
    info = os.lstat(directory)
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise StudioCoreError(f"{relative} 不是一般資料夾；不寫入", code=code)
    return directory


def _replace_config(root: Path, raw: bytes, expected_sha256: str) -> None:
    """以暫存檔原子取代 novel.project.json；取代前再核對一次設定沒有被改動，並保留原檔的權限位元。"""
    path = regular_project_path(root, CONFIG_NAME)
    studio = root / ".studio"
    try:
        staged_in_studio = stat.S_ISDIR(os.lstat(studio).st_mode)
    except OSError:
        staged_in_studio = False
    temporary = _stage(studio if staged_in_studio else root, CONFIG_NAME, raw)
    try:
        current, _config = _read_config(root)
        if _sha256(current) != expected_sha256:
            raise StudioCoreError(f"{CONFIG_NAME} 在寫入前被改動；未覆寫，請重新預覽", code="STYLE_DECISION_PLAN_CHANGED")
        os.chmod(temporary, stat.S_IMODE(os.lstat(path).st_mode))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(root)


def _remove_own_receipt(path: Path, identity: tuple[int, int]) -> None:
    """設定沒有被取代時，撤回本次剛公開的收據（只在仍是同一個檔案時刪除）；撤不掉就留著，內容與設定雜湊對不上，
    不會被當成重播。"""
    try:
        info = os.lstat(path)
        if (info.st_dev, info.st_ino) == identity:
            path.unlink()
    except OSError:
        pass


def _write(root: Path, pairs: list[tuple[str, str]], source_ref: str, note: str | None, expected: str) -> dict[str, Any]:
    with project_write_lock(root) as locked:
        plan = _plan(locked, pairs, source_ref, note)
        public = _public(locked, plan, mode="write", source_ref=source_ref, note=note)
        receipts = _receipts(locked)
        if not plan["changed"]:
            replay = _replayed(receipts, plan, expected=expected, source_ref=source_ref, note=note)
            if replay is None:
                raise _fail("沒有要變更的部分：欄位的值與作者決定紀錄都已經是這樣，而且找不到這個 plan_sha256 的收據",
                            code="STYLE_DECISION_UNCHANGED")
            sequence, name, digest = replay
            leftovers = _leftovers(locked)
            return {
                **public, **leftovers, "written": False, "replayed": True, "receipt_reused": True, "sequence": sequence,
                "receipt_path": f"{RECEIPT_DIR}/{name}", "receipt_sha256": digest,
                "next_step": ("這是同一筆決定的重播：先前已寫入，這次沒有改動任何檔案" + _remaining_note(plan["report"])
                              + _leftover_hint(leftovers)),
            }
        if plan["plan_sha256"] != expected:
            raise StudioCoreError(
                "計畫已改變（專案設定、欄位目前的值、既有的作者決定紀錄、定位或備註與預覽時不同）；請重新預覽後再寫入",
                code="STYLE_DECISION_PLAN_CHANGED",
            )
        directory = _ensure_receipt_directory(locked)
        # 上次寫入若在公開收據之後、取代設定之前中斷，同一份計畫的收據已經存在：沿用它完成寫入，不另開一筆。
        pending = next((item for item in receipts if item[2] is not None and item[2]["plan_sha256"] == expected
                        and item[2]["config_sha256_before"] == plan["config_sha256"]
                        and item[2]["config_sha256_after"] == plan["predicted_sha256"]), None)
        created: tuple[Path, tuple[int, int]] | None = None
        if pending is not None:
            sequence, name, _payload, digest = pending
        else:
            sequence = (receipts[-1][0] if receipts else 0) + 1
            if sequence > MAX_SEQUENCE:
                raise StudioCoreError("文風決定收據已達序號上限", code="STYLE_DECISION_RECEIPTS_FULL")
            receipt_raw = _json_text(_receipt(plan, sequence=sequence, source_ref=source_ref, note=note))
            if len(receipt_raw) > RECEIPT_MAX_BYTES:
                raise StudioCoreError("這次決定的收據超過大小上限（被取代的舊紀錄過大）；請作者先直接整理 "
                                      f"{RESOLUTIONS_PATH}", code="STYLE_DECISION_RECEIPT_TOO_LARGE")
            name = f"{sequence:06d}-{expected[:SHORT_HASH]}.json"
            _publish_receipt(directory, name, receipt_raw)
            digest = _sha256(receipt_raw)
            info = os.lstat(directory / name)
            created = (directory / name, (info.st_dev, info.st_ino))
        try:
            _replace_config(locked, plan["predicted_raw"], plan["config_sha256"])
        except BaseException:
            if created is not None:
                _remove_own_receipt(*created)
            raise
        written, _config = _read_config(locked)
        leftovers = _leftovers(locked)
        return {
            **public, **leftovers, "written": _sha256(written) == plan["predicted_sha256"], "replayed": False,
            "receipt_reused": pending is not None, "sequence": sequence, "receipt_path": f"{RECEIPT_DIR}/{name}",
            "receipt_sha256": digest,
            "next_step": (("已記錄作者決定；" if _values_change(plan) else
                           "已記錄作者決定：欄位的值沒有改變，只寫入作者決定紀錄；")
                          + REBUILD_MESSAGES["write"] + _format_note(plan, "write")
                          + _remaining_note(plan["report"]) + _leftover_hint(leftovers)),
        }


@_contained
def decide(project: Any, *, sets: Any, source_ref: Any, note: Any = None, write: Any = False,
           expected_plan_sha256: Any = None) -> dict[str, Any]:
    """style-decide：預設只預覽；寫入需預覽的 plan_sha256，並在專案寫入鎖下重新計算整份計畫。"""
    pairs = _set_inputs(sets)
    ref = _source_ref_input(source_ref)
    remark = _note_input(note)
    if type(write) is not bool:
        raise _fail("write 必須是布林值")
    if write:
        if expected_plan_sha256 is None:
            raise _fail("--write 需要 --expected-plan-sha256（預覽輸出的 plan_sha256）；請先不加 --write 預覽，"
                        "把預覽內容給作者確認後再寫入")
        expected = _sha_input(expected_plan_sha256)
    elif expected_plan_sha256 is not None:
        raise _fail("--expected-plan-sha256 只用於 --write；預覽不需要")
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = _project_root(project)
    if write:
        return _write(root, pairs, ref, remark, expected)
    plan = _plan(root, pairs, ref, remark)
    lock_present = _write_lock_present(root)
    leftovers = _leftovers(root, lock_present=lock_present)
    public = {**_public(root, plan, mode="preview", source_ref=ref, note=remark), **leftovers,
              "project_write_lock_present": lock_present}
    if plan["changed"]:
        write_hint = f"以同樣的參數加上 --write --expected-plan-sha256 {plan['plan_sha256']} 寫入"
        if not _values_change(plan):
            # 作者確認沿用現值（例如新專案的暫定標點）：沒有舊值、新值可以比較，照實說只記錄決定。
            superseded = any(item["superseded_records"] for item in plan["fields"])
            step = (
                "預覽模式：沒有寫入任何檔案。這次沒有任何欄位的值會改變：action 是 record-only 的欄位維持現在的值，"
                "寫入只記錄「這個值是作者的決定」" + ("，並以新紀錄取代上列被取代的舊紀錄" if superseded else "")
                + "。作者已經明確表示就用這些值時，" + write_hint
            )
        else:
            step = ("預覽模式：沒有寫入任何檔案。把上列欄位的舊值、新值與被取代的紀錄給作者確認；這正是作者的決定時，"
                    + write_hint)
            if _has_record_only(plan):
                step += "。action 是 record-only 的欄位值不變，只記錄作者的決定"
        public["next_step"] = (step + _format_note(plan, "preview") + _remaining_note(plan["report"])
                               + _leftover_hint(leftovers) + _lock_hint(lock_present))
    else:
        public["next_step"] = ("預覽模式：沒有寫入任何檔案。沒有要變更的部分：欄位的值與作者決定紀錄都已經是這樣"
                               + _remaining_note(plan["report"]) + _leftover_hint(leftovers) + _lock_hint(lock_present))
    return public

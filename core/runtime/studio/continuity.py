"""連續性紀錄（continuity-record／continuity-brief／continuity-status）：作者確認過的記事索引。

定位：助理在作者說一章寫完之後，把這一章的事實、誰知道什麼、還沒交代的事整理成筆記，作者確認一次就記下；
寫下一場之前查閱。它不是正式設定：不寫入狀態帳本（paths.stateLedger）、不取代伏筆登記表、不進 prepare-generation
的硬性檢查。設計與取捨見 docs/architecture/CONTINUITY-RECORD.md。

儲存（全部在作者的小說資料夾內，都是一般檔案，不依賴特定平台的功能）：
- ``.studio/continuity/records/<序號六位數>-<plan_sha256 前 12 位>.json``：一次寫入的差量，只新增、不覆寫；
  每筆記著前一筆檔案的 SHA-256，串成一條鏈。不存累計狀態，目前的狀態由讀取全部差量重建。
- ``.studio/continuity/evidence/<章節檔 SHA-256>.md``：記錄當時章節檔的位元組副本。紀錄的出處指向副本，
  作者之後修改章節不會讓紀錄失效；continuity-status 另外比對章節檔目前的雜湊，列出改過的章節。

語義規則不另訂：紀錄的型別與欄位沿用 narrative_state.FIELDS／COMMON，參照與矛盾規則直接呼叫
narrative_state.validate_entries（不帶專案根目錄、不重讀出處；出處由本模組自己核對）。歷史規則（事件不可改寫、
識別不可重用、承諾與伏筆的身分欄位不可改、狀態時間不可倒退、回收不早於建立）照 narrative_state.plan 與
validate_history 的行為重寫，runtime/studio/tests/test_continuity.py 以差異測試核對兩者對同一組交易的接受與拒絕一致。
刻意不同的有兩處：章節可以不照順序記（改成逐筆檢查承諾／伏筆的章序與故事時間不倒退），撤回在任何查詢點都生效。

寫入只有一個原子步驟：出處副本先公開（已有相同雜湊的副本就沿用），再以不覆寫的方式公開差量檔。差量檔一出現
就算寫入完成；行程在兩步之間被中止只會留下沒有被引用的副本，不影響紀錄。以相同筆記與相同的計畫雜湊重送時，
由鏈上那一筆的 notes_sha256 與 plan_sha256 認出是重播，不再寫入；同一份筆記要記第二次則拒絕。

作者確認的定位（--source-ref）與每筆紀錄的來源（assistant／author）都是呼叫端記錄
（caller-recorded-not-independent-human-verification），不是獨立的人工驗證。系統只驗結構、出處與可判定的矛盾，
不讀懂小說。除 StudioCoreError 外不丟出其他例外。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from functools import wraps
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import unicodedata
from typing import Any, Callable

from runtime.studio import author_sources
from runtime.studio import narrative_state
from runtime.studio import style_decisions as shared
from runtime.studio.narrative_state import COMMON, FIELDS, PREFIX
from runtime.studio.studio_core import StudioCoreError, read_project_config, validate_external_project_root
from runtime.studio.task_lock import project_write_lock, regular_project_path

SCHEMA_VERSION = 1
RECORD_KIND = "continuity-record"
ROOT_DIR = ".studio/continuity"
RECORDS_DIR = ROOT_DIR + "/records"
EVIDENCE_DIR = ROOT_DIR + "/evidence"
DECISION_EVIDENCE = shared.DECISION_EVIDENCE
AUTHORITY = "author-confirmed-notes-not-formal-canon"
LIMITS = {
    "records": 60, "text_chars": 500, "notes_bytes": 1_000_000, "chapter_bytes": 16 * 1024 * 1024,
    "record_bytes": 4_000_000, "line_ranges": 8, "retract": 60, "labels": 60, "sequence": 999_999,
    "chapter": 100_000, "story_time": 10_000_000, "brief_records": 60, "brief_chars": 20_000,
    "brief_open_items": 40, "overdue_notices": 10, "brief_time_labels": 40,
    "suggested_items": 8, "focus_chars": 2000, "reread_chapters": 5, "reread_shared_terms": 3, "related_open_items": 8, "related_shared_terms": 2, "roster": 60,
}
DEFAULT_DUE_HORIZON = 30
DEFAULT_TIME_STEP = 10
ORIGINS = ("assistant", "author")
UPDATABLE = ("promise", "foreshadowing")
IMMUTABLE = {"promise": ("commitment",), "foreshadowing": ("plant_scene_id", "promise_id")}
UNSTATED = "正文未寫明"
REFERENCE_EXAMPLE = "conversation:<今天日期> 作者看過這一章的連續性清單後說「可以，記下來」"
REFERENCE_RULE = shared.reference_rule(REFERENCE_EXAMPLE)
NOT_CANON_NOTE = "這份紀錄是作者確認過的記事索引，不是正式設定；狀態帳本與伏筆登記表沒有被改動。"
SEMANTIC_NOTE = "系統只驗結構、出處與可判定的矛盾，內容是否符合正文由整理的人與作者確認。"

_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")
_RECORD_NAME_RE = re.compile(r"([0-9]{6})-([0-9a-f]{12})\.json")
_EVIDENCE_NAME_RE = re.compile(r"([0-9a-f]{64})\.md")
_TEMP_NAME_RE = re.compile(r"\..+\.continuity-record-[0-9a-f]{16}\.tmp")
_SHA_RE = re.compile(r"[0-9a-f]{64}")
# 筆記裡可以用「同一份筆記的第幾筆」（從 1 起算）代替識別的參照欄位。
_REF_FIELDS = {
    "knowledge": ("fact_id",), "reader_info": ("fact_id",), "scene": ("desire_id",), "timeline": ("scene_id",),
    "foreshadowing": ("plant_scene_id", "promise_id", "payoff_scene_id"), "promise": ("payoff_scene_id",),
}
_REF_KIND = {"fact_id": "world_fact", "desire_id": "desire", "scene_id": "scene", "plant_scene_id": "scene",
             "promise_id": "promise", "payoff_scene_id": "scene"}
_KIND_LABEL = {
    "world_fact": "事實", "knowledge": "知情", "belief": "相信", "utterance": "說出口", "pending": "未定",
    "reader_info": "讀者已知", "desire": "想要", "scene": "行動", "timeline": "時間", "promise": "待交代", "foreshadowing": "伏筆",
}
_STATUS_LABEL = {"open": "未回收", "resolved": "已回收", "cancelled": "已放棄"}
_CONFIDENCE_LABEL = {"certain": "確信", "uncertain": "不確定", "doubted": "懷疑"}
_GROUP_ORDER = ("world_fact", "knowledge", "belief", "utterance", "reader_info", "pending", "desire", "scene", "timeline",
                "promise", "foreshadowing")
_NOTES_KEYS = {"schema_version", "chapter", "chapter_file", "story_time", "time_labels", "due_horizon", "records"}
_MACRO_KEYS = ("resolve", "cancel", "extend", "retract")


def _contained(function: Callable[..., Any]) -> Callable[..., Any]:
    """專案內容或檔案系統狀態都不能讓宿主崩潰：其他例外一律轉成 StudioCoreError，不回顯專案文字。"""

    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except StudioCoreError:
            raise
        except RecursionError:
            raise StudioCoreError("連續性資料結構過深，無法處理", code="CONTINUITY_INTERNAL") from None
        except OSError as exc:
            raise StudioCoreError(f"連續性紀錄讀寫失敗（{type(exc).__name__}）；未覆寫既有紀錄", code="CONTINUITY_IO") from None
        except Exception as exc:  # fail closed without echoing project text
            raise StudioCoreError(f"連續性紀錄處理失敗：{type(exc).__name__}", code="CONTINUITY_INTERNAL") from None

    return wrapper


def _fail(message: str, code: str = "CONTINUITY_INPUT_INVALID") -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _digest(value: Any) -> str:
    return _sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _serialize(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _natural(value: Any, maximum: int) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _text(value: Any, label: str, *, limit: int = LIMITS["text_chars"]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(f"{label}不可空白")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise _fail(f"{label}超過 {limit} 字")
    if any(unicodedata.category(char) in ("Cc", "Cs") and char not in "\t" for char in cleaned) or "\n" in cleaned or "\r" in cleaned:
        raise _fail(f"{label}必須是單行文字，且不可含控制字元")
    return cleaned


def _key(kind: str, rid: str) -> str:
    return f"{kind}/{rid}"


def _project_root(project: Any) -> Path:
    if not isinstance(project, (str, os.PathLike)) or "\x00" in os.fspath(project):
        raise _fail("--project 必須是小說資料夾的路徑")
    return validate_external_project_root(Path(project))


def _read_bounded(path: Path, limit: int, label: str) -> bytes:
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or shared._is_link_or_reparse(info):
        raise _fail(f"{label}必須是一般檔案（不可為連結）", "CONTINUITY_SOURCE_INVALID")
    if info.st_size > limit:
        raise _fail(f"{label}超過容量上限", "CONTINUITY_SOURCE_INVALID")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise _fail(f"{label}在讀取期間超過容量上限", "CONTINUITY_SOURCE_INVALID")
    return raw


def _project_file(root: Path, relative: Any, label: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise _fail(f"{label}必須是專案內的相對路徑")
    try:
        return regular_project_path(root, relative)
    except StudioCoreError:
        raise _fail(f"{label}必須位於專案內，且不可經過連結：{shared._shown(relative)}", "CONTINUITY_SOURCE_INVALID") from None
    except (OSError, ValueError):
        raise _fail(f"{label}的路徑無法使用（太長、含不能用的字元或沒有權限）：{shared._shown(relative[:120])}",
                    "CONTINUITY_SOURCE_INVALID") from None


def _protected(root: Path, config: Any, relative: str) -> bool:
    """章節是否在作者排除的來源內（或就是設定主檔）；authorSources 有任何問題即拒絕（AUTHOR_SOURCES_INVALID）。"""
    if not isinstance(config, dict) or "authorSources" not in config:
        return False
    author_sources.require_author_sources(root, config)
    return bool(author_sources.is_protected_path(root, config, relative)
                or author_sources.protected_identity(root, config, relative) is not None)


def _protected_paths(root: Path, config: Any, chain: "Chain") -> set[str]:
    """記錄過的章節檔裡，目前在作者排除範圍內的路徑。只看設定，不讀章節檔。"""
    return {path for path in sorted({path for paths in chain.source_paths.values() for path in paths})
            if _protected(root, config, path)}


def _excluded_copies(chain: "Chain", protected: set[str]) -> set[str]:
    """出處副本只要曾經對應過任何一個被排除的路徑就算被排除（內容相同的兩個檔案共用一份副本，從嚴認定）。"""
    return {evidence for evidence, paths in chain.source_paths.items() if paths & protected}


def _from_copies(chain: "Chain", copies: set[str]) -> set[tuple[str, str]]:
    """任何一版的出處用到這些副本的紀錄：待交代事項延後或回收後出處會換新，但它的內容仍然來自最早那一版。"""
    if not copies:
        return set()
    return {identity for identity in chain.entries
            if any(ref["path"] in copies for version in chain.versions[identity] for ref in version["evidence"])}


def _hidden_labels(chain: "Chain", protected: set[str]) -> set[int]:
    """時間的說法是跟著某一次記錄寫下的；那一次的章節檔被排除，說法也不再顯示。"""
    return {moment for moment, paths in chain.label_paths.items() if paths & protected}


def _hidden(root: Path, config: Any, chain: "Chain") -> set[tuple[str, str]]:
    """出處來自作者已排除的來源的紀錄；這些紀錄的文字不輸出，也不能被新的紀錄帶著走。"""
    return _from_copies(chain, _excluded_copies(chain, _protected_paths(root, config, chain)))


WITHHELD_TEXT = "（來源已被作者排除，不顯示內容）"

# ---------------------------------------------------------------------------------------------------------- 紀錄鏈


class Chain:
    """已驗證的紀錄鏈與由它重建的目前狀態。"""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.last_sha256: str | None = None
        self.entries: dict[tuple[str, str], dict[str, Any]] = {}   # 目前有效的紀錄
        self.first: dict[tuple[str, str], dict[str, Any]] = {}     # 每個識別第一次出現的內容（不可改寫的身分）
        self.retracted: dict[tuple[str, str], dict[str, Any]] = {}
        self.origins: dict[str, str] = {}
        self.recorded_in: dict[str, int] = {}                      # 紀錄識別 → 最後一次寫入的序號
        self.time_labels: dict[int, str] = {}
        self.sources: dict[str, dict[str, Any]] = {}               # 副本路徑 → {chapter, path, sha256, bytes}
        self.changes: list[dict[str, Any]] = []                    # 供查詢用的差量檢視
        self.facts: dict[tuple[Any, ...], str] = {}                # validate_entries 的身分索引（世界事實）
        self.beliefs: dict[tuple[Any, ...], str] = {}              # validate_entries 的身分索引（信念）
        self.reverse: dict[tuple[str, str], set[tuple[str, str]]] = {}  # 被引用的識別 → 引用它的紀錄
        self.versions: dict[tuple[str, str], list[dict[str, Any]]] = {}  # 有效紀錄的每一版（依寫入順序；章序與故事時間都不倒退）
        self.latest_source: dict[str, str] = {}                    # 章節檔路徑 → 最後一次記錄時的副本路徑
        self.source_paths: dict[str, set[str]] = {}                # 副本路徑 → 對應過的所有章節檔路徑
        self.path_chapter: dict[str, int] = {}                     # 章節檔路徑 → 最後一次記錄時的章序
        self.label_paths: dict[int, set[str]] = {}                 # 故事時間 → 寫下目前那個說法的那次記錄所引用的章節檔

    @property
    def sequence(self) -> int:
        return len(self.records)

    @property
    def latest_chapter(self) -> int | None:
        """已記錄的最大章序（章節可以不照順序記，所以不是最後一筆的章序）。"""
        return max((record["chapter"] for record in self.records), default=None)

    @property
    def recorded_chapters(self) -> set[int]:
        return {record["chapter"] for record in self.records}

    @property
    def max_story_time(self) -> int | None:
        times = [row["story_time"] for row in self.entries.values()]
        return max(times) if times else None



def _row_shape_error(row: Any) -> str | None:
    if not isinstance(row, dict) or row.get("kind") not in FIELDS:
        return "紀錄缺少型別"
    kind = row["kind"]
    if set(row) != COMMON | FIELDS[kind][1]:
        return f"{_KIND_LABEL[kind]}紀錄的欄位不符"
    if not isinstance(row["id"], str) or _ID_RE.fullmatch(row["id"]) is None:
        return "紀錄識別只能用英數字、底線與連字號（1 到 80 字）"
    return None


def apply_delta(chain: Chain, chapter: int, rows: list[dict[str, Any]], retract: list[str], *, sequence: int) -> None:
    """把一筆差量套到鏈的狀態上；規則與 narrative_state.plan／validate_history 對型別化紀錄的要求一致，只有一處刻意不同：
    章節可以不照順序記（先記第 3 章，再回頭補記第 2 章）。狀態帳本靠「章序只能往後」保證每一筆的歷史不倒退，
    這裡改成逐筆檢查：承諾／伏筆的新版本，章序與故事時間都不可早於它的上一版。

    只驗證這次新增或更新的紀錄，以及直接引用被更新項目的既有紀錄（與 narrative_journal 的增量驗證相同）；
    測試另以完整驗證核對兩者結果一致。失敗時丟出 CONTINUITY_CONFLICT，而且 chain 已被
    部分改動：需要保留原狀的呼叫端在副本上套用。
    """
    conflict = lambda message: _fail(message, "CONTINUITY_CONFLICT")  # noqa: E731
    removed: list[tuple[str, str]] = []
    for reference in retract:
        kind, _separator, rid = reference.partition("/") if isinstance(reference, str) else ("", "", "")
        identity = (kind, rid)
        if identity not in chain.entries:
            raise conflict(f"要撤回的紀錄不存在或已撤回：{shared._shown(str(reference))}")
        row = chain.entries.pop(identity)
        chain.retracted[identity] = row
        chain.versions.pop(identity, None)
        if kind == "world_fact":
            chain.facts.pop((row["subject"], row["predicate"], row["story_time"]), None)
        elif kind == "belief":
            chain.beliefs.pop((row["actor"], row["proposition"], row["story_time"]), None)
        removed.append(identity)
    selected: dict[tuple[str, str], dict[str, Any]] = {}
    touched: list[tuple[str, str]] = []
    for row in rows:
        problem = _row_shape_error(row)
        if problem:
            raise conflict(problem)
        kind, rid = row["kind"], row["id"]
        identity = (kind, rid)
        if identity in selected:
            raise conflict(f"同一次記錄裡重複的識別：{_key(kind, rid)}")
        if row["at_chapter"] != chapter:
            raise conflict("紀錄未綁定本次章序")
        old, original = chain.entries.get(identity), chain.first.get(identity)
        if old is None and original is not None:
            raise conflict(f"已撤回的識別不可重用：{_key(kind, rid)}")
        if old is not None:
            if kind not in UPDATABLE:
                raise conflict(f"{_KIND_LABEL[kind]}是事件，變更要用新的識別，不能改寫既有紀錄：{_key(kind, rid)}")
            if any(row.get(field) != original.get(field) for field in IMMUTABLE[kind]):
                raise conflict(f"承諾／伏筆的身分欄位不可改：{_key(kind, rid)}")
            if type(row.get("story_time")) is not int or row["story_time"] < old["story_time"]:
                raise conflict(f"承諾／伏筆的狀態時間不可倒退：{_key(kind, rid)}")
            if row["at_chapter"] < old["at_chapter"]:
                raise conflict(f"承諾／伏筆在第 {old['at_chapter']} 章已經有較新的紀錄，不能在第 {row['at_chapter']} 章再改它的狀態：{_key(kind, rid)}")
            touched.append(identity)
        chain.first.setdefault(identity, row)
        chain.entries[identity] = row
        chain.versions.setdefault(identity, []).append(row)
        selected[identity] = row
    for row in rows:
        for target in _references(row):
            origin = chain.first.get(target)
            if origin is not None and target in chain.entries and origin["at_chapter"] > row["at_chapter"]:
                raise conflict(f"第 {row['at_chapter']} 章的紀錄不能引用第 {origin['at_chapter']} 章才出現的紀錄"
                               f"（{_key(row['kind'], row['id'])} → {_key(*target)}）；把被引用的那一筆也記在較早的章節，"
                               f"或把這一筆記在第 {origin['at_chapter']} 章之後")
    # 已回收的伏筆要求它的待交代事項也已回收、回收場景相同。章節不照順序記時，要看的是「這筆伏筆所在的那一章為止」以及
    # 之後每一版的待交代事項，不能只看最新一版；否則查較早的章節時會看到伏筆已回收、它的待交代事項卻還沒。
    for row in rows:
        if row["kind"] == "foreshadowing" and row["status"] == "resolved":
            history = chain.versions.get(("promise", row["promise_id"]), [])
            upto = [version for version in history if version["at_chapter"] <= row["at_chapter"]]
            relevant = upto[-1:] + [version for version in history if version["at_chapter"] > row["at_chapter"]]
            if not upto or any(version["status"] != "resolved" or version["payoff_scene_id"] != row["payoff_scene_id"] for version in relevant):
                raise conflict(f"伏筆在第 {row['at_chapter']} 章標成已回收，但它對應的待交代事項在那一章還沒有以同一個場景回收："
                               f"{_key('foreshadowing', row['id'])}")
    # 引用者的任何一版還指著它就不能撤回：查較早的章節或較早的故事時間時，看到的是引用者當時那一版。
    # （例如待交代事項回收後又重新開啟：最新一版不再指向回收場景，但「已回收」那一版仍然指著它。）
    holders = sorted({_key(*holder) for identity in removed for holder in chain.reverse.get(identity, ())
                      if holder in chain.entries and any(identity in _references(version) for version in chain.versions[holder])})
    if holders:
        raise conflict("還有紀錄引用要撤回的項目，請一併撤回或先更正：" + "、".join(holders[:8]))
    for identity in touched:
        for holder in chain.reverse.get(identity, ()):
            if holder in chain.entries:
                selected.setdefault(holder, chain.entries[holder])
    try:
        narrative_state.validate_entries(None, chain.entries, selected=selected, identities=(chain.facts, chain.beliefs),
                                         verify_evidence=False)
    except StudioCoreError as exc:
        raise conflict(str(exc)) from None
    for (kind, rid), row in selected.items():
        if kind == "promise" and row["status"] == "resolved":
            payoff = chain.entries[("scene", row["payoff_scene_id"])]
            if payoff["story_time"] < chain.first[(kind, rid)]["story_time"]:
                raise conflict(f"回收場景早於承諾建立的時間：{_key(kind, rid)}")
    for row in rows:
        identity = (row["kind"], row["id"])
        chain.recorded_in[_key(*identity)] = sequence
        for target in _references(row):
            chain.reverse.setdefault(target, set()).add(identity)
    changes = [{"domain": FIELDS[kind][0], "key": PREFIX + _key(kind, rid), "operation": "delete"} for kind, rid in removed]
    changes += [{"domain": FIELDS[row["kind"]][0], "key": PREFIX + _key(row["kind"], row["id"]), "operation": "set",
                 "value": row} for row in rows]
    chain.changes.append({"chapter_number": chapter, "changes": changes})


def _slice(chain: Chain, *, chapter: int, story_time: int) -> list[dict[str, Any]]:
    """到某一章、某個故事時間為止成立的紀錄（倒敘時依事件生效時間取當時的值；沒有的不補成否定）。

    與 narrative_state 的查詢相同：每筆取章序與故事時間都不超過查詢點的最新一版；同一主題的世界事實、同一人物同一主張的
    信念只留故事時間最晚的一筆。不同的是撤回：撤回表示當初記錯了，所以在任何查詢點都不再出現。回傳的是鏈裡的同一批物件，
    呼叫端不可修改。
    """
    selected: list[dict[str, Any]] = []
    for identity in chain.entries:
        chosen = None
        for version in chain.versions[identity]:
            if version["at_chapter"] > chapter or version["story_time"] > story_time:
                break  # 每一版的章序與故事時間都不倒退，後面的版本也不會符合
            chosen = version
        if chosen is not None:
            selected.append(chosen)
    truth: dict[tuple[str, str], dict[str, Any]] = {}
    beliefs: dict[tuple[str, str], dict[str, Any]] = {}
    for row in selected:
        if row["kind"] == "world_fact":
            key = (row["subject"], row["predicate"])
            if key not in truth or row["story_time"] > truth[key]["story_time"]:
                truth[key] = row
        elif row["kind"] == "belief":
            key = (row["actor"], row["proposition"])
            if key not in beliefs or row["story_time"] > beliefs[key]["story_time"]:
                beliefs[key] = row
    current = {id(row) for row in truth.values()} | {id(row) for row in beliefs.values()}
    return [row for row in selected if row["kind"] not in ("world_fact", "belief") or id(row) in current]


def _references(row: dict[str, Any]) -> list[tuple[str, str]]:
    kind = row["kind"]
    refs: list[tuple[str, str]] = []
    for field in _REF_FIELDS.get(kind, ()):
        value = row.get(field)
        if isinstance(value, str):
            refs.append((_REF_KIND[field], value))
    if kind == "scene":
        refs.extend(("scene", value) for value in row.get("cause_ids") or [] if isinstance(value, str))
    return refs


def _record_file_error(payload: Any, sequence: int, short: str) -> str | None:
    keys = {"schema_version", "kind", "sequence", "previous_sha256", "plan_sha256", "notes_sha256", "chapter", "sources",
            "time_labels", "rows", "origins", "retract", "notes", "source_ref", "decision_evidence", "authority", "recorded_on"}
    if not isinstance(payload, dict) or set(payload) != keys:
        return "欄位不符"
    if payload["schema_version"] != SCHEMA_VERSION or payload["kind"] != RECORD_KIND or payload["sequence"] != sequence:
        return "版本、種類或序號不符"
    if not isinstance(payload["plan_sha256"], str) or _SHA_RE.fullmatch(payload["plan_sha256"]) is None or payload["plan_sha256"][:12] != short:
        return "plan_sha256 與檔名不符"
    if not _natural(payload["chapter"], LIMITS["chapter"]) or not isinstance(payload["rows"], list) or not isinstance(payload["retract"], list):
        return "章序或紀錄格式不符"
    if not isinstance(payload["sources"], list) or not isinstance(payload["time_labels"], list) or not isinstance(payload["origins"], dict):
        return "來源、時間標籤或紀錄來源格式不符"
    for source in payload["sources"]:
        if (not isinstance(source, dict) or set(source) != {"chapter", "path", "sha256", "evidence", "bytes"}
                or not isinstance(source["sha256"], str) or _SHA_RE.fullmatch(source["sha256"]) is None
                or source["evidence"] != f"{EVIDENCE_DIR}/{source['sha256']}.md" or not isinstance(source["path"], str)):
            return "來源章節格式不符"
    for label in payload["time_labels"]:
        if not isinstance(label, dict) or set(label) != {"time", "label"} or not _natural(label["time"], LIMITS["story_time"]) or not isinstance(label["label"], str):
            return "時間標籤格式不符"
    if _plan_digest(payload) != payload["plan_sha256"]:
        return "plan_sha256 與內容不符"
    return None


def _plan_digest(payload: dict[str, Any]) -> str:
    """計畫雜湊：不含日期、作者確認的定位與序號以外的環境資訊，跨日重算結果相同。"""
    return _digest({key: payload[key] for key in ("schema_version", "sequence", "previous_sha256", "chapter", "sources",
                                                   "time_labels", "rows", "origins", "retract", "notes")})


def _records_directory(root: Path) -> Path:
    return _project_file(root, RECORDS_DIR, "紀錄資料夾")


def read_chain(root: Path) -> Chain:
    """讀取並驗證整條紀錄鏈；任何一筆讀不出來、序號不連續或雜湊對不上都拒絕（CONTINUITY_CHAIN_INVALID）。"""
    invalid = lambda message: _fail(f"連續性紀錄鏈無法使用：{message}", "CONTINUITY_CHAIN_INVALID")  # noqa: E731
    chain = Chain()
    directory = _records_directory(root)
    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        return chain
    if not stat.S_ISDIR(info.st_mode) or shared._is_link_or_reparse(info):
        raise invalid(f"{RECORDS_DIR} 不是一般資料夾")
    names: dict[int, str] = {}
    with os.scandir(directory) as iterator:
        for entry in iterator:
            match = _RECORD_NAME_RE.fullmatch(entry.name)
            if match is None:
                continue  # 暫存檔與其他檔案由 continuity-status 列出
            sequence = int(match.group(1))
            if sequence in names:
                raise invalid(f"序號 {sequence} 有兩筆紀錄")
            names[sequence] = entry.name
            if len(names) > LIMITS["sequence"]:
                raise invalid("紀錄筆數超過上限")
    for sequence in range(1, len(names) + 1):
        name = names.get(sequence)
        if name is None:
            raise invalid(f"缺少序號 {sequence} 的紀錄")
        try:
            raw = _read_bounded(directory / name, LIMITS["record_bytes"] * 2, f"紀錄 {name}")  # 換行被轉成 CRLF 時檔案會變大
        except FileNotFoundError:
            raise invalid(f"{name} 在讀取期間不見了") from None
        except StudioCoreError as exc:
            raise invalid(str(exc)) from None
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise invalid(f"{name} 不是有效的 JSON") from None
        problem = _record_file_error(payload, sequence, _RECORD_NAME_RE.fullmatch(name).group(2))
        if problem:
            raise invalid(f"{name} {problem}")
        if payload["previous_sha256"] != chain.last_sha256:
            raise invalid(f"{name} 與前一筆的雜湊不相連")
        try:
            apply_delta(chain, payload["chapter"], payload["rows"], payload["retract"], sequence=sequence)
        except StudioCoreError as exc:
            raise invalid(f"{name} 的內容不符規則（{exc}）") from None
        for source in payload["sources"]:
            chain.sources[source["evidence"]] = source
            chain.latest_source[source["path"]] = source["evidence"]
            chain.source_paths.setdefault(source["evidence"], set()).add(source["path"])
            chain.path_chapter[source["path"]] = source["chapter"]
        for label in payload["time_labels"]:
            chain.time_labels[label["time"]] = label["label"]
            chain.label_paths[label["time"]] = {source["path"] for source in payload["sources"]}
        for reference, origin in payload["origins"].items():
            chain.origins[reference] = origin
        chain.records.append(payload)
        # 鏈結用內容的固定序列化來算，不用檔案的原始位元組：檔案被工具改了換行或空白（例如 Git 的換行轉換）不算被改動，
        # 內容只要差一個字，這裡與 plan_sha256 都會對不上。
        chain.last_sha256 = _sha256(_serialize(payload))
    return chain


# ---------------------------------------------------------------------------------------------------------- 筆記展開


def _lines_input(value: Any, label: str) -> list[tuple[int, int]]:
    ranges = value if isinstance(value, list) and value and all(isinstance(item, list) for item in value) else [value]
    if len(ranges) > LIMITS["line_ranges"]:
        raise _fail(f"{label}的行號範圍超過 {LIMITS['line_ranges']} 組")
    result = []
    for item in ranges:
        if (not isinstance(item, list) or len(item) != 2 or type(item[0]) is not int or type(item[1]) is not int
                or not 1 <= item[0] <= item[1]):
            raise _fail(f"{label}的 lines 要寫成 [起, 訖]（行號從 1 起算），或多組 [[起, 訖], …]")
        result.append((item[0], item[1]))
    return result


class _Sources:
    """本次筆記引用到的章節檔：每個檔案只讀一次，記下雜湊、行數與副本路徑。"""

    def __init__(self, root: Path, config: Any) -> None:
        self.root, self.config = root, config
        self.files: dict[str, dict[str, Any]] = {}

    def load(self, relative: Any, chapter: int, label: str) -> dict[str, Any]:
        path = _project_file(self.root, relative, label)
        normalized = Path(relative).as_posix()
        if normalized.casefold() == ROOT_DIR or normalized.casefold().startswith(ROOT_DIR + "/"):  # 不分大小寫的檔案系統也擋
            raise _fail(f"{label}不可指向連續性紀錄自己的資料夾", "CONTINUITY_SOURCE_INVALID")
        known = self.files.get(normalized)
        if known is not None:
            if known["chapter"] != chapter:
                raise _fail(f"同一個章節檔不能對應兩個章序：{shared._shown(normalized)}")
            return known
        if _protected(self.root, self.config, normalized):
            raise _fail(f"{label}在作者排除的來源內，不記錄：{shared._shown(normalized)}", "CONTINUITY_SOURCE_EXCLUDED")
        try:
            raw = _read_bounded(path, LIMITS["chapter_bytes"], label)
        except FileNotFoundError:
            raise _fail(f"找不到{label}：{shared._shown(normalized)}", "CONTINUITY_SOURCE_INVALID") from None
        except OSError:
            raise _fail(f"無法讀取{label}（路徑太長或沒有權限）：{shared._shown(normalized[:120])}", "CONTINUITY_SOURCE_INVALID") from None
        try:
            count = len(raw.decode("utf-8-sig").splitlines())
        except UnicodeError:
            raise _fail(f"{label}必須是 UTF-8 文字檔", "CONTINUITY_SOURCE_INVALID") from None
        checksum = _sha256(raw)
        entry = {"chapter": chapter, "path": normalized, "sha256": checksum, "evidence": f"{EVIDENCE_DIR}/{checksum}.md",
                 "bytes": len(raw), "lines": count, "raw": raw}
        self.files[normalized] = entry
        return entry

    def evidence(self, source: dict[str, Any], ranges: list[tuple[int, int]], label: str) -> list[dict[str, Any]]:
        refs = []
        for start, end in ranges:
            if end > source["lines"]:
                raise _fail(f"{label}的行號超出章節檔（共 {source['lines']} 行）")
            refs.append({"path": source["evidence"], "sha256": source["sha256"], "line_start": start, "line_end": end,
                         "chapter": source["chapter"]})
        return refs

    def public(self) -> list[dict[str, Any]]:
        return [{key: entry[key] for key in ("chapter", "path", "sha256", "evidence", "bytes")}
                for _name, entry in sorted(self.files.items())]


def _time_input(value: Any, label: str) -> tuple[int, str | None]:
    if isinstance(value, dict) and set(value) <= {"value", "label"} and "value" in value:
        moment, text = value["value"], value.get("label")
    else:
        moment, text = value, None
    if not _natural(moment, LIMITS["story_time"]):
        raise _fail(f"{label}必須是非負整數（只比先後的邏輯時鐘）")
    return moment, (_text(text, f"{label}的 label", limit=80) if text is not None else None)


def _default_time(chain: Chain, chapter: int) -> tuple[int, str]:
    """筆記沒寫故事時間時的預設值與它的由來（預覽會告訴作者）。"""
    same = [row["story_time"] for row in chain.entries.values() if row["at_chapter"] == chapter]
    if same:
        return max(same), "和這一章先前的紀錄相同"
    before = [row["story_time"] for row in chain.entries.values() if row["at_chapter"] < chapter]
    after = [row["story_time"] for row in chain.entries.values() if row["at_chapter"] > chapter]
    if not after:
        return (max(before) + DEFAULT_TIME_STEP if before else DEFAULT_TIME_STEP), "排在目前所有紀錄之後"
    low, high = (max(before) if before else 0), min(after)
    return (low + (high - low) // 2 if high > low else low), "排在前後章節的紀錄之間"


def _expand(root: Path, config: Any, chain: Chain, notes: Any) -> dict[str, Any]:
    """把筆記展開成一筆差量（rows、retract、sources、time_labels、origins、notes）；不寫入任何檔案。"""
    if not isinstance(notes, dict) or not set(notes) <= _NOTES_KEYS or not {"schema_version", "chapter", "chapter_file", "records"} <= set(notes):
        raise _fail("筆記的欄位不符：需要 schema_version、chapter、chapter_file、records，可另給 story_time、time_labels、due_horizon")
    if type(notes["schema_version"]) is not int or notes["schema_version"] != SCHEMA_VERSION:
        raise _fail(f"筆記的 schema_version 必須是 {SCHEMA_VERSION}")
    chapter = notes["chapter"]
    if not _natural(chapter, LIMITS["chapter"]):
        raise _fail("筆記的 chapter（章序）必須是非負整數")
    records = notes["records"]
    if not isinstance(records, list) or not 1 <= len(records) <= LIMITS["records"]:
        raise _fail(f"每次要記 1 到 {LIMITS['records']} 筆")
    horizon = notes.get("due_horizon", DEFAULT_DUE_HORIZON)
    if type(horizon) is not int or not 1 <= horizon <= LIMITS["chapter"]:
        raise _fail("due_horizon（待交代事項的預設期限，以章計）必須是正整數")
    sequence = chain.sequence + 1
    if sequence > LIMITS["sequence"]:
        raise _fail("紀錄筆數已達上限", "CONTINUITY_CONFLICT")
    sources = _Sources(root, config)
    hidden = _hidden(root, config, chain)
    main_source = sources.load(notes["chapter_file"], chapter, "chapter_file（章節檔）")
    defaults: dict[str, Any] = {}
    labels: dict[int, str] = {}
    if "story_time" in notes:
        default_time, label = _time_input(notes["story_time"], "story_time（故事時間）")
        if label is not None:
            labels[default_time] = label
    else:
        default_time, how = _default_time(chain, chapter)
        if default_time > LIMITS["story_time"]:
            raise _fail(f"故事時間已經用到上限（{LIMITS['story_time']}），系統無法再自動往後排；請在筆記裡寫明 story_time")
        defaults["story_time"], defaults["story_time_how"] = default_time, how
    extra = notes.get("time_labels", [])
    if not isinstance(extra, list) or len(extra) > LIMITS["labels"]:
        raise _fail("time_labels 必須是陣列")
    for item in extra:
        if not isinstance(item, dict) or set(item) != {"time", "label"}:
            raise _fail("time_labels 每一項要有 time 與 label")
        moment, _unused = _time_input(item["time"], "time_labels 的 time")
        labels[moment] = _text(item["label"], "time_labels 的 label", limit=80)

    # 第一輪：決定每一筆的識別，讓筆記內可以用順序互相引用。
    plain_ids: dict[int, tuple[str, str]] = {}
    for index, item in enumerate(records, start=1):
        if not isinstance(item, dict):
            raise _fail(f"第 {index} 筆不是物件")
        macros = [name for name in _MACRO_KEYS if name in item]
        if len(macros) > 1 or (macros and "kind" in item):
            raise _fail(f"第 {index} 筆只能是一般紀錄，或 resolve／cancel／extend／retract 其中一種")
        if macros:
            continue
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in FIELDS:
            raise _fail(f"第 {index} 筆的 kind 不是可用的型別：{'、'.join(FIELDS)}")
        rid = item.get("id", f"r{sequence:04d}-{index:02d}")
        if not isinstance(rid, str) or _ID_RE.fullmatch(rid) is None:
            raise _fail(f"第 {index} 筆的 id 只能用英數字、底線與連字號（1 到 80 字）；不想取名可以省略")
        plain_ids[index] = (kind, rid)

    def resolve_reference(value: Any, field: str, index: int) -> Any:
        if type(value) is int:
            target = plain_ids.get(value)
            if target is None or target[0] != _REF_KIND[field]:
                raise _fail(f"第 {index} 筆的 {field} 指向第 {value} 筆，但那一筆不是{_KIND_LABEL[_REF_KIND[field]]}紀錄")
            return target[1]
        prefix = _REF_KIND[field] + "/"
        if isinstance(value, str) and value.startswith(prefix):
            return value[len(prefix):]  # 輸出裡的識別寫成「種類/識別」，照抄也可以
        return value

    rows: list[dict[str, Any]] = []
    origins: dict[str, str] = {}
    retract: list[str] = []
    reasons: list[dict[str, Any]] = []
    working = dict(chain.entries)

    def add_row(row: dict[str, Any], origin: str) -> None:
        rows.append(row)
        working[(row["kind"], row["id"])] = row
        origins[_key(row["kind"], row["id"])] = origin

    def common(item: dict[str, Any], index: int, allowed: set[str]) -> tuple[int, list[dict[str, Any]], str]:
        unknown = set(item) - allowed - {"story_time", "lines", "origin", "chapter_file", "source_chapter"}
        if unknown:
            raise _fail(f"第 {index} 筆有不認得的欄位：{'、'.join(sorted(unknown))}")
        moment = default_time
        if "story_time" in item:
            moment, label = _time_input(item["story_time"], f"第 {index} 筆的 story_time")
            if label is not None:
                labels[moment] = label
        origin = item.get("origin", "assistant")
        if origin not in ORIGINS:
            raise _fail(f"第 {index} 筆的 origin 只能是 assistant（助理從正文整理）或 author（作者自己說的）")
        source = main_source
        if "chapter_file" in item:
            if "source_chapter" not in item:
                raise _fail(f"第 {index} 筆給了 chapter_file 就要一併給 source_chapter（那個檔案是第幾章）")
            source_chapter = item["source_chapter"]
            if not _natural(source_chapter, LIMITS["chapter"]) or source_chapter > chapter:
                raise _fail(f"第 {index} 筆的 source_chapter 不可晚於本次的章序")
            source = sources.load(item["chapter_file"], source_chapter, f"第 {index} 筆的 chapter_file")
        elif "source_chapter" in item:
            raise _fail(f"第 {index} 筆給了 source_chapter 就要一併給 chapter_file")
        if "lines" not in item:
            raise _fail(f"第 {index} 筆缺少 lines（章節檔裡的行號）")
        return moment, sources.evidence(source, _lines_input(item["lines"], f"第 {index} 筆"), f"第 {index} 筆"), origin

    def live_promise(reference: Any, index: int) -> dict[str, Any]:
        if not isinstance(reference, str):
            raise _fail(f"第 {index} 筆要寫明待交代事項的識別")
        rid = reference.partition("/")[2] if reference.startswith("promise/") else reference
        row = working.get(("promise", rid))
        if row is None:
            raise _fail(f"第 {index} 筆指的待交代事項不存在或已撤回：{shared._shown(reference)}", "CONTINUITY_CONFLICT")
        if row["status"] != "open":
            raise _fail(f"第 {index} 筆指的待交代事項已經是「{_STATUS_LABEL[row['status']]}」：{shared._shown(reference)}", "CONTINUITY_CONFLICT")
        if ("promise", rid) in hidden:
            raise _fail(f"第 {index} 筆指的待交代事項出自作者已排除的來源，不能回收、放棄或延後（那會把它的內容帶進新的紀錄）；"
                        f"不再需要它時請用撤回：{shared._shown(reference)}", "CONTINUITY_SOURCE_EXCLUDED")
        return row

    for index, item in enumerate(records, start=1):
        if "retract" in item:
            if set(item) != {"retract", "reason"} or not isinstance(item["retract"], list) or not 1 <= len(item["retract"]) <= LIMITS["retract"]:
                raise _fail(f"第 {index} 筆的撤回要寫成 {{\"retract\": [識別…], \"reason\": 原因}}，不帶其他欄位（撤回不寫 lines）")
            reason = _text(item["reason"], f"第 {index} 筆的 reason")
            for reference in item["retract"]:
                target = _find_identity(working, reference, index)
                working.pop(target)
                retract.append(_key(*target))
            reasons.append({"action": "retract", "ids": [str(value) for value in item["retract"]], "reason": reason})
            continue
        if "cancel" in item or "extend" in item:
            action = "cancel" if "cancel" in item else "extend"
            unknown = set(item) - {action, "reason", "due_chapter", "story_time", "origin"}
            if unknown:
                raise _fail(f"第 {index} 筆有不能用在這裡的欄位：{'、'.join(sorted(unknown))}（放棄與延後沿用原來的出處，不寫 lines）")
            if (action == "extend") != ("due_chapter" in item) or (action == "cancel" and "reason" not in item):
                raise _fail(f"第 {index} 筆：放棄寫成 {{\"cancel\": 識別, \"reason\": 原因}}，延後寫成 {{\"extend\": 識別, \"due_chapter\": 章序}}")
            reason = _text(item["reason"], f"第 {index} 筆的 reason") if action == "cancel" or "reason" in item else None
            if action == "extend" and not _natural(item["due_chapter"], LIMITS["chapter"]):
                raise _fail(f"第 {index} 筆的 due_chapter 必須是非負整數")
            old = live_promise(item[action], index)
            moment = default_time
            if "story_time" in item:
                moment, _label = _time_input(item["story_time"], f"第 {index} 筆的 story_time")
            origin = item.get("origin", "author")
            if origin not in ORIGINS:
                raise _fail(f"第 {index} 筆的 origin 只能是 assistant 或 author")
            row = deepcopy(old)
            row["at_chapter"], row["story_time"] = chapter, max(moment, old["story_time"])
            if action == "cancel":
                row["status"] = "cancelled"
                reasons.append({"action": "cancel", "ids": [_key("promise", old["id"])], "reason": reason})
            else:
                if item["due_chapter"] < chapter:
                    raise _fail(f"第 {index} 筆的 due_chapter 不可早於本次的章序")
                row["due_chapter"] = item["due_chapter"]
                reasons.append({"action": "extend", "ids": [_key("promise", old["id"])], "reason": reason})
            add_row(row, origin)
            continue
        if "resolve" in item:
            fields = ("actor", "goal", "stakes", "choice", "cost")
            moment, evidence, origin = common(item, index, {"resolve", "cause_ids", *fields})
            old = live_promise(item["resolve"], index)
            values = {field: _text(item.get(field), f"第 {index} 筆的 {field}（正文沒寫明時填「{UNSTATED}」）") for field in fields}
            causes = item.get("cause_ids", [])
            if not isinstance(causes, list) or not all(isinstance(value, str) and value.strip() for value in causes):
                raise _fail(f"第 {index} 筆的 cause_ids 必須是場景識別的陣列")
            moment = max(moment, old["story_time"])
            base = {"at_chapter": chapter, "story_time": moment, "evidence": evidence}
            desire_id, scene_id = f"r{sequence:04d}-{index:02d}d", f"r{sequence:04d}-{index:02d}s"
            add_row({"kind": "desire", "id": desire_id, "actor": values["actor"], "goal": values["goal"],
                     "stakes": values["stakes"], **deepcopy(base)}, origin)
            add_row({"kind": "scene", "id": scene_id, "actor": values["actor"], "desire_id": desire_id,
                     "choice": values["choice"], "cost": values["cost"], "cause_ids": list(causes), **deepcopy(base)}, origin)
            resolved = deepcopy(old)
            resolved.update({"at_chapter": chapter, "story_time": moment, "status": "resolved", "payoff_scene_id": scene_id,
                             "evidence": deepcopy(evidence)})
            add_row(resolved, origin)
            for (kind, _rid), linked in sorted(chain.entries.items()):
                if (kind == "foreshadowing" and linked["promise_id"] == old["id"] and linked["status"] == "open"
                        and (kind, _rid) in working and (kind, _rid) not in hidden):
                    closed = deepcopy(linked)
                    closed.update({"at_chapter": chapter, "story_time": max(moment, linked["story_time"]), "status": "resolved",
                                   "payoff_scene_id": scene_id, "evidence": deepcopy(evidence)})
                    add_row(closed, origin)
            reasons.append({"action": "resolve", "ids": [_key("promise", old["id"])], "reason": None})
            continue
        kind, rid = plain_ids[index]
        moment, evidence, origin = common(item, index, {"kind", "id", *FIELDS[kind][1]})
        row: dict[str, Any] = {"kind": kind, "id": rid, "at_chapter": chapter, "story_time": moment, "evidence": evidence}
        for field in sorted(FIELDS[kind][1]):
            value = item.get(field)
            if field in _REF_KIND and field != "payoff_scene_id" and field not in item:
                raise _fail(f"第 {index} 筆缺少 {field}（指向另一筆紀錄：寫它是這份筆記的第幾筆，或它的識別）")
            if field == "confidence" and (not isinstance(value, str) or value not in _CONFIDENCE_LABEL):
                raise _fail(f"第 {index} 筆的 confidence 只能是 certain（確信）、uncertain（不確定）或 doubted（懷疑）")
            if field == "status" and field in item and (not isinstance(value, str) or value not in _STATUS_LABEL):
                raise _fail(f"第 {index} 筆的 status 只能是 open、resolved 或 cancelled")
            if field == "due_chapter" and field in item and (not _natural(value, LIMITS["chapter"]) or value < chapter and item.get("status", "open") == "open"):
                raise _fail(f"第 {index} 筆的 due_chapter 必須是不早於本次章序的整數")
            if field in _REF_KIND:
                value = resolve_reference(value, field, index)
                if value is not None and not isinstance(value, str):
                    raise _fail(f"第 {index} 筆的 {field} 要寫第幾筆（整數）或識別（文字）")
            if kind == "promise" and field == "due_chapter" and field not in item:
                value = chapter + horizon
                defaults.setdefault("due_chapter", {})[rid] = value
            elif kind in UPDATABLE and field == "status" and field not in item:
                value = "open"
            elif field == "payoff_scene_id" and field not in item:
                value = None
            elif field == "cause_ids":
                value = [] if field not in item else [resolve_reference(entry, "scene_id", index) for entry in value] if isinstance(value, list) else value
            elif field in ("due_chapter", "payoff_scene_id", "status", "confidence"):
                pass  # 列舉、數字與可為空的參照由共用驗證器檢查
            elif field not in _REF_KIND or isinstance(value, str):
                value = _text(value, f"第 {index} 筆的 {field}")
            row[field] = value
        add_row(row, origin)

    if not rows and not retract:
        raise _fail("筆記沒有可記錄的內容")
    return {"sequence": sequence, "chapter": chapter, "rows": rows, "retract": retract, "origins": origins, "hidden": hidden,
            "hidden_labels": _hidden_labels(chain, _protected_paths(root, config, chain)),
            "items": len(records),
            "sources": sources, "time_labels": [{"time": moment, "label": labels[moment]} for moment in sorted(labels)],
            "notes": reasons, "defaults": defaults}


def _find_identity(entries: dict[tuple[str, str], dict[str, Any]], reference: Any, index: int) -> tuple[str, str]:
    if not isinstance(reference, str) or not reference.strip():
        raise _fail(f"第 {index} 筆要撤回的識別格式不正確")
    kind, separator, rid = reference.partition("/")
    if separator and (kind, rid) in entries:
        return (kind, rid)
    matches = [identity for identity in entries if identity[1] == reference]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise _fail(f"第 {index} 筆要撤回的紀錄不存在或已撤回：{shared._shown(reference)}", "CONTINUITY_CONFLICT")
    raise _fail(f"第 {index} 筆要撤回的識別有多筆同名紀錄，請寫成「型別/識別」：{shared._shown(reference)}")


# ---------------------------------------------------------------------------------------------------------- 說明文字


def _lines_text(row: dict[str, Any]) -> str:
    """行號的白話寫法；出處不在這筆紀錄自己的那一章時（引用較早章節，或沿用原出處的延後、放棄）寫明是第幾章。"""
    parts = []
    for ref in row["evidence"]:
        span = f"第 {ref['line_start']} 行" if ref["line_start"] == ref["line_end"] else f"第 {ref['line_start']}–{ref['line_end']} 行"
        parts.append(span if ref["chapter"] == row["at_chapter"] else f"第 {ref['chapter']} 章{span}")
    return "、".join(parts)


def describe(row: dict[str, Any], entries: dict[tuple[str, str], dict[str, Any]]) -> str:
    """一筆紀錄的白話說明，給助理轉述；找不到被引用的紀錄時照實寫出識別。"""
    kind = row["kind"]

    def fact(rid: Any) -> str:
        target = entries.get(("world_fact", rid))
        return f"{target['subject']}／{target['predicate']}＝{target['value']}" if target else f"（紀錄 {rid}）"

    if kind == "world_fact":
        return f"{row['subject']}／{row['predicate']}＝{row['value']}"
    if kind == "knowledge":
        return f"{row['actor']} 知道：{fact(row['fact_id'])}"
    if kind == "reader_info":
        return f"讀者已經知道：{fact(row['fact_id'])}"
    if kind == "belief":
        return f"{row['actor']} 認為：{row['proposition']}→{row['value']}（{_CONFIDENCE_LABEL.get(row['confidence'], row['confidence'])}）"
    if kind == "utterance":
        return f"{row['actor']} 對 {row['audience']} 說：{row['proposition']}→{row['value']}"
    if kind == "pending":
        return f"{row['proposition']}（{row['reason']}）"
    if kind == "desire":
        return f"{row['actor']} 想要：{row['goal']}（賭注：{row['stakes']}）"
    if kind == "scene":
        return f"{row['actor']} 選擇：{row['choice']}（代價：{row['cost']}）"
    if kind == "timeline":
        return f"場景 {row['scene_id']} 的時間"
    if kind == "promise":
        tail = f"預計第 {row['due_chapter']} 章前交代" if row["status"] == "open" else _STATUS_LABEL.get(row["status"], row["status"])
        return f"{row['commitment']}（{tail}）"
    promise = entries.get(("promise", row["promise_id"]))
    return f"伏筆，對應「{promise['commitment'] if promise else '紀錄 ' + row['promise_id']}」（{_STATUS_LABEL.get(row['status'], row['status'])}）"


def _evidence_file(chain: Chain, ref: dict[str, Any]) -> str | None:
    """這個出處指的是哪個章節檔。內容完全相同的幾個檔案共用一份留底，所以要再看章序：取記成那一章的那個檔案。"""
    candidates = sorted(chain.source_paths.get(ref["path"], ()))
    same_chapter = [path for path in candidates if chain.path_chapter.get(path) == ref["chapter"]]
    return (same_chapter or candidates or [None])[0]


def _public_row(row: dict[str, Any], chain_like: Chain | None, entries: dict[tuple[str, str], dict[str, Any]], *,
                labels: dict[int, str], paths: dict[str, str] | None = None) -> dict[str, Any]:
    reference = _key(row["kind"], row["id"])
    item = {"id": reference, "kind": row["kind"], "label": _KIND_LABEL[row["kind"]], "text": describe(row, entries),
            "chapter": row["at_chapter"], "story_time": row["story_time"], "lines": _lines_text(row)}
    known = dict(paths or {})
    located = ((_evidence_file(chain_like, ref) if chain_like is not None else None) or known.get(ref["path"]) for ref in row["evidence"])
    files = sorted({path for path in located if path})
    if files:
        item["files"] = files  # 行號所指的章節檔（記錄當時的路徑）
    if row["story_time"] in labels:
        item["time_label"] = labels[row["story_time"]]
    if chain_like is not None and reference in chain_like.origins:
        item["origin"] = chain_like.origins[reference]
    return item


def _open_items(entries: dict[tuple[str, str], dict[str, Any]], *, at_chapter: int,
                first: dict[tuple[str, str], dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]]:
    """還沒回收的待交代事項與伏筆：overdue 是預計章數已過的，open 是還沒到期的（兩者不重疊）。"""
    opened, overdue = [], []
    for (kind, rid), row in sorted(entries.items()):
        if kind not in UPDATABLE or row["status"] != "open":
            continue
        promise = row if kind == "promise" else entries.get(("promise", row["promise_id"]))
        due = promise["due_chapter"] if promise else None
        origin_row = (first or {}).get((kind, rid), row)  # 延後過的事項：開啟的章序看第一版
        item = {"id": _key(kind, rid), "kind": kind, "text": describe(row, entries), "opened_chapter": origin_row["at_chapter"],
                "due_chapter": due}
        if type(due) is int and due < at_chapter:
            overdue.append(item)
        else:
            opened.append(item)
    return {"open": opened, "overdue": overdue}


def _bounded_open(lists: dict[str, list[dict[str, Any]]], *, at_chapter: int) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int], dict[str, int]]:
    """每一類最多列 brief_open_items 筆，到期章序離 at_chapter 最近的優先；回傳（清單、總數、省略數），省略的不會無聲消失。"""
    limit = LIMITS["brief_open_items"]
    nearest = lambda item: (abs((item["due_chapter"] if type(item["due_chapter"]) is int else at_chapter) - at_chapter), item["id"])  # noqa: E731
    ordered = {name: sorted(items, key=nearest) for name, items in lists.items()}
    counts = {name: len(items) for name, items in ordered.items()}
    return ({name: items[:limit] for name, items in ordered.items()}, counts,
            {name: max(0, count - limit) for name, count in counts.items()})


def _fold(name: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", name).casefold() if not char.isspace())


def _grams(text: str) -> set[str]:
    """比對用的字元二元組：去掉空白與標點、不分全半形與大小寫。中文沒有空格分詞，用相鄰兩個字當單位最穩定。"""
    cleaned = "".join(char for char in _fold(text) if unicodedata.category(char)[0] in "LN")
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[index:index + 2] for index in range(len(cleaned) - 1)}


def _row_names(row: dict[str, Any], entries: dict[tuple[str, str], dict[str, Any]]) -> list[str]:
    """一筆紀錄牽涉到的名字：人物、對象、事實的主題（知情與讀者已知則看它指的那個事實）。"""
    names = [row[field] for field in ("actor", "audience", "subject") if isinstance(row.get(field), str)]
    if row["kind"] in ("knowledge", "reader_info"):
        fact = entries.get(("world_fact", row["fact_id"]))
        if fact is not None:
            names.append(fact["subject"])
    return names


# 怎樣才算真的和構想對上（strong）：對到一個不常見的名字，或共有的用字加起來夠稀有。
# 只對到到處都有的名字或用字（長篇裡的主角、「的時候」）不算，否則每一章都會被建議重讀。
_DISTINCT_NAME = 0.5  # 名字的稀有度到這裡才算不常見（大約是：出現的筆數不超過候選筆數的平方根）
_DISTINCT_TEXT = 1.0  # 共有用字的稀有度合計


def _rank_by_focus(rows: list[dict[str, Any]], texts: dict[tuple[str, str], str], entries: dict[tuple[str, str], dict[str, Any]], *,
                   focus: str, target_chapter: int) -> dict[tuple[str, str], dict[str, Any]]:
    """每一筆紀錄和這一場的構想有多相關：名字出現在構想裡最重，其次是文字重疊，最後才是遠近。

    全部是字面比對，不懂語意。越少見的名字與字詞越有分量：長篇裡主角幾乎每一筆都有，光憑主角的名字分不出哪一筆要緊。
    """
    folded, focus_grams = _fold(focus), _grams(focus)
    row_grams: dict[tuple[str, str], set[str]] = {}
    row_names: dict[tuple[str, str], set[str]] = {}
    seen: dict[str, int] = {}
    for row in rows:
        identity = (row["kind"], row["id"])
        row_grams[identity] = _grams(texts[identity])
        row_names[identity] = {name for name in _row_names(row, entries) if len(_fold(name)) >= 2 and _fold(name) in folded}
        for token in (*(row_grams[identity] & focus_grams), *(f"name:{name}" for name in row_names[identity])):
            seen[token] = seen.get(token, 0) + 1
    scale = math.log1p(len(rows)) or 1.0
    weight = {token: math.log1p(len(rows) / count) / scale for token, count in seen.items()}  # 只出現一次的是 1，到處都有的趨近 0
    scores = {}
    for row in rows:
        identity = (row["kind"], row["id"])
        grams, names = row_grams[identity], row_names[identity]
        shared = grams & focus_grams
        overlap = sum(weight[gram] for gram in shared) / (max(len(grams), 8) / 8) ** 0.5
        recency = 0.5 / (1.0 + max(0, target_chapter - row["at_chapter"]) / 20.0)  # 遠近只在其他條件差不多時才分得出高下
        strong = (any(weight[f"name:{name}"] >= _DISTINCT_NAME for name in names)
                  or sum(weight[gram] for gram in shared) >= _DISTINCT_TEXT)
        scores[identity] = {"score": round(3.0 * sum(weight[f"name:{name}"] for name in names) + 2.0 * overlap + recency, 4),
                            "matched_names": sorted(names), "shared_terms": len(shared), "strong": strong}
    return scores


def _actors(entries: dict[tuple[str, str], dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for row in entries.values():
        for field in ("actor", "audience"):
            if isinstance(row.get(field), str):
                names.add(row[field])
    return names


def _name_notices(before: set[str], after: set[str]) -> tuple[list[str], list[dict[str, str]]]:
    new = sorted(after - before)
    similar = []
    for name in new:
        for known in sorted(after - {name}):
            a, b = _fold(name), _fold(known)
            if a and b and (a == b or (min(len(a), len(b)) >= 2 and (a in b or b in a))):
                similar.append({"name": name, "similar_to": known})
                break
    return new, similar


# ---------------------------------------------------------------------------------------------------------- 預覽與寫入


def _load_notes(path: Any) -> tuple[Any, str]:
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        raise _fail("缺少 --input（筆記檔）")
    try:
        raw = _read_bounded(Path(path), LIMITS["notes_bytes"], "筆記檔")
    except FileNotFoundError:
        raise _fail("找不到筆記檔") from None
    try:
        notes = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=shared._unique_object)
    except StudioCoreError:
        raise
    except (UnicodeError, ValueError):
        raise _fail("筆記檔不是有效的 UTF-8 JSON") from None
    try:
        return notes, _digest(notes)
    except UnicodeEncodeError:
        raise _fail("筆記裡有無法以 UTF-8 表示的字元（例如寫了一半的表情符號編碼）；請改正後重試") from None


def _plan(root: Path, notes: Any, notes_sha256: str) -> dict[str, Any]:
    config = read_project_config(root)
    chain = read_chain(root)
    for earlier in chain.records:
        # 自動編號的紀錄再記一次會變成內容相同的另一筆；那一次的紀錄已經全部撤回，或筆記只有延後、放棄這類動作時不算重複
        prefix = f"r{earlier['sequence']:04d}-"
        if earlier["notes_sha256"] == notes_sha256 and any(
                row["id"].startswith(prefix) and (row["kind"], row["id"]) in chain.entries for row in earlier["rows"]):
            raise _fail(f"這份筆記已經在第 {earlier['sequence']} 次記錄時記過了（第 {earlier['chapter']} 章）；再記一次只會產生重複的紀錄。"
                        "要補記新的內容，請另外寫一份只含新內容的筆記", "CONTINUITY_CONFLICT")
    expanded = _expand(root, config, chain, notes)
    candidate = deepcopy(chain)
    apply_delta(candidate, expanded["chapter"], expanded["rows"], expanded["retract"], sequence=expanded["sequence"])
    payload = {
        "schema_version": SCHEMA_VERSION, "kind": RECORD_KIND, "sequence": expanded["sequence"],
        "previous_sha256": chain.last_sha256, "chapter": expanded["chapter"], "sources": expanded["sources"].public(),
        "time_labels": expanded["time_labels"], "rows": expanded["rows"], "origins": expanded["origins"],
        "retract": expanded["retract"], "notes": expanded["notes"],
    }
    payload["plan_sha256"] = _plan_digest(payload)
    # 寫入時還會加上作者確認的定位等幾個欄位；留 8 KiB 的餘裕，讓預覽通過的計畫寫入時不會才發現太大
    if len(_serialize(payload)) + 8192 > LIMITS["record_bytes"]:
        raise _fail(f"這次要寫入的紀錄太大（展開後有 {len(payload['rows'])} 筆，超過單一紀錄檔的上限）；請分成幾份筆記，"
                    "或先把連到同一件待交代事項的伏筆分批處理")
    return {"chain": chain, "candidate": candidate, "payload": payload, "expanded": expanded}


def _still_hidden(expanded: dict[str, Any]) -> set[tuple[str, str]]:
    """這次寫入之後仍然不顯示的紀錄：出自排除來源、而且沒有被這次的新紀錄（新出處）取代的。"""
    return expanded["hidden"] - {(row["kind"], row["id"]) for row in expanded["rows"]}


def _notices(plan: dict[str, Any]) -> list[dict[str, str]]:
    chain, candidate, expanded = plan["chain"], plan["candidate"], plan["expanded"]
    notices: list[dict[str, str]] = []
    chapter = expanded["chapter"]
    if chain.latest_chapter is not None and chapter > chain.latest_chapter + 1:
        notices.append({"code": "CHAPTERS_SKIPPED", "message": (
            f"目前記到第 {chain.latest_chapter} 章，這次記的是第 {chapter} 章；中間的章節之後仍可補記。")})
    if chapter in chain.recorded_chapters:
        notices.append({"code": "SAME_CHAPTER_AGAIN", "message": f"第 {chapter} 章已經記過，這次是補記。"})
    elif chain.latest_chapter is not None and chapter < chain.latest_chapter:
        notices.append({"code": "EARLIER_CHAPTER", "message": (
            f"目前已經記到第 {chain.latest_chapter} 章，這次是回頭補記第 {chapter} 章。")})
    if expanded["items"] > LIMITS["suggested_items"]:
        notices.append({"code": "MANY_ITEMS", "message": (
            f"這次整理了 {expanded['items']} 筆，比建議的 {LIMITS['suggested_items']} 筆多。清單是給作者看的，太長就沒有人讀："
            "只留之後的章節可能寫錯或需要呼應的事，其餘先刪掉再給作者看。")})
    if "story_time" in expanded["defaults"]:
        notices.append({"code": "STORY_TIME_DEFAULTED", "message": (
            f"筆記沒有寫故事時間，系統用 {expanded['defaults']['story_time']}（{expanded['defaults']['story_time_how']}）。"
            "這一章若是倒敘或回憶，請在筆記裡寫明。")})
    for rid, due in sorted(expanded["defaults"].get("due_chapter", {}).items()):
        notices.append({"code": "DUE_CHAPTER_DEFAULTED", "message": f"待交代事項 {rid} 沒有寫期限，預設在第 {due} 章前交代。"})
    for label in expanded["time_labels"]:
        known = chain.time_labels.get(label["time"])
        if known is not None and known != label["label"]:
            before_text = "另一個說法" if label["time"] in expanded["hidden_labels"] else f"「{known}」"
            notices.append({"code": "TIME_LABEL_CHANGED", "message": f"故事時間 {label['time']} 原本的說法是{before_text}，這次改成「{label['label']}」。"})
    hidden = expanded["hidden"]
    shown = {identity: row for identity, row in candidate.entries.items() if identity not in _still_hidden(expanded)}
    subjects: dict[tuple[str, str], dict[str, Any]] = {}
    for identity, row in candidate.entries.items():  # 這次撤回的不算：撤回後重記就是更正，不必再提醒
        if row["kind"] == "world_fact" and identity not in hidden and identity in chain.entries:
            key = (row["subject"], row["predicate"])
            if key not in subjects or row["story_time"] > subjects[key]["story_time"]:
                subjects[key] = row
    for row in expanded["rows"]:
        if row["kind"] == "world_fact":
            earlier = subjects.get((row["subject"], row["predicate"]))
            if earlier is not None and earlier["value"] != row["value"]:
                when = "之後" if row["story_time"] > earlier["story_time"] else "之前（倒敘）"  # 時間相同的兩種說法在驗證時就被拒絕
                notices.append({"code": "FACT_CHANGED", "message": (
                    f"「{row['subject']}／{row['predicate']}」先前記的是「{earlier['value']}」（{_key('world_fact', earlier['id'])}），"
                    f"這次記的是「{row['value']}」，故事時間{when}。如果是原本記錯，請把原來那一筆撤回。")})
    following = max(chapter, chain.latest_chapter or 0) + 1
    overdue, counts, _omitted = _bounded_open({"overdue": _open_items(shown, at_chapter=following)["overdue"]}, at_chapter=following)
    for item in overdue["overdue"][:LIMITS["overdue_notices"]]:
        notices.append({"code": "ITEM_OVERDUE", "message": f"已過期限仍未交代：{item['text']}（{item['id']}）"})
    if counts["overdue"] > LIMITS["overdue_notices"]:
        notices.append({"code": "ITEM_OVERDUE_MORE", "message": (
            f"已過期限仍未交代的共有 {counts['overdue']} 項，這裡只列出最近到期的 {LIMITS['overdue_notices']} 項；"
            "完整清單用 continuity-status 查看，確定不交代的可以用「放棄」結掉。")})
    return notices


def _public(plan: dict[str, Any], *, mode: str, notes_sha256: str) -> dict[str, Any]:
    chain, candidate, payload, expanded = plan["chain"], plan["candidate"], plan["payload"], plan["expanded"]
    labels = {moment: label for moment, label in chain.time_labels.items() if moment not in expanded["hidden_labels"]}
    labels.update({item["time"]: item["label"] for item in expanded["time_labels"]})
    hidden = expanded["hidden"]
    shown = {identity: row for identity, row in candidate.entries.items() if identity not in _still_hidden(expanded)}
    before = {identity: row for identity, row in chain.entries.items() if identity not in hidden}
    groups: dict[str, list[dict[str, Any]]] = {}
    paths = {evidence: source["path"] for evidence, source in chain.sources.items()}
    paths.update({source["evidence"]: source["path"] for source in payload["sources"]})
    for row in expanded["rows"]:
        item = _public_row(row, None, shown, labels=labels, paths=paths)
        item["origin"] = expanded["origins"][item["id"]]
        groups.setdefault(row["kind"], []).append(item)
    new_actors, similar = _name_notices(_actors(before), _actors(shown))
    following = max(payload["chapter"], chain.latest_chapter or 0) + 1
    open_after, open_counts, open_omitted = _bounded_open(_open_items(shown, at_chapter=following, first=candidate.first),
                                                          at_chapter=following)
    return {
        "command": "continuity-record", "mode": mode, "authority": AUTHORITY, "decision_evidence": DECISION_EVIDENCE,
        "sequence": payload["sequence"], "chapter": payload["chapter"], "plan_sha256": payload["plan_sha256"],
        "notes_sha256": notes_sha256,
        "sources": [{key: source[key] for key in ("chapter", "path", "sha256")} for source in payload["sources"]],
        "summary": [{"kind": kind, "label": _KIND_LABEL[kind], "items": groups[kind]} for kind in _GROUP_ORDER if kind in groups],
        "retract": [{"id": reference, "chapter": chain.entries[tuple(reference.split("/", 1))]["at_chapter"],
                     "story_time": chain.entries[tuple(reference.split("/", 1))]["story_time"],
                     "text": (WITHHELD_TEXT if tuple(reference.split("/", 1)) in hidden
                              else describe(chain.entries[tuple(reference.split("/", 1))], before))}
                    for reference in payload["retract"]],
        "actions": payload["notes"],
        # items 是筆記裡寫了幾項；records 是實際寫入的紀錄筆數（回收會多產生兩筆，也包含被更新的待交代事項與伏筆）
        "counts": {"items": expanded["items"], "records": len(payload["rows"]), "retracted": len(payload["retract"]),
                   "total_after": len(candidate.entries)},
        "new_actors": new_actors, "similar_names": similar, "notices": _notices(plan),
        "open_after": open_after, "open_after_counts": open_counts, "open_after_omitted": open_omitted,
        "withheld_excluded": len(hidden),
        "notes": [NOT_CANON_NOTE, SEMANTIC_NOTE],
    }


def _publish(directory: Path, name: str, raw: bytes, conflict: str) -> None:
    shared._publish_receipt(directory, name, raw, label="continuity-record",
                            conflict=_fail(conflict, "CONTINUITY_PLAN_CHANGED"), io_code="CONTINUITY_IO")


def _ensure_directory(root: Path, relative: str) -> Path:
    return shared._ensure_receipt_directory(root, relative, "CONTINUITY_CHAIN_INVALID")


def _publish_evidence(root: Path, source: dict[str, Any]) -> bool:
    """公開出處副本；已有相同雜湊的副本就沿用。回傳是否新建。"""
    directory = _ensure_directory(root, EVIDENCE_DIR)
    name = f"{source['sha256']}.md"
    target = directory / name
    try:
        existing = _read_bounded(target, LIMITS["chapter_bytes"], "出處副本")
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if _sha256(existing) != source["sha256"]:
            raise _fail(f"既有的出處副本內容與檔名不符：{name}；未寫入", "CONTINUITY_EVIDENCE_INVALID")
        return False
    _publish(directory, name, source["raw"], f"出處副本 {name} 在寫入期間出現；請重新預覽")
    return True


@_contained
def record(project: Any, *, input_path: Any, write: Any = False, source_ref: Any = None, expected_plan_sha256: Any = None) -> dict[str, Any]:
    """預覽或寫入一次連續性紀錄。預覽不寫入任何檔案、不取得鎖。"""
    root = _project_root(project)
    notes, notes_sha256 = _load_notes(input_path)
    if write is not True:
        if write not in (False, None):
            raise _fail("--write 必須是布林值")
        if source_ref is not None or expected_plan_sha256 is not None:
            raise _fail("--source-ref 與 --expected-plan-sha256 只在加上 --write 時使用")
        plan = _plan(root, notes, notes_sha256)
        result = _public(plan, mode="preview", notes_sha256=notes_sha256)
        result["write_possible"] = True
        result["project_write_lock_present"] = shared._write_lock_present(root)
        result["next_step"] = ("把 summary、notices 與 open_after 用白話說給作者聽，作者同意後以同一份筆記加上 --write、--source-ref"
                               "（作者確認的定位）與 --expected-plan-sha256 寫入。" + REFERENCE_RULE)
        return result
    reference = shared._source_ref_input(source_ref, label="--source-ref（作者確認的定位）",
                                         code="CONTINUITY_SOURCE_REF_INVALID", rule=REFERENCE_RULE)
    expected = shared._sha_input(expected_plan_sha256, code="CONTINUITY_INPUT_INVALID")
    with project_write_lock(root):
        chain = read_chain(root)
        last = next((item for item in chain.records if item["notes_sha256"] == notes_sha256 and item["plan_sha256"] == expected), None)
        if last is not None:
            return {"command": "continuity-record", "mode": "replayed", "authority": AUTHORITY, "decision_evidence": DECISION_EVIDENCE,
                    "sequence": last["sequence"], "chapter": last["chapter"], "plan_sha256": last["plan_sha256"],
                    "record": f"{RECORDS_DIR}/{last['sequence']:06d}-{last['plan_sha256'][:12]}.json",
                    "notes": ["這份筆記已經記過了，沒有再寫入。", NOT_CANON_NOTE]}
        plan = _plan(root, notes, notes_sha256)
        payload = plan["payload"]
        if payload["plan_sha256"] != expected:
            raise _fail("計畫已經和預覽時不同（筆記、章節檔或既有紀錄有變動）；未寫入，請重新預覽並再向作者確認", "CONTINUITY_PLAN_CHANGED")
        result = _public(plan, mode="recorded", notes_sha256=notes_sha256)
        created = [source["evidence"] for source in plan["expanded"]["sources"].files.values() if _publish_evidence(root, source)]
        payload = dict(payload)
        payload.update({"notes_sha256": notes_sha256, "source_ref": reference, "decision_evidence": DECISION_EVIDENCE,
                        "authority": AUTHORITY, "recorded_on": date.today().isoformat()})
        name = f"{payload['sequence']:06d}-{payload['plan_sha256'][:12]}.json"
        if len(_serialize(payload)) > LIMITS["record_bytes"]:
            raise _fail("這次要寫入的紀錄超過單一紀錄檔的上限；未寫入紀錄，請分成幾份筆記")
        _publish(_ensure_directory(root, RECORDS_DIR), name, _serialize(payload),
                 f"紀錄 {name} 在寫入期間出現；未覆寫，請重新預覽")
        result.update({"record": f"{RECORDS_DIR}/{name}", "evidence_created": sorted(created), "source_ref": reference,
                       "next_step": "已記下。寫下一場之前先執行 continuity-brief 查閱。"})
        return result


# ---------------------------------------------------------------------------------------------------------- 查詢摘要


def _source_state(root: Path, config: Any, chain: Chain) -> dict[str, Any]:
    """出處副本與章節檔目前的狀況。

    copies：每份副本是否存在且內容相符、是否已被作者排除、哪些對應過的章節檔現在仍與它相同（可用來補回遺失的副本）。
    chapters：每個記錄過的章節檔，和它最後一次記錄時的內容相比是否改過。
    """
    protected = _protected_paths(root, config, chain)
    current: dict[str, str | None] = {}

    def digest_of(path: str) -> str | None:
        if path not in current:
            try:
                current[path] = _sha256(_read_bounded(_project_file(root, path, "章節檔"), LIMITS["chapter_bytes"], "章節檔"))
            except FileNotFoundError:
                current[path] = None
            except StudioCoreError:
                current[path] = "unreadable"
        return current[path]

    copies: dict[str, Any] = {}
    for evidence_path, source in sorted(chain.sources.items()):
        paths = sorted(chain.source_paths[evidence_path])
        state = {"evidence": evidence_path, "sha256": source["sha256"], "paths": paths, "evidence_ok": False,
                 "excluded": bool(set(paths) & protected),
                 "restorable_from": [path for path in paths if path not in protected and digest_of(path) == source["sha256"]]}
        try:
            copy = _read_bounded(_project_file(root, evidence_path, "出處副本"), LIMITS["chapter_bytes"], "出處副本")
            state["evidence_ok"] = _sha256(copy) == source["sha256"]
            state["evidence_state"] = "ok" if state["evidence_ok"] else "mismatch"
        except FileNotFoundError:
            state["evidence_state"] = "missing"
        except StudioCoreError:
            state["evidence_state"] = "unreadable"
        copies[evidence_path] = state
    chapters: dict[str, Any] = {}
    for path, evidence_path in sorted(chain.latest_source.items()):
        now = digest_of(path)
        chapters[path] = {"path": path, "chapter": chain.path_chapter[path], "evidence": evidence_path,
                          "state": ("missing" if now is None else "unreadable" if now == "unreadable" else
                                    "unchanged" if now == chain.sources[evidence_path]["sha256"] else "changed")}
    return {"copies": copies, "chapters": chapters, "protected": protected}


def _withheld(chain: Chain, states: dict[str, Any]) -> set[tuple[str, str]]:
    return _from_copies(chain, {evidence for evidence, state in states["copies"].items() if state["excluded"]})


def _as_of(chain: Chain, chapter: int) -> dict[tuple[str, str], dict[str, Any]]:
    """每筆有效紀錄在某一章為止的最新一版（那一章之後才出現的不在裡面）。"""
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for identity in chain.entries:
        chosen = None
        for version in chain.versions[identity]:
            if version["at_chapter"] > chapter:
                break
            chosen = version
        if chosen is not None:
            result[identity] = chosen
    return result


def _changed_list(states: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"chapter": state["chapter"], "path": path, "state": state["state"]}
            for path, state in sorted(states["chapters"].items(), key=lambda pair: (pair[1]["chapter"], pair[0]))
            if state["state"] != "unchanged"]


@_contained
def brief(project: Any, *, chapter: Any = None, story_time: Any = None, actor: Any = None, about: Any = None,
          limit: Any = None, max_chars: Any = None, focus: Any = None) -> dict[str, Any]:
    """唯讀：規劃下一場要看的事實、視角人物的認知、未回收與逾期的事項。

    給了 focus（這一場的構想，一兩句話）時，各組改依相關程度排列，並回傳建議重讀的章節與行號；沒給時由近到遠。
    """
    root = _project_root(project)
    config = read_project_config(root)
    chain = read_chain(root)
    target_chapter = min((chain.latest_chapter or 0) + 1, LIMITS["chapter"]) if chapter is None else chapter
    if not _natural(target_chapter, LIMITS["chapter"]):
        raise _fail("--chapter 必須是非負整數")
    moment = (chain.max_story_time or 0) if story_time is None else story_time
    if not _natural(moment, LIMITS["story_time"]):
        raise _fail("--story-time 必須是非負整數")
    viewpoint = _text(actor, "--actor（視角人物）", limit=80) if actor is not None else None
    keywords = [] if about is None else about
    if not isinstance(keywords, list) or len(keywords) > 20:
        raise _fail("--about 最多 20 個關鍵字")
    keywords = [_fold(_text(word, "--about 的關鍵字", limit=80)) for word in keywords]
    focus_text = None
    if focus is not None:
        if not isinstance(focus, str) or not focus.strip() or len(focus) > LIMITS["focus_chars"]:
            raise _fail(f"--focus 要是 1 到 {LIMITS['focus_chars']} 字的文字（這一場的構想）")
        if any(unicodedata.category(char) == "Cs" for char in focus):
            raise _fail("--focus 含有無法處理的字元")
        focus_text = focus.strip()
    budget_records = LIMITS["brief_records"] if limit is None else limit
    budget_chars = LIMITS["brief_chars"] if max_chars is None else max_chars
    if type(budget_records) is not int or not 1 <= budget_records <= 500 or type(budget_chars) is not int or not 500 <= budget_chars <= 200_000:
        raise _fail("--limit 要在 1 到 500 之間，--max-chars 要在 500 到 200000 之間")
    states = _source_state(root, config, chain)
    withheld = _withheld(chain, states)
    # 查的是「寫到這一章為止」的樣子：之後才出現或才改變的不算（例如第 5 章才回收的事，在第 3 章仍是未交代）
    visible = {identity: row for identity, row in _as_of(chain, target_chapter).items() if identity not in withheld}
    labels = {moment_: label for moment_, label in chain.time_labels.items()
              if moment_ not in _hidden_labels(chain, states["protected"])}
    selected = [row for row in _slice(chain, chapter=target_chapter, story_time=moment) if (row["kind"], row["id"]) in visible]

    def matches(row: dict[str, Any]) -> bool:
        if not keywords:
            return True
        haystack = _fold(describe(row, visible))
        return any(word in haystack for word in keywords)

    facts, view, others = [], [], []
    for row in selected:
        kind = row["kind"]
        if kind in UPDATABLE or kind in ("timeline", "scene", "desire", "pending", "reader_info"):
            if kind in ("desire", "scene") and viewpoint is not None and row["actor"] == viewpoint and matches(row):
                view.append(row)  # 這個人物想要的事，以及已經做出的選擇
            elif kind == "pending" and matches(row):
                others.append(row)
            continue
        if kind == "world_fact":
            if matches(row):
                facts.append(row)
        elif viewpoint is not None and (row.get("actor") == viewpoint or (kind == "utterance" and row["audience"] == viewpoint)):
            if matches(row):
                view.append(row)
    open_items = _open_items(visible, at_chapter=target_chapter, first=chain.first)
    soon = [item for item in open_items["open"] if type(item["due_chapter"]) is int and item["due_chapter"] - target_chapter <= 3]
    order = lambda row: (-row["at_chapter"], -row["story_time"], row["id"])  # noqa: E731  最近的章節優先
    scores: dict[tuple[str, str], dict[str, Any]] = {}
    if focus_text is not None:
        candidates = [*view, *facts, *others]
        scores = _rank_by_focus(candidates, {(row["kind"], row["id"]): describe(row, visible) for row in candidates}, visible,
                                focus=focus_text, target_chapter=target_chapter)
        order = lambda row: (-scores[(row["kind"], row["id"])]["score"], -row["at_chapter"], -row["story_time"], row["id"])  # noqa: E731
    groups = {"viewpoint": sorted(view, key=order), "facts": sorted(facts, key=order), "unsettled": sorted(others, key=order)}
    listed_rows: list[dict[str, Any]] = []
    out: dict[str, list[dict[str, Any]]] = {name: [] for name in groups}
    used_chars, used_records, dropped = 0, 0, {name: 0 for name in groups}
    # 三組輪流取，各自由近到遠：任何一組再多，也不會把另外兩組擠到一筆都不剩
    for position in range(max((len(rows) for rows in groups.values()), default=0)):
        for name, rows in groups.items():
            if position >= len(rows):
                continue
            if used_records >= budget_records:
                dropped[name] += 1
                continue
            item = _public_row(rows[position], chain, visible, labels=labels)
            if used_chars + len(item["text"]) > budget_chars:
                dropped[name] += 1
                continue
            if focus_text is not None:
                item["relevance"] = scores[(rows[position]["kind"], rows[position]["id"])]
            listed_rows.append(rows[position])
            out[name].append(item)
            used_records += 1
            used_chars += len(item["text"])
    open_lists, open_counts, open_omitted = _bounded_open(
        {"overdue": open_items["overdue"], "due_soon": soon, "open": open_items["open"]}, at_chapter=target_chapter)
    changed = _changed_list(states)
    shown_labels = sorted(labels.items())
    label_limit = LIMITS["brief_time_labels"]
    reread, related = None, None
    if focus_text is not None:
        # 這一場可能碰到的未回收事項：不受「離到期最近的 40 筆」限制，從全部還沒回收的裡面挑字面上對得上的
        by_id = {item["id"]: {**item, "overdue": group == "overdue"} for group in ("overdue", "open") for item in open_items[group]}
        unsettled_rows = [visible[identity] for identity in sorted(visible) if _key(*identity) in by_id]
        open_scores = _rank_by_focus(unsettled_rows, {(row["kind"], row["id"]): by_id[_key(row["kind"], row["id"])]["text"]
                                                      for row in unsettled_rows}, visible, focus=focus_text, target_chapter=target_chapter)
        touched = sorted((row for row in unsettled_rows
                          if open_scores[(row["kind"], row["id"])]["strong"]
                          and (open_scores[(row["kind"], row["id"])]["matched_names"]
                               or open_scores[(row["kind"], row["id"])]["shared_terms"] >= LIMITS["related_shared_terms"])),
                         key=lambda row: (-open_scores[(row["kind"], row["id"])]["score"], row["kind"], row["id"]))
        related = {"items": [{**by_id[_key(row["kind"], row["id"])], "relevance": open_scores[(row["kind"], row["id"])]}
                             for row in touched[:LIMITS["related_open_items"]]],
                   "omitted": max(0, len(touched) - LIMITS["related_open_items"])}
        # 建議重讀：列出來的紀錄裡，真的和構想對得上的（名字出現，或文字重疊夠多），它們的出處在哪幾章、哪幾行
        spots: dict[tuple[int, str], dict[str, Any]] = {}
        for row, relevance in (*((row, scores[(row["kind"], row["id"])]) for row in listed_rows),
                               *((row, open_scores[(row["kind"], row["id"])]) for row in touched[:LIMITS["related_open_items"]])):
            if not relevance["strong"] or (not relevance["matched_names"] and relevance["shared_terms"] < LIMITS["reread_shared_terms"]):
                continue
            for ref in row["evidence"]:
                path = _evidence_file(chain, ref)
                if path is None:
                    continue
                spot = spots.setdefault((ref["chapter"], path), {"chapter": ref["chapter"], "path": path, "score": 0.0, "spans": set(),
                                                                 "records": set(), "stale": False})
                spot["score"] += relevance["score"]
                spot["spans"].add((ref["line_start"], ref["line_end"]))
                spot["records"].add(_key(row["kind"], row["id"]))
                # 行號是記錄當時那一版的：章節之後改過，或這筆紀錄不是照最新一版記的，行號可能對不上
                if chain.latest_source.get(path) != ref["path"] or states["chapters"].get(path, {}).get("state") != "unchanged":
                    spot["stale"] = True
        ranked = sorted(spots.values(), key=lambda spot: (-spot["score"], -spot["chapter"], spot["path"]))
        reread = {"chapters": [{"chapter": spot["chapter"], "path": spot["path"],
                                "lines": [list(span) for span in sorted(spot["spans"])][:LIMITS["line_ranges"] * 2],
                                "records": sorted(spot["records"])[:20], "line_numbers_may_be_stale": spot["stale"]}
                               for spot in ranked[:LIMITS["reread_chapters"]]],
                  "omitted": max(0, len(ranked) - LIMITS["reread_chapters"]),
                  "basis": "literal-name-and-text-overlap-not-semantic"}
    return {
        "command": "continuity-brief", "authority": AUTHORITY, "chapter": target_chapter, "story_time": moment,
        "actor": viewpoint, "about": [] if about is None else list(about), "focus": focus_text, "reread": reread,
        "related_open_items": related,
        "ordering": "relevance-to-focus" if focus_text is not None else "most-recent-first",
        "recorded": {"sequence": chain.sequence, "latest_chapter": chain.latest_chapter, "records": len(chain.entries)},
        "facts": out["facts"], "viewpoint": out["viewpoint"], "unsettled": out["unsettled"],
        "open_items": open_lists, "open_counts": open_counts, "open_items_omitted": open_omitted,
        # 還沒交代的事一共幾件（只算待交代事項，不算伏筆；已過期限的也算在內）
        "open_promises_total": sum(1 for group in ("overdue", "open") for item in open_items[group] if item["kind"] == "promise"),
        "actor_known": None if viewpoint is None else viewpoint in _actors(visible),
        "story_time_range": ({"earliest": min(row["story_time"] for row in visible.values()),
                              "latest": max(row["story_time"] for row in visible.values())} if visible else None),
        # 時間說法最多列 label_limit 個（最晚的優先）；改過的章節最多列 40 個，總數另外給
        "time_labels": [{"time": moment_, "label": label} for moment_, label in shown_labels[-label_limit:]],
        "time_labels_omitted": max(0, len(shown_labels) - label_limit),
        "truncated": {"dropped": dropped, "total_dropped": sum(dropped.values()), "limit": budget_records, "max_chars": budget_chars},
        "withheld_excluded": len(withheld),
        "changed_chapters": changed[:40], "changed_chapters_total": len(changed),
        "missing_evidence": [state["evidence"] for state in states["copies"].values() if not state["evidence_ok"]][:40],
        "missing_means": "unknown-not-false",
        "notes": [NOT_CANON_NOTE, "沒有列出的事不代表沒有發生：只有記下來的才查得到；還沒記錄的章節仍要重讀。", SEMANTIC_NOTE],
    }


# ---------------------------------------------------------------------------------------------------------- 狀態檢查


def _chapter_files(root: Path, config: Any) -> list[str]:
    folder = (config.get("paths") or {}).get("chapters", "chapters") if isinstance(config, dict) else "chapters"
    if not isinstance(folder, str) or not folder.strip():
        return []
    try:
        base = regular_project_path(root, folder)
    except StudioCoreError:
        return []
    if not base.is_dir():
        return []
    found = []
    for path in sorted(base.rglob("*")):
        if path.suffix.lower() in (".md", ".txt") and path.is_file() and not path.is_symlink():
            relative = path.relative_to(root).as_posix()
            try:
                relative.encode("utf-8")
            except UnicodeEncodeError:
                continue  # 檔名不是 UTF-8（舊編碼留下的檔名）：無法寫進輸出，也無法記錄
            found.append(relative)
            if len(found) >= 20_000:
                break
    return found


def _stray(root: Path) -> list[str]:
    found = []
    for relative in (RECORDS_DIR, EVIDENCE_DIR):
        try:
            directory = regular_project_path(root, relative)
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    known = _RECORD_NAME_RE.fullmatch(entry.name) if relative == RECORDS_DIR else _EVIDENCE_NAME_RE.fullmatch(entry.name)
                    if known is None:
                        found.append(f"{relative}/{entry.name}")
        except (OSError, StudioCoreError):
            continue
    return sorted(found)[:200]


def _unreferenced_evidence(root: Path, chain: Chain) -> list[str]:
    """沒有任何紀錄引用的章節留底（例如寫入在留底之後、紀錄之前被中止）；不影響紀錄，可由作者決定要不要刪。"""
    found = []
    try:
        with os.scandir(regular_project_path(root, EVIDENCE_DIR)) as iterator:
            for entry in iterator:
                relative = f"{EVIDENCE_DIR}/{entry.name}"
                if _EVIDENCE_NAME_RE.fullmatch(entry.name) and relative not in chain.sources:
                    found.append(relative)
    except (OSError, StudioCoreError):
        return []
    return sorted(found)[:200]


def _graph(chain: Chain, withheld: set[tuple[str, str]], hidden_labels: set[int]) -> dict[str, Any]:
    nodes, edges = [], []
    visible = {identity: row for identity, row in chain.entries.items() if identity not in withheld}
    labels = {moment: label for moment, label in chain.time_labels.items() if moment not in hidden_labels}
    for (kind, rid), row in sorted(chain.entries.items()):
        if (kind, rid) in withheld:
            continue
        nodes.append(_public_row(row, chain, visible, labels=labels))
        for target_kind, target in _references(row):
            if (target_kind, target) not in withheld:
                edges.append({"source": _key(kind, rid), "target": _key(target_kind, target), "kind": "refers"})
    actors = sorted(_actors({identity: row for identity, row in chain.entries.items() if identity not in withheld}))
    for name in actors:
        nodes.append({"id": "actor/" + name, "kind": "actor", "label": "人物", "text": name})
    for (kind, rid), row in sorted(chain.entries.items()):
        if (kind, rid) in withheld:
            continue
        for field in ("actor", "audience"):
            if isinstance(row.get(field), str):
                edges.append({"source": "actor/" + row[field], "target": _key(kind, rid), "kind": field})
    return {"nodes": nodes, "edges": edges}


@_contained
def status(project: Any, *, repair_evidence: Any = False, graph: Any = False) -> dict[str, Any]:
    """唯讀（repair_evidence 除外）：紀錄鏈、各章筆數、沒有紀錄的章節檔、改過的章節、副本狀況與殘留檔案。"""
    root = _project_root(project)
    config = read_project_config(root)
    if repair_evidence not in (True, False, None) or graph not in (True, False, None):
        raise _fail("--repair-evidence 與 --graph 必須是布林值")
    repaired: list[str] = []
    if repair_evidence is True:
        with project_write_lock(root):
            chain = read_chain(root)
            for evidence_path, state in _source_state(root, config, chain)["copies"].items():
                if state["evidence_state"] != "missing" or state["excluded"] or not state["restorable_from"]:
                    continue
                raw = _read_bounded(_project_file(root, state["restorable_from"][0], "章節檔"), LIMITS["chapter_bytes"], "章節檔")
                if _sha256(raw) != state["sha256"]:
                    continue  # 檢查之後檔案又變了：不補
                if _publish_evidence(root, {"sha256": state["sha256"], "raw": raw}):
                    repaired.append(evidence_path)
    chain = read_chain(root)
    states = _source_state(root, config, chain)
    withheld = _withheld(chain, states)
    per_chapter: dict[int, int] = {}
    for row in chain.entries.values():
        per_chapter[row["at_chapter"]] = per_chapter.get(row["at_chapter"], 0) + 1
    recorded_paths = set(chain.path_chapter)
    cited: dict[str, list[str]] = {}
    for (kind, rid), row in sorted(chain.entries.items()):
        for ref in row["evidence"]:
            cited.setdefault(ref["path"], []).append(_key(kind, rid))
    changed = []
    for item in _changed_list(states):
        affected = sorted(set(cited.get(states["chapters"][item["path"]]["evidence"], [])))
        changed.append({**item, "affected_records": affected[:200], "affected_count": len(affected)})
    evidence_problems = [{"evidence": state["evidence"], "path": state["paths"][-1], "paths": state["paths"],
                          "state": state["evidence_state"],
                          "repairable": state["evidence_state"] == "missing" and not state["excluded"] and bool(state["restorable_from"]),
                          "affected_count": len(set(cited.get(state["evidence"], [])))}
                         for state in states["copies"].values() if not state["evidence_ok"]]
    # 這裡是完整清單：依到期章序排列，不裁切（open_counts 是各類的筆數）
    open_lists = _open_items({identity: row for identity, row in chain.entries.items() if identity not in withheld},
                             at_chapter=(chain.latest_chapter or 0) + 1, first=chain.first)
    for items in open_lists.values():
        items.sort(key=lambda item: (item["due_chapter"] if type(item["due_chapter"]) is int else 10 ** 9, item["id"]))
    open_counts = {name: len(items) for name, items in open_lists.items()}
    roster: dict[tuple[str, str], dict[str, Any]] = {}
    for identity, row in chain.entries.items():
        if identity in withheld:
            continue
        for kind_name, names in (("person", [row[field] for field in ("actor", "audience") if isinstance(row.get(field), str)]),
                                 ("subject", [row["subject"]] if row["kind"] == "world_fact" else [])):
            for name in names:
                entry = roster.setdefault((kind_name, name), {"name": name, "type": kind_name, "records": 0,
                                                              "first_chapter": row["at_chapter"], "last_chapter": row["at_chapter"]})
                entry["records"] += 1
                entry["first_chapter"] = min(entry["first_chapter"], row["at_chapter"])
                entry["last_chapter"] = max(entry["last_chapter"], row["at_chapter"])
    roster_list = sorted(roster.values(), key=lambda entry: (-entry["last_chapter"], -entry["records"], entry["type"], entry["name"]))
    result = {
        "command": "continuity-status", "authority": AUTHORITY,
        # 已經用過的人物名稱與事實主題（最近出現的優先）：整理新的筆記時沿用同一個寫法
        "roster": roster_list[:LIMITS["roster"]], "roster_omitted": max(0, len(roster_list) - LIMITS["roster"]),
        "chain": {"ok": True, "sequence": chain.sequence, "latest_chapter": chain.latest_chapter, "records": len(chain.entries),
                  "retracted": len(chain.retracted), "last_sha256": chain.last_sha256},
        "chapters": [{"chapter": number, "records": count} for number, count in sorted(per_chapter.items())],
        "unrecorded_chapter_files": [path for path in _chapter_files(root, config) if path not in recorded_paths][:500],
        "changed_chapters": changed[:500], "changed_chapters_total": len(changed),
        "evidence_problems": evidence_problems[:500], "evidence_repaired": repaired,
        "withheld_excluded": len(withheld), "open_items": open_lists, "open_counts": open_counts,
        "unreferenced_evidence": _unreferenced_evidence(root, chain),
        "stray_files": _stray(root), "project_write_lock_present": shared._write_lock_present(root),
        "notes": [NOT_CANON_NOTE, "changed_chapters 列的是記錄之後內容有變的章節：紀錄仍指向記錄當時的副本，要不要補記由作者決定。"],
    }
    if graph is True:
        result["graph"] = _graph(chain, withheld, _hidden_labels(chain, states["protected"]))
    return result

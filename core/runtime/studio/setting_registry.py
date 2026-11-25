"""專案層級的設定登錄（SPEC §5.3／§5.4）：把設定主檔的條目與分類列狀態登錄成不可變、串鏈的收據。

收據與 HEAD 位於外部專案的 `.studio/setting-registry/`，不在任何任務工作區，也不經 record_artifact 或工作台
stage（D4）。所有路徑經 regular_project_path（拒絕符號連結與接合點）；寫入在 project_write_lock 之下重新計算
整份計畫，並以不覆寫的方式公開收據（publish_new_directory；平台不支援時以硬連結公開已 fsync 的暫存檔，
連硬連結也不支援時才用 O_EXCL 直接寫入）。

本模組只讀作者主檔，不改寫、不移動。收據與輸出只含條目標題、主檔狀態原文、行號與雜湊，不含其他正文；
作者排除的頁籤只出現編號與行號。確認（acknowledgement）、來源定位與理由都是呼叫端記錄
（caller-recorded-not-independent-human-verification），不是獨立的人工驗證；有檔案權限的宿主仍可改寫
收據，鏈結只用來偵測意外損壞或改動。除 StudioCoreError 外不丟出其他例外。

3.x 段落格式的主檔（setting_master.FORMAT_3X）：設定項目是 family 為 entry、鍵為「章節代號/中文數字」的紀錄，收據格式、
串鏈與計畫規則與 2.x 相同；沒有數字編號的輪次，`--round`（登錄與查詢）以 SETTING_ROUND_NOT_APPLICABLE 拒絕。

介面：
- ``scan(project)``：setting-scan（唯讀）。
- ``register(project, *, round_label | keys | baseline, acknowledge, write, source_ref, reason, expected_plan_sha256)``：
  setting-register（預設只預覽）。
- ``history(project, key)``：setting-history（唯讀）。
- ``search(project, *, text, tab, status, round_label, similar_to, include_registered)``：setting-search（唯讀）。
- ``read_registry(project_root)``：驗證整條收據鏈並回傳 RegistryState。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import errno
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import unicodedata
from typing import Any, Callable, Iterable, Sequence

from runtime.studio import author_sources, setting_master
from runtime.studio.studio_core import (
    StudioCoreError,
    canonical_json_bytes,
    read_project_config,
    validate_external_project_root,
)
from runtime.studio.task_lock import project_write_lock, publish_new_directory, regular_project_path


SCHEMA_VERSION = 1
REGISTRY_DIR = ".studio/setting-registry"
HEAD_NAME = "HEAD.json"
RECEIPT_KIND = "setting-registration"
PLAN_KIND = "setting-registration-plan"
RECEIPT_MAX_BYTES = 1_900_000
HEAD_MAX_BYTES = 4_096
MAX_SEQUENCE = 999_999
MAX_DIRECTORY_ENTRIES = MAX_SEQUENCE + 10_000
ACK_EVIDENCE = "caller-recorded-not-independent-human-verification"
SELECTION_MODES = ("round", "keys", "baseline")
STATUS_FILTERS = (*setting_master.STATUS_VALUES, "unresolved")
# A selected key is "unchanged" when all of these equal its latest registration; line shifts alone are no change.
IDENTITY_FIELDS = ("status", "status_state", "status_raw", "carried_over", "superseded", "entry_title", "tab", "content_sha256")
STATUS_SIGNATURE_FIELDS = ("status", "status_state", "carried_over", "superseded")
# Regression = moving to a lower rank: a decided status becoming less decided, or a withdrawal being revived.
STATUS_RANK = {"candidate": 1, "dynamic": 2, "approved": 3, "withdrawn": 4}
IGNORED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
LIMITS = {
    "keys": 1_000, "key_chars": 1_000, "acknowledge": 1_000, "ack_chars": 2_000, "similar_to": 20, "similar_chars": 200,
    "text": 200, "ref": 1_000, "reason": 2_000, "round_chars": 40, "tab_chars": 16,
}
# Upper bound of the serialised source_ref + reason: at most 4 UTF-8 bytes per character (control characters are refused,
# so JSON escapes only '"' and '\\', which take 2 bytes each).
TEXT_BYTES_MAX = 4 * (LIMITS["ref"] + LIMITS["reason"])
SHORT_HASH = 12
COMMAND_HINT = "runtime/studio/main.py setting-scan"
# REG3-06: the shared project write lock (task_lock.project_write_lock); a stale one is never taken over
PROJECT_LOCK = ".studio/operation-locks/project.lock"
STALE_LOCK_PROCEDURE = "docs/PORTABLE-INSTALLATION.md 的殘留鎖程序"
# REG3-07: errors of os.link that mean "this file system has no hard links" (then the O_EXCL in-place write is used)
LINK_UNSUPPORTED_ERRNOS = frozenset(
    value for value in (getattr(errno, name, None) for name in ("EPERM", "EOPNOTSUPP", "ENOTSUP", "ENOSYS", "EXDEV"))
    if value is not None)

_RECEIPT_NAME_RE = re.compile(r"([0-9]{6})\.json")
_TEMP_NAME_RE = re.compile(r"\.(?:[0-9]{6}|HEAD)\.json\.[0-9a-f]{16}\.tmp")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")

_RECEIPT_KEYS = frozenset({
    "schema_version", "kind", "sequence", "previous_sha256", "master", "author_sources_sha256", "selection", "entries",
    "acknowledged", "warnings", "plan_sha256", "source_ref", "reason", "acknowledgement_evidence",
})
_MASTER_KEYS = frozenset({"path", "sha256", "bytes"})
_ENTRY_RECORD_KEYS = frozenset({
    "key", "family", "id", "tab", "entry_title", "status", "status_raw", "status_state", "carried_over", "superseded",
    "lines", "content_sha256",
})
_ROW_RECORD_KEYS = _ENTRY_RECORD_KEYS - {"id", "entry_title"}
_ISSUE_REF_KEYS = frozenset({"issue_id", "code", "keys"})
_HEAD_KEYS = frozenset({"schema_version", "sequence", "receipt_sha256"})


# ---------------------------------------------------------------------------
# containment and small helpers


def _contained(function: Callable[..., Any]) -> Callable[..., Any]:
    """作者的 Markdown、收據或檔案系統狀態都不能讓宿主崩潰：其他例外一律轉成 StudioCoreError。"""

    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except StudioCoreError:
            raise
        except RecursionError:
            raise StudioCoreError("設定登錄資料結構過深，無法處理", code="SETTING_REGISTRY_INTERNAL") from None
        except OSError as exc:
            raise StudioCoreError(f"設定登錄讀寫失敗（{type(exc).__name__}）；未覆寫既有收據", code="SETTING_REGISTRY_IO") from None
        except Exception as exc:  # fail closed without echoing author text
            raise StudioCoreError(f"設定登錄處理失敗：{type(exc).__name__}", code="SETTING_REGISTRY_INTERNAL") from None

    return wrapper


def _fail(message: str, code: str = "SETTING_INPUT_INVALID") -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _short(value: Any) -> Any:
    return value[:SHORT_HASH] if isinstance(value, str) else value


def _bad_characters(value: str) -> bool:
    """C0／C1 控制字元、代理字元與 U+2028／U+2029 不進入收據（§5.4 INT-14）。"""
    for character in value:
        if character in (" ", " ") or unicodedata.category(character) in ("Cc", "Cs"):
            return True
    return False


def _fold(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _is_link_or_reparse(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _refuse_constant(value: str) -> Any:
    raise ValueError(f"non-finite number {value}")


# ---------------------------------------------------------------------------
# input bounds (shared by CLI, MCP and the workbench; checked before any file access)


def _text_input(value: Any, label: str, limit: int, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise _fail(f"缺少{label}")
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit or _bad_characters(value):
        raise _fail(f"{label}必須是 1 到 {limit} 字、不含控制字元的字串")
    return value


def _list_input(value: Any, label: str, *, max_items: int, max_chars: int) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise _fail(f"{label}必須是字串陣列")
    if len(value) > max_items:
        raise _fail(f"{label}最多 {max_items} 項")
    result: list[str] = []
    for item in value:
        text = _text_input(item, label, max_chars)
        result.append(text.strip())
    return result


def _key_input(value: Any) -> str:
    return _text_input(value, "鍵（條目編號、3.x 的「章節代號/中文數字」或「頁籤/第一欄」分類列鍵）", LIMITS["key_chars"]).strip()


def _round_input(value: Any) -> tuple[int, int, str]:
    text = _text_input(value, "輪次（AAA–BBB）", LIMITS["round_chars"])
    return setting_master.parse_round_label(text)


def _selection_input(round_label: Any, keys: Any, baseline: Any) -> dict[str, Any]:
    if type(baseline) is not bool:
        raise _fail("baseline 必須是布林值")
    chosen = [name for name, present in (("round", round_label is not None), ("keys", keys is not None), ("baseline", baseline)) if present]
    if len(chosen) != 1:
        raise _fail("請只用一種選取方式：--round AAA–BBB、--key（可重複）或 --baseline", code="SETTING_SELECTION_INVALID")
    mode = chosen[0]
    if mode == "round":
        start, end, label = _round_input(round_label)
        return {"mode": "round", "start": start, "end": end, "label": label}
    if mode == "keys":
        items = _list_input(keys, "--key", max_items=LIMITS["keys"], max_chars=LIMITS["key_chars"])
        if not items:
            raise _fail("--key 至少要有一個鍵", code="SETTING_SELECTION_INVALID")
        unique = sorted(set(items), key=setting_master.natural_key)
        return {"mode": "keys", "keys": unique}
    return {"mode": "baseline"}


def _ack_input(value: Any) -> list[str]:
    return sorted(set(_list_input(value, "--acknowledge（問題代號 issue_id）", max_items=LIMITS["acknowledge"], max_chars=LIMITS["ack_chars"])))


def _sha_input(value: Any) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value.strip().lower()) is None:
        raise _fail("--expected-plan-sha256 必須是預覽輸出的 64 位十六進位 plan_sha256")
    return value.strip().lower()


# ---------------------------------------------------------------------------
# closed receipt / HEAD formats


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _is_int(value: Any, minimum: int = 0, maximum: int | None = None) -> bool:
    return type(value) is int and value >= minimum and (maximum is None or value <= maximum)


def _issue_refs_error(value: Any, label: str) -> str | None:
    if not isinstance(value, list):
        return f"{label} 必須是陣列"
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != _ISSUE_REF_KEYS:
            return f"{label} 每項只能含 issue_id、code、keys"
        if not isinstance(item["issue_id"], str) or not item["issue_id"] or item["issue_id"] in seen:
            return f"{label} 的 issue_id 必須是不重複的字串"
        if item["code"] not in setting_master.ISSUE_SEVERITY:
            return f"{label} 含未定義的問題代碼"
        if not isinstance(item["keys"], list) or not all(isinstance(key, str) and key for key in item["keys"]):
            return f"{label} 的 keys 必須是字串陣列"
        seen.add(item["issue_id"])
    return None


def _record_error(record: Any, keys: set[str]) -> str | None:
    if not isinstance(record, dict) or record.get("family") not in ("entry", "row"):
        return "entries 每項必須是 family 為 entry 或 row 的物件"
    expected = _ENTRY_RECORD_KEYS if record["family"] == "entry" else _ROW_RECORD_KEYS
    if set(record) != expected:
        return f"entries 的 {record['family']} 欄位不符封閉格式"
    key = record["key"]
    if not isinstance(key, str) or not key or key in keys:
        return "entries 的 key 必須是不重複的字串"
    if record["family"] == "entry":
        if record["id"] != key or not isinstance(record["entry_title"], str):
            return f"entries 的條目 {key} 編號或標題格式不正確"
    elif "/" not in key:
        return f"entries 的分類列鍵格式不正確：{key}"
    if record["tab"] is not None and not isinstance(record["tab"], str):
        return f"entries 的 {key} 頁籤格式不正確"
    if record["status"] is not None and record["status"] not in setting_master.STATUS_VALUES:
        return f"entries 的 {key} 狀態不在固定對照內"
    if record["status_state"] not in setting_master.STATUS_STATES:
        return f"entries 的 {key} 狀態判定不正確"
    if (record["status"] is None) != (record["status_state"] != "determined"):
        return f"entries 的 {key} 狀態與判定不一致"
    if record["status_raw"] is not None and not isinstance(record["status_raw"], str):
        return f"entries 的 {key} 狀態原文格式不正確"
    if type(record["carried_over"]) is not bool or type(record["superseded"]) is not bool:
        return f"entries 的 {key} 旗標必須是布林值"
    lines = record["lines"]
    if not isinstance(lines, dict) or set(lines) != {"start", "end"} or not _is_int(lines["start"], 1) or not _is_int(lines["end"], 1) \
            or lines["start"] > lines["end"]:
        return f"entries 的 {key} 行範圍格式不正確"
    if not _is_sha(record["content_sha256"]):
        return f"entries 的 {key} 內容雜湊格式不正確"
    keys.add(key)
    return None


def receipt_schema_error(payload: Any) -> str | None:
    """封閉的收據格式；None 表示通過。寫入前也以同一函式檢查，系統不會寫出讀取時會拒絕的收據。"""
    if not isinstance(payload, dict) or set(payload) != _RECEIPT_KEYS:
        return "收據欄位不符封閉格式"
    if type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION:
        return "schema_version 必須是 1"
    if payload["kind"] != RECEIPT_KIND:
        return f"kind 必須是 {RECEIPT_KIND}"
    sequence = payload["sequence"]
    if not _is_int(sequence, 1, MAX_SEQUENCE):
        return "sequence 必須是 1 到 999999 的整數"
    previous = payload["previous_sha256"]
    if (sequence == 1 and previous is not None) or (sequence > 1 and not _is_sha(previous)):
        return "previous_sha256 格式不正確（第一筆為 null，其後為前一筆收據的 SHA-256）"
    master = payload["master"]
    if not isinstance(master, dict) or set(master) != _MASTER_KEYS or not isinstance(master["path"], str) or not master["path"] \
            or not _is_sha(master["sha256"]) or not _is_int(master["bytes"], 0):
        return "master 必須含 path、sha256、bytes"
    if not _is_sha(payload["author_sources_sha256"]):
        return "author_sources_sha256 格式不正確"
    selection = payload["selection"]
    if not isinstance(selection, dict) or selection.get("mode") not in SELECTION_MODES:
        return "selection.mode 必須是 round、keys 或 baseline"
    allowed = {"mode", "keys", "round_label"} if selection["mode"] == "round" else {"mode", "keys"}
    if set(selection) != allowed:
        return "selection 欄位不符封閉格式（round 才有 round_label）"
    if selection["mode"] == "round" and (not isinstance(selection["round_label"], str) or not selection["round_label"]):
        return "selection.round_label 必須是字串"
    selected = selection["keys"]
    if not isinstance(selected, list) or not selected or not all(isinstance(key, str) and key for key in selected) \
            or len(set(selected)) != len(selected):
        return "selection.keys 必須是不重複、非空的字串陣列"
    entries = payload["entries"]
    if not isinstance(entries, list):
        return "entries 必須是陣列"
    seen: set[str] = set()
    for record in entries:
        error = _record_error(record, seen)
        if error:
            return error
    if [record["key"] for record in entries] != selected:
        return "entries 的鍵必須與 selection.keys 相同且同序"
    for name in ("acknowledged", "warnings"):
        error = _issue_refs_error(payload[name], name)
        if error:
            return error
    if any(setting_master.ISSUE_SEVERITY[item["code"]] != "ack" for item in payload["acknowledged"]):
        return "acknowledged 只能列需確認（ack）的問題"
    if any(setting_master.ISSUE_SEVERITY[item["code"]] != "warn" for item in payload["warnings"]):
        return "warnings 只能列警告（warn）的問題"
    if not _is_sha(payload["plan_sha256"]):
        return "plan_sha256 格式不正確"
    for name, limit in (("source_ref", LIMITS["ref"]), ("reason", LIMITS["reason"])):
        value = payload[name]
        if not isinstance(value, str) or not value.strip() or len(value) > limit or _bad_characters(value):
            return f"{name} 必須是 1 到 {limit} 字、不含控制字元的字串"
    if payload["acknowledgement_evidence"] != ACK_EVIDENCE:
        return f"acknowledgement_evidence 必須是 {ACK_EVIDENCE}"
    return None


def _head_error(payload: Any) -> str | None:
    if not isinstance(payload, dict) or set(payload) != _HEAD_KEYS:
        return "HEAD.json 欄位不符封閉格式"
    if type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION:
        return "HEAD.json 的 schema_version 必須是 1"
    if not _is_int(payload["sequence"], 1, MAX_SEQUENCE):
        return "HEAD.json 的 sequence 必須是 1 到 999999 的整數"
    if not _is_sha(payload["receipt_sha256"]):
        return "HEAD.json 的 receipt_sha256 格式不正確"
    return None


def serialize(payload: Any) -> bytes:
    """收據與 HEAD 的唯一寫入格式：compact、sorted keys、UTF-8，結尾一個換行。"""
    return canonical_json_bytes(payload) + b"\n"


def _parse_exact(raw: bytes) -> tuple[Any, str | None]:
    """解析並確認位元組正是系統寫入的精確格式（任何改寫、重排或空白差異都算改動）。"""
    try:
        payload = json.loads(raw.decode("utf-8"), parse_constant=_refuse_constant)
    except (UnicodeError, ValueError, RecursionError):
        return None, "不是有效的 UTF-8 JSON"
    try:
        exact = serialize(payload)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return None, "無法以系統格式重新序列化"
    if exact != raw:
        return None, "不是系統寫入的精確位元組（已被改寫或重新排版）"
    return payload, None


# ---------------------------------------------------------------------------
# registry state


@dataclass
class RegistryState:
    """整條收據鏈的驗證結果；state ∈ empty／ok／behind／tampered。"""

    path: str = REGISTRY_DIR
    exists: bool = False
    state: str = "empty"
    receipts: list[dict[str, Any]] = field(default_factory=list)
    head_sequence: int = 0
    problems: list[dict[str, str]] = field(default_factory=list)
    stray_temp_files: list[str] = field(default_factory=list)
    ignored_files: list[str] = field(default_factory=list)

    @property
    def tampered(self) -> bool:
        return self.state == "tampered"

    @property
    def committed_sequence(self) -> int:
        return self.receipts[-1]["sequence"] if self.receipts else 0

    @property
    def committed_sha256(self) -> str | None:
        return self.receipts[-1]["sha256"] if self.receipts else None

    def problem(self, name: str, message: str) -> None:
        self.state = "tampered"
        self.problems.append({"code": "SETTING_REGISTRY_TAMPERED", "file": f"{REGISTRY_DIR}/{name}", "message": message})

    def summary(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "path": self.path,
            "state": self.state,
            "sequence": self.committed_sequence,
            "head_sequence": self.head_sequence,
            "receipt_sha256": self.committed_sha256,
            "receipts": len(self.receipts),
            "stray_temp_files": len(self.stray_temp_files),
            "ignored_files": len(self.ignored_files),
            "problems": [dict(item) for item in self.problems],
        }
        if self.tampered:
            result["verified_prefix_only"] = True
        return result

    def issues(self) -> list[dict[str, Any]]:
        if self.tampered:
            first = self.problems[0]
            files = sorted({item["file"] for item in self.problems})
            return [setting_master.make_issue(
                "SETTING_REGISTRY_TAMPERED", raw=[[item["file"], item["message"]] for item in self.problems],
                message=(f"設定登錄已被改動或損壞：{first['file']}（{first['message']}）"
                         f"{'；另有 ' + str(len(files) - 1) + ' 個檔案有問題' if len(files) > 1 else ''}。"
                         "寫入一律拒絕；請從專案備份（checkpoint）恢復原檔，系統不自動修復"),
            )]
        if self.state == "behind":
            return [setting_master.make_issue(
                "REGISTRY_HEAD_BEHIND", raw=[self.head_sequence, self.committed_sequence],
                message=(f"HEAD.json 停在第 {self.head_sequence} 筆，但第 {self.committed_sequence} 筆收據已正確串鏈"
                         "（上次寫入可能在更新 HEAD 前中斷）；該收據視為已登錄，下次寫入時修復 HEAD。"
                         f"若上次寫入是被強制中斷，專案寫入鎖 {PROJECT_LOCK} 可能仍在，下次寫入會以 PROJECT_WRITE_LOCKED 拒絕："
                         f"請先確認沒有執行中的寫入，再依 {STALE_LOCK_PROCEDURE}處理該鎖"),
            )]
        return []

    def latest_records(self) -> dict[str, tuple[int, dict[str, Any]]]:
        latest: dict[str, tuple[int, dict[str, Any]]] = {}
        for receipt in self.receipts:
            for record in receipt["payload"]["entries"]:
                latest[record["key"]] = (receipt["sequence"], record)
        return latest

    def baseline_registered_keys(self) -> list[str]:
        """REGISTERED_KEY_MISSING 的比較集合：最近一次 baseline 收據及其後各收據的鍵；沒有 baseline 時為全部收據。"""
        start = 0
        for index, receipt in enumerate(self.receipts):
            if receipt["payload"]["selection"]["mode"] == "baseline":
                start = index
        keys: list[str] = []
        seen: set[str] = set()
        for receipt in self.receipts[start:]:
            for record in receipt["payload"]["entries"]:
                if record["key"] not in seen:
                    seen.add(record["key"])
                    keys.append(record["key"])
        return keys


def _read_bounded(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        chunks = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _registry_directory(root: Path) -> Path:
    return regular_project_path(root, REGISTRY_DIR)


def _scan_directory(directory: Path, state: RegistryState) -> tuple[dict[int, str], bool]:
    receipts: dict[int, str] = {}
    head_present = False
    count = 0
    with os.scandir(directory) as iterator:
        for entry in iterator:
            count += 1
            if count > MAX_DIRECTORY_ENTRIES:
                state.problem(".", "設定登錄資料夾的項目數超過上限")
                break
            name = entry.name
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue  # vanished while listing (for example a temp file of a concurrent writer)
            except OSError as exc:
                state.problem(name, f"項目無法讀取（{type(exc).__name__}）")
                continue
            regular = stat.S_ISREG(info.st_mode) and not _is_link_or_reparse(info)
            if name == HEAD_NAME:
                head_present = True
                if not regular:
                    state.problem(name, "HEAD.json 不是一般檔案（可能是連結、接合點或資料夾）")
                continue
            match = _RECEIPT_NAME_RE.fullmatch(name)
            if match is not None:
                if not regular:
                    state.problem(name, "收據不是一般檔案（可能是連結、接合點或資料夾）")
                else:
                    receipts[int(match.group(1))] = name
                continue
            if regular and _TEMP_NAME_RE.fullmatch(name):
                state.stray_temp_files.append(name)
                continue
            if regular and name in IGNORED_FILE_NAMES:
                state.ignored_files.append(name)
                continue
            state.problem(name, "設定登錄資料夾中有系統不認得的項目")
    state.stray_temp_files.sort()
    state.ignored_files.sort()
    return receipts, head_present


def _verify_chain(directory: Path, receipts: dict[int, str], state: RegistryState) -> bool:
    expected = 1
    previous: str | None = None
    for sequence in sorted(receipts):
        name = receipts[sequence]
        if sequence < 1:
            state.problem(name, "收據序號必須從 000001 開始")
            return False
        if sequence != expected:
            missing = f"{expected:06d}.json"
            state.problem(missing if sequence > expected else name, f"收據序號不連續：缺少 {missing}")
            return False
        try:
            raw = _read_bounded(directory / name, RECEIPT_MAX_BYTES)
        except OSError as exc:
            state.problem(name, f"收據無法讀取（{type(exc).__name__}）")
            return False
        if len(raw) > RECEIPT_MAX_BYTES:
            state.problem(name, f"收據超過 {RECEIPT_MAX_BYTES:,} 位元組上限")
            return False
        payload, error = _parse_exact(raw)
        if error is None:
            error = receipt_schema_error(payload)
            if error is not None:
                error = f"格式不符：{error}"
        if error is None and payload["sequence"] != sequence:
            error = f"收據內的序號 {payload['sequence']} 與檔名不符"
        if error is None and payload["previous_sha256"] != previous:
            # REGISTRY-08: either this receipt or the one before it was altered or replaced; name both and keep the
            # contradicted receipt out of the verified prefix that history, search and dry-run diffs use
            state.problem(name, "previous_sha256 與前一筆收據的 SHA-256 不符（此筆或前一筆已被改動或替換）")
            if state.receipts:
                prior = state.receipts.pop()
                state.problem(prior["name"], f"此收據的 SHA-256 與下一筆 {name} 記錄的 previous_sha256 不符（此筆或下一筆已被改動或替換），"
                                             "不列入已驗證的紀錄")
            return False
        if error is not None:
            state.problem(name, error)
            return False
        digest = _sha256(raw)
        state.receipts.append({"sequence": sequence, "name": name, "sha256": digest, "bytes": len(raw), "payload": payload})
        previous = digest
        expected += 1
    return True


def _verify_head(directory: Path, head_present: bool, state: RegistryState) -> None:
    count = len(state.receipts)
    if not head_present:
        if count == 1:
            state.state, state.head_sequence = "behind", 0
        elif count > 1:
            state.problem(HEAD_NAME, f"HEAD.json 遺失（已有 {count} 筆收據）")
        return
    try:
        raw = _read_bounded(directory / HEAD_NAME, HEAD_MAX_BYTES)
    except OSError as exc:
        state.problem(HEAD_NAME, f"HEAD.json 無法讀取（{type(exc).__name__}）")
        return
    if len(raw) > HEAD_MAX_BYTES:
        state.problem(HEAD_NAME, "HEAD.json 超過大小上限")
        return
    payload, error = _parse_exact(raw)
    if error is None:
        error = _head_error(payload)
    if error is not None:
        state.problem(HEAD_NAME, error)
        return
    sequence, digest = payload["sequence"], payload["receipt_sha256"]
    state.head_sequence = sequence
    if count and sequence == count and digest == state.receipts[-1]["sha256"]:
        state.state = "ok"
    elif count >= 2 and sequence == count - 1 and digest == state.receipts[-2]["sha256"]:
        state.state = "behind"
    else:
        state.problem(HEAD_NAME, f"HEAD.json（第 {sequence} 筆）與最後一筆已串鏈收據（第 {count} 筆）不符")


@_contained
def read_registry(project_root: Path | str) -> RegistryState:
    """每次讀取與寫入前都驗證：檔名序號連續、精確格式、封閉格式、previous_sha256 串鏈、HEAD 對到最後一筆。

    HEAD 落後一筆且該筆正確串鏈 → behind（視為已登錄，下次寫入修復）；其他不符 → tampered（寫入拒絕，
    讀取回報錯誤並只使用已驗證的前段收據）。殘留暫存檔忽略並計數。
    """
    root = Path(project_root)
    state = RegistryState()
    try:
        directory = _registry_directory(root)
    except StudioCoreError:
        state.problem(".", "設定登錄路徑不得經過符號連結或接合點")
        return state
    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        return state
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        state.problem(".", "設定登錄路徑不是一般資料夾")
        return state
    state.exists = True
    receipts, head_present = _scan_directory(directory, state)
    chained = _verify_chain(directory, receipts, state)
    if chained and not state.tampered:
        _verify_head(directory, head_present, state)
    elif chained:
        # an unknown item elsewhere: still report HEAD consistency of the verified chain
        probe = RegistryState(receipts=state.receipts)
        _verify_head(directory, head_present, probe)
        state.head_sequence = probe.head_sequence
        for item in probe.problems:
            state.problems.append(item)
    if not state.tampered and state.state == "empty" and state.receipts:
        state.state = "ok"
    return state


# ---------------------------------------------------------------------------
# reading the master once per call


def _context(root: Path, config: Any) -> author_sources.AuthorContext:
    if not isinstance(config, dict) or "authorSources" not in config:
        raise StudioCoreError(
            f"此專案未設定作者來源（authorSources）；請先以 {author_sources.COMMAND_HINT} 指定設定主檔",
            code="SETTING_MASTER_NOT_CONFIGURED",
        )
    return author_sources.prepare(root, config["authorSources"])


def _load(project: Any) -> tuple[Path, dict[str, Any], author_sources.AuthorContext, dict[str, Any]]:
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = validate_external_project_root(Path(project))
    config = read_project_config(root)
    context = _context(root, config)
    inventory = setting_master.scan_context(context)
    return root, config, context, inventory


def _require_parsed(inventory: dict[str, Any]) -> None:
    if inventory.get("parsed"):
        return
    errors = [issue for issue in inventory.get("issues", []) if issue.get("severity") == "error"]
    first = errors[0] if errors else {"code": "SETTING_MASTER_UNUSABLE", "message": "設定主檔無法解析"}
    more = f"（共 {len(errors)} 項）" if len(errors) > 1 else ""
    raise StudioCoreError(
        f"設定主檔或作者來源設定有問題，無法讀入：{first['message']}{more}。請先以 {COMMAND_HINT} 檢視，"
        f"再以 {author_sources.COMMAND_HINT} 修正",
        code=first["code"],
    )


def _write_lock_present(root: Path) -> bool:
    """REG3-06：專案寫入鎖檔是否存在（只做 lstat，不讀、不接管、不刪除）；路徑經過連結或無法檢查時不下結論。"""
    try:
        path = regular_project_path(root, PROJECT_LOCK)
        os.lstat(path)
    except (StudioCoreError, OSError):
        return False
    return True


def _write_lock_issue(root: Path) -> dict[str, Any] | None:
    """setting-scan 與預覽用的提示：鎖可能屬於執行中的寫入，也可能是被強制中斷的寫入留下的殘留鎖。"""
    if not _write_lock_present(root):
        return None
    return setting_master.make_issue(
        "PROJECT_WRITE_LOCK_PRESENT", raw=[PROJECT_LOCK],
        message=(f"專案寫入鎖 {PROJECT_LOCK} 目前存在：可能有執行中的寫入（任務、接入或設定登錄），也可能是被強制中斷的寫入"
                 f"留下的殘留鎖。鎖還在時寫入會以 PROJECT_WRITE_LOCKED 拒絕，系統不自行接管；確認沒有執行中的寫入後，"
                 f"再依 {STALE_LOCK_PROCEDURE}（先備份並檢查帳本與最後收據）處理。此提示不阻擋預覽，也不計入 plan_sha256"),
    )


def _excluded_codes(context: author_sources.AuthorContext) -> set[str]:
    return {code.casefold() for code in context.spec.excluded_tab_codes}


def _whole_master_excluded(context: author_sources.AuthorContext) -> bool:
    return any(code is None for _start, _end, code in context.excluded_spans)


# ---------------------------------------------------------------------------
# records, diffs and registry issues


def carried_display(record: dict[str, Any], item: dict[str, Any] | None = None) -> dict[str, Any]:
    """REGISTRY-07：沿用接受的顯示用註記（只在輸出，不寫入收據）。

    carried_over 為 true 時加上 carried_from（主檔載明的來源輪次；主檔沒寫時為 null）與 carried_note
    （沒有來源輪次時為「主檔未載明來源輪次」）；其他紀錄原樣回傳。"""
    if not record.get("carried_over"):
        return record
    source = item if isinstance(item, dict) else {}
    view = dict(record)
    view["carried_from"] = source.get("carried_from")
    view["carried_note"] = source.get("carried_note") or (setting_master.CARRIED_NOTE if view["carried_from"] is None else None)
    return view


def entry_record(item: dict[str, Any]) -> dict[str, Any]:
    """收據的條目／分類列紀錄：只有標題、狀態原文、行範圍與雜湊，不含正文。"""
    record: dict[str, Any] = {
        "key": item["key"],
        "family": item["family"],
        "tab": item.get("tab"),
        "status": item.get("status"),
        "status_raw": item.get("status_raw"),
        "status_state": item.get("status_state"),
        "carried_over": bool(item.get("carried_over")),
        "superseded": bool(item.get("superseded")),
        "lines": {"start": item["lines"]["start"], "end": item["lines"]["end"]},
        "content_sha256": item["content_sha256"],
    }
    if item["family"] == "entry":
        record["id"] = item["id"]
        record["entry_title"] = item.get("entry_title", "")
    return record


def _signature(record: dict[str, Any]) -> dict[str, Any]:
    return {name: record.get(name) for name in STATUS_SIGNATURE_FIELDS}


def _status_text(record: dict[str, Any]) -> str:
    if record.get("status_state") == "determined":
        text = str(record.get("status"))
    else:
        text = f"未判定（{record.get('status_state')}）"
    if record.get("carried_over"):
        text += "，沿用接受"
    if record.get("superseded"):
        text += "，已被取代"
    return text


def _direction(previous: dict[str, Any], current: dict[str, Any]) -> str:
    old = STATUS_RANK.get(previous.get("status"), 0)
    new = STATUS_RANK.get(current.get("status"), 0)
    if new < old:
        return "regression"
    if new > old:
        return "forward"
    return "lateral"


def changed_fields(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    if previous is None:
        return []
    return [name for name in IDENTITY_FIELDS if previous.get(name) != current.get(name)]


def _diff_issues(key: str, sequence: int, previous: dict[str, Any], current: dict[str, Any], changed: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    issues: list[dict[str, Any]] = []
    transition = None
    lines = [current["lines"]["start"]]
    if _signature(previous) != _signature(current):
        direction = _direction(previous, current)
        transition = {"from": _signature(previous), "to": _signature(current), "direction": direction,
                      "regression": direction == "regression"}
        label = "（倒退）" if direction == "regression" else ""
        issues.append(setting_master.make_issue(
            "STATUS_TRANSITION", keys=[key], lines=lines, raw=[sequence, transition],
            extra={"regression": direction == "regression", "direction": direction},
            message=(f"狀態變更{label}：{key} 由「{_status_text(previous)}」改為「{_status_text(current)}」"
                     f"（上次登錄第 {sequence} 筆）；登錄前須確認"),
        ))
    identity = [name for name in ("entry_title", "tab") if name in changed]
    if identity:
        parts = []
        if "entry_title" in identity:
            parts.append(f"標題「{previous.get('entry_title')}」→「{current.get('entry_title')}」")
        if "tab" in identity:
            parts.append(f"頁籤 {previous.get('tab')} → {current.get('tab')}")
        issues.append(setting_master.make_issue(
            "REGISTERED_IDENTITY_CHANGED", keys=[key], lines=lines,
            raw=[sequence, {name: [previous.get(name), current.get(name)] for name in identity}],
            message=f"已登錄的 {key} 標題或頁籤改變（{'；'.join(parts)}）；請作者確認仍是同一設定再登錄",
        ))
    elif "content_sha256" in changed:
        issues.append(setting_master.make_issue(
            "REGISTERED_BLOCK_CHANGED", keys=[key], lines=lines,
            raw=[sequence, _short(previous.get("content_sha256")), _short(current.get("content_sha256"))],
            message=(f"已登錄的 {key} 內容區段已變動（第 {current['lines']['start']}–{current['lines']['end']} 行，"
                     f"標題與頁籤相同）；僅供提示"),
        ))
    return issues, transition


def _excluded_issue(key: str, record: dict[str, Any], context: author_sources.AuthorContext,
                    inventory: dict[str, Any]) -> dict[str, Any] | None:
    codes = _excluded_codes(context)
    tab = record.get("tab")
    excluded_lines = [item["line"] for item in inventory.get("excluded_ids", []) if item.get("id") == key]
    hit = (isinstance(tab, str) and tab.casefold() in codes) or bool(excluded_lines) or _whole_master_excluded(context)
    if not hit:
        return None
    return setting_master.make_issue(
        "EXCLUDED_SINCE_REGISTRATION", keys=[key], lines=excluded_lines, raw=[tab],
        message=f"{key} 登錄時位於頁籤 {tab}，現已由作者排除；系統不再從該處取設定，登錄紀錄只供查詢",
    )


# ---------------------------------------------------------------------------
# plan (dry run) — shared by the dry run and the write, recomputed under the write lock


@dataclass
class _Plan:
    public: dict[str, Any]
    selection: dict[str, Any]
    entries: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    acks_required: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    missing: list[str]
    unknown: list[str]
    unchanged: bool
    registry: RegistryState
    config: dict[str, Any]
    inventory: dict[str, Any]


def _select(inventory: dict[str, Any], selection_input: dict[str, Any], context: author_sources.AuthorContext) -> tuple[list[str], list[dict[str, Any]], dict[str, Any] | None]:
    mode = selection_input["mode"]
    if mode == "round":
        chosen = setting_master.select_round(inventory, selection_input["label"])
        info = {"label": chosen["label"], "heading_line": chosen["heading_line"], "round_headings": chosen["round_headings"]}
        return list(chosen["keys"]), list(chosen["issues"]), info
    if mode == "baseline":
        # every near-miss entry heading is a would-be entry of the baseline, whatever entry it sits after (REGISTRY-01)
        return setting_master.inventory_keys(inventory), setting_master.near_miss_issues(inventory), None
    excluded_ids = {item.get("id") for item in inventory.get("excluded_ids", [])}
    index = setting_master.lookup_index(inventory)
    for key in selection_input["keys"]:
        if setting_master.lookup(inventory, key, index=index):
            continue
        if key in excluded_ids:
            raise StudioCoreError(f"此鍵只在作者排除的頁籤，系統不從排除頁籤取設定：{key}", code="EXCLUDED_SOURCE_REFERENCE")
        others = setting_master.other_spellings(inventory, key)
        hint = f"；主檔有寫法不同的同一編號：{'、'.join(others[:5])}" if others else ""
        if inventory.get("format") == setting_master.FORMAT_3X:
            hint += "；3.x 段落格式的鍵寫成「章節代號/中文數字」（例如 01/一），可先以 setting-search 查詢"
        raise StudioCoreError(f"主檔目前沒有這個鍵：{key}（查已登錄紀錄可用 setting-history）{hint}", code="SETTING_KEY_UNKNOWN")
    return list(selection_input["keys"]), [], None


def _plan(root: Path, selection_input: dict[str, Any], acknowledged: list[str], *,
          registry: RegistryState | None = None, lock_check: bool = False) -> _Plan:
    """登錄計畫。lock_check 只用於預覽（寫入時本程序自己持有鎖）：鎖存在時預覽另列 PROJECT_WRITE_LOCK_PRESENT 提示，
    該提示不計入 plan_sha256、不寫入收據（REG3-06）。"""
    config = read_project_config(root)
    context = _context(root, config)
    inventory = setting_master.scan_context(context)
    _require_parsed(inventory)
    if not inventory.get("author_sources_sha256") or not isinstance(inventory.get("master"), dict):
        raise StudioCoreError("作者來源設定無法計算雜湊，不能登錄", code="AUTHOR_SOURCES_INVALID")
    if registry is None:
        registry = read_registry(root)
    keys, selection_issues, round_info = _select(inventory, selection_input, context)
    latest = registry.latest_records()
    index = setting_master.lookup_index(inventory)
    entries: list[dict[str, Any]] = []
    shown_entries: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    registry_issues: list[dict[str, Any]] = []
    unchanged = True
    for key in keys:
        matches = setting_master.lookup(inventory, key, index=index)
        if len(matches) != 1:
            diffs.append({"key": key, "state": "duplicate", "occurrences": len(matches),
                          "lines": [item["lines"]["start"] for item in matches]})
            unchanged = False
            continue
        record = entry_record(matches[0])
        entries.append(record)
        shown_entries.append(carried_display(record, matches[0]))
        previous = latest.get(key)
        if previous is None:
            diffs.append({"key": key, "state": "new", "previous_sequence": None})
            unchanged = False
            continue
        sequence, prior = previous
        changed = changed_fields(prior, record)
        diff: dict[str, Any] = {"key": key, "state": "changed" if changed else "unchanged", "previous_sequence": sequence}
        if prior.get("lines") != record["lines"]:
            diff["lines_moved"] = True
        if changed:
            unchanged = False
            found, transition = _diff_issues(key, sequence, prior, record, changed)
            registry_issues.extend(found)
            diff["changed_fields"] = changed
            if transition is not None:
                diff["transition"] = transition
        diffs.append(diff)
    if selection_input["mode"] == "baseline":
        present = set(keys)
        for key in registry.baseline_registered_keys():
            if key in present or key not in latest:
                continue
            sequence, prior = latest[key]
            unchanged = False
            diffs.append({"key": key, "state": "missing", "previous_sequence": sequence})
            registry_issues.append(setting_master.make_issue(
                "REGISTERED_KEY_MISSING", keys=[key], lines=[prior["lines"]["start"]],
                raw=[sequence, _short(prior.get("content_sha256"))],
                message=(f"已登錄的 {key} 在主檔中已找不到（上次登錄第 {sequence} 筆，當時第 {prior['lines']['start']} 行）；"
                         "確認後新的基準登錄會記錄它已不在主檔"),
            ))
            excluded = _excluded_issue(key, prior, context, inventory)
            if excluded is not None:
                registry_issues.append(excluded)
    if not keys:
        unchanged = False
    issues = setting_master.relevant_issues(inventory, keys, [*selection_issues, *registry_issues, *registry.issues()])
    errors = [issue for issue in issues if issue["severity"] == "error"]
    required = [issue for issue in issues if issue["severity"] == "ack"]
    required_ids = {issue["issue_id"] for issue in required}
    missing = sorted(required_ids - set(acknowledged))
    unknown = sorted(set(acknowledged) - required_ids)
    selection: dict[str, Any] = {"mode": selection_input["mode"], "keys": keys}
    if selection_input["mode"] == "round":
        selection["round_label"] = selection_input["label"]
    master = inventory["master"]
    core = {
        "schema_version": SCHEMA_VERSION,
        "kind": PLAN_KIND,
        "master": {"path": master["path"], "sha256": master["sha256"], "bytes": master["bytes"]},
        "author_sources_sha256": inventory["author_sources_sha256"],
        "selection": selection,
        "round": round_info,
        "entries": entries,
        "diffs": diffs,
        "issues": issues,
        "acknowledged": acknowledged,
        "registry_head": {"sequence": registry.committed_sequence, "receipt_sha256": registry.committed_sha256,
                          "state": registry.state},
    }
    plan_sha256 = _digest(core)
    # REGISTRY-06: the dry run (the only mode the workbench has) already knows the receipt size; only source_ref and
    # reason are unknown, so measure the receipt with both empty and report what is left for them under the cap
    receipt_bytes = len(serialize(_receipt(
        master=core["master"], author_sources_sha256=core["author_sources_sha256"], selection=selection, entries=entries,
        acks_required=required, warnings=[issue for issue in issues if issue["severity"] == "warn"], plan_sha256=plan_sha256,
        sequence=min(registry.committed_sequence + 1, MAX_SEQUENCE), previous_sha256=registry.committed_sha256,
        source_ref="", reason="")))
    text_budget = RECEIPT_MAX_BYTES - receipt_bytes
    receipt_fits = text_budget >= 2  # source_ref and reason need at least one byte each
    # an unchanged selection with nothing new to record writes nothing, whatever the open acknowledgements
    write_possible = (bool(keys) and not unchanged and not errors and not missing and not unknown and not registry.tampered
                      and receipt_fits)
    public: dict[str, Any] = {
        "mode": "dry-run",
        "written": False,
        "unchanged": unchanged,
        "selection": selection,
        "round": round_info,
        "master": core["master"],
        "author_sources_sha256": core["author_sources_sha256"],
        "entries": shown_entries,
        "diffs": diffs,
        "diff_summary": _diff_summary(diffs),
        "issues": issues,
        "required_acknowledgements": [_issue_ref(issue, message=True) for issue in required],
        "acknowledged": acknowledged,
        "missing_acknowledgements": missing,
        "unknown_acknowledgements": unknown,
        "blocking_issues": [issue["issue_id"] for issue in errors],
        "write_possible": write_possible,
        "receipt_bytes_estimate": receipt_bytes,
        "receipt_bytes_limit": RECEIPT_MAX_BYTES,
        "receipt_text_budget_bytes": max(text_budget, 0),
        "registry": registry.summary(),
        "plan_sha256": plan_sha256,
        "acknowledgement_evidence": ACK_EVIDENCE,
        "next_step": _next_step(plan_sha256, keys, unchanged, errors, missing, unknown, registry,
                                receipt_bytes=receipt_bytes, text_budget=text_budget),
    }
    if lock_check:
        lock_issue = _write_lock_issue(root)
        public["registry"]["project_write_lock_present"] = lock_issue is not None
        if lock_issue is not None:
            # REG3-06: listed after the hashed issues, outside plan_sha256 and the receipt; a live writer holds the same
            # file, so it decides nothing (write_possible keeps its meaning)
            public["issues"] = [*issues, lock_issue]
            public["next_step"] += f"；另：專案寫入鎖 {PROJECT_LOCK} 目前存在，鎖還在時寫入會被拒絕（PROJECT_WRITE_LOCKED）"
    return _Plan(public=public, selection=selection, entries=entries, issues=issues, acks_required=required, errors=errors,
                 missing=missing, unknown=unknown, unchanged=unchanged, registry=registry, config=config, inventory=inventory)


def _issue_ref(issue: dict[str, Any], *, message: bool = False) -> dict[str, Any]:
    result = {"issue_id": issue["issue_id"], "code": issue["code"], "keys": list(issue.get("keys", []))}
    if message:
        result["message"] = issue.get("message", "")
    return result


def _diff_summary(diffs: Sequence[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for item in diffs:
        summary[item["state"]] = summary.get(item["state"], 0) + 1
    regressions = sum(1 for item in diffs if item.get("transition", {}).get("regression"))
    if regressions:
        summary["regressions"] = regressions
    return dict(sorted(summary.items()))


def _next_step(plan_sha256: str, keys: Sequence[str], unchanged: bool, errors: Sequence[dict[str, Any]],
               missing: Sequence[str], unknown: Sequence[str], registry: RegistryState, *, receipt_bytes: int = 0,
               text_budget: int = RECEIPT_MAX_BYTES) -> str:
    if registry.tampered:
        return "設定登錄已被改動或損壞；請先從專案備份恢復 .studio/setting-registry/ 的原檔，系統不自動修復"
    if not keys:
        return "選取範圍沒有任何條目或分類列，沒有可登錄的內容"
    if unchanged:
        return "所選的鍵與最近一次登錄相同（只有行號移動不算變更），不需要寫入"
    if errors:
        return f"有 {len(errors)} 個錯誤（error）須先由作者修正主檔或作者來源設定；錯誤不能以確認略過"
    if text_budget < 2:
        return (f"這次登錄的收據不含來源定位與理由就有 {receipt_bytes:,} 位元組，超過 {RECEIPT_MAX_BYTES:,} 位元組上限，"
                "寫入會被拒絕；請分成較小的選取範圍（例如逐輪或分批 --key）登錄")
    if unknown:
        return f"有 {len(unknown)} 個確認的問題代號不在本次需確認的清單；請依最新預覽的 required_acknowledgements 重新指定"
    if missing:
        return (f"有 {len(missing)} 個需確認的問題：請作者逐一決定後，以 --acknowledge <issue_id> 列出並重新預覽；"
                "plan_sha256 涵蓋確認清單，加入確認後會產生新的 plan_sha256")
    step = (f"確認後以 --write --source-ref <實際使用者指示或作者決定的定位> --reason <理由> "
            f"--expected-plan-sha256 {plan_sha256} 寫入（--acknowledge 須與本次預覽相同）")
    if text_budget < TEXT_BYTES_MAX:
        step += f"；收據已接近上限：--source-ref 與 --reason 以 UTF-8 JSON 寫入後合計不得超過 {text_budget:,} 位元組"
    return step


# ---------------------------------------------------------------------------
# writing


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


def _write_all(descriptor: int, raw: bytes) -> None:
    view = memoryview(raw)
    while view:
        written = os.write(descriptor, view)
        view = view[written:]
    os.fsync(descriptor)


def _stage(directory: Path, name: str, raw: bytes) -> Path:
    temporary = directory / f".{name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o644)
    try:
        _write_all(descriptor, raw)
    except BaseException:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    os.close(descriptor)
    return temporary


def _write_exclusive(target: Path, raw: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(target, flags, 0o644)
    except FileExistsError:
        raise StudioCoreError(f"收據已存在，禁止覆寫：{target.name}", code="SETTING_REGISTRY_CONFLICT") from None
    identity = os.fstat(descriptor)
    try:
        _write_all(descriptor, raw)
    except BaseException:
        os.close(descriptor)
        try:
            current = os.lstat(target)
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                target.unlink()
        except OSError:
            pass
        raise
    os.close(descriptor)


def _link_or_create(temporary: Path, target: Path, raw: bytes) -> str:
    """REG3-07：沒有不覆寫 rename 時，以硬連結公開已 fsync 的暫存檔（原子、不覆寫）；中斷時最多留下殘留暫存檔。

    只有檔案系統不支援硬連結（LINK_UNSUPPORTED_ERRNOS）時才改用 O_EXCL 直接寫入目標檔；這條路徑若在寫入中途被
    強制中斷，仍可能留下不完整的收據（讀取時成為 SETTING_REGISTRY_TAMPERED，須從備份恢復）。"""
    try:
        os.link(temporary, target)
    except FileExistsError:
        raise StudioCoreError(f"收據已存在，禁止覆寫：{target.name}", code="SETTING_REGISTRY_CONFLICT") from None
    except OSError as exc:
        if exc.errno not in LINK_UNSUPPORTED_ERRNOS:
            raise
        _write_exclusive(target, raw)
        return "exclusive-create"
    return "hard-link"


def _publish_receipt(directory: Path, name: str, raw: bytes) -> str:
    """暫存檔 fsync 後以不覆寫的 rename 公開；平台不支援時以硬連結公開，連硬連結也不支援時才用 O_EXCL 直接建立。
    不使用 os.replace。"""
    temporary = _stage(directory, name, raw)
    try:
        try:
            publish_new_directory(temporary, directory / name)
            method = "no-replace-rename"
        except StudioCoreError as exc:
            if exc.code == "PUBLICATION_CONFLICT":
                raise StudioCoreError(f"收據已存在，禁止覆寫：{name}", code="SETTING_REGISTRY_CONFLICT") from None
            if exc.code != "ATOMIC_PUBLISH_UNAVAILABLE":
                raise
            method = _link_or_create(temporary, directory / name, raw)
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(directory)
    return method


def _write_head(directory: Path, sequence: int, receipt_sha256: str) -> None:
    raw = serialize({"schema_version": SCHEMA_VERSION, "sequence": sequence, "receipt_sha256": receipt_sha256})
    temporary = _stage(directory, HEAD_NAME, raw)
    try:
        os.replace(temporary, directory / HEAD_NAME)  # HEAD is a system pointer; receipts are never replaced
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(directory)


def _ensure_directory(root: Path) -> Path:
    directory = _registry_directory(root)
    directory.mkdir(exist_ok=True)
    info = os.lstat(directory)
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise StudioCoreError("設定登錄路徑不是一般資料夾；不寫入", code="SETTING_REGISTRY_TAMPERED")
    return directory


def _receipt(*, master: dict[str, Any], author_sources_sha256: str, selection: dict[str, Any], entries: Sequence[dict[str, Any]],
             acks_required: Sequence[dict[str, Any]], warnings: Sequence[dict[str, Any]], plan_sha256: str, sequence: int,
             previous_sha256: str | None, source_ref: str, reason: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": RECEIPT_KIND,
        "sequence": sequence,
        "previous_sha256": previous_sha256,
        "master": dict(master),
        "author_sources_sha256": author_sources_sha256,
        "selection": dict(selection),
        "entries": list(entries),
        "acknowledged": [_issue_ref(issue) for issue in acks_required],
        "warnings": [_issue_ref(issue) for issue in warnings],
        "plan_sha256": plan_sha256,
        "source_ref": source_ref,
        "reason": reason,
        "acknowledgement_evidence": ACK_EVIDENCE,
    }


def build_receipt(plan: _Plan, *, sequence: int, previous_sha256: str | None, source_ref: str, reason: str) -> dict[str, Any]:
    warnings = [issue for issue in plan.issues if issue["severity"] == "warn"]
    return _receipt(master=plan.public["master"], author_sources_sha256=plan.public["author_sources_sha256"],
                    selection=plan.selection, entries=plan.entries, acks_required=plan.acks_required, warnings=warnings,
                    plan_sha256=plan.public["plan_sha256"], sequence=sequence, previous_sha256=previous_sha256,
                    source_ref=source_ref, reason=reason)


def _write(root: Path, selection_input: dict[str, Any], acknowledged: list[str], *, source_ref: str, reason: str,
           expected: str) -> dict[str, Any]:
    with project_write_lock(root) as locked:
        registry = read_registry(locked)
        if registry.tampered:
            first = registry.problems[0]
            others = sorted({item["file"] for item in registry.problems} - {first["file"]})
            more = f"；另有問題的檔案：{'、'.join(others[:5])}{'…' if len(others) > 5 else ''}" if others else ""
            raise StudioCoreError(f"設定登錄已被改動或損壞，拒絕寫入：{first['file']}（{first['message']}）{more}；請從專案備份恢復原檔",
                                  code="SETTING_REGISTRY_TAMPERED")
        plan = _plan(locked, selection_input, acknowledged, registry=registry)
        public = plan.public
        if public["plan_sha256"] != expected:
            raise StudioCoreError("登錄計畫已改變（主檔、作者來源、選取、差異、問題、確認清單或登錄紀錄不同）；請重新預覽後再寫入",
                                  code="SETTING_PLAN_CHANGED")
        if plan.unchanged:
            return {**public, "mode": "write", "written": False,
                    "next_step": "所選的鍵與最近一次登錄相同，沒有寫入任何檔案"}
        if not plan.selection["keys"]:
            raise StudioCoreError("選取範圍沒有任何條目或分類列，不能登錄", code="SETTING_SELECTION_EMPTY")
        if plan.errors:
            first = plan.errors[0]
            raise StudioCoreError(f"有 {len(plan.errors)} 個錯誤，不能登錄：{first['message']}（{first['issue_id']}）",
                                  code="SETTING_REGISTER_BLOCKED")
        if plan.unknown:
            raise StudioCoreError(f"確認的問題代號不在本次需確認的清單：{'、'.join(plan.unknown[:5])}", code="SETTING_ACK_UNKNOWN")
        if plan.missing:
            raise StudioCoreError(f"尚有 {len(plan.missing)} 個需確認的問題未確認：{'、'.join(plan.missing[:5])}", code="SETTING_ACK_REQUIRED")
        author_sources.check_reference(locked, plan.config, source_ref, use="setting-register source_ref")
        sequence = plan.registry.committed_sequence + 1
        if sequence > MAX_SEQUENCE:
            raise StudioCoreError("設定登錄已達序號上限", code="SETTING_REGISTRY_FULL")
        receipt = build_receipt(plan, sequence=sequence, previous_sha256=plan.registry.committed_sha256,
                                source_ref=source_ref, reason=reason)
        error = receipt_schema_error(receipt)
        if error is not None:
            raise StudioCoreError(f"收據格式檢查未通過，未寫入：{error}", code="SETTING_REGISTRY_INTERNAL")
        raw = serialize(receipt)
        if len(raw) > RECEIPT_MAX_BYTES:
            raise StudioCoreError(
                f"這次登錄的收據有 {len(raw):,} 位元組，超過 {RECEIPT_MAX_BYTES:,} 位元組上限；請分成較小的選取範圍（例如逐輪或分批 --key）登錄",
                code="SETTING_RECEIPT_TOO_LARGE",
            )
        directory = _ensure_directory(locked)
        name = f"{sequence:06d}.json"
        head_repaired = False
        if plan.registry.state == "behind":
            # REGISTRY-03: repair HEAD for the already committed receipt BEFORE publishing the next one; if that fails,
            # publish nothing, so HEAD can never fall two receipts behind (which verifies as tampered)
            try:
                _write_head(directory, plan.registry.committed_sequence, plan.registry.committed_sha256)
            except OSError as exc:
                raise StudioCoreError(
                    f"HEAD.json 無法修復（{type(exc).__name__}），未寫入新收據；第 {plan.registry.committed_sequence} 筆收據仍視為已登錄。"
                    "請排除 HEAD.json 被占用或唯讀的原因後重新預覽並寫入",
                    code="SETTING_REGISTRY_IO",
                ) from None
            head_repaired = True
        method = _publish_receipt(directory, name, raw)
        digest = _sha256(raw)
        warnings: list[str] = []
        try:
            _write_head(directory, sequence, digest)
        except OSError as exc:
            warnings.append(f"收據已登錄，但 HEAD.json 更新失敗（{type(exc).__name__}）；該收據視為已登錄，下次寫入時先修復 HEAD")
        result = {
            **public,
            "mode": "write",
            "written": True,
            "sequence": sequence,
            "receipt_path": f"{REGISTRY_DIR}/{name}",
            "receipt_sha256": digest,
            "receipt_bytes": len(raw),
            "publish_method": method,
            "head_repaired": head_repaired,
            "source_ref": source_ref,
            "write_warnings": warnings,
            "next_step": "已登錄；可用 setting-history 查詢各鍵的登錄歷程",
        }
        result["registry"] = read_registry(locked).summary()
        return result


@_contained
def register(project: Any, *, round_label: Any = None, keys: Any = None, baseline: Any = False, acknowledge: Any = None,
             write: Any = False, source_ref: Any = None, reason: Any = None, expected_plan_sha256: Any = None) -> dict[str, Any]:
    """setting-register：預設只預覽；寫入需 source_ref、reason 與預覽的 plan_sha256，並在寫入鎖下重新計算整份計畫。"""
    selection_input = _selection_input(round_label, keys, baseline)
    acknowledged = _ack_input(acknowledge)
    if type(write) is not bool:
        raise _fail("write 必須是布林值")
    if write:
        ref = _text_input(source_ref, "--source-ref（實際使用者指示或作者決定的定位）", LIMITS["ref"])
        why = _text_input(reason, "--reason（登錄理由）", LIMITS["reason"])
        expected = _sha_input(expected_plan_sha256)
    elif any(value is not None for value in (source_ref, reason, expected_plan_sha256)):
        raise _fail("--source-ref、--reason 與 --expected-plan-sha256 只用於 --write；預覽不需要")
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = validate_external_project_root(Path(project))
    if not write:
        return _plan(root, selection_input, acknowledged, lock_check=True).public
    return _write(root, selection_input, acknowledged, source_ref=ref, reason=why, expected=expected)


# ---------------------------------------------------------------------------
# scan, history and search (read-only)


@_contained
def scan(project: Any) -> dict[str, Any]:
    """setting-scan：各家族／頁籤／狀態判定的計數、全部問題、未讀入的計數、頁籤、排除與登錄摘要。"""
    root, _config, context, inventory = _load(project)
    registry = read_registry(root)
    lock_issue = _write_lock_issue(root)
    issues = list(inventory.get("issues", [])) + registry.issues() + ([lock_issue] if lock_issue is not None else [])
    severity: dict[str, int] = {}
    for issue in issues:
        severity[issue["severity"]] = severity.get(issue["severity"], 0) + 1
    global_errors = [issue for issue in issues if issue["severity"] == "error" and issue.get("scope") == "global"]
    return {
        "project_root": str(root),
        "parsed": bool(inventory.get("parsed")),
        "format": inventory.get("format"),
        "master": inventory.get("master"),
        "author_sources_sha256": inventory.get("author_sources_sha256"),
        "round_size": inventory.get("round_size"),
        "status_notes": inventory.get("status_notes", []),
        "tabs": inventory.get("tabs", []),
        "preamble": inventory.get("preamble"),
        "excluded_ranges": inventory.get("excluded_ranges", []),
        "exclusions": [{"path": item["path"], "tab": item["tab"], "reason": item["reason"], "decisionRef": item["decisionRef"]}
                       for item in context.spec.excluded],
        "counts": inventory.get("counts", {}),
        "sections": [{"code": item["code"], "line": item["line"], "excluded": bool(item.get("excluded"))}
                     for item in inventory.get("sections", [])],
        "rounds": [{"label": item["label"], "heading_line": item["heading_line"], "tab": item.get("tab"),
                    "members": len(item.get("member_ids", []))} for item in inventory.get("rounds", [])],
        "not_imported": inventory.get("not_imported", {}),
        "duplicate_check": inventory.get("duplicate_check", {}),
        "issues": issues,
        "issue_summary": dict(sorted(severity.items())),
        "writes_blocked": bool(global_errors),
        "registry": {**registry.summary(), "project_write_lock_present": lock_issue is not None},
        "generation_mapping_documentation_only": dict(setting_master.GENERATION_MAPPING),
    }


def _registered_view(sequence: int, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    key = record["key"]
    view = {
        "sequence": sequence,
        "selection_mode": payload["selection"]["mode"],
        "round_label": payload["selection"].get("round_label"),
        "master_sha256_prefix": _short(payload["master"]["sha256"]),
        "status": record["status"],
        "status_raw": record["status_raw"],
        "status_state": record["status_state"],
        "carried_over": record["carried_over"],
        "superseded": record["superseded"],
        "tab": record["tab"],
        "lines": dict(record["lines"]),
        "content_sha256_prefix": _short(record["content_sha256"]),
        "acknowledged": [item["issue_id"] for item in payload["acknowledged"] if key in item["keys"]],
        "acknowledged_global": [item["issue_id"] for item in payload["acknowledged"] if not item["keys"]],
        "source_ref": payload["source_ref"],
        "reason": payload["reason"],
    }
    if record["family"] == "entry":
        view["entry_title"] = record["entry_title"]
    return carried_display(view)


@_contained
def history(project: Any, key: Any) -> dict[str, Any]:
    """setting-history：含此鍵的每筆收據、目前主檔狀態與自上次登錄後的變更；排除後另列 EXCLUDED_SINCE_REGISTRATION。"""
    key = _key_input(key)
    if not isinstance(project, (str, os.PathLike)):
        raise _fail("--project 必須是倉庫外小說專案的路徑")
    root = validate_external_project_root(Path(project))
    config = read_project_config(root)
    registry = read_registry(root)
    registrations = []
    previous: dict[str, Any] | None = None
    latest: tuple[int, dict[str, Any]] | None = None
    for receipt in registry.receipts:
        payload = receipt["payload"]
        record = next((item for item in payload["entries"] if item["key"] == key), None)
        if record is None:
            continue
        view = _registered_view(receipt["sequence"], record, payload)
        view["changed_from_previous"] = changed_fields(previous, record) if previous is not None else None
        registrations.append(view)
        previous = record
        latest = (receipt["sequence"], record)
    current: dict[str, Any]
    issues: list[dict[str, Any]] = list(registry.issues())
    context = None
    inventory: dict[str, Any] | None = None
    try:
        context = _context(root, config)
        inventory = setting_master.scan_context(context)
    except StudioCoreError as exc:
        current = {"available": False, "code": exc.code, "message": str(exc)}
    else:
        if not inventory.get("parsed"):
            errors = [issue for issue in inventory.get("issues", []) if issue.get("severity") == "error"]
            current = {"available": False, "code": errors[0]["code"] if errors else "SETTING_MASTER_UNUSABLE",
                       "message": errors[0]["message"] if errors else "設定主檔無法解析"}
        else:
            matches = setting_master.lookup(inventory, key)
            excluded_lines = [item["line"] for item in inventory.get("excluded_ids", []) if item.get("id") == key]
            if not matches and excluded_lines:
                current = {"available": True, "state": "excluded", "lines": excluded_lines}
            elif not matches:
                current = {"available": True, "state": "absent"}
            elif len(matches) > 1:
                current = {"available": True, "state": "duplicate", "lines": [item["lines"]["start"] for item in matches]}
            else:
                record = entry_record(matches[0])
                current = {"available": True, "state": "present", "record": carried_display(record, matches[0])}
                if latest is not None:
                    changed = changed_fields(latest[1], record)
                    current["changed_since_last_registration"] = bool(changed)
                    current["changed_fields"] = changed
                    current["lines_moved"] = latest[1]["lines"] != record["lines"]
            current["issues"] = [issue for issue in inventory.get("issues", []) if key in issue.get("keys", [])]
    if latest is not None and context is not None and inventory is not None and inventory.get("parsed"):
        excluded = _excluded_issue(key, latest[1], context, inventory)
        if excluded is not None:
            issues.append(excluded)
    elif latest is not None and context is not None:
        codes = _excluded_codes(context)
        tab = latest[1].get("tab")
        if isinstance(tab, str) and tab.casefold() in codes:
            issues.append(setting_master.make_issue(
                "EXCLUDED_SINCE_REGISTRATION", keys=[key], raw=[tab],
                message=f"{key} 登錄時位於頁籤 {tab}，現已由作者排除；系統不再從該處取設定，登錄紀錄只供查詢"))
    return {
        "key": key,
        "registered": bool(registrations),
        "registrations": registrations,
        "latest_sequence": latest[0] if latest is not None else None,
        "current": current,
        "excluded_since_registration": any(issue["code"] == "EXCLUDED_SINCE_REGISTRATION" for issue in issues),
        "issues": issues,
        "registry": registry.summary(),
        "acknowledgement_evidence": ACK_EVIDENCE,
    }


def _search_view(record: dict[str, Any], *, registered: tuple[int, dict[str, Any]] | None, registered_only: bool,
                 item: dict[str, Any] | None = None) -> dict[str, Any]:
    view = {name: record.get(name) for name in ("key", "family", "tab", "status", "status_raw", "status_state",
                                                "carried_over", "superseded")}
    view = carried_display(view, item)
    view["lines"] = dict(record["lines"])
    if record["family"] == "entry":
        view["id"] = record["id"]
        view["entry_title"] = record.get("entry_title")
    view["registered_only"] = registered_only
    if registered is None:
        view["registered"] = None
    else:
        sequence, prior = registered
        view["registered"] = {"sequence": sequence, "status": prior["status"], "status_state": prior["status_state"],
                              "tab": prior["tab"], "content_sha256_prefix": _short(prior["content_sha256"])}
        if prior["family"] == "entry":
            view["registered"]["entry_title"] = prior["entry_title"]
        if not registered_only:
            view["changed_since_registration"] = bool(changed_fields(prior, record))
    return view


def _matches(record: dict[str, Any], *, text: str | None, tab: str | None, status: str | None,
             numeric_range: tuple[int, int] | None) -> bool:
    if text is not None:
        needle = _fold(text)
        haystack = [record.get("key"), record.get("entry_title"), record.get("status_raw")]
        if not any(isinstance(value, str) and needle in _fold(value) for value in haystack):
            return False
    if tab is not None:
        value = record.get("tab")
        if tab == "_":
            if value is not None:
                return False
        elif not isinstance(value, str) or value.casefold() != tab.casefold():
            return False
    if status is not None:
        if status == "unresolved":
            if record.get("status") is not None:
                return False
        elif record.get("status") != status:
            return False
    if numeric_range is not None:
        identifier = record.get("id") if record.get("family") == "entry" else None
        if not (isinstance(identifier, str) and identifier.isascii() and identifier.isdigit() and len(identifier) <= 9):
            return False
        if not numeric_range[0] <= int(identifier) <= numeric_range[1]:
            return False
    return True


@_contained
def search(project: Any, *, text: Any = None, tab: Any = None, status: Any = None, round_label: Any = None,
           similar_to: Any = None, include_registered: Any = False) -> dict[str, Any]:
    """setting-search（唯讀）：條件以 AND 組合；--similar-to 只提供標題重複／相近提示；--include-registered 加入只存在於收據的鍵。"""
    text = _text_input(text, "--text", LIMITS["text"], required=False)
    tab = _text_input(tab, "--tab（頁籤代號；未分頁時用 _）", LIMITS["tab_chars"], required=False)
    if tab is not None:
        tab = tab.strip()
    if status is not None and status not in STATUS_FILTERS:
        raise _fail(f"--status 只接受 {'、'.join(STATUS_FILTERS)}")
    numeric_range = None
    if round_label is not None:
        start, end, _label = _round_input(round_label)
        numeric_range = (start, end)
    titles = _list_input(similar_to, "--similar-to", max_items=LIMITS["similar_to"], max_chars=LIMITS["similar_chars"])
    if type(include_registered) is not bool:
        raise _fail("include_registered 必須是布林值")
    root, _config, context, inventory = _load(project)
    _require_parsed(inventory)
    if numeric_range is not None and inventory.get("format") == setting_master.FORMAT_3X:
        raise StudioCoreError("3.x 段落格式的設定主檔沒有數字編號，--round 不適用；請改用 --tab <章節代號>、--text 或 --status 查詢",
                              code="SETTING_ROUND_NOT_APPLICABLE")
    registry = read_registry(root)
    latest = registry.latest_records()
    current_keys: set[str] = set()
    issue_codes: dict[str, set[str]] = {}
    for issue in inventory.get("issues", []):
        for key in issue.get("keys", []):
            issue_codes.setdefault(key, set()).add(issue["code"])
    results = []
    for item in [*inventory.get("entries", []), *inventory.get("rows", [])]:
        record = entry_record(item)
        current_keys.add(record["key"])
        if not _matches(record, text=text, tab=tab, status=status, numeric_range=numeric_range):
            continue
        view = _search_view(record, registered=latest.get(record["key"]), registered_only=False, item=item)
        view["issue_codes"] = sorted(issue_codes.get(record["key"], set()))
        results.append(view)
    issues: list[dict[str, Any]] = list(registry.issues())
    registered_only = []
    if include_registered:
        for key, (sequence, record) in latest.items():
            if key in current_keys or not _matches(record, text=text, tab=tab, status=status, numeric_range=numeric_range):
                continue
            view = _search_view(record, registered=(sequence, record), registered_only=True)
            excluded = _excluded_issue(key, record, context, inventory)
            view["excluded_since_registration"] = excluded is not None
            if excluded is not None:
                issues.append(excluded)
            registered_only.append(view)
        registered_only.sort(key=lambda view: setting_master.natural_key(view["key"]))
    similar = []
    for title in titles:
        found = setting_master.similar_titles(inventory, title)
        if include_registered:
            pseudo = {"entries": [{"id": record["key"], "entry_title": record["entry_title"], "line": record["lines"]["start"]}
                                  for key, (_sequence, record) in latest.items()
                                  if record["family"] == "entry" and key not in current_keys]}
            extra = setting_master.similar_titles(pseudo, title)
            found["registered_only_exact"] = extra["exact"]
            found["registered_only_near"] = extra["near"]
        similar.append(found)
    combined = results + registered_only
    return {
        "filters": {"text": text, "tab": tab, "status": status,
                    "round": None if numeric_range is None else f"{numeric_range[0]}–{numeric_range[1]}",
                    "similar_to": titles, "include_registered": include_registered},
        "match_count": len(combined),
        "results": combined,
        "similar": similar,
        "similar_is_hint_only": True,
        "issues": issues,
        "registry": registry.summary(),
    }


__all__ = [
    "ACK_EVIDENCE", "HEAD_NAME", "LIMITS", "RECEIPT_KIND", "RECEIPT_MAX_BYTES", "REGISTRY_DIR", "RegistryState",
    "TEXT_BYTES_MAX", "build_receipt", "carried_display", "changed_fields", "entry_record", "history", "read_registry",
    "receipt_schema_error", "register", "scan", "search", "serialize",
]

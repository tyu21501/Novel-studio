"""受限檔案交換：只包裝既有帳本操作，不執行任意命令或產生隔離證明。"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
import stat
from typing import Any

from runtime.studio import studio_core as core
from runtime.studio.task_lock import regular_project_path, task_write_lock

CONTRACT = Path(__file__).resolve().parents[2] / ".agents/skills/novel-studio/contracts/file-exchange.schema.json"
MAX_METADATA_BYTES = 65536
MAX_RECEIPTS = 1024


def fail(code: str = "INVALID_EXCHANGE") -> None:
    raise core.StudioCoreError("交換檔的契約、身分、版本或雜湊驗證失敗；未套用操作。", code=code)


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            fail("DUPLICATE_EXCHANGE_KEY")
        result[key] = value
    return result


def read_metadata(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_METADATA_BYTES + 1)
        if len(raw) > MAX_METADATA_BYTES:
            fail("EXCHANGE_TOO_LARGE")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=lambda _: fail())
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        raise core.StudioCoreError("無法讀取受限交換中繼資料。", code="INVALID_EXCHANGE_JSON") from exc
    if not isinstance(data, dict):
        fail()
    return data


def _validate(value: Any, schema: dict, root: dict) -> None:
    """僅支援本契約用到的 JSON Schema 子集；資料契約是唯一欄位來源。"""
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            fail()
        return _validate(value, root["$defs"][ref.removeprefix("#/$defs/")], root)
    if "oneOf" in schema:
        matches = 0
        for branch in schema["oneOf"]:
            try:
                _validate(value, branch, root)
                matches += 1
            except core.StudioCoreError:
                pass
        if matches != 1:
            fail()
    kind = schema.get("type")
    types = {"object": dict, "string": str, "integer": int, "boolean": bool, "array": list}
    if kind is not None and (kind not in types or type(value) is not types[kind]):
        fail()
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        fail()
    if "enum" in schema and value not in schema["enum"]:
        fail()
    if kind == "object":
        if any(key not in value for key in schema.get("required", [])) or len(value) > schema.get("maxProperties", len(value)):
            fail()
        for key, item in value.items():
            child = schema.get("properties", {}).get(key, schema.get("additionalProperties", True))
            if child is False:
                fail()
            if isinstance(child, dict):
                _validate(item, child, root)
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            fail()
        if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
            fail()
    elif kind == "integer" and value < schema.get("minimum", value):
        fail()


def validate_packet(packet: dict) -> None:
    schema = read_metadata(CONTRACT)
    _validate(packet, schema, schema)
    _validate(packet["arguments"], schema["$defs"][packet["operation"]], schema)


def _file(root: Path, path: Path) -> Path:
    # 絕對路徑僅用於宿主選擇的請求／參數檔，不能出現在交換封包內。
    absolute = path.expanduser().absolute()
    try:
        relative = absolute.relative_to(root).as_posix()
    except ValueError:
        # Windows 短路徑別名必須先核對實際解析範圍。
        resolved = absolute.resolve()
        if not resolved.is_relative_to(root):
            fail("EXCHANGE_OUTSIDE_PROJECT")
        relative = resolved.relative_to(root).as_posix()
        if any(p.is_symlink() or (p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)) for p in (absolute, *absolute.parents)):
            fail("EXCHANGE_LINK_PATH")
    return regular_project_path(root, relative)


def _input(root: Path, packet: dict) -> Path:
    args = packet["arguments"]
    relative = args["path" if packet["operation"] == "record_artifact" else "handoff"]
    if not relative.startswith(f".studio-work/{packet['task']['task_id']}/"):
        fail("EXCHANGE_INPUT_OUTSIDE_TASK")
    if packet["input"]["path"] != relative:
        fail("EXCHANGE_INPUT_MISMATCH")
    path = regular_project_path(root, relative)
    if path.name.casefold() in {"task-state.json", "recovery-manifest.json"} or not path.is_file():
        fail("INVALID_EXCHANGE_INPUT")
    return path


def _project_binding(root: Path) -> dict:
    path = root / "novel.project.json"
    data = read_metadata(path)
    return {"project_id": data["projectId"], "config_sha256": core.sha256_file(path)}


def prepare(project: Path, task: str, mode: str, task_revision: str, exchange_id: str, operation: str, arguments: Path) -> dict:
    root = core.validate_external_project_root(project)
    args = read_metadata(_file(root, arguments))
    ledger = core.TaskStateLedger(root, task, mode, task_revision)
    regular_project_path(root, f".studio-work/{task}/task-state.json")
    state = ledger.load(create=False)
    packet = {
        "schema_version": "1.0.0", "exchange_id": exchange_id, "project": _project_binding(root),
        "task": {"task_id": task, "primary_mode": mode, "task_revision": task_revision},
        "precondition": {"state_revision": state["state_revision"], "state_sha256": core.sha256_file(ledger.state_path)},
        "operation": operation, "arguments": args,
        "input": {"path": args.get("path", args.get("handoff")), "sha256": "0" * 64},
    }
    validate_packet(packet)
    packet["input"]["sha256"] = core.sha256_file(_input(root, packet))
    return packet


class _BufferedLedger(core.TaskStateLedger):
    """只可用於既存任務的 record_artifact／record_handoff，禁止直接寫檔。"""
    def load(self, *, create: bool = True) -> dict:
        return self.pending

    def _save(self, state: dict) -> None:
        self.pending = state


def apply(project: Path, request: Path) -> dict:
    root = core.validate_external_project_root(project)
    packet = read_metadata(_file(root, request))
    validate_packet(packet)
    task = packet["task"]
    with task_write_lock(root, task["task_id"]):
        try:
            return _apply_locked(root, packet)
        except core.StudioCoreError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise core.StudioCoreError("交換操作未能完成；請核對帳本收據後重送相同請求。", code="EXCHANGE_COMMIT_FAILED") from exc


def _apply_locked(root: Path, packet: dict) -> dict:
    task = packet["task"]
    if _project_binding(root) != packet["project"]:
        fail("EXCHANGE_PROJECT_MISMATCH")
    ledger = core.TaskStateLedger(root, task["task_id"], task["primary_mode"], task["task_revision"])
    state = ledger.load(create=False)
    receipts = state.get("exchange_receipts", {})
    schema = read_metadata(CONTRACT)
    _validate(receipts, {"type": "object", "maxProperties": MAX_RECEIPTS, "additionalProperties": {"$ref": "#/$defs/receipt"}}, schema)
    digest = core.payload_sha256(packet)
    existing = receipts.get(packet["exchange_id"])
    if existing:
        if existing["request_sha256"] != digest:
            fail("EXCHANGE_ID_CONFLICT")
        if core.payload_sha256(existing["result"]) != existing["result_sha256"]:
            fail("EXCHANGE_RECEIPT_CORRUPT")
        return {"idempotent": True, "receipt": existing, "current_state_revision": state["state_revision"]}
    if len(receipts) >= MAX_RECEIPTS:
        fail("EXCHANGE_RECEIPT_LIMIT")
    before = packet["precondition"]
    path = _input(root, packet)

    def unchanged() -> None:
        if core.sha256_file(ledger.state_path) != before["state_sha256"] or state["state_revision"] != before["state_revision"]:
            fail("EXCHANGE_STALE_STATE")
        if core.sha256_file(path) != packet["input"]["sha256"]:
            fail("EXCHANGE_STALE_INPUT")
        if _project_binding(root) != packet["project"]:
            fail("EXCHANGE_PROJECT_MISMATCH")

    unchanged()
    buffered = _BufferedLedger(root, task["task_id"], task["primary_mode"], task["task_revision"])
    buffered.pending = deepcopy(state)
    args = packet["arguments"]
    if packet["operation"] == "record_artifact":
        # 被重新登錄的單一產物可有新版本；其餘既存產物仍必須完整。
        check = deepcopy(state)
        check["artifacts"].pop(args["path"], None)
        if not ledger.verify_artifact_ledger(check)["ok"]:
            fail("EXCHANGE_ARTIFACT_DRIFT")
        result = buffered.record_artifact(args["path"], **{key: value for key, value in args.items() if key != "path"})
    else:
        if not ledger.verify_artifact_ledger(state)["ok"]:
            fail("EXCHANGE_ARTIFACT_DRIFT")
        handoff = read_metadata(path)
        if core._has_text_leak_key(handoff):
            fail("EXCHANGE_RAW_CONTENT")
        result = buffered.record_handoff(handoff)
    candidate = buffered.pending
    # 即使核心操作本身是重播，新交換收據也必須取得新的帳本版本。
    candidate["state_revision"] = max(candidate["state_revision"], state["state_revision"] + 1)
    result["state_revision"] = candidate["state_revision"]
    receipt = {
        "exchange_id": packet["exchange_id"], "request_sha256": digest,
        "operation": packet["operation"], "status": "LOCAL_OPERATION_COMMITTED",
        "before": before, "after_state_revision": candidate["state_revision"], "input": packet["input"],
        "result": result, "result_sha256": core.payload_sha256(result),
    }
    _validate(receipt, schema["$defs"]["receipt"], schema)
    if len(core.canonical_json_bytes(receipt)) > MAX_METADATA_BYTES:
        fail("EXCHANGE_TOO_LARGE")
    candidate.setdefault("exchange_receipts", {})[packet["exchange_id"]] = receipt
    unchanged()
    # 同一次原子置換保存操作結果與收據，不存在「已寫狀態、未寫收據」窗口。
    core.atomic_write_json(ledger.state_path, candidate)
    return {"idempotent": False, "receipt": receipt, "current_state_revision": candidate["state_revision"]}

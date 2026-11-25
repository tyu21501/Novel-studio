"""精確研究提交綁定與授權收據格式；不核准、不查核 current、不執行交易。"""
from __future__ import annotations

from datetime import datetime
import hashlib
import importlib.util
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any

from runtime.studio.research_recipes import TASK
from runtime.studio.studio_core import StudioCoreError


_CODE_ROOT = Path(__file__).resolve().parents[2]
MAX_BINDING_BYTES = 4096
MAX_GRANT_BYTES = 65536
MAX_ATTESTATION_BYTES = 32768
MAX_STATE_BYTES = 4 * 1024 * 1024
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
TRANSACTION = re.compile(r"TX-V3-TXT-BOUNDARY-[A-Z0-9][A-Z0-9-]{2,60}\Z")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z")
BINDING_FIELDS = frozenset({
    "schema_version", "kind", "bundle_path", "bundle_manifest_sha256", "plan_file_sha256",
    "plan_payload_sha256", "before_manifest_sha256", "transaction_id",
})
GRANT_FIELDS = frozenset({
    "schema_version", "kind", "decision", "scope_sha256", "issuer_id", "authorization_id",
    "issued_at", "attestation",
})


class ResearchCommitError(StudioCoreError):
    def __init__(self, code: str):
        super().__init__("研究提交綁定或授權收據格式無效；未授予核准或執行任何交易。", code=code)


def _reject(code: str):
    raise ResearchCommitError(code) from None


def _encoded(value: Any, limit: int, code: str) -> bytes:
    """先限制結構與字串總量，再產生與帳本相同的標準 JSON 位元組。"""
    nodes, characters = 0, 0

    def walk(item, depth=0):
        nonlocal nodes, characters
        nodes += 1
        if depth > 32 or nodes > 32768:
            _reject(code)
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    _reject(code)
                walk(key, depth + 1)
                walk(child, depth + 1)
        elif type(item) is list:
            for child in item:
                walk(child, depth + 1)
        elif type(item) is str:
            characters += len(item)
            if characters > limit:
                _reject(code)
        elif type(item) is int:
            if item.bit_length() > 332:
                _reject(code)
        elif type(item) is float:
            if not math.isfinite(item):
                _reject(code)
        elif type(item) not in (bool, type(None)):
            _reject(code)

    try:
        walk(value)
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
        if len(raw) > limit:
            _reject(code)
        return raw
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        _reject(code)


def _digest(value: Any, limit=MAX_STATE_BYTES) -> str:
    return hashlib.sha256(_encoded(value, limit, "RESEARCH_COMMIT_BINDING_INVALID")).hexdigest()


def _hash(value) -> bool:
    return type(value) is str and SHA256.fullmatch(value) is not None


def _relative(value: Any) -> str:
    if (type(value) is not str or not 1 <= len(value) <= 1024
            or "\\" in value or ":" in value or any(ord(char) < 32 for char in value)):
        _reject("RESEARCH_COMMIT_PATH_INVALID")
    path = PurePosixPath(value)
    if (path.is_absolute() or any(part in ("", ".", "..") or part.endswith((" ", "."))
                                  for part in value.split("/")) or path.as_posix() != value):
        _reject("RESEARCH_COMMIT_PATH_INVALID")
    return value


def validate_binding(value: Any) -> dict:
    """只驗封閉中繼資料；雜湊與結構不能代替實際載入或宿主核准。"""
    code = "RESEARCH_COMMIT_BINDING_INVALID"
    if (type(value) is not dict or set(value) != BINDING_FIELDS
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["kind"] != "TXT_BOUNDARY_COMMIT_BINDING"
            or not all(_hash(value[key]) for key in (
                "bundle_manifest_sha256", "plan_file_sha256", "plan_payload_sha256", "before_manifest_sha256"))
            or type(value["transaction_id"]) is not str or not TRANSACTION.fullmatch(value["transaction_id"])):
        _reject(code)
    relative = _relative(value["bundle_path"])
    if relative.split("/", 1)[0].casefold() == ".research-work":
        _reject("RESEARCH_COMMIT_PATH_INVALID")
    return json.loads(_encoded(value, MAX_BINDING_BYTES, code))


def validate_grant_digest(receipt: Any, expected_scope_sha256: Any) -> dict:
    """依預期摘要驗收據格式；不證明摘要來源、宿主證明或真正使用者核准。"""
    code = "RESEARCH_COMMIT_GRANT_INVALID"
    if (type(receipt) is not dict or set(receipt) != GRANT_FIELDS
            or type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1
            or receipt["kind"] != "RESEARCH_COMMIT_AUTHORIZATION"
            or type(receipt["decision"]) is not str or receipt["decision"] not in {"approved", "denied"}
            or not _hash(receipt["scope_sha256"])
            or not all(type(receipt[key]) is str and TASK.fullmatch(receipt[key])
                       for key in ("issuer_id", "authorization_id"))
            or type(receipt["issued_at"]) is not str or not TIMESTAMP.fullmatch(receipt["issued_at"])
            or type(receipt["attestation"]) is not dict or not receipt["attestation"]
            or not _hash(expected_scope_sha256)):
        _reject(code)
    try:
        parsed = datetime.fromisoformat(receipt["issued_at"].replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            _reject(code)
    except (TypeError, ValueError, OverflowError):
        _reject(code)
    _encoded(receipt["attestation"], MAX_ATTESTATION_BYTES, code)
    if receipt["scope_sha256"] != expected_scope_sha256:
        _reject(code)
    return json.loads(_encoded(receipt, MAX_GRANT_BYTES, code))


def validate_grant(receipt: Any, scope: Any) -> dict:
    """只驗收據格式與 scope 摘要；真正證明必須另由預先注入的宿主核驗。"""
    code = "RESEARCH_COMMIT_GRANT_INVALID"
    if type(scope) is not dict or not scope:
        _reject(code)
    expected = hashlib.sha256(_encoded(scope, MAX_STATE_BYTES, code)).hexdigest()
    return validate_grant_digest(receipt, expected)


def _bundle_module():
    """只從已安裝倉庫的固定腳本載入；root_repo 或 CLI 不能指定可執行模組。"""
    directory = _CODE_ROOT / "scripts"
    path = directory / "v3_txt_boundary_prepared_bundle.py"
    name = "v3_txt_boundary_prepared_bundle"
    try:
        existing = sys.modules.get(name)
        if existing is not None:
            if Path(existing.__file__).resolve() != path.resolve():
                _reject("RESEARCH_COMMIT_ADAPTER_INVALID")
            return existing
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            _reject("RESEARCH_COMMIT_ADAPTER_INVALID")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            if sys.modules.get(name) is module:
                del sys.modules[name]
            raise
        return module
    except (OSError, ValueError, TypeError, AttributeError, ImportError, RuntimeError):
        _reject("RESEARCH_COMMIT_ADAPTER_INVALID")


def _inside(snapshots, workspace: Path, relative: str) -> Path:
    path = snapshots._checked_path(workspace / _relative(relative))
    if path == workspace or not path.is_relative_to(workspace):
        _reject("RESEARCH_COMMIT_PATH_INVALID")
    return path


def binding(root_repo: Path, workspace: Path, state: dict, bundle_path: Path,
            expected_manifest_sha256: str) -> dict:
    """核對外部保存包與帳本成果的精確綁定；不宣稱目前世代有效或已取得批准。"""
    try:
        if (type(state) is not dict or not isinstance(root_repo, Path) or not isinstance(workspace, Path)
                or not isinstance(bundle_path, Path) or not root_repo.is_absolute() or not workspace.is_absolute()
                or not _hash(expected_manifest_sha256)):
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        state = json.loads(_encoded(state, MAX_STATE_BYTES, "RESEARCH_COMMIT_BINDING_INVALID"))
        module = _bundle_module()
        snapshots = module.snapshots
        repo = snapshots._root(root_repo)
        work = snapshots._root(workspace)
        if repo == work or repo.is_relative_to(work) or work.is_relative_to(repo):
            _reject("RESEARCH_COMMIT_PATH_INVALID")
        target = snapshots._checked_path(bundle_path if bundle_path.is_absolute() else work / bundle_path)
        if not target.is_dir() or target == work or not target.is_relative_to(work):
            _reject("RESEARCH_COMMIT_PATH_INVALID")
        directory_identities = {path: snapshots._identity(path.lstat()) for path in (repo, work, target)}
        relative = _relative(target.relative_to(work).as_posix())
        if relative.split("/", 1)[0].casefold() == ".research-work":
            _reject("RESEARCH_COMMIT_PATH_INVALID")
        task = state.get("task")
        if (type(task) is not dict or type(task.get("recipe")) is not dict
                or task["recipe"].get("recipe_id") != "source-curation"
                or type(task.get("task_id")) is not str or not TASK.fullmatch(task["task_id"])
                or not _hash(state.get("source_snapshot_sha256"))):
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        sources = state.get("source_bindings")
        if type(sources) is not list or not 1 <= len(sources) <= 64:
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        for source in sources:
            if type(source) is not dict or type(source.get("path")) is not str:
                _reject("RESEARCH_COMMIT_BINDING_INVALID")
            source_path = _inside(snapshots, work, source["path"])
            if not source_path.is_file() or source_path == target or source_path.is_relative_to(target) or target.is_relative_to(source_path):
                _reject("RESEARCH_COMMIT_PATH_INVALID")
        if state["source_snapshot_sha256"] != _digest(sources):
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        artifacts = state.get("artifacts")
        if type(artifacts) is not dict or not {"candidate", "review"}.issubset(artifacts):
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        review_kind = "adjudication" if "adjudication" in artifacts else "review"
        documents = {}
        for kind in ("candidate", review_kind):
            artifact = artifacts[kind]
            if type(artifact) is not dict or set(artifact) != {"path", "sha256"} or not _hash(artifact["sha256"]):
                _reject("RESEARCH_COMMIT_BINDING_INVALID")
            path = _inside(snapshots, work, artifact["path"])
            task_directory = work / ".research-work" / task["task_id"]
            if not path.is_relative_to(task_directory):
                _reject("RESEARCH_COMMIT_PATH_INVALID")
            raw = snapshots._read(path, MAX_STATE_BYTES)
            if hashlib.sha256(raw).hexdigest() != artifact["sha256"]:
                _reject("RESEARCH_COMMIT_BINDING_INVALID")
            documents[kind] = (raw, snapshots._json(raw), path)
        review_target = json.loads(_encoded(state.get("review_target"), MAX_STATE_BYTES,
                                            "RESEARCH_COMMIT_BINDING_INVALID"))
        if type(review_target) is not dict:
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        if review_kind == "adjudication":
            review_target["producer_contexts"].append(state["executions"]["review"]["context_id"])
        prepared = module.load_bundle(repo, target, expected_manifest_sha256=expected_manifest_sha256)
        plan = prepared.plan
        expected = {
            "task_id": task["task_id"], "task_sha256": _digest(task),
            "source_snapshot_sha256": state["source_snapshot_sha256"],
            "candidate_file_sha256": hashlib.sha256(documents["candidate"][0]).hexdigest(),
            "review_sha256": _digest(documents[review_kind][1]),
            "review_target_sha256": _digest(review_target),
        }
        if any(plan.get(key) != value for key, value in expected.items()):
            _reject("RESEARCH_COMMIT_SCOPE_MISMATCH")
        if (prepared.manifest_sha256 != expected_manifest_sha256
                or plan["before_snapshot_manifest_sha256"] != prepared.before.manifest_sha256):
            _reject("RESEARCH_COMMIT_BINDING_INVALID")
        for raw, _, path in documents.values():
            if snapshots._read(path, MAX_STATE_BYTES) != raw:
                _reject("RESEARCH_COMMIT_BINDING_INVALID")
        for path, identity in directory_identities.items():
            snapshots._guard_directory(path, identity)
        return validate_binding({
            "schema_version": 1, "kind": "TXT_BOUNDARY_COMMIT_BINDING", "bundle_path": relative,
            "bundle_manifest_sha256": prepared.manifest_sha256,
            "plan_file_sha256": hashlib.sha256(prepared.plan_bytes).hexdigest(),
            "plan_payload_sha256": plan["payload_sha256"],
            "before_manifest_sha256": prepared.before.manifest_sha256,
            "transaction_id": plan["transaction_id"],
        })
    except ResearchCommitError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError,
            OverflowError, RecursionError):
        _reject("RESEARCH_COMMIT_BINDING_INVALID")

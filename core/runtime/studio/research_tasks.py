"""倉庫外研究帳本；候選、宿主覆核及正式交易各自驗證，不假造研究資格。"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Any, Protocol
from uuid import uuid4

from runtime.studio import research_recipes, role_registry
from runtime.studio import research_commit
from runtime.studio.reader_trust import strict_json
from runtime.studio.studio_core import StudioCoreError, overlaps_protected_root, protected_root
from runtime.studio.model_policy import valid_model_effort

ROOT = Path(__file__).resolve().parents[2]
MARKER = "novel.research.json"
STATES = {"PLANNED", "RUNNING", "NEEDS_REVIEW", "READY_TO_COMMIT", "COMMITTED", "PAUSED", "BLOCKED"}
MAX_STATE_BYTES = 4 * 1024 * 1024
OPERATIONS = {"run", "review", "adjudicate", "pause", "resume", "commit", "reconcile", "authorize-commit"}
EXECUTION_OPERATIONS = {"run", "review", "adjudicate", "commit", "authorize-commit"}


class ResearchHost(Protocol):
    """只能由宿主組裝注入；CLI／MCP 不能指定實作、執行檔或驗證旗標。"""

    def execute(self, task: dict, sources: list[dict], *, attempt_id: str,
                candidate: Path | None) -> dict: ...

    def adjudicate(self, task: dict, sources: list[dict], *, attempt_id: str,
                   candidate: Path, prior_review: Path, binding: dict) -> dict: ...

    def verify_execution(self, receipt: dict, expected: dict) -> dict: ...

    def verify_review(self, review: dict, target: dict) -> dict: ...

    def authorize_commit(self, scope: dict) -> dict: ...

    def inspect_prepared_commit(self, scope: dict, binding: dict) -> dict:
        """完整重建領域計畫、核對 current 與來源；不是使用者核准。"""
        ...

    def verify_commit_authorization(self, receipt: dict, scope: dict) -> dict: ...

    def commit(self, scope: dict) -> dict: ...

    def verify_commit(self, receipt: dict, scope: dict) -> dict: ...

    def reconcile(self, scope: dict) -> dict: ...

    def verify_reconciliation(self, receipt: dict, scope: dict) -> dict: ...


def fail(code: str) -> None:
    raise StudioCoreError("研究工作區、來源、契約或恢復驗證失敗；未授予研究資格。", code=code) from None


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def verified(callback, *args) -> bool:
    try:
        result = callback(*args)
        return isinstance(result, dict) and result.get("ok") is True
    except Exception:
        return False


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        checksum = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
        return checksum.hexdigest()


def identifier(value: str) -> str:
    if not isinstance(value, str) or not research_recipes.TASK.fullmatch(value):
        fail("INVALID_RESEARCH_ID")
    return value


def no_links(path: Path) -> None:
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0)
                                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            fail("RESEARCH_LINK_PATH")


def external_root(path: Path) -> Path:
    if not path.is_absolute():
        fail("RESEARCH_ABSOLUTE_PATH_REQUIRED")
    no_links(path)
    root = path.resolve()
    # 與小說專案同一條規則：核心位於宿主安裝包內時，保護範圍是整個安裝包資料夾（見 studio_core.protected_root）。
    guarded = protected_root(ROOT)
    if overlaps_protected_root(root, guarded):
        fail("RESEARCH_REPOSITORY_OVERLAP")
    if any((item / ".git").exists() for item in (root, *root.parents)):
        fail("RESEARCH_GIT_WORKSPACE_REFUSED")
    if any((item / "novel.project.json").exists() for item in (root, *root.parents)):
        fail("RESEARCH_NOVEL_PROJECT_OVERLAP")
    return root


def inside(root: Path, value: str | Path) -> Path:
    path = Path(value)
    if any(":" in part or "\x00" in part for part in path.parts[1:] if part != path.anchor):
        fail("RESEARCH_PATH_ESCAPE")
    if not path.is_absolute():
        if ".." in path.parts or ":" in str(path):
            fail("RESEARCH_PATH_ESCAPE")
        path = root / path
    no_links(path)
    path = path.resolve()
    if path == root or not path.is_relative_to(root):
        fail("RESEARCH_PATH_ESCAPE")
    return path


def atomic_json(path: Path, value: dict) -> None:
    raw = canonical(value) + b"\n"
    if len(raw) > MAX_STATE_BYTES:
        fail("RESEARCH_METADATA_TOO_LARGE")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".research-write-", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def initialize(path: Path) -> dict:
    root = external_root(path)
    marker = inside(root, MARKER)
    if marker.exists():
        return workspace(root)[1]
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        fail("RESEARCH_INIT_REQUIRES_EMPTY_DIRECTORY")
    root.mkdir(parents=True, exist_ok=True)
    descriptor = {"schema_version": 1, "workspace_id": str(uuid4()), "kind": "research",
                  "raw_content_in_git": False, "paid_api_authorized": False}
    # 初始化不覆寫；與其他初始化競爭時由使用者重新讀取既有描述檔。
    with marker.open("xb") as stream:
        stream.write(canonical(descriptor) + b"\n")
    return descriptor


def workspace(path: Path) -> tuple[Path, dict]:
    root = external_root(path)
    descriptor = strict_json(inside(root, MARKER), 16384)
    if (set(descriptor) != {"schema_version", "workspace_id", "kind", "raw_content_in_git", "paid_api_authorized"}
            or type(descriptor["schema_version"]) is not int or descriptor["schema_version"] != 1
            or not isinstance(descriptor["workspace_id"], str) or not descriptor["workspace_id"]
            or descriptor["kind"] != "research" or descriptor["raw_content_in_git"] is not False
            or descriptor["paid_api_authorized"] is not False):
        fail("INVALID_RESEARCH_WORKSPACE")
    return root, descriptor


STANDARD_EXECUTION_POLICY = "standard-v1"
FAST_EXECUTION_POLICY = "sol-ultra-fast-v2"
FAST_EXECUTION_DISCRIMINATORS = frozenset({"policy_version", "fast_policy_evidence"})
FAST_EXECUTION_METADATA = frozenset({
    "policy_version", "policy_sha256", "connection_id", "authority_epoch",
    "model_catalog_sha256", "request_sha256", "input_sha256", "input_manifest_sha256",
    "checkpoint_sha256", "fast_policy_evidence",
})
FAST_EXECUTION_FIELDS = FAST_EXECUTION_METADATA | {
    "schema_version", "workspace_id", "role", "context_id", "turn_id", "attempt_id",
    "model_version", "model", "service_tier", "authentication", "effort",
    "maximum_advertised_effort", "task_sha256", "source_snapshot_sha256", "artifact_sha256",
}
FAST_EXPECTED_FIELDS = frozenset({
    "workspace_id", "task_sha256", "source_snapshot_sha256", "artifact_sha256", "role",
})


def fast_execution_binding(receipt: Any, role: str, expected: dict, *, phase="complete") -> dict:
    """Validate V2 receipt structure and derive an independently selected scope.

    This is not authentication.  The expected task/artifact scope comes from the
    ledger/issuer, while top-level execution metadata is separately tied to the
    saved dispatch by DurableResearchHost.  A reconciliation scope derives from
    the original complete receipt; its fresh proof must be authenticated later.
    """
    try:
        from integrations import model_service_policy as service_policy
        optional = {"adjudication_binding_sha256"}
        if (type(receipt) is not dict or not FAST_EXECUTION_FIELDS <= set(receipt)
                or not set(receipt) <= FAST_EXECUTION_FIELDS | optional
                or type(expected) is not dict or not FAST_EXPECTED_FIELDS <= set(expected)
                or not set(expected) <= FAST_EXPECTED_FIELDS | optional
                or type(receipt["schema_version"]) is not int or receipt["schema_version"] != 2
                or receipt["policy_version"] != FAST_EXECUTION_POLICY
                or receipt["role"] != role or expected["role"] != role
                or set(receipt) & optional != set(expected) & optional
                or any(receipt.get(key) != value for key, value in expected.items())
                or phase not in {"complete", "reconcile"}):
            fail("RESEARCH_FAST_EXECUTION_INVALID")
        if (not all(type(receipt[key]) is str and receipt[key].strip() and len(receipt[key]) <= 128
                    for key in ("workspace_id", "role", "context_id", "turn_id", "attempt_id", "model_version"))
                or not valid_model_effort(receipt["model"], receipt["effort"], receipt["maximum_advertised_effort"])
                or receipt["model"] != "gpt-6.1-sol" or receipt["effort"] != "ultra"
                or receipt["maximum_advertised_effort"] != "ultra"
                or receipt["service_tier"] != "priority"
                or receipt["authentication"] != "chatgpt-managed"):
            fail("RESEARCH_FAST_EXECUTION_INVALID")
        checksums = {"task_sha256", "source_snapshot_sha256", "artifact_sha256", "policy_sha256",
                     "model_catalog_sha256", "request_sha256", "input_sha256", "input_manifest_sha256",
                     "checkpoint_sha256"} | (set(receipt) & optional)
        if any(type(receipt[key]) is not str or not role_registry.SHA256.fullmatch(receipt[key])
               for key in checksums):
            fail("RESEARCH_FAST_EXECUTION_INVALID")
        complete = service_policy.validate_binding({
            "schema_version": 2, "policy_version": FAST_EXECUTION_POLICY, "phase": "complete",
            "policy_sha256": receipt["policy_sha256"], "connection_id": receipt["connection_id"],
            "authority_epoch": receipt["authority_epoch"], "catalog_sha256": receipt["model_catalog_sha256"],
            "request_sha256": receipt["request_sha256"], "input_sha256": receipt["input_sha256"],
            "context_id": receipt["context_id"], "turn_id": receipt["turn_id"],
        })
        service_policy.validate_fast_evidence(receipt["fast_policy_evidence"], complete)
        return service_policy.validate_binding({**complete, "phase": phase})
    except StudioCoreError:
        raise
    except Exception:
        fail("RESEARCH_FAST_EXECUTION_INVALID")


def execution_policy(receipt: Any, role: str, *, policy_version=STANDARD_EXECUTION_POLICY,
                     authority=None, expected=None) -> bool:
    if policy_version == FAST_EXECUTION_POLICY:
        try:
            from integrations import model_service_policy as service_policy
            binding = fast_execution_binding(receipt, role, expected)
            return service_policy.verify_fast_receipt(authority, receipt["fast_policy_evidence"], binding)
        except Exception:
            return False
    if (policy_version != STANDARD_EXECUTION_POLICY
            or isinstance(receipt, dict) and FAST_EXECUTION_DISCRIMINATORS & set(receipt)):
        return False
    return (isinstance(receipt, dict) and receipt.get("role") == role
            and all(isinstance(receipt.get(key), str) and receipt[key].strip()
                    for key in ("context_id", "attempt_id", "model_version"))
            and valid_model_effort(receipt.get("model"), receipt.get("effort"), receipt.get("maximum_advertised_effort"))
            and receipt.get("service_tier") == "default"
            and receipt.get("authentication") == "chatgpt-managed"
            and isinstance(receipt.get("effort"), str) and receipt["effort"] in {"low", "medium", "high", "xhigh", "max", "ultra"}
            and receipt.get("effort") == receipt.get("maximum_advertised_effort"))


def host_execution_policy(host, receipt: Any, expected: dict) -> bool:
    """Only host assembly selects V2; receipt JSON cannot select its own policy."""
    try:
        version = getattr(host, "execution_policy_version", STANDARD_EXECUTION_POLICY)
        return execution_policy(receipt, expected["role"], policy_version=version,
                                authority=host, expected=expected)
    except Exception:
        return False


def validate_task(task: dict) -> None:
    try:
        expected = research_recipes.build_task(task["recipe"]["recipe_id"], task_id=task["task_id"],
                                               revision=task["revision"], input_refs=task["input_refs"])
    except (KeyError, TypeError, ValueError):
        fail("INVALID_RESEARCH_TASK")
    if task != expected:
        fail("RESEARCH_CONTRACT_DRIFT")


def bind_sources(root: Path, packet: dict, task: dict) -> list[dict]:
    if set(packet) != {"schema_version", "bindings"} or type(packet["schema_version"]) is not int or packet["schema_version"] != 1:
        fail("INVALID_RESEARCH_SOURCE_PACKET")
    rows = packet["bindings"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        fail("INVALID_RESEARCH_SOURCE_PACKET")
    bound, seen = [], set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"reference", "path", "sha256"}
                or not isinstance(row["reference"], str) or row["reference"] not in task["input_refs"].values()
                or row["reference"] in seen or not isinstance(row["path"], str)
                or not isinstance(row["sha256"], str) or not role_registry.SHA256.fullmatch(row["sha256"])):
            fail("INVALID_RESEARCH_SOURCE_BINDING")
        path = inside(root, row["path"])
        relative = path.relative_to(root).as_posix()
        if relative == MARKER or relative.startswith(".research-work/") or not path.is_file():
            fail("INVALID_RESEARCH_SOURCE_PATH")
        checksum = file_digest(path)
        size = path.stat().st_size
        if checksum != row["sha256"] or size <= 0:
            fail("RESEARCH_SOURCE_DRIFT")
        seen.add(row["reference"])
        bound.append({"reference": row["reference"], "path": relative, "sha256": checksum, "size": size})
    if seen != set(task["input_refs"].values()):
        fail("RESEARCH_SOURCE_BINDINGS_INCOMPLETE")
    return sorted(bound, key=lambda row: row["reference"])


class ResearchLedger:
    def __init__(self, path: Path, task_id: str, *, host: ResearchHost | None = None):
        self.root, self.descriptor = workspace(path)
        self.task_id, self.host = identifier(task_id), host
        self.path = inside(self.root, f".research-work/{self.task_id}/task-state.json")

    @contextmanager
    def locked(self):
        lock = inside(self.root, f".research-work/{self.task_id}/operation.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = lock.open("xb")
        except FileExistsError:
            fail("RESEARCH_TASK_LOCKED")
        identity = os.fstat(handle.fileno())
        try:
            yield
        finally:
            handle.close()
            current = lock.lstat()
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                fail("RESEARCH_LOCK_REPLACED")
            lock.unlink()

    def save(self, state: dict) -> None:
        unsigned = {key: value for key, value in state.items() if key != "state_sha256"}
        state["state_sha256"] = digest(unsigned)
        atomic_json(self.path, state)

    def load(self) -> dict:
        state = strict_json(self.path, MAX_STATE_BYTES)
        unsigned = {key: value for key, value in state.items() if key != "state_sha256"}
        required = {"schema_version", "workspace", "task", "source_bindings", "source_snapshot_sha256",
                    "state_revision", "status", "operations", "artifacts", "executions", "blocker",
                    "active_attempt", "review_contexts", "paused_status", "state_sha256"}
        version = state.get("schema_version")
        extensions = {"commit_binding", "commit_authorization"} if type(version) is int and version == 2 else set()
        if (not required.issubset(state) or not set(state).issubset(required | {"review_target", "commit_receipt", "commit_attempt_id", "reconciliations"} | extensions)
                or type(version) is not int or version not in {1, 2} or state.get("workspace") != self.descriptor
                or state.get("state_sha256") != digest(unsigned) or not isinstance(state.get("status"), str) or state["status"] not in STATES
                or type(state.get("state_revision")) is not int or not 1 <= state["state_revision"] <= 1024
                or not isinstance(state.get("operations"), dict) or not 1 <= len(state["operations"]) <= 1024
                or not isinstance(state.get("task"), dict)
                or state["task"].get("task_id") != self.task_id
                or not isinstance(state.get("artifacts"), dict) or not set(state["artifacts"]).issubset({"candidate", "review", "adjudication"})
                or not isinstance(state.get("executions"), dict) or set(state["executions"]) != set(state["artifacts"])
                or not isinstance(state.get("review_contexts"), list) or len(state["review_contexts"]) > 2
                or not all(isinstance(value, str) and value.strip() for value in state["review_contexts"])
                or len(state["review_contexts"]) != len(set(state["review_contexts"]))
                or (state["blocker"] is not None and (not isinstance(state["blocker"], str)
                                                     or not research_recipes.TASK.fullmatch(state["blocker"])))
                or (state["paused_status"] is not None and (not isinstance(state["paused_status"], str)
                                                           or state["paused_status"] not in STATES))):
            fail("INVALID_RESEARCH_STATE")
        for key, receipt in state["operations"].items():
            identifier(key)
            if (not isinstance(receipt, dict) or set(receipt) != {"operation", "idempotency_key", "request_sha256", "state_revision", "status", "recorded_at"}
                    or receipt["idempotency_key"] != key
                    or not isinstance(receipt["operation"], str) or receipt["operation"] not in OPERATIONS | {"start"}
                    or not isinstance(receipt["request_sha256"], str) or not role_registry.SHA256.fullmatch(receipt["request_sha256"])
                    or type(receipt["state_revision"]) is not int or not 1 <= receipt["state_revision"] <= state["state_revision"]
                    or not isinstance(receipt["status"], str) or receipt["status"] not in STATES
                    or not isinstance(receipt["recorded_at"], str) or not receipt["recorded_at"]):
                fail("INVALID_RESEARCH_OPERATION_RECEIPT")
        if sorted(receipt["state_revision"] for receipt in state["operations"].values()) != list(range(1, state["state_revision"] + 1)):
            fail("INVALID_RESEARCH_OPERATION_SEQUENCE")
        attempt = state["active_attempt"]
        if version == 2:
            research_commit.validate_binding(state.get("commit_binding"))
        if attempt is not None and (not isinstance(attempt, dict) or set(attempt) not in ({"operation", "id"}, {"operation", "id", "idempotency_key", "request"})
                                    or not isinstance(attempt["operation"], str) or attempt["operation"] not in EXECUTION_OPERATIONS
                                    or not isinstance(attempt["id"], str) or not research_recipes.TASK.fullmatch(attempt["id"])):
            fail("INVALID_RESEARCH_ACTIVE_ATTEMPT")
        if version == 1 and (any(row["operation"] == "authorize-commit" for row in state["operations"].values())
                             or (attempt is not None and attempt["operation"] == "authorize-commit")):
            fail("INVALID_RESEARCH_STATE")
        if attempt is not None and "request" in attempt:
            identifier(attempt["idempotency_key"])
            if (attempt["idempotency_key"] in state["operations"]
                    or attempt["request"] != self.request(state, attempt["operation"], state["state_revision"])):
                fail("INVALID_RESEARCH_ACTIVE_ATTEMPT")
        if "commit_attempt_id" in state:
            identifier(state["commit_attempt_id"])
            if (state["status"] != "COMMITTED"
                    and (attempt is None or attempt["operation"] != "commit" or attempt["id"] != state["commit_attempt_id"])):
                fail("INVALID_RESEARCH_COMMIT_ATTEMPT")
        reconciliations = state.get("reconciliations", {})
        if not isinstance(reconciliations, dict) or len(reconciliations) > 1024:
            fail("INVALID_RESEARCH_RECONCILIATIONS")
        for attempt_id, record in reconciliations.items():
            identifier(attempt_id)
            if (not isinstance(record, dict) or set(record) != {"scope_sha256", "result_sha256", "attestation"}
                    or not all(isinstance(record[key], str) and role_registry.SHA256.fullmatch(record[key])
                               for key in ("scope_sha256", "result_sha256"))
                    or not isinstance(record["attestation"], dict) or not record["attestation"]):
                fail("INVALID_RESEARCH_RECONCILIATIONS")
        if ((state["status"] == "RUNNING") != (attempt is not None)
                or ("review" in state["artifacts"] and ("candidate" not in state["artifacts"] or not state["review_contexts"]
                                                       or not isinstance(state.get("review_target"), dict)))
                or ("adjudication" in state["artifacts"] and ("review" not in state["artifacts"] or len(state["review_contexts"]) != 2))
                or (state["status"] in {"READY_TO_COMMIT", "COMMITTED"} and not {"candidate", "review"}.issubset(state["artifacts"]))
                or (state["status"] == "NEEDS_REVIEW" and "candidate" not in state["artifacts"])
                or (state["status"] == "PLANNED" and state["artifacts"])
                or (state["status"] == "COMMITTED" and not isinstance(state.get("commit_receipt"), dict))):
            fail("INVALID_RESEARCH_STATE")
        for execution in state["executions"].values():
            if not isinstance(execution, dict) or not isinstance(execution.get("context_id"), str) or not execution["context_id"]:
                fail("INVALID_RESEARCH_EXECUTION_RECEIPT")
        validate_task(state["task"])
        bindings = state.get("source_bindings")
        if (not isinstance(bindings, list) or not bindings
                or not all(isinstance(row, dict) and set(row) == {"reference", "path", "sha256", "size"} for row in bindings)
                or state.get("source_snapshot_sha256") != digest(bindings)):
            fail("RESEARCH_SOURCE_SNAPSHOT_DRIFT")
        packet = {"schema_version": 1, "bindings": [{key: row[key] for key in ("reference", "path", "sha256")} for row in bindings]}
        if bind_sources(self.root, packet, state["task"]) != bindings:
            fail("RESEARCH_SOURCE_DRIFT")
        for artifact in state.get("artifacts", {}).values():
            if (not isinstance(artifact, dict) or set(artifact) != {"path", "sha256"}
                    or not isinstance(artifact["path"], str) or not isinstance(artifact["sha256"], str)):
                fail("INVALID_RESEARCH_ARTIFACT")
            path = inside(self.root, artifact["path"])
            if not path.is_relative_to(self.path.parent) or not path.is_file() or file_digest(path) != artifact["sha256"]:
                fail("RESEARCH_ARTIFACT_DRIFT")
        if version == 2:
            self.validate_authorization_state(state)
        return state

    def validate_authorization_state(self, state: dict) -> None:
        """載入只核對結構與交叉綁定；不簽章、不回填或升級舊資料。"""
        research_commit.validate_binding(state.get("commit_binding"))
        if (state["task"]["recipe"]["recipe_id"] != "source-curation"
                or not {"candidate", "review"}.issubset(state["artifacts"])):
            fail("INVALID_RESEARCH_COMMIT_BINDING")
        attempt = state["active_attempt"]
        record = state.get("commit_authorization")
        if record is None:
            if (state["status"] != "RUNNING" or attempt is None
                    or attempt["operation"] != "authorize-commit" or "request" not in attempt):
                fail("RESEARCH_COMMIT_AUTHORIZATION_REQUIRED")
            return
        if (not isinstance(record, dict) or set(record) != {"scope", "receipt", "receipt_sha256"}
                or not isinstance(record["scope"], dict)):
            fail("INVALID_RESEARCH_COMMIT_AUTHORIZATION")
        scope = record["scope"]
        expected_revision = scope.get("expected_revision")
        key, attempt_id = scope.get("idempotency_key"), scope.get("authorization_attempt_id")
        identifier(key)
        identifier(attempt_id)
        if (type(expected_revision) is not int or not 1 <= expected_revision < state["state_revision"]
                or scope != self.authorization_scope(state, attempt_id, key, expected_revision)):
            fail("RESEARCH_COMMIT_AUTHORIZATION_SCOPE_DRIFT")
        receipt = research_commit.validate_grant(record["receipt"], scope)
        operation = state["operations"].get(key)
        if (record["receipt_sha256"] != digest(receipt) or operation is None
                or operation["operation"] != "authorize-commit"
                or operation["state_revision"] != expected_revision + 1
                or operation["request_sha256"] != digest(self.request(state, "authorize-commit", expected_revision))
                or (attempt is not None and (attempt["operation"] != "commit" or "request" not in attempt))
                or (receipt["decision"] == "denied" and state["status"] != "BLOCKED")):
            fail("INVALID_RESEARCH_COMMIT_AUTHORIZATION")

    def summary(self, state: dict) -> dict:
        # 不回傳候選內容、原文或來源檔案；帳本雜湊不是宿主簽章。
        result = {"task_id": self.task_id, "task_revision": state["task"]["revision"],
                "status": state["status"], "state_revision": state["state_revision"],
                "source_snapshot_sha256": state["source_snapshot_sha256"],
                "source_binding_count": len(state["source_bindings"]),
                "candidate_recorded": "candidate" in state["artifacts"],
                "review_recorded": "review" in state["artifacts"],
                "adjudication_recorded": "adjudication" in state["artifacts"],
                "review_execution_count": len(state["review_contexts"]),
                "reconciliation_count": len(state.get("reconciliations", {})),
                "host_reconciliation_required": state.get("active_attempt") is not None,
                "blocker": state.get("blocker"), "release_credit_granted": False,
                "transaction_committed": state["status"] == "COMMITTED"}
        if state["schema_version"] == 2:
            result.update(exact_commit_binding_recorded=True,
                          commit_authorization_recorded="commit_authorization" in state,
                          commit_authorization_decision=state.get("commit_authorization", {}).get("receipt", {}).get("decision"))
        return result

    def status(self) -> dict:
        state = self.load()
        if state["schema_version"] == 2 and "commit_authorization" in state:
            self.verify_authorization(state, approved=False)
        if state["status"] in {"READY_TO_COMMIT", "COMMITTED"}:
            self.verify_review(state)
        if state["status"] == "COMMITTED":
            if self.host is None or not verified(self.host.verify_commit, deepcopy(state["commit_receipt"]), self.commit_scope(state)):
                fail("RESEARCH_COMMIT_NOT_VERIFIED")
        return self.summary(state)

    def finish(self, state: dict, key: str, request: dict, *, persist: bool = True) -> dict:
        if len(state["operations"]) >= 1024:
            fail("RESEARCH_OPERATION_LIMIT")
        state["state_revision"] += 1
        receipt = {"operation": request["operation"], "idempotency_key": key,
                   "request_sha256": digest(request), "state_revision": state["state_revision"],
                   "status": state["status"], "recorded_at": datetime.now(timezone.utc).isoformat()}
        state["operations"][key] = receipt
        if persist:
            self.save(state)
        return {**self.summary(state), "receipt": receipt, "replayed": False}

    def replay(self, state: dict, key: str, request: dict, revision: int | None) -> dict | None:
        identifier(key)
        previous = state["operations"].get(key)
        if previous is not None:
            if previous["request_sha256"] != digest(request):
                fail("RESEARCH_IDEMPOTENCY_CONFLICT")
            return {**self.status(), "receipt": previous, "replayed": True}
        if len(state["operations"]) >= 1024:
            fail("RESEARCH_OPERATION_LIMIT")
        if type(revision) is not int or revision != state["state_revision"]:
            fail("RESEARCH_REVISION_CONFLICT")
        return None

    def start(self, task_file: Path, bindings_file: Path, key: str) -> dict:
        identifier(key)
        task = strict_json(inside(self.root, task_file), 65536)
        validate_task(task)
        if task["task_id"] != self.task_id:
            fail("RESEARCH_TASK_MISMATCH")
        bindings = bind_sources(self.root, strict_json(inside(self.root, bindings_file), 65536), task)
        request = {"operation": "start", "task_sha256": digest(task), "source_snapshot_sha256": digest(bindings)}
        with self.locked():
            if self.path.exists():
                state = self.load()
                replayed = self.replay(state, key, request, None)
                if replayed is not None:
                    return replayed
                fail("RESEARCH_TASK_ALREADY_EXISTS")
            state = {"schema_version": 1, "workspace": self.descriptor, "task": task,
                     "source_bindings": bindings, "source_snapshot_sha256": digest(bindings),
                     "state_revision": 0, "status": "PLANNED", "operations": {}, "artifacts": {},
                     "executions": {}, "blocker": None, "active_attempt": None,
                     "review_contexts": [], "paused_status": None}
            return self.finish(state, key, request)

    def scope(self, state: dict) -> dict:
        scope = {"workspace_id": self.descriptor["workspace_id"], "task_id": self.task_id, "task_sha256": digest(state["task"]),
                "source_snapshot_sha256": state["source_snapshot_sha256"],
                "artifacts": deepcopy(state["artifacts"]), "executions": deepcopy(state["executions"])}
        if state["schema_version"] == 2:
            scope["commit_binding"] = deepcopy(state["commit_binding"])
        return scope

    def commit_scope(self, state: dict) -> dict:
        scope = self.scope(state)
        if "commit_attempt_id" in state:
            scope["attempt_id"] = state["commit_attempt_id"]
        if state["schema_version"] == 2:
            scope["authorization_sha256"] = state["commit_authorization"]["receipt_sha256"]
        return scope

    def request(self, state: dict, operation: str, revision: int) -> dict:
        request = {"operation": operation, "task_sha256": digest(state["task"]),
                "source_snapshot_sha256": state["source_snapshot_sha256"], "expected_revision": revision}
        if state["schema_version"] == 2 and operation in {"authorize-commit", "commit"}:
            research_commit.validate_binding(state.get("commit_binding"))
            request["commit_binding_sha256"] = digest(state["commit_binding"])
            if operation == "commit":
                authorization = state.get("commit_authorization")
                if (not isinstance(authorization, dict) or not isinstance(authorization.get("receipt_sha256"), str)
                        or not role_registry.SHA256.fullmatch(authorization["receipt_sha256"])):
                    fail("RESEARCH_COMMIT_AUTHORIZATION_REQUIRED")
                request["authorization_sha256"] = authorization["receipt_sha256"]
        return request

    def authorization_scope(self, state: dict, attempt_id: str, key: str, revision: int) -> dict:
        return {**self.scope(state), "authorization_attempt_id": attempt_id,
                "idempotency_key": key, "expected_revision": revision}

    def verify_bound_bundle(self, state: dict, *, current: bool = False) -> None:
        binding = state["commit_binding"]
        actual = research_commit.binding(ROOT, self.root, state, Path(binding["bundle_path"]),
                                         binding["bundle_manifest_sha256"])
        if actual != binding:
            fail("RESEARCH_COMMIT_BINDING_DRIFT")
        if current and (not callable(getattr(self.host, "inspect_prepared_commit", None))
                        or not verified(self.host.inspect_prepared_commit, self.scope(state), deepcopy(binding))):
            fail("RESEARCH_COMMIT_PLAN_NOT_VERIFIED")

    def verify_authorization(self, state: dict, *, approved: bool = True) -> None:
        record = state.get("commit_authorization")
        if not isinstance(record, dict):
            fail("RESEARCH_COMMIT_AUTHORIZATION_REQUIRED")
        self.verify_review(state)
        self.verify_bound_bundle(state)
        receipt = research_commit.validate_grant(record["receipt"], record["scope"])
        if (not callable(getattr(self.host, "verify_commit_authorization", None))
                or not verified(self.host.verify_commit_authorization, deepcopy(receipt), deepcopy(record["scope"]))):
            fail("RESEARCH_COMMIT_AUTHORIZATION_NOT_VERIFIED")
        if approved and receipt["decision"] != "approved":
            fail("RESEARCH_COMMIT_AUTHORIZATION_DENIED")

    def authorize_commit(self, bundle_path: Path, expected_manifest_sha256: str, key: str, revision: int) -> dict:
        """保存精確核准意圖及宿主結果；與真正提交分開，允許原嘗試回補。"""
        identifier(key)
        with self.locked():
            state = self.load()
            if state["active_attempt"] is not None and key not in state["operations"]:
                fail("RESEARCH_EXECUTION_OUTCOME_UNKNOWN")
            binding = research_commit.binding(ROOT, self.root, state, bundle_path, expected_manifest_sha256)
            staged = deepcopy(state)
            staged.update(schema_version=2, commit_binding=binding)
            request = self.request(staged, "authorize-commit", revision)
            replayed = self.replay(state, key, request, revision)
            if replayed is not None:
                return replayed
            if state["active_attempt"] is not None:
                fail("RESEARCH_EXECUTION_OUTCOME_UNKNOWN")
            if state["status"] != "READY_TO_COMMIT" or "commit_authorization" in state:
                fail("RESEARCH_NOT_READY_TO_AUTHORIZE")
            self.verify_review(state)
            if not all(callable(getattr(self.host, name, None)) for name in
                       ("authorize_commit", "verify_commit_authorization", "inspect_prepared_commit")):
                fail("RESEARCH_COMMIT_AUTHORIZATION_HOST_UNAVAILABLE")
            self.verify_bound_bundle(staged, current=True)
            self.check_checkpoint(state)
            if not self.host_ready(state, "authorize-commit"):
                fail("RESEARCH_COMMIT_AUTHORIZATION_HOST_UNAVAILABLE")
            state = staged
            attempt_id = self.begin_attempt(state, "authorize-commit", key, request)
            scope = self.authorization_scope(state, attempt_id, key, revision)
            try:
                result = self.host.authorize_commit(deepcopy(scope))
            except Exception:
                fail("RESEARCH_AUTHORIZATION_OUTCOME_UNKNOWN")
            self.accept_authorization(state, result)
            return self.finish(state, key, request)

    def accept_authorization(self, state: dict, result: dict) -> None:
        attempt = state["active_attempt"]
        if attempt is None or attempt["operation"] != "authorize-commit":
            fail("INVALID_RESEARCH_AUTHORIZATION_ATTEMPT")
        scope = self.authorization_scope(state, attempt["id"], attempt["idempotency_key"],
                                         attempt["request"]["expected_revision"])
        receipt = research_commit.validate_grant(result, scope)
        if (not callable(getattr(self.host, "verify_commit_authorization", None))
                or not verified(self.host.verify_commit_authorization, deepcopy(receipt), deepcopy(scope))):
            fail("RESEARCH_COMMIT_AUTHORIZATION_NOT_VERIFIED")
        self.verify_review(state)
        self.verify_bound_bundle(state)
        self.check_checkpoint(state)
        state["commit_authorization"] = {"scope": scope, "receipt": receipt, "receipt_sha256": digest(receipt)}
        state.update(active_attempt=None, status="READY_TO_COMMIT" if receipt["decision"] == "approved" else "BLOCKED",
                     blocker=None if receipt["decision"] == "approved" else "RESEARCH_COMMIT_AUTHORIZATION_DENIED")

    def review_target(self, state: dict) -> dict:
        task = state["task"]
        producer = task["role_chain"][1]
        return {"task_id": self.task_id, "kind": task["deliverables"][0]["kind"], "producer_role": producer,
                "producer_contexts": [state["executions"]["candidate"]["context_id"]],
                "artifact_sha256": state["artifacts"]["candidate"]["sha256"],
                "source_snapshot_sha256": state["source_snapshot_sha256"],
                "role_contract": role_registry.role_contract_binding([producer, "evidence-reviewer"])}

    def adjudication_binding(self, state: dict) -> dict:
        return {"target": self.review_target(state),
                "prior_review_sha256": state["artifacts"]["review"]["sha256"],
                "prior_execution_sha256": digest(state["executions"]["review"]),
                "excluded_contexts": [state["executions"][kind]["context_id"] for kind in ("candidate", "review")]}

    def execution_expected(self, state: dict, kind: str, artifact_hash: str) -> dict:
        expected = {"workspace_id": self.descriptor["workspace_id"], "task_sha256": digest(state["task"]),
                    "source_snapshot_sha256": state["source_snapshot_sha256"], "artifact_sha256": artifact_hash,
                    "role": state["task"]["role_chain"][1] if kind == "candidate" else "evidence-reviewer"}
        if kind == "adjudication":
            expected["adjudication_binding_sha256"] = digest(self.adjudication_binding(state))
        return expected

    def verify_execution(self, state: dict, kind: str) -> None:
        execution = state["executions"][kind]
        expected = self.execution_expected(state, kind, state["artifacts"][kind]["sha256"])
        if (self.host is None or not host_execution_policy(self.host, execution, expected)
                or not verified(self.host.verify_execution, deepcopy(execution), expected)):
            fail("RESEARCH_EXECUTION_NOT_VERIFIED")

    def verify_first_review(self, state: dict) -> dict:
        if self.host is None or not {"candidate", "review"}.issubset(state["artifacts"]):
            fail("RESEARCH_TRUSTED_REVIEW_REQUIRED")
        target = self.review_target(state)
        if state.get("review_target") != target:
            fail("RESEARCH_REVIEW_TARGET_DRIFT")
        for kind in ("candidate", "review"):
            self.verify_execution(state, kind)
        review = strict_json(inside(self.root, state["artifacts"]["review"]["path"]), MAX_STATE_BYTES)
        if review.get("reviewer_context") != state["executions"]["review"]["context_id"]:
            fail("RESEARCH_REVIEW_CONTEXT_MISMATCH")
        if (not state["review_contexts"] or state["review_contexts"][0] != review["reviewer_context"]
                or not research_recipes.validate_review_record(target, review, host_verifier=self.host.verify_review)["ok"]):
            fail("RESEARCH_REVIEW_NOT_VERIFIED")
        return review

    def verify_review(self, state: dict) -> None:
        review = self.verify_first_review(state)
        target = self.review_target(state)
        if "adjudication" in state["artifacts"]:
            if review["decision"] != "block":
                fail("RESEARCH_ADJUDICATION_WITHOUT_DISAGREEMENT")
            self.verify_execution(state, "adjudication")
            target["producer_contexts"].append(state["executions"]["review"]["context_id"])
            review = strict_json(inside(self.root, state["artifacts"]["adjudication"]["path"]), MAX_STATE_BYTES)
            if (review.get("reviewer_context") != state["executions"]["adjudication"]["context_id"]
                    or state["review_contexts"] != target["producer_contexts"][1:] + [review.get("reviewer_context")]):
                fail("RESEARCH_REVIEW_CONTEXT_MISMATCH")
        elif len(state["review_contexts"]) != 1:
            fail("RESEARCH_REVIEW_HISTORY_REQUIRED")
        if not research_recipes.validate_review(target, review, host_verifier=self.host.verify_review)["ok"]:
            fail("RESEARCH_REVIEW_NOT_VERIFIED")

    def operate(self, operation: str, key: str, revision: int) -> dict:
        if operation not in OPERATIONS - {"authorize-commit"}:
            fail("INVALID_RESEARCH_OPERATION")
        identifier(key)
        with self.locked():
            state = self.load()
            if key in state["operations"] and state["operations"][key]["operation"] != operation:
                fail("RESEARCH_IDEMPOTENCY_CONFLICT")
            if state["active_attempt"] is not None and key not in state["operations"] and operation != "reconcile":
                fail("RESEARCH_EXECUTION_OUTCOME_UNKNOWN")
            request = self.request(state, operation, revision)
            replayed = self.replay(state, key, request, revision)
            if replayed is not None:
                return replayed
            if state["status"] == "COMMITTED":
                fail("RESEARCH_ALREADY_COMMITTED")
            if operation == "reconcile":
                return self.reconcile(state, key, request)
            if state["active_attempt"] is not None or state["status"] == "RUNNING":
                fail("RESEARCH_EXECUTION_OUTCOME_UNKNOWN")
            if state["schema_version"] == 2:
                self.verify_authorization(state)
            if operation == "pause":
                if state["status"] != "PAUSED":
                    state["paused_status"] = state["status"]
                state.update(status="PAUSED", blocker=None)
            elif operation == "resume":
                if state["status"] not in {"PAUSED", "BLOCKED"}:
                    fail("RESEARCH_NOT_PAUSED")
                resume_status = "NEEDS_REVIEW" if "candidate" in state["artifacts"] else "PLANNED"
                if "review" in state["artifacts"]:
                    # 暫停不是丟棄負面覆核或重抽答案的入口。
                    try:
                        self.verify_review(state)
                    except StudioCoreError:
                        resume_status = "BLOCKED"
                    else:
                        resume_status = "READY_TO_COMMIT"
                state.update(status=resume_status, paused_status=None, blocker=None)
                if resume_status == "BLOCKED":
                    state["blocker"] = "RESEARCH_REVIEW_REQUIRES_RESOLUTION"
            elif operation == "commit":
                if state["status"] != "READY_TO_COMMIT":
                    fail("RESEARCH_NOT_READY_TO_COMMIT")
                self.verify_review(state)
                if state["schema_version"] == 2:
                    self.verify_bound_bundle(state, current=True)
                    self.check_checkpoint(state)
                elif state["task"]["recipe"]["recipe_id"] == "source-curation":
                    # 歷史交易仍可查核／回補；新的資料整理提交不得回走布林核准。
                    fail("RESEARCH_EXACT_COMMIT_BINDING_REQUIRED")
                elif not verified(self.host.authorize_commit, self.scope(state)):
                    fail("RESEARCH_COMMIT_AUTHORIZATION_REQUIRED")
                if not self.host_ready(state, operation):
                    fail("RESEARCH_COMMIT_HOST_UNAVAILABLE")
                self.begin_attempt(state, operation, key, request)
                try:
                    receipt = self.host.commit(self.commit_scope(state))
                except Exception:
                    fail("RESEARCH_COMMIT_OUTCOME_UNKNOWN")
                self.accept_commit(state, receipt)
            elif operation == "adjudicate":
                self.require_adjudication(state)
                if not callable(getattr(self.host, "adjudicate", None)):
                    fail("RESEARCH_ADJUDICATION_HOST_UNAVAILABLE")
                self.execute(state, operation, key, request)
            else:
                required = "PLANNED" if operation == "run" else "NEEDS_REVIEW"
                if state["status"] != required:
                    fail("RESEARCH_OPERATION_STATE_CONFLICT")
                if operation == "review" and (state["review_contexts"] or "review" in state["artifacts"]):
                    fail("RESEARCH_REVIEW_ALREADY_RECORDED")
                if state["task"]["recipe"]["recipe_id"] == "evidence-review":
                    state.update(status="BLOCKED", blocker="RESEARCH_PARENT_REVIEW_TARGET_REQUIRED")
                elif self.host is None:
                    state.update(status="BLOCKED", blocker="RESEARCH_EXECUTION_HOST_UNAVAILABLE")
                else:
                    self.execute(state, operation, key, request)
            return self.finish(state, key, request)

    def require_adjudication(self, state: dict) -> None:
        if state["status"] != "BLOCKED" or "adjudication" in state["artifacts"] or len(state["review_contexts"]) != 1:
            fail("RESEARCH_ADJUDICATION_NOT_ELIGIBLE")
        if self.verify_first_review(state)["decision"] != "block":
            fail("RESEARCH_ADJUDICATION_WITHOUT_DISAGREEMENT")

    def begin_attempt(self, state: dict, operation: str, key: str, request: dict) -> str:
        # 保留原操作及一次結果回補的兩個收據位置，避免先執行才發現帳本已滿。
        if len(state["operations"]) > 1022:
            fail("RESEARCH_OPERATION_LIMIT")
        attempt_id = uuid4().hex
        state.update(status="RUNNING", active_attempt={"id": attempt_id, "operation": operation,
                                                       "idempotency_key": key, "request": deepcopy(request)})
        if operation == "commit":
            state["commit_attempt_id"] = attempt_id
        self.save(state)  # 先保存執行意圖；崩潰後不自動重試可能已完成的外部動作。
        return attempt_id

    def host_ready(self, state: dict, operation: str) -> bool:
        # 新宿主可在保存執行意圖前回報缺少能力；舊宿主介面保持相容。
        # 這只確認可開始，不證明模型、來源、獨立覆核或使用者授權。
        preflight = getattr(self.host, "preflight", None)
        if preflight is not None:
            ready = callable(preflight) and verified(preflight, self.scope(state), operation)
            self.check_checkpoint(state)
            return ready
        return True

    def execute(self, state: dict, operation: str, key: str, request: dict) -> None:
        if not self.host_ready(state, operation):
            state.update(status="BLOCKED", blocker="RESEARCH_EXECUTION_HOST_NOT_READY")
            return
        attempt_id = self.begin_attempt(state, operation, key, request)
        task = deepcopy(state["task"])
        candidate = inside(self.root, state["artifacts"]["candidate"]["path"]) if operation != "run" else None
        sources = [{**row, "path": inside(self.root, row["path"])} for row in state["source_bindings"]]
        try:
            if operation == "adjudicate":
                result = self.host.adjudicate(task, sources, attempt_id=attempt_id, candidate=candidate,
                    prior_review=inside(self.root, state["artifacts"]["review"]["path"]), binding=self.adjudication_binding(state))
            else:
                result = self.host.execute(task, sources, attempt_id=attempt_id, candidate=candidate)
        except Exception:
            fail("RESEARCH_EXECUTION_OUTCOME_UNKNOWN")
        self.accept_execution(state, result)

    def accept_execution(self, state: dict, result: dict) -> None:
        attempt_id, operation = state["active_attempt"]["id"], state["active_attempt"]["operation"]
        kind = {"run": "candidate", "review": "review", "adjudicate": "adjudication"}[operation]
        if not isinstance(result, dict) or set(result) != {"artifact", "execution"} or not isinstance(result["artifact"], dict):
            fail("INVALID_RESEARCH_EXECUTION_RESULT")
        execution = result["execution"]
        artifact_hash = hashlib.sha256(canonical(result["artifact"]) + b"\n").hexdigest()
        expected = self.execution_expected(state, kind, artifact_hash)
        if (not host_execution_policy(self.host, execution, expected)
                or execution.get("attempt_id") != attempt_id
                or not verified(self.host.verify_execution, deepcopy(execution), expected)):
            fail("RESEARCH_EXECUTION_NOT_VERIFIED")
        # 執行後再次重算來源，不讓讀取期間變動的資料取得候選收據。
        self.check_checkpoint(state)
        output = inside(self.root, f".research-work/{self.task_id}/{kind}-{attempt_id}.json")
        if kind in state["artifacts"]:
            fail("RESEARCH_ARTIFACT_ALREADY_RECORDED")
        if output.exists():
            # 最終檢查點寫入失敗後可以回補相同成果，絕不覆寫不同位元組。
            if not output.is_file() or file_digest(output) != artifact_hash:
                fail("RESEARCH_RECOVERED_ARTIFACT_CONFLICT")
        else:
            atomic_json(output, result["artifact"])
        state["artifacts"][kind] = {"path": output.relative_to(self.root).as_posix(), "sha256": artifact_hash}
        state["executions"][kind] = execution
        state.update(status="NEEDS_REVIEW", active_attempt=None, blocker=None)
        if kind in {"review", "adjudication"}:
            if execution["context_id"] in state["review_contexts"]:
                fail("RESEARCH_REVIEW_CONTEXT_REUSED")
            state["review_contexts"].append(execution["context_id"])
            if kind == "review":
                state["review_target"] = self.review_target(state)
            try:
                first = self.verify_first_review(state)
                if kind == "review" and first["decision"] == "block":
                    state.update(status="BLOCKED", blocker="RESEARCH_REVIEW_DISAGREEMENT")
                    return
                self.verify_review(state)
            except StudioCoreError:
                state.update(status="BLOCKED", blocker="RESEARCH_REVIEW_NOT_VERIFIED" if kind == "review" else "RESEARCH_ADJUDICATION_NOT_PASSED")
            else:
                state["status"] = "READY_TO_COMMIT"

    def check_checkpoint(self, state: dict) -> None:
        current = self.load()
        if current != state:
            fail("RESEARCH_CHECKPOINT_CHANGED")

    def accept_commit(self, state: dict, receipt: dict) -> None:
        self.verify_review(state)
        if state["schema_version"] == 2:
            self.verify_authorization(state)
        if not verified(self.host.verify_commit, deepcopy(receipt), self.commit_scope(state)):
            fail("RESEARCH_COMMIT_NOT_VERIFIED")
        self.check_checkpoint(state)
        state.update(status="COMMITTED", active_attempt=None, commit_receipt=deepcopy(receipt))

    def reconcile(self, state: dict, key: str, request: dict) -> dict:
        attempt = deepcopy(state["active_attempt"])
        if state["status"] != "RUNNING" or attempt is None:
            fail("RESEARCH_NO_PENDING_ATTEMPT")
        if "request" not in attempt:
            fail("RESEARCH_LEGACY_ATTEMPT_NEEDS_AUDIT")
        if key == attempt["idempotency_key"]:
            fail("RESEARCH_IDEMPOTENCY_CONFLICT")
        if len(state["operations"]) > 1022:
            fail("RESEARCH_OPERATION_LIMIT")
        if not all(callable(getattr(self.host, name, None)) for name in ("reconcile", "verify_reconciliation")):
            fail("RESEARCH_RECONCILIATION_HOST_UNAVAILABLE")
        scope = {**self.scope(state), "attempt": attempt, "checkpoint_sha256": state["state_sha256"]}
        try:
            recovered = self.host.reconcile(deepcopy(scope))
        except Exception:
            fail("RESEARCH_RECONCILIATION_UNAVAILABLE")
        if (not isinstance(recovered, dict) or set(recovered) != {"status", "result", "attestation"}
                or recovered["status"] != "COMPLETED" or not isinstance(recovered["result"], dict)
                or not isinstance(recovered["attestation"], dict) or not recovered["attestation"]):
            fail("RESEARCH_RECONCILIATION_UNRESOLVED")
        receipt = {"status": "COMPLETED", "result_sha256": digest(recovered["result"]),
                   "attestation": deepcopy(recovered["attestation"])}
        if not verified(self.host.verify_reconciliation, receipt, deepcopy(scope)):
            fail("RESEARCH_RECONCILIATION_NOT_VERIFIED")
        self.check_checkpoint(state)
        if attempt["operation"] == "authorize-commit":
            self.accept_authorization(state, recovered["result"])
        elif attempt["operation"] == "commit":
            self.accept_commit(state, recovered["result"])
        else:
            if attempt["operation"] == "adjudicate":
                if self.verify_first_review(state)["decision"] != "block" or len(state["review_contexts"]) != 1:
                    fail("RESEARCH_ADJUDICATION_NOT_ELIGIBLE")
            self.accept_execution(state, recovered["result"])
        state.setdefault("reconciliations", {})[attempt["id"]] = {
            "scope_sha256": digest(scope), "result_sha256": receipt["result_sha256"],
            "attestation": receipt["attestation"]}
        # 原操作與查核收據一併提交；任一寫入失敗仍保有原本 RUNNING 檢查點。
        self.finish(state, attempt["idempotency_key"], attempt["request"], persist=False)
        return self.finish(state, key, request)

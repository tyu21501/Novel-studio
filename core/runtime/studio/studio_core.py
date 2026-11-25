#!/usr/bin/env python3
"""Deterministic Studio Core V2.9 task/artifact/recovery primitives.

This module is deliberately provider-free. It gives the Novel Studio a host-side
chain of custody for task contracts, story contracts, editorial evidence,
artifact revisions, handoffs, and recovery manifests without embedding private
manuscript text in the ledger itself.
"""
from __future__ import annotations

from collections import deque
import copy
from dataclasses import dataclass
import errno
from functools import lru_cache, wraps
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import runpy
import tempfile
import unicodedata
import urllib.parse
from typing import Any, Callable, Iterable

from runtime.studio import author_reserved, role_registry


STUDIO_CORE_VERSION = "1.4.0"
TASK_STATE_SCHEMA_VERSION = 1
RECOVERY_MANIFEST_SCHEMA_VERSION = 1
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
# 宿主安裝包（scripts/build_host_package.py）把核心放在 <安裝包>/core，把技能放在 <安裝包>/skills/novel-studio，
# 指標檔 LOCAL-CORE.json 就在技能資料夾裡。核心根目錄的上一層有這個檔案，表示核心位於安裝包內（見 protected_root）。
HOST_PACKAGE_POINTER = ("skills", "novel-studio", "LOCAL-CORE.json")

ReaderAttestationVerifier = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]

ROLES = role_registry.role_ids()

PRIMARY_MODES = {
    "setting-room",
    "drafting",
    "developmental-review",
    "line-copy-edit",
    "finalization",
}

TASK_STATUSES = {
    "ACTIVE",
    "BLOCKED",
    "PAUSED",
    "READY_TO_COMPLETE",
    "COMPLETED",
}

ARTIFACT_KINDS = {
    "task-brief",
    "project-contract",
    "task-contract",
    "style-contract",
    "accepted-prose",
    "canon-snapshot",
    "story-contract",
    "planning-contract",
    "spoiler-boundary",
    "research-brief",
    "draft",
    "canon-delta",
    "editorial-report",
    "narrative-evidence",
    "release-gate",
    "handoff",
    "task-state",
    "recovery-manifest",
    "tool-report",
    "other",
}

ARTIFACT_OWNERS: dict[str, set[str]] = {
    kind: owners for kind, owners in role_registry.artifact_owners().items()
    if kind in ARTIFACT_KINDS
}
# Interim ownership of the two contract kinds that the role registry does not list yet (editing the registry would
# drift every bound task brief). It is enforced exactly like ARTIFACT_OWNERS: record_artifact (CLI, MCP, file
# exchange and workbench stage), recipe catalog validation and workbench staging all use artifact_kind_owners().
CONTRACT_KIND_OWNERS: dict[str, frozenset[str]] = {
    "planning-contract": frozenset({"story-architect"}),
    "spoiler-boundary": frozenset({"story-architect"}),
}


def artifact_kind_owners(kind: str) -> set[str] | frozenset[str] | None:
    """Roles that may register an artifact kind; None means the kind has no owner rule."""
    owners = ARTIFACT_OWNERS.get(kind)
    return owners if owners is not None else CONTRACT_KIND_OWNERS.get(kind)


MODE_ROUTE_HEAD = {
    "setting-room": "director",
    "drafting": "director",
    "developmental-review": "director",
    "line-copy-edit": "director",
    "finalization": "director",
}

CONTRACTS_ROOT = REPOSITORY_ROOT / ".agents" / "skills" / "novel-studio" / "contracts"
# The unified CLI bundles the stdlib JSON Schema subset that already validates handoffs (validate-contract).
SCHEMA_VALIDATOR_SCRIPT = REPOSITORY_ROOT / ".agents" / "skills" / "novel-studio" / "scripts" / "novel_agents.py"
# Handoffs without schema_version only need the original ten keys; the schema stays closed, so fields that are
# present are still type- and enum-checked and fields outside the contract are rejected.
LEGACY_HANDOFF_KEYS = (
    "handoff_id", "task_id", "from_role", "to_role", "primary_mode", "status", "inputs", "outputs", "blockers", "next_action",
)
CONTRACT_ARTIFACT_MAX_BYTES = 2_000_000
# Another task's task-state.json is read only to carry the 「作者保留」 memory of a contract its brief cites.
SEED_TASK_STATE_MAX_BYTES = 16 * 1024 * 1024
# A safety budget, far above realistic re-plan chains: the visited set already ends every citation walk, so this only
# bounds the cost of one check. More other tasks (direct and transitive citations together) seeding one task's
# 「作者保留」 memory for a contract kind fail closed with their own code (AUTHOR_RESERVED_SEED_LIMIT) instead of
# checking an incomplete memory; every ledger on the way was readable, so it is not AUTHOR_RESERVED_MEMORY_UNREADABLE.
SEED_TASK_LIMIT = 4096
# .studio/adoption.json (written by adopt) lists the writingContract fields reserved at adoption.
ADOPTION_RECEIPT_PATH = ".studio/adoption.json"

# Completion requirements per mode. A tuple is a requirement group: any one of its kinds satisfies it. Setting-room
# tasks deliver a planning contract (legacy unbound tasks a story contract); drafting tasks deliver a story contract
# for scenes or a spoiler boundary for copy tasks. A recipe may require only one kind of each group.
MODE_EXPECTED_ARTIFACTS: dict[str, list[str | tuple[str, ...]]] = {
    "setting-room": ["task-brief", "canon-snapshot", ("planning-contract", "story-contract")],
    "drafting": ["task-brief", "canon-snapshot", ("story-contract", "spoiler-boundary"), "draft"],
    "developmental-review": ["task-brief", "canon-snapshot", "editorial-report"],
    "line-copy-edit": ["task-brief", "canon-snapshot", "editorial-report"],
    "finalization": ["task-brief", "canon-snapshot", "editorial-report", "release-gate"],
}


def mode_requirement_groups(mode: str) -> list[tuple[str, ...]]:
    """The completion requirement groups of a primary mode, each as a tuple of kinds (single kinds are 1-tuples)."""
    if mode not in MODE_EXPECTED_ARTIFACTS:
        raise StudioCoreError(f"Unknown primary mode: {mode}", code="INVALID_MODE")
    return [item if isinstance(item, tuple) else (item,) for item in MODE_EXPECTED_ARTIFACTS[mode]]


def missing_mode_groups(mode: str, kinds: Iterable[str]) -> list[tuple[str, ...]]:
    """Requirement groups of the mode that none of the given kinds satisfies, in declaration order."""
    present = {kind for kind in kinds if isinstance(kind, str)}
    return [group for group in mode_requirement_groups(mode) if not present.intersection(group)]


def requirement_group_label(group: Iterable[str]) -> str:
    """「planning-contract 或 story-contract」 for a group, the kind itself for a single kind."""
    return " 或 ".join(group)


TEXT_LEAK_KEYS = {
    "raw_text",
    "raw_content",
    "full_text",
    "novel_text",
    "chapter_text",
    "draft_text",
    "manuscript",
    "prose",
}
RULE_ID_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")


class StudioCoreError(RuntimeError):
    """Deterministic Studio Core failure with a stable code."""

    def __init__(self, message: str, code: str = "STUDIO_CORE_ERROR") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    errors: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "errors": list(self.errors)}


def _contained_validator(validator: Callable[[Any], ValidationResult]) -> Callable[[Any], ValidationResult]:
    """Make malformed input fail validation instead of raising.

    The validators compare raw field values, so a wrong-typed field (a list where a status string belongs) or a
    deeply nested value would escape as TypeError or RecursionError and crash the CLI, the MCP server or the
    workbench that share them. Deliberate StudioCoreError failures keep their codes.
    """

    @wraps(validator)
    def contained(payload: Any) -> ValidationResult:
        try:
            return validator(payload)
        except StudioCoreError:
            raise
        except Exception as exc:  # fail closed with a readable reason
            return ValidationResult(False, (f"內容結構或欄位型別不符契約：{type(exc).__name__}: {exc}",))

    return contained


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def payload_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_absolute_any_platform(value: str) -> bool:
    return Path(value).is_absolute() or PureWindowsPath(value).is_absolute()


def safe_relative_path(value: str) -> bool:
    if not isinstance(value, str) or not value.strip() or "\x00" in value or is_absolute_any_platform(value):
        return False  # a NUL is not a path on any platform (Path.resolve would raise ValueError)
    normalized = value.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    return bool(parts) and ".." not in parts and not normalized.casefold().startswith("file:")


def confined(root: Path, relative_path: str) -> Path:
    if not safe_relative_path(relative_path):
        raise StudioCoreError(f"Unsafe relative path: {relative_path}", code="UNSAFE_PATH")
    root_resolved = root.resolve()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise StudioCoreError(f"Path escapes project root: {relative_path}", code="UNSAFE_PATH") from exc
    return candidate


WORKSPACE_CITATION_PIN = re.compile(r"@([0-9A-Fa-f]{6,64})$")
_CITATION_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")


def names_no_ledger(exc: OSError) -> bool:
    """The filesystem refused the name itself, so no ledger can be stored under it: longer than NAME_MAX
    (ENAMETOOLONG) or, on Windows, an invalid name (EINVAL). Any other OSError leaves an existing ledger unread."""
    return exc.errno == errno.ENAMETOOLONG or (os.name == "nt" and exc.errno == errno.EINVAL)


def _cited_task_id(root: Path, parts: list[str]) -> str:
    """The task owning `.studio-work/<segments>/<file>` (RSV3-03). Task ids may have nested segments (`BOOK/OLD`), so
    the deepest directory under `.studio-work/` that holds a task-state.json names the task, the rule
    revision_candidates.assert_candidate_active uses; without one, the first segment (a task cited before its ledger
    exists). A probe the filesystem refuses for any other reason than the name itself names that directory, so reading
    its ledger then fails closed instead of the citation silently moving to another task.
    """
    workspace = root.resolve() / ".studio-work"
    for end in range(len(parts) - 1, 2, -1):
        candidate = "/".join(parts[1:end])
        ledger = workspace.joinpath(*parts[1:end], "task-state.json")
        try:
            if ledger.is_symlink() or ledger.exists():
                return candidate
        except OSError as exc:
            if not names_no_ledger(exc):
                return candidate
    return parts[1]


def workspace_citation(project_root: Path, reference: Any) -> tuple[str, str, str | None, str | None] | None:
    """A citation of a file inside `.studio-work/<task>/`, in any spelling the system accepts as a reference.

    Any scheme prefix (`project:`, `artifact:`, `file:`, …) or none is accepted, and NFKC (full-width letters,
    colon and `＃`), percent escapes, backslashes, leading `./` and the letter case of the `.studio-work`
    segment are normalised. Reservation seeding and the cited-planning-contract check both use this, so an
    unusual spelling cannot make them skip a citation (including more citations only adds checks).
    Returns (project-relative path, task id, fragment or None, lower-case hash pin or None), or None when the
    reference does not name a file under `.studio-work/<task>/`. A nested task id (`.studio-work/BOOK/OLD/…`) is
    the deepest directory holding a task ledger (_cited_task_id).
    """
    if not isinstance(reference, str):
        return None
    text = unicodedata.normalize("NFKC", reference).strip()
    match = _CITATION_SCHEME.match(text)
    if match is not None and len(match.group(1)) > 1:  # a one-letter "scheme" is a Windows drive, never a workspace path
        text = text[match.end():].strip()
    locator, separator, fragment = text.partition("#")
    if "#" in reference:  # keep the fragment's own spelling (unit ids are compared literally)
        fragment = reference.split("#", 1)[1]
    locator = urllib.parse.unquote(locator).strip().replace("\\", "/")
    pin = None
    found = WORKSPACE_CITATION_PIN.search(locator)
    if found is not None:
        pin = found.group(1).casefold()
        locator = locator[:found.start()]
    while locator.startswith("./"):
        locator = locator[2:]
    head, slash, rest = locator.partition("/")
    if not slash or head.casefold() != ".studio-work":
        return None
    locator = ".studio-work/" + rest
    if not safe_relative_path(locator):
        return None
    try:
        root = Path(project_root)
        normalized = confined(root, locator).relative_to(root.resolve()).as_posix()
    except (StudioCoreError, ValueError, OSError):
        return None
    parts = normalized.split("/")
    if len(parts) < 3 or parts[0] != ".studio-work":
        return None
    return normalized, _cited_task_id(root, parts), (fragment if separator and fragment else None), pin


# Percent-encoding layers a lenient citation reading undoes after workspace_citation's own (author sources allow three).
_LENIENT_CITATION_DECODE_ROUNDS = 3


def lenient_workspace_citation(project_root: Path, reference: Any) -> tuple[str, str, str | None, str | None] | None:
    """寫法不標準的工作區引用的寬鬆讀法（N1）：workspace_citation 讀出的路徑帶百分比編碼的 `#…` 尾段（`%23U2`）、
    `?…` 查詢、不是雜湊釘選的 `@…` 後綴或結尾的句點時，去掉這些後再讀一次。

    百分比編碼最多再解三層（每層做 NFKC）；解出的 `#…` 尾段是片段（原本另有片段時以 `#` 接在後面，找不到唯一單元
    就阻擋）。`@` 加 6–64 個十六進位字元仍是雜湊釘選；多個釘選互不相容時以 `@` 相連，永遠不符登錄雜湊。
    只供企劃契約引用檢查（generation_preflight.check_cited_planning_contracts）在原路徑沒有登錄紀錄時使用：讀出的
    路徑在所屬任務的帳本中曾是企劃契約才依此讀法核對，所以只會多擋、不會少擋。回傳形狀同 workspace_citation；
    讀不出另一個工作區檔案時回傳 None。
    """
    target = workspace_citation(project_root, reference)
    if target is None:
        return None
    locator, _task_id, fragment, pin = target
    for _round in range(_LENIENT_CITATION_DECODE_ROUNDS):
        decoded = unicodedata.normalize("NFKC", urllib.parse.unquote(locator))
        if decoded == locator:
            break
        locator = decoded
    locator, hashed, tail = locator.partition("#")
    if hashed:
        fragment = tail + ("#" + fragment if fragment else "")
    directory, slash, name = locator.partition("?")[0].rpartition("/")
    pins = [pin] if pin else []
    previous = None
    while name != previous:  # only the file name loses its tail; a name left empty (`..@x`, `...`) names no file
        previous = name
        name = name.rstrip(". ")
        found = WORKSPACE_CITATION_PIN.search(name)
        if found is not None:
            pins.append(found.group(1).casefold())
            name = name[:found.start()]
        elif "@" in name:
            name = name.rpartition("@")[0]
    if not name or not safe_relative_path(directory + slash + name):
        return None
    try:
        root = Path(project_root)
        normalized = confined(root, directory + slash + name).relative_to(root.resolve()).as_posix()
    except (StudioCoreError, ValueError, OSError):
        return None
    parts = normalized.split("/")
    if len(parts) < 3 or parts[0] != ".studio-work":
        return None
    distinct = sorted(set(pins), key=lambda item: (len(item), item))
    if distinct and not all(distinct[-1].startswith(item) for item in distinct):
        pin = "@".join(distinct)
    else:
        pin = distinct[-1] if distinct else None
    lenient = (normalized, _cited_task_id(root, parts), fragment or None, pin)
    return None if lenient == target else lenient


def protected_root(repository_root: Path = REPOSITORY_ROOT) -> Path:
    """Return the folder that no project path may overlap.

    Normally that is the repository (core) root itself. When the core sits inside a host package, i.e. the folder
    above it holds ``skills/novel-studio/LOCAL-CORE.json``, it is the whole package folder: an update may replace
    the package as a whole, so a novel kept anywhere inside it could be lost. The decision comes only from where
    this code is installed (never from the current directory or from a command argument) and the pointer file is
    not read; its presence is the signal. Without it (full repository, unpacked core package) nothing changes.
    The project tool applies the same rule in ``ensure_external_project`` (novel_agents.py); keep the two alike.
    """
    repository = repository_root.expanduser().resolve()
    package = repository.parent
    if package != repository and os.path.lexists(package.joinpath(*HOST_PACKAGE_POINTER)):
        return package
    return repository


def overlaps_protected_root(path: Path, protected: Path) -> bool:
    """Whether ``path`` is the protected folder, lies inside it or contains it. Both paths are already resolved.

    Comparing the spelling is not enough on a file system that ignores letter case or normalises names (the default
    on macOS): the same folder typed another way resolves to a different spelling. Folders that exist are therefore
    also compared by identity (``os.path.samefile``); a path that does not exist yet is judged by the existing
    folders above it. The project tool applies the same rule in ``ensure_external_project`` (novel_agents.py); keep
    the two alike.
    """
    if path == protected or protected in path.parents or path in protected.parents:
        return True
    for candidate in (path, *path.parents):  # the path, or a folder above it, is the protected folder
        try:
            if os.path.samefile(candidate, protected):
                return True
        except OSError:
            continue
    for ancestor in protected.parents:  # the path is a folder above the protected folder
        try:
            if os.path.samefile(ancestor, path):
                return True
        except OSError:
            continue
    return False


def validate_external_project_root(
    project_root: Path,
    *,
    repository_root: Path = REPOSITORY_ROOT,
) -> Path:
    """Return a validated external Novel Studio project root.

    Every lifecycle writer calls this boundary directly or through
    ``TaskStateLedger``. Merely pointing at a writable directory is not enough:
    the directory must not overlap the agent repository (inside a host package:
    the whole package folder, see ``protected_root``) and must contain a
    minimally valid, path-confined ``novel.project.json``.
    """
    try:
        root = project_root.expanduser().resolve()
    except (RuntimeError, OSError) as exc:  # for example ~name for a user that does not exist
        raise StudioCoreError(
            "External project path cannot be resolved",
            code="INVALID_EXTERNAL_PROJECT",
        ) from exc
    repository = protected_root(repository_root)
    if overlaps_protected_root(root, repository):
        raise StudioCoreError(
            "Project path must not overlap the Novel Studio repository",
            code="PROJECT_REPOSITORY_OVERLAP",
        )
    if not root.is_dir():
        raise StudioCoreError(
            "External project directory does not exist",
            code="INVALID_EXTERNAL_PROJECT",
        )
    config_path = root / "novel.project.json"
    if not config_path.is_file() or config_path.is_symlink():
        raise StudioCoreError(
            "External project must contain a regular novel.project.json",
            code="INVALID_EXTERNAL_PROJECT",
        )
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise StudioCoreError(
            f"External project config is unreadable: {exc}",
            code="INVALID_EXTERNAL_PROJECT",
        ) from exc
    if not isinstance(config, dict):
        raise StudioCoreError(
            "External project config root must be an object",
            code="INVALID_EXTERNAL_PROJECT",
        )
    if config.get("schemaVersion") != 1:
        raise StudioCoreError(
            "External project config schemaVersion must be 1",
            code="INVALID_EXTERNAL_PROJECT",
        )
    for key in ("projectId", "title"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise StudioCoreError(
                f"External project config {key} must be a non-empty string",
                code="INVALID_EXTERNAL_PROJECT",
            )
    paths = config.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise StudioCoreError(
            "External project config paths must be a non-empty object",
            code="INVALID_EXTERNAL_PROJECT",
        )
    for key, value in paths.items():
        if not isinstance(key, str) or not key or not isinstance(value, str) or not safe_relative_path(value):
            raise StudioCoreError(
                f"External project config path is unsafe: {key}",
                code="INVALID_EXTERNAL_PROJECT",
            )
        confined(root, value)
    return root


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.stage-",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _strings(value: Any, *, allow_empty: bool = False) -> bool:
    if not isinstance(value, list):
        return False
    if not allow_empty and not value:
        return False
    return all(isinstance(item, str) and bool(item.strip()) for item in value)


def _has_text_leak_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() in TEXT_LEAK_KEYS:
                return True
            if _has_text_leak_key(child):
                return True
    elif isinstance(value, list):
        return any(_has_text_leak_key(item) for item in value)
    return False


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value.casefold())
    )


def _is_rule_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and all(character in RULE_ID_CHARACTERS for character in value)
    )


def _is_one_of(value: Any, options: Any) -> bool:
    """Enum and reference membership for JSON values.

    A list or object is never a valid option; testing it against a set would raise TypeError, which the
    contained validator could only report without the field name and without the document's other errors.
    """
    return not isinstance(value, (dict, list)) and value in options


def _scalar_items(values: list[Any]) -> set[Any]:
    """The set of a JSON array's scalar items; lists and objects cannot be set members and are reported elsewhere."""
    return {value for value in values if not isinstance(value, (dict, list))}


@_contained_validator
def validate_task_brief(payload: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    required = {
        "schema_version",
        "task_id",
        "primary_mode",
        "contract_revisions",
        "permissions",
        "assigned_roles",
        "deliverables",
        "acceptance_criteria",
        "constraints",
        "recovery",
    }
    missing = sorted(required - set(payload))
    if missing:
        errors.append(f"missing required fields: {missing}")
    unexpected = sorted(set(payload) - required - {"recipe", "input_refs", "role_contract"})
    if unexpected:
        errors.append(f"unexpected task brief fields: {unexpected}")
    if payload.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if not isinstance(payload.get("task_id"), str) or not payload.get("task_id", "").strip():
        errors.append("task_id must be a non-empty string")
    mode = payload.get("primary_mode")
    if not _is_one_of(mode, PRIMARY_MODES):
        errors.append(f"primary_mode must be one of {sorted(PRIMARY_MODES)}")

    revisions = payload.get("contract_revisions")
    if not isinstance(revisions, dict) or not isinstance(revisions.get("task"), str) or not revisions.get("task"):
        errors.append("contract_revisions.task must be a non-empty revision")

    permissions = payload.get("permissions")
    permission_keys = {
        "read_project",
        "external_research",
        "create_prose",
        "modify_prose",
        "propose_canon",
        "commit_canon",
        "finalize",
    }
    if not isinstance(permissions, dict):
        errors.append("permissions must be an object")
        permissions = {}
    else:
        missing_permissions = sorted(permission_keys - set(permissions))
        if missing_permissions:
            errors.append(f"permissions missing fields: {missing_permissions}")
        for key in permission_keys & set(permissions):
            if not isinstance(permissions[key], bool):
                errors.append(f"permissions.{key} must be boolean")

    roles = payload.get("assigned_roles")
    if not isinstance(roles, list) or not roles or not all(isinstance(role, str) for role in roles):
        errors.append("assigned_roles must be a non-empty array of role identifiers")
        roles = []
    else:
        if len(set(roles)) != len(roles):
            errors.append("assigned_roles must not contain duplicates")
        invalid_roles = sorted(set(roles) - ROLES)
        if invalid_roles:
            errors.append(f"unknown assigned roles: {invalid_roles}")
        if roles and roles[0] != "director":
            errors.append("assigned_roles must begin with director")

    if "role_contract" in payload:
        errors.extend(role_registry.validate_binding(payload["role_contract"], roles))
    elif any(role not in role_registry.LEGACY_ROLE_IDS for role in roles):
        errors.append("新增角色必須綁定目前角色契約；舊版未綁定任務不得擴張角色權限。")

    deliverables = payload.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        errors.append("deliverables must be a non-empty array")
    else:
        seen_paths: set[str] = set()
        for idx, item in enumerate(deliverables):
            if not isinstance(item, dict):
                errors.append(f"deliverables[{idx}] must be an object")
                continue
            path = item.get("path")
            kind = item.get("kind")
            if not safe_relative_path(path) if isinstance(path, str) else True:
                errors.append(f"deliverables[{idx}].path is unsafe")
            elif path in seen_paths:
                errors.append(f"duplicate deliverable path: {path}")
            else:
                seen_paths.add(path)
            if not _is_one_of(kind, ARTIFACT_KINDS):
                errors.append(f"deliverables[{idx}].kind is unknown: {kind}")

    if not _strings(payload.get("acceptance_criteria")):
        errors.append("acceptance_criteria must contain at least one non-empty string")

    constraints = payload.get("constraints")
    if not isinstance(constraints, dict):
        errors.append("constraints must be an object")
    else:
        if not _strings(constraints.get("hard", []), allow_empty=True):
            errors.append("constraints.hard must be an array of strings")
        if not _strings(constraints.get("soft", []), allow_empty=True):
            errors.append("constraints.soft must be an array of strings")

    recovery = payload.get("recovery")
    if not isinstance(recovery, dict):
        errors.append("recovery must be an object")
        recovery = {}
    else:
        for key in ("checkpoint_required", "snapshot_required"):
            if not isinstance(recovery.get(key), bool):
                errors.append(f"recovery.{key} must be boolean")

    if mode == "developmental-review" and permissions.get("modify_prose"):
        errors.append("developmental-review cannot authorize prose mutation")
    if mode == "drafting" and "scene-writer" in roles and not permissions.get("create_prose"):
        errors.append("drafting with scene-writer requires create_prose permission")
    if mode == "line-copy-edit" and "editor" in roles and not permissions.get("modify_prose"):
        errors.append("line-copy-edit with editor requires modify_prose permission")
    if mode == "finalization":
        if "reader-qa" not in roles or "canon-steward" not in roles:
            errors.append("finalization requires canon-steward and reader-qa")
        if not recovery.get("snapshot_required"):
            errors.append("finalization requires recovery.snapshot_required=true")

    if _has_text_leak_key(payload):
        errors.append("task brief must not embed raw manuscript/prose fields")
    if "recipe" in payload or "input_refs" in payload:
        # Lazy import avoids a module cycle: work_recipes reuses the generic
        # task validator while this core validates recipe-bound task starts.
        from runtime.studio.work_recipes import validate_recipe_bound_task_brief

        binding = validate_recipe_bound_task_brief(payload)
        errors.extend(binding.errors)
    return ValidationResult(not errors, tuple(errors))


@_contained_validator
def validate_story_contract(payload: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    required = {
        "schema_version",
        "task_id",
        "revision",
        "viewpoint",
        "scene",
        "reveal_policy",
        "continuity_refs",
        "research_refs",
        "prose_constraints",
    }
    missing = sorted(required - set(payload))
    if missing:
        errors.append(f"missing required fields: {missing}")
    if payload.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    for key in ("task_id", "revision"):
        if not isinstance(payload.get(key), str) or not payload.get(key, "").strip():
            errors.append(f"{key} must be a non-empty string")

    viewpoint = payload.get("viewpoint")
    if not isinstance(viewpoint, dict):
        errors.append("viewpoint must be an object")
    else:
        for key in ("character", "person"):
            if not isinstance(viewpoint.get(key), str) or not viewpoint.get(key, "").strip():
                errors.append(f"viewpoint.{key} must be a non-empty string")
        if not _strings(viewpoint.get("knowledge_boundary", []), allow_empty=True):
            errors.append("viewpoint.knowledge_boundary must be an array of strings")

    scene = payload.get("scene")
    if not isinstance(scene, dict):
        errors.append("scene must be an object")
    else:
        for key in ("time", "place", "function", "ending_effect"):
            if not isinstance(scene.get(key), str) or not scene.get(key, "").strip():
                errors.append(f"scene.{key} must be a non-empty string")
        for key in ("start_state", "obstacles", "expected_change"):
            if not _strings(scene.get(key)):
                errors.append(f"scene.{key} must contain at least one non-empty string")

    reveal = payload.get("reveal_policy")
    if not isinstance(reveal, dict):
        errors.append("reveal_policy must be an object")
    else:
        allowed = reveal.get("allowed", [])
        forbidden = reveal.get("forbidden", [])
        if not _strings(allowed, allow_empty=True) or not _strings(forbidden, allow_empty=True):
            errors.append("reveal_policy.allowed/forbidden must be arrays of strings")
        elif author_reserved.reveal_overlap(allowed, forbidden):
            # 「作者保留」 items are undecided, so they never count as an overlap.
            errors.append("reveal_policy allowed and forbidden entries must not overlap")

    for key in ("continuity_refs", "research_refs"):
        if not _strings(payload.get(key, []), allow_empty=True):
            errors.append(f"{key} must be an array of strings")

    prose_constraints = payload.get("prose_constraints")
    if not isinstance(prose_constraints, dict):
        errors.append("prose_constraints must be an object")
    else:
        if not _strings(prose_constraints.get("hard", []), allow_empty=True):
            errors.append("prose_constraints.hard must be an array of strings")
        if not _strings(prose_constraints.get("adaptive", []), allow_empty=True):
            errors.append("prose_constraints.adaptive must be an array of strings")

    if _has_text_leak_key(payload):
        errors.append("story contract must describe constraints/state, not embed manuscript prose")
    errors.extend(author_reserved.marker_errors(author_reserved.STORY_CONTRACT, payload))
    errors.extend(author_reserved.validate_resolutions(author_reserved.STORY_CONTRACT, payload))
    return ValidationResult(not errors, tuple(errors))


PLANNING_CONTRACT_REQUIRED = (
    "schema_version", "task_id", "revision", "scope", "candidates", "affected_tabs", "pending_decisions",
    "operating_engine", "variable_state", "follow_up_obligations", "source_refs",
)
PLANNING_SCOPE_KINDS = ("project", "outline")
PLANNING_CANDIDATE_STATUSES = ("approved", "dynamic", "candidate", "withdrawn", "unresolved")
OUTLINE_UNIT_LEVELS = ("volume", "arc", "chapter")
FORESHADOWING_ACTIONS = ("plant", "advance", "payoff", "retire")
PLANNING_CANDIDATE_ID_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,31}")
TAB_CODE_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,15}")
OUTLINE_UNIT_FIELDS = ("unit_id", "level", "function", "causes", "effects", "reveals", "foreshadowing")
SPOILER_BOUNDARY_REQUIRED = ("schema_version", "task_id", "revision", "reveal_policy", "source_refs")


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_schema_version_one(value: Any) -> bool:
    return type(value) is int and value == 1


def _object_shape_errors(value: dict[str, Any], required: Iterable[str], optional: Iterable[str], label: str) -> list[str]:
    """Missing and undefined keys of a closed contract object, named with the object's path."""
    required = tuple(required)
    allowed = set(required) | set(optional)
    errors: list[str] = []
    missing = [key for key in required if key not in value]
    if missing:
        errors.append(f"{label} 缺少必要欄位：{missing}")
    extra = sorted(str(key) for key in value if key not in allowed)
    if extra:
        errors.append(f"{label} 含契約未定義的欄位：{extra}")
    return errors


def _text_list_errors(value: Any, label: str, *, allow_empty: bool = True) -> list[str]:
    if not _strings(value, allow_empty=allow_empty):
        return [f"{label} 必須是非空白字串陣列" + ("" if allow_empty else "（至少一項）")]
    return []


def _reveal_errors(value: Any, label: str, *, require_content: bool = False) -> list[str]:
    if not isinstance(value, dict):
        return [f"{label} 必須是物件"]
    errors = _object_shape_errors(value, ("allowed", "forbidden"), (), label)
    allowed, forbidden = value.get("allowed"), value.get("forbidden")
    errors.extend(_text_list_errors(allowed, f"{label}.allowed") if "allowed" in value else [])
    errors.extend(_text_list_errors(forbidden, f"{label}.forbidden") if "forbidden" in value else [])
    overlap = author_reserved.reveal_overlap(allowed, forbidden)
    if overlap:
        errors.append(f"{label} 的 allowed 與 forbidden 不可重疊：{overlap[:8]}")
    if require_content and not (isinstance(allowed, list) and allowed) and not (isinstance(forbidden, list) and forbidden):
        errors.append(f"{label} 的 allowed 與 forbidden 至少一項須非空（未決時寫「作者保留」）")
    return errors


def _outline_errors(outline: Any) -> list[str]:
    if not isinstance(outline, dict):
        return ["outline 必須是物件"]
    errors = _object_shape_errors(outline, ("units",), (), "outline")
    units = outline.get("units")
    if not isinstance(units, list) or not units:
        errors.append("outline.units 必須是至少含一個單元的陣列")
        return errors
    unit_ids: set[str] = set()
    for index, unit in enumerate(units):
        where = f"outline.units[{index}]"
        if not isinstance(unit, dict):
            errors.append(f"{where} 必須是物件")
            continue
        errors.extend(_object_shape_errors(unit, OUTLINE_UNIT_FIELDS, (), where))
        unit_id = unit.get("unit_id")
        if not _nonblank(unit_id):
            errors.append(f"{where}.unit_id 必須是非空白字串（作為穩定代號）")
        elif unit_id in unit_ids:
            errors.append(f"outline.units 的 unit_id 重複：{unit_id[:120]}")
        else:
            unit_ids.add(unit_id)
        if not _is_one_of(unit.get("level"), OUTLINE_UNIT_LEVELS):
            errors.append(f"{where}.level 必須是 volume、arc 或 chapter")
        if not _nonblank(unit.get("function")):
            errors.append(f"{where}.function 必須是非空白字串")
        for key in ("causes", "effects"):
            if key in unit:
                errors.extend(_text_list_errors(unit[key], f"{where}.{key}"))
        if "reveals" in unit:
            errors.extend(_reveal_errors(unit["reveals"], f"{where}.reveals"))
        foreshadowing = unit.get("foreshadowing")
        if "foreshadowing" not in unit:
            continue
        if not isinstance(foreshadowing, list):
            errors.append(f"{where}.foreshadowing 必須是陣列")
            continue
        seen: set[str] = set()
        for position, item in enumerate(foreshadowing):
            item_where = f"{where}.foreshadowing[{position}]"
            if not isinstance(item, dict):
                errors.append(f"{item_where} 必須是物件")
                continue
            errors.extend(_object_shape_errors(item, ("id", "action", "note"), (), item_where))
            identifier = item.get("id")
            if not _nonblank(identifier):
                errors.append(f"{item_where}.id 必須是非空白字串（作為穩定代號）")
            elif identifier in seen:
                errors.append(f"{where}.foreshadowing 的 id 重複：{identifier[:120]}")
            else:
                seen.add(identifier)
            if not _is_one_of(item.get("action"), FORESHADOWING_ACTIONS):
                errors.append(f"{item_where}.action 必須是 plant、advance、payoff 或 retire")
            if not _nonblank(item.get("note")):
                errors.append(f"{item_where}.note 必須是非空白字串")
    return errors


@_contained_validator
def validate_planning_contract(payload: dict[str, Any]) -> ValidationResult:
    """企劃／大綱契約（contracts/planning-contract.schema.json）。

    封閉物件；候選編號、待決主題、大綱單元與單元內伏筆代號各自不重複；scope.kind 為 outline 時必須有
    outline，否則不可有。沒有視角、人稱、時間或地點欄位。內容欄位可寫「作者保留」（仍可登錄與完成），
    寫法不正確或寫在不可保留的欄位會被拒絕；author_resolutions 依 §2.2 純檢查。
    """
    if not isinstance(payload, dict):
        return ValidationResult(False, ("企劃契約的根節點必須是 JSON 物件",))
    errors = _object_shape_errors(
        payload, PLANNING_CONTRACT_REQUIRED, ("outline", author_reserved.RESOLUTIONS_KEY), "企劃契約",
    )
    if not _is_schema_version_one(payload.get("schema_version")):
        errors.append("schema_version 必須是 1")
    for key in ("task_id", "revision"):
        if not _nonblank(payload.get(key)):
            errors.append(f"{key} 必須是非空白字串")

    scope = payload.get("scope")
    scope_kind = None
    if not isinstance(scope, dict):
        errors.append("scope 必須是物件")
    else:
        errors.extend(_object_shape_errors(scope, ("kind", "summary"), ("range",), "scope"))
        if _is_one_of(scope.get("kind"), PLANNING_SCOPE_KINDS):
            scope_kind = scope["kind"]
        else:
            errors.append("scope.kind 必須是 project 或 outline")
        if not _nonblank(scope.get("summary")):
            errors.append("scope.summary 必須是非空白字串")
        if "range" in scope and not _nonblank(scope["range"]):
            errors.append("scope.range 若提供必須是非空白字串")

    candidates = payload.get("candidates")
    if "candidates" in payload and not isinstance(candidates, list):
        errors.append("candidates 必須是陣列")
    elif isinstance(candidates, list):
        seen_ids: set[str] = set()
        for index, item in enumerate(candidates):
            where = f"candidates[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{where} 必須是物件")
                continue
            errors.extend(_object_shape_errors(item, ("id", "role_in_scope", "status_seen"), (), where))
            identifier = item.get("id")
            if not (isinstance(identifier, str) and PLANNING_CANDIDATE_ID_PATTERN.fullmatch(identifier)):
                errors.append(f"{where}.id 必須是候選編號（英數字與連字號，開頭為英數字，最多 32 字元）")
            elif identifier in seen_ids:
                errors.append(f"candidates 的 id 重複：{identifier}")
            else:
                seen_ids.add(identifier)
            if not _nonblank(item.get("role_in_scope")):
                errors.append(f"{where}.role_in_scope 必須是非空白字串")
            if not _is_one_of(item.get("status_seen"), PLANNING_CANDIDATE_STATUSES):
                errors.append(f"{where}.status_seen 必須是 approved、dynamic、candidate、withdrawn 或 unresolved")

    tabs = payload.get("affected_tabs")
    if "affected_tabs" in payload and not isinstance(tabs, list):
        errors.append("affected_tabs 必須是陣列")
    elif isinstance(tabs, list):
        invalid = [index for index, code in enumerate(tabs) if not (isinstance(code, str) and TAB_CODE_PATTERN.fullmatch(code))]
        if invalid:
            errors.append(f"affected_tabs[{invalid[0]}] 必須是頁籤代碼（英數字與連字號，開頭為英數字，最多 16 字元）")
        codes = [code.casefold() for code in tabs if isinstance(code, str)]
        if len(codes) != len(set(codes)):
            errors.append("affected_tabs 不可重複（不分大小寫）")

    decisions = payload.get("pending_decisions")
    if "pending_decisions" in payload and not isinstance(decisions, list):
        errors.append("pending_decisions 必須是陣列")
    elif isinstance(decisions, list):
        topics: set[str] = set()
        for index, item in enumerate(decisions):
            where = f"pending_decisions[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{where} 必須是物件")
                continue
            errors.extend(_object_shape_errors(item, ("topic", "options", "blocks", "owner"), (), where))
            topic = item.get("topic")
            if not _nonblank(topic):
                errors.append(f"{where}.topic 必須是非空白字串（作為穩定代號）")
            elif topic in topics:
                errors.append(f"pending_decisions 的 topic 重複：{topic[:120]}")
            else:
                topics.add(topic)
            for key in ("options", "blocks"):
                if key in item:
                    errors.extend(_text_list_errors(item[key], f"{where}.{key}"))
            if item.get("owner") != "author" or not isinstance(item.get("owner"), str):
                errors.append(f"{where}.owner 必須是 author（待決事項只由作者決定）")

    if "operating_engine" in payload and not _nonblank(payload["operating_engine"]):
        errors.append("operating_engine（運作引擎）必須是非空白字串")
    for key, label in (("variable_state", "可變狀態"), ("follow_up_obligations", "後續義務"), ("source_refs", "來源引用")):
        if key in payload:
            errors.extend(_text_list_errors(payload[key], f"{key}（{label}）"))

    if scope_kind == "outline" and "outline" not in payload:
        errors.append("scope.kind 為 outline 時必須提供 outline")
    elif scope_kind == "project" and "outline" in payload:
        errors.append("scope.kind 為 project 時不可提供 outline（大綱請以 scope.kind 為 outline 的契約登錄）")
    if "outline" in payload:
        errors.extend(_outline_errors(payload["outline"]))

    if _has_text_leak_key(payload):
        errors.append("企劃契約只記錄規劃決策與狀態，不得夾帶正文欄位")
    errors.extend(author_reserved.marker_errors(author_reserved.PLANNING_CONTRACT, payload))
    errors.extend(author_reserved.validate_resolutions(author_reserved.PLANNING_CONTRACT, payload))
    return ValidationResult(not errors, tuple(errors))


@_contained_validator
def validate_spoiler_boundary(payload: dict[str, Any]) -> ValidationResult:
    """書名簡介、投稿摘要與宣傳文案的劇透邊界（contracts/spoiler-boundary.schema.json）。

    封閉物件；reveal_policy 的 allowed 與 forbidden 至少一項非空（「作者保留」項目也算內容），兩者不可重疊
    （作者保留項目不計）。標記與 author_resolutions 規則與其他契約相同。
    """
    if not isinstance(payload, dict):
        return ValidationResult(False, ("劇透邊界的根節點必須是 JSON 物件",))
    errors = _object_shape_errors(payload, SPOILER_BOUNDARY_REQUIRED, (author_reserved.RESOLUTIONS_KEY,), "劇透邊界")
    if not _is_schema_version_one(payload.get("schema_version")):
        errors.append("schema_version 必須是 1")
    for key in ("task_id", "revision"):
        if not _nonblank(payload.get(key)):
            errors.append(f"{key} 必須是非空白字串")
    if "reveal_policy" in payload:
        errors.extend(_reveal_errors(payload["reveal_policy"], "reveal_policy", require_content=True))
    if "source_refs" in payload:
        errors.extend(_text_list_errors(payload["source_refs"], "source_refs（來源引用）"))
    if _has_text_leak_key(payload):
        errors.append("劇透邊界只記錄可揭露範圍與來源，不得夾帶正文欄位")
    errors.extend(author_reserved.marker_errors(author_reserved.SPOILER_BOUNDARY, payload))
    errors.extend(author_reserved.validate_resolutions(author_reserved.SPOILER_BOUNDARY, payload))
    return ValidationResult(not errors, tuple(errors))


CANON_DELTA_REQUIRED = ("schema_version", "task_id", "revision", "deltas")
# Each item keeps the seven keys and enums of handoff.schema.json $defs/canonDelta, so a handoff item is also a valid
# canon-delta.json item; it may add the previous value, the new value and the affected scope the canon steward tracks.
CANON_DELTA_ITEM_REQUIRED = (
    "delta_id", "operation", "target", "summary", "status", "authority_refs", "requires_user_decision",
)
CANON_DELTA_ITEM_OPTIONAL = ("before", "after", "impact_refs")
CANON_DELTA_OPERATIONS = ("add", "update", "retcon", "remove")
CANON_DELTA_STATUSES = ("proposed", "accepted", "rejected", "needs-decision")


@_contained_validator
def validate_canon_delta(payload: dict[str, Any]) -> ValidationResult:
    """正式設定變更（contracts/canon-delta.schema.json）。

    封閉物件；deltas 每一項沿用 handoff.schema.json 的 canonDelta（delta_id、operation、target、summary、status、
    authority_refs、requires_user_decision），可另附前值 before、後值 after 與影響範圍 impact_refs。delta_id 不重複，
    文字欄位不可只有空白，標為 accepted 時 authority_refs 至少一項（核准依據）。誰能登錄 accepted 由登錄情境檢查
    （canon_delta_role_issue），與交接的 canon_delta 相同。
    """
    if not isinstance(payload, dict):
        return ValidationResult(False, ("設定變更的根節點必須是 JSON 物件",))
    errors = _object_shape_errors(payload, CANON_DELTA_REQUIRED, (), "設定變更")
    if not _is_schema_version_one(payload.get("schema_version")):
        errors.append("schema_version 必須是 1")
    for key in ("task_id", "revision"):
        if not _nonblank(payload.get(key)):
            errors.append(f"{key} 必須是非空白字串")
    deltas = payload.get("deltas")
    if "deltas" in payload and not isinstance(deltas, list):
        errors.append("deltas 必須是陣列")
    elif isinstance(deltas, list):
        seen: set[str] = set()
        for index, item in enumerate(deltas):
            where = f"deltas[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{where} 必須是物件")
                continue
            errors.extend(_object_shape_errors(item, CANON_DELTA_ITEM_REQUIRED, CANON_DELTA_ITEM_OPTIONAL, where))
            delta_id = item.get("delta_id")
            if not _nonblank(delta_id):
                errors.append(f"{where}.delta_id 必須是非空白字串（作為穩定代號）")
            elif delta_id in seen:
                errors.append(f"deltas 的 delta_id 重複：{delta_id[:120]}")
            else:
                seen.add(delta_id)
            if not _is_one_of(item.get("operation"), CANON_DELTA_OPERATIONS):
                errors.append(f"{where}.operation 必須是 add、update、retcon 或 remove")
            for key in ("target", "summary"):
                if not _nonblank(item.get(key)):
                    errors.append(f"{where}.{key} 必須是非空白字串")
            status = item.get("status")
            if not _is_one_of(status, CANON_DELTA_STATUSES):
                errors.append(f"{where}.status 必須是 proposed、accepted、rejected 或 needs-decision")
            authority = item.get("authority_refs")
            if "authority_refs" in item:
                errors.extend(_text_list_errors(authority, f"{where}.authority_refs（依據）"))
            if status == "accepted" and isinstance(authority, list) and not authority:
                errors.append(f"{where} 標為 accepted 時必須在 authority_refs 附上核准依據")
            if "requires_user_decision" in item and not isinstance(item["requires_user_decision"], bool):
                errors.append(f"{where}.requires_user_decision 必須是布林值")
            if "impact_refs" in item:
                errors.extend(_text_list_errors(item["impact_refs"], f"{where}.impact_refs（影響範圍）"))
    if _has_text_leak_key(payload):
        errors.append("設定變更只記錄變更內容、依據與影響範圍，不得夾帶正文欄位")
    return ValidationResult(not errors, tuple(errors))


# drafting is the editor's report in a drafting task (the title-and-blurb, submission-summary and promotional-copy
# recipes require one and grant no modify_prose), so like developmental-review it is review-only. Only drafting tasks
# may register it (editorial_mode_issue); the other three modes keep their rules.
EDITORIAL_MODES = ("drafting", "developmental-review", "line-copy-edit", "finalization")


@_contained_validator
def validate_editorial_report(payload: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    required = {
        "schema_version",
        "task_id",
        "mode",
        "candidate",
        "editor_context_id",
        "mutation_performed",
        "authorized_rewrite",
        "findings",
        "blockers",
        "summary",
    }
    missing = sorted(required - set(payload))
    if missing:
        errors.append(f"missing required fields: {missing}")
    if payload.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    mode = payload.get("mode")
    if not _is_one_of(mode, EDITORIAL_MODES):
        errors.append("editorial mode must be drafting, developmental-review, line-copy-edit, or finalization")
    for key in ("task_id", "editor_context_id", "summary"):
        if not isinstance(payload.get(key), str) or not payload.get(key, "").strip():
            errors.append(f"{key} must be a non-empty string")

    candidate = payload.get("candidate")
    if not isinstance(candidate, dict):
        errors.append("candidate must be an object")
    else:
        path = candidate.get("path")
        if not isinstance(path, str) or not safe_relative_path(path):
            errors.append("candidate.path must be a safe relative path")
        revision = candidate.get("revision")
        if not isinstance(revision, str) or not revision:
            errors.append("candidate.revision must be non-empty")
        digest = candidate.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.casefold()):
            errors.append("candidate.sha256 must be a 64-character hexadecimal digest")

    mutation = payload.get("mutation_performed")
    authorized = payload.get("authorized_rewrite")
    if not isinstance(mutation, bool) or not isinstance(authorized, bool):
        errors.append("mutation_performed and authorized_rewrite must be boolean")
    if mode == "developmental-review" and mutation:
        errors.append("developmental-review is review-only and cannot mutate prose")
    if mode == "drafting" and mutation:
        errors.append("drafting 模式的編輯報告只審不改（正文由場景寫手以新的草稿修訂版交付），mutation_performed 必須為 false")
    if mutation and not authorized:
        errors.append("prose mutation requires authorized_rewrite=true")

    categories = {"structure", "character", "continuity", "causality", "pacing", "prose", "dialogue", "language", "delivery", "research"}
    severities = {"blocker", "major", "moderate", "minor", "note"}
    findings = payload.get("findings")
    finding_ids: set[str] = set()
    if not isinstance(findings, list):
        errors.append("findings must be an array")
        findings = []
    elif len(findings) > 256:
        errors.append("findings must contain at most 256 items")
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            errors.append(f"findings[{idx}] must be an object")
            continue
        finding_id = finding.get("finding_id")
        if not isinstance(finding_id, str) or not finding_id:
            errors.append(f"findings[{idx}].finding_id must be non-empty")
        elif finding_id in finding_ids:
            errors.append(f"duplicate finding_id: {finding_id}")
        else:
            finding_ids.add(finding_id)
        if not _is_one_of(finding.get("severity"), severities):
            errors.append(f"findings[{idx}].severity is invalid")
        if not _is_one_of(finding.get("category"), categories):
            errors.append(f"findings[{idx}].category is invalid")
        for key in ("symptom", "cause", "minimal_repair", "status"):
            if not isinstance(finding.get(key), str) or not finding.get(key, "").strip():
                errors.append(f"findings[{idx}].{key} must be non-empty")
        if not _strings(finding.get("evidence_refs")):
            errors.append(f"findings[{idx}].evidence_refs must be non-empty")
        if not _strings(finding.get("rerun_scope", []), allow_empty=True):
            errors.append(f"findings[{idx}].rerun_scope must be an array of strings")

    blockers = payload.get("blockers")
    if not isinstance(blockers, list):
        errors.append("blockers must be an array")
    else:
        unknown = [item for item in blockers if not _is_one_of(item, finding_ids)]
        if unknown:
            errors.append(f"blockers reference unknown finding ids: {unknown}")

    if _has_text_leak_key(payload):
        errors.append("editorial report must reference evidence, not embed manuscript prose")
    return ValidationResult(not errors, tuple(errors))


@_contained_validator
def validate_narrative_evidence(payload: dict[str, Any]) -> ValidationResult:
    """Validate a compact, non-predictive narrative evidence lifecycle artifact."""

    errors: list[str] = []
    required = {
        "schema_version",
        "task_id",
        "revision",
        "candidate",
        "editor_context_id",
        "diagnostic_profile_version",
        "authority",
        "detector_claim",
        "policy_binding",
        "findings",
        "limitations",
        "aggregate_score",
        "authorship_claim",
        "mutation_performed",
        "source_text_embedded",
        "overall_status",
        "blocked_rule_ids",
    }
    missing = sorted(required - set(payload))
    if missing:
        errors.append(f"missing required fields: {missing}")
    unexpected = sorted(set(payload) - required)
    if unexpected:
        errors.append(f"unexpected narrative evidence fields: {unexpected}")
    if payload.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    for key in ("task_id", "revision", "editor_context_id", "diagnostic_profile_version"):
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            errors.append(f"{key} must be a non-empty single-line string")
    if payload.get("authority") != "ADVISORY":
        errors.append("authority must be ADVISORY")
    if payload.get("detector_claim") != "EVIDENCE_PACKET_NOT_AUTHORSHIP_DETECTION":
        errors.append("detector_claim must deny authorship detection")
    if payload.get("aggregate_score") is not None:
        errors.append("aggregate_score must be null")
    for key in ("authorship_claim", "mutation_performed", "source_text_embedded"):
        if payload.get(key) is not False:
            errors.append(f"{key} must be false")

    candidate = payload.get("candidate")
    if not isinstance(candidate, dict):
        errors.append("candidate must be an object")
        candidate = {}
    else:
        candidate_fields = {"path", "revision", "sha256"}
        if set(candidate) != candidate_fields:
            errors.append("candidate must contain only path, revision, and sha256")
        if not isinstance(candidate.get("path"), str) or not safe_relative_path(candidate.get("path", "")):
            errors.append("candidate.path must be a safe relative path")
        if not isinstance(candidate.get("revision"), str) or not candidate.get("revision", "").strip():
            errors.append("candidate.revision must be non-empty")
        if not _is_sha256(candidate.get("sha256")):
            errors.append("candidate.sha256 must be a 64-character hexadecimal digest")

    binding = payload.get("policy_binding")
    binding_status: Any = None
    contract: Any = None
    blocking_rule_ids: list[Any] = []
    if not isinstance(binding, dict):
        errors.append("policy_binding must be an object")
    else:
        binding_fields = {"status", "contract", "blocking_rule_ids"}
        if set(binding) != binding_fields:
            errors.append("policy_binding must contain only status, contract, and blocking_rule_ids")
        binding_status = binding.get("status")
        if not _is_one_of(binding_status, {"UNVERIFIED_STANDALONE", "VERIFIED_TASK_CONTRACT"}):
            errors.append("policy_binding.status is invalid")
        contract = binding.get("contract")
        blocking_rule_ids = binding.get("blocking_rule_ids", [])
        if not isinstance(blocking_rule_ids, list):
            errors.append("policy_binding.blocking_rule_ids must be an array")
            blocking_rule_ids = []
        elif any(not _is_rule_id(rule_id) for rule_id in blocking_rule_ids):
            errors.append("policy_binding.blocking_rule_ids contains an invalid rule ID")
        elif len(set(blocking_rule_ids)) != len(blocking_rule_ids):
            errors.append("policy_binding.blocking_rule_ids must not contain duplicates")

        if binding_status == "UNVERIFIED_STANDALONE":
            if contract is not None:
                errors.append("unverified policy binding cannot carry a contract")
            if blocking_rule_ids:
                errors.append("unverified policy binding cannot declare blocking rules")
        elif binding_status == "VERIFIED_TASK_CONTRACT":
            if not isinstance(contract, dict):
                errors.append("verified policy binding requires a contract object")
            else:
                contract_fields = {"path", "kind", "revision", "sha256"}
                if set(contract) != contract_fields:
                    errors.append("policy contract must contain only path, kind, revision, and sha256")
                if not isinstance(contract.get("path"), str) or not safe_relative_path(contract.get("path", "")):
                    errors.append("policy contract path must be a safe relative path")
                if contract.get("kind") != "task-brief":
                    errors.append("policy contract kind must be task-brief")
                if not isinstance(contract.get("revision"), str) or not contract.get("revision", "").strip():
                    errors.append("policy contract revision must be non-empty")
                if not _is_sha256(contract.get("sha256")):
                    errors.append("policy contract sha256 must be a 64-character hexadecimal digest")
            if not blocking_rule_ids:
                errors.append("verified policy binding requires at least one explicit blocking rule")

    findings = payload.get("findings")
    finding_ids: set[str] = set()
    observed_rule_ids: set[str] = set()
    if not isinstance(findings, list):
        errors.append("findings must be an array")
        findings = []
    for index, finding in enumerate(findings):
        if not isinstance(finding, dict):
            errors.append(f"findings[{index}] must be an object")
            continue
        finding_fields = {
            "finding_id",
            "rule_id",
            "layer",
            "assessment",
            "evidence_locations",
            "functional_loss",
            "overcorrection_risk",
            "notes",
        }
        if set(finding) != finding_fields:
            errors.append(f"findings[{index}] has unexpected or missing fields")
        finding_id = finding.get("finding_id")
        if not isinstance(finding_id, str) or not finding_id.strip() or len(finding_id) > 128:
            errors.append(f"findings[{index}].finding_id must be a bounded string")
        elif finding_id in finding_ids:
            errors.append(f"duplicate finding_id: {finding_id}")
        else:
            finding_ids.add(finding_id)
        rule_id = finding.get("rule_id")
        if not _is_rule_id(rule_id):
            errors.append(f"findings[{index}].rule_id is invalid")
        if not _is_one_of(finding.get("layer"), {"architecture", "discourse", "prose"}):
            errors.append(f"findings[{index}].layer is invalid")
        assessment = finding.get("assessment")
        if not _is_one_of(assessment, {
            "observed",
            "not-applicable",
            "insufficient-evidence",
            "overcorrection-risk",
        }):
            errors.append(f"findings[{index}].assessment is invalid")

        locations = finding.get("evidence_locations")
        if not isinstance(locations, list):
            errors.append(f"findings[{index}].evidence_locations must be an array")
            locations = []
        elif len(locations) > 64:
            errors.append(f"findings[{index}].evidence_locations must contain at most 64 items")
        for location_index, location in enumerate(locations):
            if not isinstance(location, dict) or set(location) != {"path", "line_start", "line_end"}:
                errors.append(
                    f"findings[{index}].evidence_locations[{location_index}] must contain only path and line range"
                )
                continue
            if location.get("path") != candidate.get("path"):
                errors.append(
                    f"findings[{index}].evidence_locations[{location_index}].path must match candidate.path"
                )
            line_start = location.get("line_start")
            line_end = location.get("line_end")
            if (
                isinstance(line_start, bool)
                or not isinstance(line_start, int)
                or isinstance(line_end, bool)
                or not isinstance(line_end, int)
                or line_start < 1
                or line_end < line_start
            ):
                errors.append(
                    f"findings[{index}].evidence_locations[{location_index}] has an invalid line range"
                )

        functional_loss = finding.get("functional_loss")
        overcorrection_risk = finding.get("overcorrection_risk")
        notes = finding.get("notes")
        for name, value in (
            ("functional_loss", functional_loss),
            ("overcorrection_risk", overcorrection_risk),
        ):
            if value is not None and (
                not isinstance(value, str) or not value.strip() or len(value) > 1000
            ):
                errors.append(f"findings[{index}].{name} must be null or a bounded string")
        if not isinstance(notes, str) or len(notes) > 1000:
            errors.append(f"findings[{index}].notes must be a bounded string")
        if assessment == "observed":
            if not locations:
                errors.append(f"findings[{index}] observed assessment requires evidence locations")
            if not isinstance(functional_loss, str) or not functional_loss.strip():
                errors.append(f"findings[{index}] observed assessment requires functional_loss")
            if _is_rule_id(rule_id):
                observed_rule_ids.add(rule_id)
        if assessment == "overcorrection-risk" and (
            not isinstance(overcorrection_risk, str) or not overcorrection_risk.strip()
        ):
            errors.append(f"findings[{index}] overcorrection-risk assessment requires overcorrection_risk")

    limitations = payload.get("limitations")
    if not _strings(limitations):
        errors.append("limitations must contain at least one non-empty string")
    elif len(limitations) > 64 or any(len(item) > 1000 for item in limitations):
        errors.append("limitations must contain at most 64 bounded strings")
    blocked_rule_ids = payload.get("blocked_rule_ids")
    if not isinstance(blocked_rule_ids, list):
        errors.append("blocked_rule_ids must be an array")
        blocked_rule_ids = []
    elif any(not _is_rule_id(rule_id) for rule_id in blocked_rule_ids):
        errors.append("blocked_rule_ids contains an invalid rule ID")
    elif len(set(blocked_rule_ids)) != len(blocked_rule_ids):
        errors.append("blocked_rule_ids must not contain duplicates")
    if _scalar_items(blocked_rule_ids) - _scalar_items(blocking_rule_ids):
        errors.append("blocked_rule_ids must be declared by policy_binding.blocking_rule_ids")
    if _scalar_items(blocked_rule_ids) - observed_rule_ids:
        errors.append("blocked_rule_ids must reference observed findings")
    if binding_status != "VERIFIED_TASK_CONTRACT" and blocked_rule_ids:
        errors.append("only a verified task contract can produce blocked_rule_ids")
    overall_status = payload.get("overall_status")
    if not _is_one_of(overall_status, {"ADVISORY_ONLY", "BLOCKED_BY_VERIFIED_CONTRACT"}):
        errors.append("overall_status is invalid")
    if blocked_rule_ids and overall_status != "BLOCKED_BY_VERIFIED_CONTRACT":
        errors.append("blocked_rule_ids require BLOCKED_BY_VERIFIED_CONTRACT")
    if not blocked_rule_ids and overall_status != "ADVISORY_ONLY":
        errors.append("no blocked rules requires ADVISORY_ONLY")
    if _has_text_leak_key(payload):
        errors.append("narrative evidence must use bounded locations, not embed manuscript prose")
    return ValidationResult(not errors, tuple(errors))


@_contained_validator
def validate_release_gate(payload: dict[str, Any]) -> ValidationResult:
    """Validate host-critical release semantics before task completion."""
    errors: list[str] = []
    required = {
        "schema_version",
        "task_id",
        "evaluator_role",
        "evaluation_context",
        "host_attestation",
        "candidate",
        "contract_revisions",
        "overall_status",
        "gates",
        "blockers",
        "evidence_limits",
        "next_route",
    }
    missing = sorted(required - set(payload))
    if missing:
        errors.append(f"missing required fields: {missing}")
    if payload.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if payload.get("evaluator_role") != "reader-qa":
        errors.append("evaluator_role must be reader-qa")
    if not _is_one_of(payload.get("overall_status"), {"pass", "block", "not-run"}):
        errors.append("overall_status must be pass, block, or not-run")

    context = payload.get("evaluation_context")
    if not isinstance(context, dict):
        errors.append("evaluation_context must be an object")
        context = {}
    if not isinstance(context.get("context_id"), str) or not context.get("context_id"):
        errors.append("evaluation_context.context_id must be non-empty")
    if not isinstance(context.get("independent"), bool):
        errors.append("evaluation_context.independent must be boolean")
    excluded = context.get("excluded_context_ids")
    if not _strings(excluded, allow_empty=True):
        errors.append("evaluation_context.excluded_context_ids must be an array of strings")
        excluded = []
    elif len(set(excluded)) != len(excluded):
        errors.append("evaluation_context.excluded_context_ids must be unique")
    if context.get("context_id") in excluded:
        errors.append("reader context cannot exclude itself")

    attestation = payload.get("host_attestation")
    if attestation is not None and not isinstance(attestation, dict):
        errors.append("host_attestation must be an object or null")
        attestation = None
    if isinstance(attestation, dict):
        required_attestation = {
            "schema_version",
            "issuer",
            "receipt_id",
            "method",
            "execution_id",
            "evaluator_context_id",
            "producer_context_ids",
            "candidate_sha256",
            "observed_artifacts",
            "trace_id",
            "workspace_id",
            "runtime_contract_version",
            "signature_algorithm",
            "signature",
        }
        missing_attestation = sorted(required_attestation - set(attestation))
        if missing_attestation:
            errors.append(f"host_attestation missing required fields: {missing_attestation}")
        if attestation.get("schema_version") != 1:
            errors.append("host_attestation.schema_version must be 1")
        for key in (
            "issuer",
            "receipt_id",
            "execution_id",
            "evaluator_context_id",
            "trace_id",
            "workspace_id",
            "runtime_contract_version",
            "signature",
        ):
            if not isinstance(attestation.get(key), str) or not attestation.get(key, "").strip():
                errors.append(f"host_attestation.{key} must be non-empty")
        if not _is_one_of(attestation.get("method"), {
            "host-isolated-context",
            "sandbox-workspace",
            "external-review-run",
        }):
            errors.append("host_attestation.method is invalid")
        if not _is_one_of(attestation.get("signature_algorithm"), {"HMAC-SHA256", "SSHSIG-ED25519"}):
            errors.append("host_attestation.signature_algorithm is invalid")
        if attestation.get("signature_algorithm") == "SSHSIG-ED25519":
            if not isinstance(attestation.get("issued_at"), str) or not attestation["issued_at"]:
                errors.append("host_attestation.issued_at is required")
            if attestation.get("isolation_policy") != "fresh-context-candidate-only-v1":
                errors.append("host_attestation.isolation_policy is invalid")
        producer_ids = attestation.get("producer_context_ids")
        if not _strings(producer_ids or []):
            errors.append("host_attestation.producer_context_ids must be a non-empty array of strings")
            producer_ids = []
        elif len(set(producer_ids)) != len(producer_ids):
            errors.append("host_attestation.producer_context_ids must be unique")
        if attestation.get("evaluator_context_id") in producer_ids:
            errors.append("host_attestation evaluator context cannot be a producer context")
        digest = attestation.get("candidate_sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(
            character not in "0123456789abcdef" for character in digest.casefold()
        ):
            errors.append("host_attestation.candidate_sha256 must be a 64-character hexadecimal digest")
        if not _strings(attestation.get("observed_artifacts") or []):
            errors.append("host_attestation.observed_artifacts must be a non-empty array of strings")

    candidate = payload.get("candidate")
    if not isinstance(candidate, dict):
        errors.append("candidate must be an object")
    else:
        if not isinstance(candidate.get("path"), str) or not safe_relative_path(candidate.get("path", "")):
            errors.append("candidate.path must be a safe relative path")
        if not isinstance(candidate.get("revision"), str) or not candidate.get("revision"):
            errors.append("candidate.revision must be non-empty")
        digest = candidate.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(
            character not in "0123456789abcdef" for character in digest.casefold()
        ):
            errors.append("candidate.sha256 must be a 64-character hexadecimal digest")

    revisions = payload.get("contract_revisions")
    if not isinstance(revisions, dict):
        errors.append("contract_revisions must be an object")
        revisions = {}
    for key in ("task", "canon_snapshot"):
        if not isinstance(revisions.get(key), str) or not revisions.get(key):
            errors.append(f"contract_revisions.{key} must be a non-empty revision")
    for key in ("project", "story", "style"):
        if key in revisions and revisions.get(key) is not None and (
            not isinstance(revisions.get(key), str) or not revisions.get(key)
        ):
            errors.append(f"contract_revisions.{key} must be null or a non-empty revision")

    gates = payload.get("gates")
    if not isinstance(gates, list) or not gates:
        errors.append("gates must contain at least one gate")
        gates = []
    gate_ids: set[str] = set()
    categories = {
        "authority",
        "canon",
        "continuity",
        "story-contract",
        "character",
        "prose",
        "research",
        "task-contract",
        "delivery",
    }
    repair_roles = ROLES - {"reader-qa"}
    for idx, gate in enumerate(gates):
        if not isinstance(gate, dict):
            errors.append(f"gates[{idx}] must be an object")
            continue
        gate_id = gate.get("gate_id")
        if not isinstance(gate_id, str) or not gate_id:
            errors.append(f"gates[{idx}].gate_id must be non-empty")
        elif gate_id in gate_ids:
            errors.append(f"duplicate gate_id: {gate_id}")
        else:
            gate_ids.add(gate_id)
        if not _is_one_of(gate.get("category"), categories):
            errors.append(f"gates[{idx}].category is invalid")
        if not _is_one_of(gate.get("status"), {"pass", "fail", "not-applicable", "not-run"}):
            errors.append(f"gates[{idx}].status is invalid")
        if not isinstance(gate.get("finding"), str) or not gate.get("finding"):
            errors.append(f"gates[{idx}].finding must be non-empty")
        if not _strings(gate.get("evidence_refs") or []):
            errors.append(f"gates[{idx}].evidence_refs must be non-empty")
        repair_owner = gate.get("repair_owner")
        if repair_owner is not None and not _is_one_of(repair_owner, repair_roles):
            errors.append(f"gates[{idx}].repair_owner is invalid")

    blockers = payload.get("blockers")
    if not isinstance(blockers, list):
        errors.append("blockers must be an array")
        blockers = []
    for idx, blocker in enumerate(blockers):
        if not isinstance(blocker, dict):
            errors.append(f"blockers[{idx}] must be an object")
            continue
        if not _is_one_of(blocker.get("gate_id"), gate_ids):
            errors.append(f"blockers[{idx}].gate_id must reference a gate")
        if not isinstance(blocker.get("summary"), str) or not blocker.get("summary"):
            errors.append(f"blockers[{idx}].summary must be non-empty")
        if not _is_one_of(blocker.get("repair_owner"), repair_roles):
            errors.append(f"blockers[{idx}].repair_owner is invalid")
        if not _strings(blocker.get("rerun_scope") or []):
            errors.append(f"blockers[{idx}].rerun_scope must be non-empty")
    if not _strings(payload.get("evidence_limits", []), allow_empty=True):
        errors.append("evidence_limits must be an array of strings")
    next_route = payload.get("next_route")
    if next_route is not None and not _is_one_of(next_route, repair_roles):
        errors.append("next_route is invalid")
    if payload.get("overall_status") == "pass":
        if not isinstance(attestation, dict):
            errors.append("pass requires a host_attestation object")
        if context.get("independent") is not True or not excluded:
            errors.append("pass requires an independent context and excluded authoring contexts")
        if blockers:
            errors.append("pass cannot contain blockers")
        if any(not _is_one_of(gate.get("status"), {"pass", "not-applicable"}) for gate in gates if isinstance(gate, dict)):
            errors.append("pass requires every gate to pass or be not-applicable")
        if not _is_one_of(payload.get("next_route"), {"director", "canon-steward"}):
            errors.append("pass must route to director or canon-steward")
    elif not blockers:
        errors.append("block and not-run require at least one blocker")

    if _has_text_leak_key(payload):
        errors.append("release gate must reference evidence, not embed manuscript prose")
    return ValidationResult(not errors, tuple(errors))


# JSON artifact kinds whose content is checked when registered and again before completion.
CONTRACT_ARTIFACT_VALIDATORS: dict[str, tuple[Callable[[dict[str, Any]], ValidationResult], str]] = {
    "story-contract": (validate_story_contract, "INVALID_STORY_CONTRACT"),
    "planning-contract": (validate_planning_contract, "INVALID_PLANNING_CONTRACT"),
    "spoiler-boundary": (validate_spoiler_boundary, "INVALID_SPOILER_BOUNDARY"),
    "canon-delta": (validate_canon_delta, "INVALID_CANON_DELTA"),
    "editorial-report": (validate_editorial_report, "INVALID_EDITORIAL_REPORT"),
    "release-gate": (validate_release_gate, "INVALID_RELEASE_GATE"),
}
# narrative-evidence has a stronger record-time binding check; completion re-checks its payload only.
COMPLETION_CONTENT_VALIDATORS = {
    **CONTRACT_ARTIFACT_VALIDATORS,
    "narrative-evidence": (validate_narrative_evidence, "INVALID_NARRATIVE_EVIDENCE"),
}


# Each kind is decoded the way its consumers read it, so registration is never stricter than they are: generation
# preflight and scene feedback read story contracts as plain UTF-8; the finalization gate (reader_trust.strict_json)
# accepts a UTF-8 BOM in editorial reports and release gates, and line-copy-edit revision staging decodes editorial
# reports with decode_contract_payload; narrative evidence keeps its registration rule. Planning contracts, spoiler
# boundaries and canon deltas are read like story contracts (plain UTF-8). The 2,000,000-byte cap is looser than the
# finalization gate's 1 MiB limit.
CONTRACT_ARTIFACT_ENCODINGS = {
    "story-contract": "utf-8",
    "planning-contract": "utf-8",
    "spoiler-boundary": "utf-8",
    "canon-delta": "utf-8",
    "editorial-report": "utf-8-sig",
    "release-gate": "utf-8-sig",
    "narrative-evidence": "utf-8",
}
MARKDOWN_COMPANION_HINT = "這是 Markdown 檔：閱讀版請改用 other 種類登錄（已登錄者須換新的修訂號），機器契約請另寫 JSON 檔再以此種類登錄"
BRIEF_DELIVERABLE_HINT = (
    "此路徑是任務簡報宣告的 {kind} 交付，改用其他種類登錄會造成 DELIVERABLE_KIND_MISMATCH：請把符合契約的 JSON 寫入此檔"
    "{markdown}再重新登錄（已登錄者須換新的修訂號）；工作台不能覆寫既有檔案，須由能直接寫入專案檔案的宿主修正，或以新任務重新規劃"
)
REGISTERED_ARTIFACT_HINT = (
    "請修正此檔內容後以新的修訂號重新登錄，或在此檔不再需要時以新的修訂號改登錄為 other；"
    "工作台不能覆寫既有檔案，須由能直接寫入專案檔案的宿主修正"
)
PAUSED_TASK_NOTE = "任務暫停中，請先續作再修正（暫停時改寫檔案會使續作因產物漂移而失敗）："
COMPLETED_TASK_NOTE = "任務已完成，產物不可再登錄；改寫此檔會使完成重播因產物漂移而失敗，如需修正請以新任務重新規劃"


def contract_repair_hint(
    kind: str, relative_path: str, *, brief_deliverable: bool, registered: bool = False,
) -> str | None:
    """How to repair a rejected contract artifact; a path the task brief binds to this kind must be fixed in place.

    registered=True (the revalidate report) always yields a next step, because a registered file needs a new revision.
    """
    markdown = Path(relative_path).suffix.casefold() == ".md"
    if brief_deliverable:
        note = "（原本的 Markdown 閱讀版可另存新檔名，以 other 登錄）" if markdown else ""
        return BRIEF_DELIVERABLE_HINT.format(kind=kind, markdown=note)
    if markdown:
        return MARKDOWN_COMPANION_HINT
    return REGISTERED_ARTIFACT_HINT if registered else None


def decode_contract_payload(kind: str, raw: bytes) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Decode contract artifact bytes with the size cap and decoding shared by registration and completion."""
    code = COMPLETION_CONTENT_VALIDATORS[kind][1]
    if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES:
        return None, {"code": code, "errors": [f"{kind} 超過 {CONTRACT_ARTIFACT_MAX_BYTES} 位元組上限"]}
    encoding = CONTRACT_ARTIFACT_ENCODINGS[kind]
    try:
        payload = json.loads(raw.decode(encoding))
    except (UnicodeError, ValueError, RecursionError) as exc:
        label = "UTF-8（可含 BOM）" if encoding == "utf-8-sig" else "UTF-8（不含 BOM）"
        return None, {"code": code, "errors": [f"{kind} 不是可解析的 {label} JSON：{type(exc).__name__}: {exc}"]}
    if not isinstance(payload, dict):
        return None, {"code": code, "errors": [f"{kind} 的根節點必須是 JSON 物件"]}
    return payload, None


def contract_payload_issue(
    kind: str, raw: bytes, task_id: str, *, task_mode: str | None = None, role: str | None = None,
) -> dict[str, Any] | None:
    """Return the first content problem of contract artifact bytes, or None when they are valid.

    task_mode and role add the rules that depend on where the payload is registered (contract_context_issue); the
    ledger passes its primary mode and the registering role (at completion the role of the ledger record).
    """
    payload, issue = decode_contract_payload(kind, raw)
    if issue is not None:
        return issue
    validator, code = COMPLETION_CONTENT_VALIDATORS[kind]
    result = validator(payload)
    if not result.ok:
        return {"code": code, "errors": list(result.errors)}
    if payload.get("task_id") != task_id:
        return {"code": "CONTRACT_ARTIFACT_IDENTITY_MISMATCH", "errors": [f"{kind} 的 task_id 不是目前任務"]}
    return contract_context_issue(kind, payload, task_mode=task_mode, role=role)


def canon_reviewer() -> str:
    """The canon reviewer of the role registry (approval_separation.canon.reviewer)."""
    try:
        return role_registry.load_registry()["approval_separation"]["canon"]["reviewer"]
    except role_registry.RoleRegistryError as exc:
        raise StudioCoreError(str(exc), code="INVALID_ROLE_REGISTRY") from exc


def editorial_mode_issue(payload: dict[str, Any], task_mode: str) -> dict[str, Any] | None:
    """A drafting-mode editorial report belongs to a drafting task; the other modes keep their own rules."""
    if payload.get("mode") != "drafting" or task_mode == "drafting":
        return None
    return {"code": "EDITORIAL_MODE_MISMATCH", "errors": [
        f"編輯報告的 drafting 模式只用於主要模式為 drafting 的任務（例如書名簡介、投稿摘要與宣傳文案）；本任務是 {task_mode}，"
        "請改用 developmental-review、line-copy-edit 或 finalization 中符合本任務的模式",
    ]}


def canon_delta_role_issue(payload: dict[str, Any], role: str) -> dict[str, Any] | None:
    """Approval separation for canon-delta.json, the rule record_handoff applies to a handoff's canon_delta items."""
    accepted = [item["delta_id"] for item in payload["deltas"] if item["status"] == "accepted"]
    if not accepted:
        return None
    reviewer = canon_reviewer()
    if role == reviewer:
        return None
    return {"code": "CANON_DELTA_APPROVAL_FORBIDDEN", "errors": [
        f"設定變更 {'、'.join(delta_id[:120] for delta_id in accepted[:8])} 只能由 {reviewer} 標為 accepted"
        f"（本次以 {role} 登錄）；提出變更的角色不得自行核准，"
        f"請保留 proposed／needs-decision，交由 {reviewer} 審查後以新的修訂號登錄判定",
    ]}


def contract_context_issue(
    kind: str, payload: dict[str, Any], *, task_mode: str | None, role: str | None,
) -> dict[str, Any] | None:
    """Rules of a valid payload that depend on its registration context; a context value of None skips its rule."""
    if kind == "editorial-report" and task_mode is not None:
        return editorial_mode_issue(payload, task_mode)
    if kind == "canon-delta" and role is not None:
        return canon_delta_role_issue(payload, role)
    return None


def read_contract_bytes(path: Path) -> bytes:
    """Read at most one byte past the contract cap, so an oversized file is detected without loading all of it."""
    with path.open("rb") as stream:
        return stream.read(CONTRACT_ARTIFACT_MAX_BYTES + 1)


def read_project_config(project_root: Path) -> dict[str, Any]:
    """novel.project.json as an object, read with the contract size cap (INVALID_EXTERNAL_PROJECT otherwise)."""
    path = Path(project_root) / "novel.project.json"
    try:
        raw = read_contract_bytes(path)
    except OSError as exc:
        raise StudioCoreError(f"專案設定無法讀取：{type(exc).__name__}", code="INVALID_EXTERNAL_PROJECT") from exc
    if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES:
        raise StudioCoreError("專案設定超過讀取上限", code="INVALID_EXTERNAL_PROJECT")
    try:
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise StudioCoreError(f"專案設定不是可解析的 JSON：{type(exc).__name__}", code="INVALID_EXTERNAL_PROJECT") from exc
    if not isinstance(config, dict):
        raise StudioCoreError("專案設定的根節點必須是物件", code="INVALID_EXTERNAL_PROJECT")
    return config


def check_brief_input_references(project_root: Path, brief: Any, *, use: str) -> list[dict[str, Any]]:
    """SPEC §2.4: every task-brief input_refs reference passes the excluded-source check.

    A no-op without authorSources. EXCLUDED_SOURCE_REFERENCE, AMBIGUOUS_MASTER_REFERENCE or AUTHOR_SOURCES_INVALID
    refuse; called by work_recipes.write_task_brief and TaskStateLedger.start_task (build_task_brief stays pure).
    """
    items = brief.get("input_refs") if isinstance(brief, dict) else None
    refs = [item["reference"] for item in items if isinstance(item, dict) and isinstance(item.get("reference"), str)] if isinstance(items, list) else []
    if not refs:
        return []
    config = read_project_config(project_root)
    if "authorSources" not in config:
        return []
    from runtime.studio import author_sources

    return author_sources.check_references(project_root, config, refs, use=use)


def contract_artifact_check(
    kind: str, path: Path, task_id: str, *, task_mode: str | None = None, role: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bytes | None]:
    """Read and check a JSON contract artifact once: (issue, payload, raw); payload is set only when it is valid."""
    try:
        raw = read_contract_bytes(path)
    except OSError as exc:
        return {"code": COMPLETION_CONTENT_VALIDATORS[kind][1], "errors": [f"{kind} 無法讀取：{exc}"]}, None, None
    issue = contract_payload_issue(kind, raw, task_id, task_mode=task_mode, role=role)
    if issue is not None:
        return issue, None, raw
    payload, _ = decode_contract_payload(kind, raw)
    return None, payload, raw


def contract_artifact_issue(kind: str, path: Path, task_id: str) -> dict[str, Any] | None:
    """Return the first content problem of a registered JSON contract artifact, or None when it is valid."""
    return contract_artifact_check(kind, path, task_id)[0]


@lru_cache(maxsize=1)
def _bundled_schema_validator() -> tuple[Callable[..., list[str]], type[Exception]]:
    entry = runpy.run_path(str(SCHEMA_VALIDATOR_SCRIPT), run_name="_studio_core_contracts")
    return entry["_validate_schema"], entry["CommandFailure"]


@lru_cache(maxsize=1)
def _handoff_schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    full = json.loads((CONTRACTS_ROOT / "handoff.schema.json").read_text(encoding="utf-8"))
    legacy = copy.deepcopy(full)
    legacy["required"] = [key for key in full["required"] if key in LEGACY_HANDOFF_KEYS]
    legacy["$defs"]["artifact"]["required"] = ["path"]
    return full, legacy


def validate_handoff_contract(handoff: dict[str, Any]) -> ValidationResult:
    """Apply handoff.schema.json; a handoff without schema_version uses the legacy ten-key profile of it."""
    validate, failure = _bundled_schema_validator()
    full, legacy = _handoff_schemas()
    schema = full if "schema_version" in handoff else legacy
    try:
        errors = validate(handoff, schema, schema)
    except failure as exc:
        raise StudioCoreError(f"交接契約本身無效：{exc}", code="INVALID_CONTRACT_SCHEMA") from exc
    return ValidationResult(not errors, tuple(errors))


def classify_artifact_kind(path: str) -> str:
    name = Path(path).name.casefold()
    if name == "task-brief.json":
        return "task-brief"
    if name == "canon-snapshot.json":
        return "canon-snapshot"
    # Markdown companions (story-contract.md, editorial-report.md) are reading copies and are labelled other.
    if name == "story-contract.json":
        return "story-contract"
    if name == "planning-contract.json":
        return "planning-contract"
    if name == "spoiler-boundary.json":
        return "spoiler-boundary"
    if name == "research-brief.md":
        return "research-brief"
    if name == "draft.md":
        return "draft"
    if name == "canon-delta.json":
        return "canon-delta"
    if name == "editorial-report.json":
        return "editorial-report"
    if name == "narrative-evidence.json":
        return "narrative-evidence"
    if name == "release-gate.json":
        return "release-gate"
    if name == "task-state.json":
        return "task-state"
    if name == "recovery-manifest.json":
        return "recovery-manifest"
    if name.startswith("handoff-") and name.endswith(".json"):
        return "handoff"
    return "other"


def _workspace_files(project_root: Path, task_id: str) -> list[Path]:
    workspace = confined(project_root, f".studio-work/{task_id}")
    if not workspace.is_dir():
        raise StudioCoreError(f"Task workspace does not exist: {workspace}", code="WORKSPACE_NOT_FOUND")
    files: list[Path] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink():
            raise StudioCoreError(f"Symlink is not allowed in recovery snapshot: {path}", code="SYMLINK_FORBIDDEN")
        if path.name == "recovery-manifest.json" or ".stage-" in path.name or path.name.endswith(".lock"):
            continue
        files.append(path)
    return files


def build_workspace_manifest(project_root: Path, task_id: str) -> dict[str, Any]:
    project_root = validate_external_project_root(project_root)
    artifacts: list[dict[str, Any]] = []
    for path in _workspace_files(project_root, task_id):
        rel = path.relative_to(project_root).as_posix()
        artifacts.append({
            "path": rel,
            "kind": classify_artifact_kind(rel),
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    return {
        "schema_version": RECOVERY_MANIFEST_SCHEMA_VERSION,
        "studio_core_version": STUDIO_CORE_VERSION,
        "task_id": task_id,
        "workspace": f".studio-work/{task_id}",
        "private_content_embedded": False,
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
    }


def validate_recovery_manifest(payload: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    if payload.get("schema_version") != RECOVERY_MANIFEST_SCHEMA_VERSION:
        errors.append(f"schema_version must be {RECOVERY_MANIFEST_SCHEMA_VERSION}")
    if payload.get("private_content_embedded") is not False:
        errors.append("private_content_embedded must be false")
    task_id = payload.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        errors.append("task_id must be non-empty")
    workspace = payload.get("workspace")
    if workspace != f".studio-work/{task_id}" if isinstance(task_id, str) else True:
        errors.append("workspace must match .studio-work/<task_id>")
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list):
        errors.append("artifacts must be an array")
        artifacts = []
    seen: set[str] = set()
    for idx, item in enumerate(artifacts):
        if not isinstance(item, dict):
            errors.append(f"artifacts[{idx}] must be an object")
            continue
        path = item.get("path")
        if not isinstance(path, str) or not safe_relative_path(path):
            errors.append(f"artifacts[{idx}].path is unsafe")
        elif not path.startswith(f".studio-work/{task_id}/"):
            errors.append(f"artifacts[{idx}].path is outside task workspace")
        elif path in seen:
            errors.append(f"duplicate manifest path: {path}")
        else:
            seen.add(path)
        if not _is_one_of(item.get("kind"), ARTIFACT_KINDS):
            errors.append(f"artifacts[{idx}].kind is unknown")
        if not isinstance(item.get("size_bytes"), int) or item.get("size_bytes", -1) < 0:
            errors.append(f"artifacts[{idx}].size_bytes must be non-negative integer")
        digest = item.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            errors.append(f"artifacts[{idx}].sha256 must be a 64-character digest")
    if payload.get("artifact_count") != len(artifacts):
        errors.append("artifact_count does not match artifacts length")
    if _has_text_leak_key(payload):
        errors.append("recovery manifest must contain metadata only")
    return ValidationResult(not errors, tuple(errors))


def write_workspace_manifest(project_root: Path, task_id: str) -> Path:
    manifest = build_workspace_manifest(project_root, task_id)
    path = confined(project_root.resolve(), f".studio-work/{task_id}/recovery-manifest.json")
    atomic_write_json(path, manifest)
    return path


def verify_workspace_manifest(project_root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    validation = validate_recovery_manifest(manifest)
    if not validation.ok:
        return {"ok": False, "exact": False, "errors": list(validation.errors), "missing": [], "mismatched": [], "extra": []}
    project_root = validate_external_project_root(project_root)
    task_id = manifest["task_id"]
    expected = {item["path"]: item for item in manifest["artifacts"]}
    missing: list[str] = []
    mismatched: list[dict[str, Any]] = []
    for rel, item in expected.items():
        path = confined(project_root, rel)
        if not path.is_file():
            missing.append(rel)
            continue
        actual_sha = sha256_file(path)
        actual_size = path.stat().st_size
        if actual_sha != item["sha256"] or actual_size != item["size_bytes"]:
            mismatched.append({
                "path": rel,
                "expected_sha256": item["sha256"],
                "actual_sha256": actual_sha,
                "expected_size_bytes": item["size_bytes"],
                "actual_size_bytes": actual_size,
            })
    current = {
        path.relative_to(project_root).as_posix()
        for path in _workspace_files(project_root, task_id)
    }
    extra = sorted(current - set(expected))
    ok = not missing and not mismatched
    return {
        "ok": ok,
        "exact": ok and not extra,
        "errors": [],
        "missing": sorted(missing),
        "mismatched": mismatched,
        "extra": extra,
        "artifact_count": len(expected),
    }


# C-02: files the system writes itself are never registered as task artifacts. task-state.json is rewritten on every
# ledger save and recovery-manifest.json by pause-task, snapshot --write and finalization complete-task, so a registered
# copy drifts at once and the task can no longer pause, resume or complete. Registration refuses both names in any
# folder (a nested task's ledger included), without case, and both kinds on any file, before content checks and before
# anything is written: CLI／MCP record-artifact, the workbench record_artifact tool and stage_artifact (which calls this
# before its exclusive write), and file exchange (whose input check also refuses the names on its own). The finalization
# brief's recovery-manifest deliverable stays a host output (_deliverable_readiness: pending_host_outputs).
SYSTEM_GENERATED_ARTIFACTS = {
    "task-state.json": (
        "task-state", "任務狀態帳本", "帳本由 start-task 建立，之後每次登錄、交接、暫停、續作與完成都會改寫",
    ),
    "recovery-manifest.json": (
        "recovery-manifest", "恢復快照",
        "快照由 pause-task、snapshot --write 與定稿的 complete-task 寫入，以 verify-recovery 核對；"
        "定稿任務簡報列出的這項交付在完成前列於 pending_host_outputs，由 complete-task 在完成交易中產生",
    ),
}
SYSTEM_GENERATED_KINDS = {kind: name for name, (kind, _label, _note) in SYSTEM_GENERATED_ARTIFACTS.items()}


def system_generated_name(relative_path: str) -> str | None:
    """The system file a path's last part names, or None: without case, and with the Windows aliases of that file
    (a trailing dot or space, an NTFS `:stream` suffix such as `::$DATA`)."""
    name = relative_path.replace("\\", "/").rsplit("/", 1)[-1]
    base = name.split(":", 1)[0].rstrip(" .").casefold()
    return base if base in SYSTEM_GENERATED_ARTIFACTS else None


def refuse_system_generated_artifact(relative_path: str, kind: str) -> None:
    """Refuse registering the task ledger or a recovery snapshot by name or by kind (SYSTEM_GENERATED_ARTIFACT)."""
    name = system_generated_name(relative_path)
    if name is not None:
        _kind, label, note = SYSTEM_GENERATED_ARTIFACTS[name]
        raise StudioCoreError(
            f"{relative_path}：{name} 是系統產生的{label}，一律不登錄為工作產物（任何種類、任何子資料夾、任何大小寫都一樣），"
            f"登錄後帳本記下的雜湊會與檔案永遠不符，任務將無法暫停、續作或完成。{note}。若這是另一份檔案，請改用其他檔名再登錄。",
            code="SYSTEM_GENERATED_ARTIFACT",
        )
    if isinstance(kind, str) and kind in SYSTEM_GENERATED_KINDS:
        name = SYSTEM_GENERATED_KINDS[kind]
        raise StudioCoreError(
            f"{kind} 種類只用來標示系統產生的{SYSTEM_GENERATED_ARTIFACTS[name][1]}（{name}），系統產生的檔案一律不登錄，"
            f"所以不能用這個種類登錄 {relative_path}；請依內容改用其他種類（例如 other 或 tool-report）。",
            code="SYSTEM_GENERATED_ARTIFACT",
        )


def system_generated_deliverable(task_id: str, mode: str, path: Any, kind: Any) -> str | None:
    """Why a task brief's deliverable can never be registered (a zh-TW reason), or None.

    record-artifact refuses the system files by name and the system kinds on any file, so a brief that lists one as a
    deliverable could never be completed. The one deliverable of this shape a brief may list is the finalization
    task's own recovery snapshot, which complete-task writes itself (_deliverable_readiness: pending_host_outputs).
    """
    if not isinstance(path, str) or not isinstance(kind, str):
        return None
    relative = Path(path.replace("\\", "/")).as_posix()
    if mode == "finalization" and kind == "recovery-manifest" and relative == f".studio-work/{task_id}/recovery-manifest.json":
        return None
    name = system_generated_name(relative)
    if name is not None:
        return f"{relative} 是系統產生的{SYSTEM_GENERATED_ARTIFACTS[name][1]}（{name}），一律不登錄"
    if kind in SYSTEM_GENERATED_KINDS:
        name = SYSTEM_GENERATED_KINDS[kind]
        return f"{relative} 的種類 {kind} 只用來標示系統產生的{SYSTEM_GENERATED_ARTIFACTS[name][1]}（{name}），不能登錄其他檔案"
    return None


SYSTEM_GENERATED_DELIVERABLE_RULE = (
    "只有定稿任務自己的 .studio-work/<任務>/recovery-manifest.json（種類 recovery-manifest）可以列為交付，"
    "由 complete-task 在完成交易中產生。"
)
# record-artifact always refuses two shapes of brief deliverable, so a task whose brief lists one could never be
# completed: a path outside the task's own workspace (ARTIFACT_OUTSIDE_WORKSPACE) and a system-generated file or kind
# (SYSTEM_GENERATED_ARTIFACT). A new brief is refused before it is written or started (write_task_brief, workbench
# staging, start-task) and validate-task reports it; the brief of a task already started keeps validating
# (validate_task_brief is unchanged) and _deliverable_readiness reports the same code with what to do. start-task does
# not accept another brief for a started task (TASK_ALREADY_EXISTS), so the remedy there is a new task name.
# 已寫入或暫存、但尚未開始的簡報不會被 write-task-brief 或工作台暫存取代，所以改簡報要由宿主直接動檔案，或換任務代號。
UNSTARTED_BRIEF_REPLACEMENT = (
    "已寫入但尚未開始的簡報不會被 write-task-brief 或工作台暫存取代：請由宿主直接修正或移除 "
    ".studio-work/<任務>/task-brief.json，或改用新的任務代號。"
)
UNREGISTRABLE_DELIVERABLE_BEFORE_START = {
    "DELIVERABLE_OUTSIDE_WORKSPACE": (
        "工作產物只能登錄在任務自己的工作區 .studio-work/<任務>/ 內，這種交付永遠無法登錄，任務也就無法完成；"
        "請把交付路徑改到任務工作區內，再開始任務。"
    ),
    "DELIVERABLE_PATH_UNUSABLE": (
        "檔案系統無法在這個路徑建立檔案，這種交付永遠無法登錄，任務也就無法完成；請改用較短、且不以任務簡報或"
        "系統檔名當資料夾的路徑，再開始任務。"
    ),
    "SYSTEM_GENERATED_DELIVERABLE": (
        "這種交付永遠無法登錄，任務也就無法完成；請從任務簡報的 deliverables 移除它，或改用其他檔名與種類"
        "（例如 other 或 tool-report），再開始任務。" + SYSTEM_GENERATED_DELIVERABLE_RULE
    ),
}
UNREGISTRABLE_DELIVERABLE_AFTER_START = {
    "DELIVERABLE_OUTSIDE_WORKSPACE": (
        "這項交付永遠無法登錄，所以依這份簡報這個任務無法完成；start-task 不接受替已開始的任務更換簡報，"
        "請以新的任務代號重新規劃，新簡報的交付路徑都放在任務工作區 .studio-work/<任務>/ 內。"
    ),
    "DELIVERABLE_PATH_UNUSABLE": (
        "這項交付永遠無法登錄，所以依這份簡報這個任務無法完成；start-task 不接受替已開始的任務更換簡報，"
        "請以新的任務代號重新規劃，新簡報的交付改用較短、且不以任務簡報或系統檔名當資料夾的路徑。"
    ),
    "SYSTEM_GENERATED_DELIVERABLE": (
        "這項交付永遠無法登錄，所以依這份簡報這個任務無法完成；start-task 不接受替已開始的任務更換簡報，"
        "請以新的任務代號重新規劃，新簡報的 deliverables 不要列系統產生的檔案或種類。" + SYSTEM_GENERATED_DELIVERABLE_RULE
    ),
}


DELIVERABLE_NAME_MAX_BYTES = 255  # NAME_MAX of the common file systems (ext4, APFS, NTFS in UTF-16 units)


def unregistrable_deliverable(task_id: Any, mode: Any, path: Any, kind: Any) -> tuple[str, str] | None:
    """(code, zh-TW reason) when record-artifact could never register this task-brief deliverable, or None.

    The path is spelled as _deliverable_readiness spells it. Outside the task workspace comes first, as in
    record_artifact; then a path no file system can hold (a name longer than NAME_MAX, or a folder named like the task
    brief or a system file, which are files in the workspace); then the system-generated names and kinds
    (system_generated_deliverable). A NUL is already refused by safe_relative_path in validate_task_brief.
    """
    if not isinstance(task_id, str) or not isinstance(path, str) or not isinstance(kind, str):
        return None
    relative = Path(path.replace("\\", "/")).as_posix()
    shown = relative if len(relative) <= 160 else relative[:160] + "…"
    prefix = f".studio-work/{task_id}/"
    if not relative.startswith(prefix):
        return ("DELIVERABLE_OUTSIDE_WORKSPACE",
                f"{shown} 不在任務工作區 {prefix} 內，登錄只接受任務工作區內的檔案（ARTIFACT_OUTSIDE_WORKSPACE）")
    parts = relative[len(prefix):].split("/")
    if any(len(part.encode("utf-8", "surrogatepass")) > DELIVERABLE_NAME_MAX_BYTES for part in parts):
        return ("DELIVERABLE_PATH_UNUSABLE", f"{shown} 有一段名稱超過 {DELIVERABLE_NAME_MAX_BYTES} 位元組，檔案系統無法建立")
    if len(parts) > 1 and (parts[0].casefold() == "task-brief.json" or system_generated_name(parts[0]) is not None):
        return ("DELIVERABLE_PATH_UNUSABLE", f"{shown} 把任務工作區裡的檔案 {parts[0]} 當成資料夾，檔案系統無法建立")
    reason = system_generated_deliverable(task_id, mode, path, kind)
    return None if reason is None else ("SYSTEM_GENERATED_DELIVERABLE", reason)


def unregistrable_deliverables(task_id: Any, mode: Any, brief: Any) -> list[tuple[str, str]]:
    """Every (code, reason) of unregistrable_deliverable over a brief's deliverables, in order."""
    items = brief.get("deliverables") if isinstance(brief, dict) else None
    problems: list[tuple[str, str]] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            problem = unregistrable_deliverable(task_id, mode, item.get("path"), item.get("kind"))
            if problem is not None:
                problems.append(problem)
    return problems


def refuse_unregistrable_deliverables(task_id: str, mode: str, brief: dict[str, Any]) -> None:
    """Refuse a new brief that lists a deliverable no one can register; the code is that of the first such item
    (DELIVERABLE_OUTSIDE_WORKSPACE or SYSTEM_GENERATED_DELIVERABLE) and the message names every one."""
    problems = unregistrable_deliverables(task_id, mode, brief)
    if not problems:
        return
    remedies = "".join(UNREGISTRABLE_DELIVERABLE_BEFORE_START[code] for code in dict.fromkeys(code for code, _reason in problems))
    raise StudioCoreError(
        "任務簡報列出永遠無法登錄的交付：" + "；".join(reason for _code, reason in problems) + "。" + remedies
        + UNSTARTED_BRIEF_REPLACEMENT,
        code=problems[0][0],
    )


def validate_new_task_brief(payload: Any) -> ValidationResult:
    """validate_task_brief plus the deliverables record-artifact would always refuse.

    validate-task and validate_artifact use this, so they report what start-task refuses. The ledger keeps reading the
    brief of a started task with validate_task_brief, which does not include this rule.
    """
    result = validate_task_brief(payload)
    if not isinstance(payload, dict):
        return result
    problems = unregistrable_deliverables(payload.get("task_id"), payload.get("primary_mode"), payload)
    if not problems:
        return result
    return ValidationResult(False, (*result.errors, *(f"{code}：{reason}" for code, reason in problems)))


def task_state_shape_problem(state: Any) -> str | None:
    """Why a parsed task-state.json cannot be read as a ledger (wrong JSON types), or None.

    Only the types the ledger code indexes into are checked, and only for keys that are present; identity, revision
    and status values keep their own refusals in TaskStateLedger.load.
    """
    if not isinstance(state, dict):
        return "最外層必須是 JSON 物件"
    artifacts = state.get("artifacts", {})
    if not isinstance(artifacts, dict):
        return "artifacts 必須是物件"
    for path, container in artifacts.items():
        shown = path if len(path) <= 120 else path[:120] + "…"
        if not isinstance(container, dict) or not isinstance(container.get("current"), dict):
            return f"artifacts 的 {shown} 必須是含有 current 物件的物件"
        history = container.get("history", [])
        if not isinstance(history, list) or any(not isinstance(record, dict) for record in history):
            return f"artifacts 的 {shown} 的 history 必須是物件清單"
    handoffs = state.get("handoffs", [])
    if not isinstance(handoffs, list) or any(not isinstance(entry, dict) for entry in handoffs):
        return "handoffs 必須是物件清單"
    if not isinstance(state.get("blockers", []), list):
        return "blockers 必須是清單"
    revision = state.get("state_revision", 0)
    if not isinstance(revision, int) or isinstance(revision, bool):
        return "state_revision 必須是整數"
    return None


TASK_BRIEF_NOT_REGISTERED_MESSAGE = (
    "帳本沒有登錄過任務簡報，不是經 start-task 開始的任務，不能回報為可完成；"
    "這個任務名稱不能再經 start-task 開始（會回報 TASK_ALREADY_EXISTS），請保留工作區供人工核對，"
    "正式工作改用新的任務名稱，以有效 task-brief.json 經 start-task 開始。"
)


class TaskStateLedger:
    """Hash-bound, idempotent task handoff/artifact ledger for an external project."""

    def __init__(
        self,
        project_root: Path,
        task_id: str,
        mode: str,
        task_revision: str,
        *,
        reader_attestation_verifier: ReaderAttestationVerifier | None = None,
    ) -> None:
        self.project_root = validate_external_project_root(project_root)
        self.task_id = task_id
        self.mode = mode
        self.task_revision = task_revision
        self.reader_attestation_verifier = reader_attestation_verifier
        if mode not in PRIMARY_MODES:
            raise StudioCoreError(f"Unknown primary mode: {mode}", code="INVALID_MODE")
        if not task_id or not task_revision:
            raise StudioCoreError("task_id and task_revision are required", code="INVALID_TASK")
        self.workspace = confined(self.project_root, f".studio-work/{task_id}")
        self.state_path = self.workspace / "task-state.json"

    def _initial_state(self) -> dict[str, Any]:
        return {
            "schema_version": TASK_STATE_SCHEMA_VERSION,
            "studio_core_version": STUDIO_CORE_VERSION,
            "task_id": self.task_id,
            "primary_mode": self.mode,
            "task_revision": self.task_revision,
            "state_revision": 0,
            "status": "ACTIVE",
            "expected_role": MODE_ROUTE_HEAD[self.mode],
            "handoff_tip": None,
            "handoffs": [],
            "artifacts": {},
            "blockers": [],
            "pause_reason": None,
            "paused_from_status": None,
            "completion": None,
        }

    def load(self, *, create: bool = True) -> dict[str, Any]:
        if not self.state_path.is_file():
            if not create:
                raise StudioCoreError(
                    f"任務尚未開始：找不到 .studio-work/{self.task_id}/task-state.json。"
                    "請先以 start-task 驗證任務簡報並建立狀態帳本，再登錄產物、交接或執行其他任務操作。",
                    code="TASK_STATE_NOT_FOUND",
                )
            self.workspace.mkdir(parents=True, exist_ok=True)
            state = self._initial_state()
            atomic_write_json(self.state_path, state)
            return state
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise StudioCoreError(f"Task state is unreadable: {exc}", code="TASK_STATE_CORRUPT") from exc
        shape_problem = task_state_shape_problem(state)
        if shape_problem is not None:
            raise StudioCoreError(
                f"任務狀態帳本 .studio-work/{self.task_id}/task-state.json 的結構不正確（{shape_problem}），無法讀取；"
                "帳本由系統產生，請以備份或恢復快照還原，不要手動修改。",
                code="TASK_STATE_CORRUPT",
            )
        if state.get("task_id") != self.task_id or state.get("primary_mode") != self.mode:
            raise StudioCoreError("Task state identity/mode mismatch", code="TASK_STATE_IDENTITY_MISMATCH")
        if state.get("task_revision") != self.task_revision:
            raise StudioCoreError("Task revision mismatch", code="STALE_TASK_REVISION")
        if not _is_one_of(state.get("status"), TASK_STATUSES):
            raise StudioCoreError("Task status is invalid", code="TASK_STATE_CORRUPT")
        state.setdefault("pause_reason", None)
        state.setdefault("paused_from_status", None)
        state.setdefault("completion", None)
        return state

    def _save(self, state: dict[str, Any]) -> None:
        atomic_write_json(self.state_path, state)

    def start_task(self, task_brief_path: str, *, context_id: str | None = None) -> dict[str, Any]:
        canonical_path = f".studio-work/{self.task_id}/task-brief.json"
        path = confined(self.project_root, task_brief_path)
        normalized = path.relative_to(self.project_root).as_posix()
        if normalized != canonical_path or not path.is_file():
            raise StudioCoreError(
                f"Task brief must exist at {canonical_path}",
                code="INVALID_TASK_BRIEF_PATH",
            )
        try:
            brief = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise StudioCoreError(f"Task brief is unreadable: {exc}", code="INVALID_TASK_BRIEF") from exc
        validation = validate_task_brief(brief)
        if not validation.ok:
            raise StudioCoreError("; ".join(validation.errors), code="INVALID_TASK_BRIEF")
        if brief.get("task_id") != self.task_id or brief.get("primary_mode") != self.mode:
            raise StudioCoreError("Task brief identity/mode mismatch", code="TASK_BRIEF_IDENTITY_MISMATCH")
        if brief.get("contract_revisions", {}).get("task") != self.task_revision:
            raise StudioCoreError("Task brief revision mismatch", code="STALE_TASK_REVISION")
        # SPEC §2.4: a task cannot start from a source the author excluded (CLI/MCP start-task, workbench, planning).
        check_brief_input_references(self.project_root, brief, use="task-brief input_refs (start-task)")
        if self.state_path.is_file():
            state = self.load(create=False)
            entry = state.get("artifacts", {}).get(canonical_path, {}).get("current")
            if entry and entry.get("revision") == self.task_revision and entry.get("sha256") == sha256_file(path):
                return {"idempotent": True, "state": state, "task_brief": entry}
            if not self._task_brief_registered(state):
                # 舊版隱式建立的帳本：start-task 不改寫既有帳本，所以這個任務名稱不能補開始。
                raise StudioCoreError(
                    f"任務名稱 {self.task_id} 已有一份沒有登錄過任務簡報的舊帳本（不是經 start-task 開始的任務），不能重新開始；"
                    f"請保留 .studio-work/{self.task_id}/ 供人工核對，正式工作改用新的任務名稱經 start-task 開始。",
                    code="TASK_ALREADY_EXISTS",
                )
            raise StudioCoreError("Task already exists with different state", code="TASK_ALREADY_EXISTS")
        # A new task is not started from a brief whose deliverable record-artifact always refuses; tasks already
        # started keep replaying idempotently above and get the same code from _deliverable_readiness.
        refuse_unregistrable_deliverables(self.task_id, self.mode, brief)
        # A re-plan's prior-contract citation is checked again for briefs not written by write_task_brief (MCP hosts,
        # workbench staging, hand-written briefs); the lazy import avoids a module cycle with work_recipes.
        from runtime.studio.work_recipes import check_prior_contract

        check_prior_contract(self.project_root, brief)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._save(self._initial_state())
        recorded = self.record_artifact(
            canonical_path,
            kind="task-brief",
            role="director",
            revision=self.task_revision,
            context_id=context_id,
        )
        return {"idempotent": False, "state": self.load(create=False), "task_brief": recorded["record"]}

    def _ensure_mutable(self, state: dict[str, Any]) -> None:
        if state.get("status") == "PAUSED":
            raise StudioCoreError("Task is paused", code="TASK_PAUSED")
        if state.get("status") == "COMPLETED":
            raise StudioCoreError("Task is completed", code="TASK_COMPLETED")

    def verify_artifact_ledger(self, state: dict[str, Any] | None = None) -> dict[str, Any]:
        state = state or self.load(create=False)
        missing: list[str] = []
        mismatched: list[dict[str, Any]] = []
        for rel, container in sorted(state.get("artifacts", {}).items()):
            current = container.get("current", {}) if isinstance(container, dict) else {}
            path = confined(self.project_root, rel)
            if not path.is_file() or path.is_symlink():
                missing.append(rel)
                continue
            actual_sha = sha256_file(path)
            actual_size = path.stat().st_size
            if actual_sha != current.get("sha256") or actual_size != current.get("size_bytes"):
                mismatched.append({
                    "path": rel,
                    "revision": current.get("revision"),
                    "expected_sha256": current.get("sha256"),
                    "actual_sha256": actual_sha,
                    "expected_size_bytes": current.get("size_bytes"),
                    "actual_size_bytes": actual_size,
                })
        return {"ok": not missing and not mismatched, "missing": missing, "mismatched": mismatched}

    def _validate_narrative_evidence_record(
        self,
        *,
        state: dict[str, Any],
        path: Path,
        normalized: str,
        revision: str,
        context_id: str | None,
    ) -> None:
        canonical_path = f".studio-work/{self.task_id}/narrative-evidence.json"
        if normalized != canonical_path:
            raise StudioCoreError(
                f"Narrative evidence must exist at {canonical_path}",
                code="INVALID_NARRATIVE_EVIDENCE_PATH",
            )
        try:
            raw = read_contract_bytes(path)
        except OSError as exc:
            raise StudioCoreError(
                f"Narrative evidence is unreadable: {exc}",
                code="INVALID_NARRATIVE_EVIDENCE",
            ) from exc
        # The completion re-check reads the packet the same way, so a packet accepted here cannot block completion.
        payload, issue = decode_contract_payload("narrative-evidence", raw)
        if issue is not None:
            raise StudioCoreError("; ".join(issue["errors"]), code=issue["code"])
        validation = validate_narrative_evidence(payload)
        if not validation.ok:
            raise StudioCoreError(
                "; ".join(validation.errors),
                code="INVALID_NARRATIVE_EVIDENCE",
            )
        if payload.get("task_id") != self.task_id or payload.get("revision") != revision:
            raise StudioCoreError(
                "Narrative evidence task/revision does not match the ledger request",
                code="NARRATIVE_EVIDENCE_IDENTITY_MISMATCH",
            )
        if (
            not isinstance(context_id, str)
            or not context_id.strip()
            or payload.get("editor_context_id") != context_id
        ):
            raise StudioCoreError(
                "Narrative evidence requires the exact editor execution context",
                code="NARRATIVE_EVIDENCE_CONTEXT_MISMATCH",
            )

        candidate = payload["candidate"]
        candidate_path = candidate["path"]
        current = (
            state.get("artifacts", {})
            .get(candidate_path, {})
            .get("current")
        )
        if not isinstance(current, dict) or current.get("kind") not in {"draft", "accepted-prose"}:
            raise StudioCoreError(
                "Narrative evidence candidate is not a recorded draft or accepted-prose artifact",
                code="NARRATIVE_EVIDENCE_CANDIDATE_UNBOUND",
            )
        if (
            current.get("revision") != candidate["revision"]
            or current.get("sha256") != candidate["sha256"].casefold()
        ):
            raise StudioCoreError(
                "Narrative evidence candidate revision/hash does not match the current ledger artifact",
                code="NARRATIVE_EVIDENCE_CANDIDATE_DRIFT",
            )
        candidate_file = confined(self.project_root, candidate_path)
        if (
            not candidate_file.is_file()
            or candidate_file.is_symlink()
            or sha256_file(candidate_file) != candidate["sha256"].casefold()
        ):
            raise StudioCoreError(
                "Narrative evidence candidate bytes no longer match the bound hash",
                code="NARRATIVE_EVIDENCE_CANDIDATE_DRIFT",
            )
        try:
            candidate_line_count = len(candidate_file.read_text(encoding="utf-8").splitlines())
        except Exception as exc:
            raise StudioCoreError(
                f"Narrative evidence candidate is not readable UTF-8 text: {exc}",
                code="NARRATIVE_EVIDENCE_CANDIDATE_UNREADABLE",
            ) from exc
        if any(
            location["line_end"] > candidate_line_count
            for finding in payload["findings"]
            for location in finding["evidence_locations"]
        ):
            raise StudioCoreError(
                "Narrative evidence line locations exceed the bound candidate",
                code="NARRATIVE_EVIDENCE_LOCATION_OUT_OF_RANGE",
            )

        binding = payload["policy_binding"]
        if binding["status"] != "VERIFIED_TASK_CONTRACT":
            return
        contract = binding["contract"]
        brief_path = f".studio-work/{self.task_id}/task-brief.json"
        if contract["path"] != brief_path:
            raise StudioCoreError(
                "Narrative blocking policy must bind the canonical task brief",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            )
        brief_current = (
            state.get("artifacts", {})
            .get(brief_path, {})
            .get("current")
        )
        if (
            not isinstance(brief_current, dict)
            or brief_current.get("kind") != "task-brief"
            or brief_current.get("revision") != contract["revision"]
            or brief_current.get("revision") != self.task_revision
            or brief_current.get("sha256") != contract["sha256"].casefold()
        ):
            raise StudioCoreError(
                "Narrative blocking policy contract does not match the current task brief ledger entry",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            )
        brief_file = confined(self.project_root, brief_path)
        if (
            not brief_file.is_file()
            or brief_file.is_symlink()
            or sha256_file(brief_file) != contract["sha256"].casefold()
        ):
            raise StudioCoreError(
                "Narrative blocking policy task brief bytes no longer match the bound hash",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            )
        try:
            brief = json.loads(brief_file.read_text(encoding="utf-8"))
        except Exception as exc:
            raise StudioCoreError(
                f"Narrative policy task brief is unreadable: {exc}",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            ) from exc
        brief_validation = validate_task_brief(brief) if isinstance(brief, dict) else ValidationResult(False, ("root must be an object",))
        if not brief_validation.ok:
            raise StudioCoreError(
                "Narrative policy task brief is no longer valid",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            )
        hard_constraints = brief.get("constraints", {}).get("hard", [])
        missing_rules = sorted(
            rule_id
            for rule_id in binding["blocking_rule_ids"]
            if f"blocking-rule:{rule_id}" not in hard_constraints
        )
        if missing_rules:
            raise StudioCoreError(
                f"Narrative blocking rules are absent from task hard constraints: {missing_rules}",
                code="NARRATIVE_EVIDENCE_POLICY_UNBOUND",
            )

    # ------------------------------------------------------------------
    # 「作者保留」 record-time rules (SPEC §2.2) for story-contract, planning-contract and spoiler-boundary.
    # Author decisions (author_resolutions) and their source references are caller-recorded
    # (caller-recorded-not-independent-human-verification); these rules only keep the AI from filling or rewriting
    # reserved fields through ordinary registrations.

    def _project_config(self) -> dict[str, Any]:
        """novel.project.json as an object, read with the contract size cap."""
        return read_project_config(self.project_root)

    def _registered_contract_payload(self, record: Any, kind: str) -> dict[str, Any] | None:
        """A registered contract's current bytes decoded as `kind`, only while they still match the record's sha256."""
        if not isinstance(record, dict):
            return None
        relative, expected = record.get("path"), record.get("sha256")
        if not isinstance(relative, str) or not isinstance(expected, str):
            return None
        try:
            path = confined(self.project_root, relative)
            if not path.is_file() or path.is_symlink():
                return None
            raw = read_contract_bytes(path)
        except (OSError, StudioCoreError):
            return None
        if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES or hashlib.sha256(raw).hexdigest() != expected.casefold():
            return None
        payload, issue = decode_contract_payload(kind, raw)
        return payload if issue is None else None

    def _seed_references(self, state: dict[str, Any], task_id: str | None = None) -> list[str]:
        """input_refs references of a task's registered brief (this task unless `task_id` names another task of the
        project, `state` being that task's ledger); empty for a ledger without a registered brief and for legacy briefs
        without input_refs. A registered brief that cannot be read, drifted from its record or is not JSON fails closed.
        """
        task = self.task_id if task_id is None else task_id
        owner = "" if task == self.task_id else f"任務 {task} 的"
        canonical = f".studio-work/{task}/task-brief.json"
        artifacts = state.get("artifacts", {})
        container = artifacts.get(canonical) if isinstance(artifacts, dict) else None
        record = container.get("current") if isinstance(container, dict) else None
        if not isinstance(record, dict) or record.get("kind") != "task-brief":
            return []
        try:
            raw = read_contract_bytes(confined(self.project_root, canonical))
        except OSError as exc:
            raise StudioCoreError(
                f"{owner}任務簡報無法讀取，無法核對輸入引用中舊契約的作者保留紀錄：{type(exc).__name__}",
                code=author_reserved.MEMORY_UNREADABLE,
            ) from exc
        if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES or hashlib.sha256(raw).hexdigest() != record.get("sha256"):
            raise StudioCoreError(
                f"{owner}任務簡報與帳本紀錄不符（已漂移）；請先恢復{owner}任務簡報再登錄契約，以免遺漏輸入引用中舊契約的作者保留紀錄",
                code=author_reserved.MEMORY_UNREADABLE,
            )
        try:
            brief = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise StudioCoreError(
                f"{owner}任務簡報不是可解析的 JSON，無法核對輸入引用中舊契約的作者保留紀錄", code=author_reserved.MEMORY_UNREADABLE,
            ) from exc
        refs = brief.get("input_refs") if isinstance(brief, dict) else None
        if not isinstance(refs, list):
            return []
        return [item["reference"] for item in refs if isinstance(item, dict) and isinstance(item.get("reference"), str)]

    def _seed_target(self, reference: str, citing: str) -> tuple[str, str] | None:
        """(project-relative path, task id) of a citation of a file of a task other than `citing` (workspace_citation)."""
        target = workspace_citation(self.project_root, reference)
        if target is None or target[1] == citing:
            return None
        return target[0], target[1]

    @staticmethod
    def _names_no_ledger(exc: OSError) -> bool:
        """The filesystem refused the name itself (names_no_ledger): no ledger can be stored under it."""
        return names_no_ledger(exc)

    def _other_task_state(self, task_id: str) -> dict[str, Any] | None:
        """Another task's task-state.json, or None when that task has no ledger; unreadable ledgers fail closed.

        "No ledger" means the file does not exist, confined() refuses the path, or the filesystem cannot hold the task
        component at all (ENAMETOOLONG, on Windows also EINVAL; RESERVED-05): a cited planning-contract file name then
        still fails closed in the cited-contract check as unregistered. Any other OSError of the probes (EACCES, EIO, …)
        means a ledger that may exist cannot be read, so it fails closed (AUTHOR_RESERVED_MEMORY_UNREADABLE) instead of
        seeding nothing.
        """
        try:
            path = confined(self.project_root, f".studio-work/{task_id}/task-state.json")
            if not path.exists() and not path.is_symlink():
                return None
            not_regular = path.is_symlink() or not path.is_file()
        except StudioCoreError:
            return None
        except OSError as exc:
            if self._names_no_ledger(exc):
                return None
            raise StudioCoreError(
                f"輸入引用所指舊任務 {task_id} 的帳本無法讀取（{type(exc).__name__}），無法帶入其作者保留紀錄",
                code=author_reserved.MEMORY_UNREADABLE,
            ) from exc
        problem = None
        state: Any = None
        if not_regular:
            problem = "不是一般檔案"
        else:
            try:
                with path.open("rb") as stream:
                    raw = stream.read(SEED_TASK_STATE_MAX_BYTES + 1)
                if len(raw) > SEED_TASK_STATE_MAX_BYTES:
                    problem = "超過讀取上限"
                else:
                    state = json.loads(raw.decode("utf-8"))
            except (OSError, UnicodeError, ValueError, RecursionError) as exc:
                problem = type(exc).__name__
        if problem is None and not isinstance(state, dict):
            problem = "根節點不是物件"
        if problem is None and not isinstance(state.get("artifacts", {}), dict):
            problem = "產物紀錄 artifacts 不是物件"
        if problem is not None:
            raise StudioCoreError(
                f"輸入引用所指舊任務 {task_id} 的帳本無法讀取（{problem}），無法帶入其作者保留紀錄",
                code=author_reserved.MEMORY_UNREADABLE,
            )
        return state

    def task_reservation_memory(
        self, task_id: str, state: dict[str, Any], kind: str, *, references: list[str] | None = None,
    ) -> "author_reserved.ReservationMemory":
        """M(task, K) and RP(task, K) of `task_id` (this task or another task of the project, `state` being its
        ledger): every record of `kind` in that task (current and history, any path; legacy records without the record
        keys by their current bytes) plus the memory its brief seeds (_seeded_containers). This is the memory that
        task's own registrations use; the cited-planning-contract check (RESERVED-01) reads it for the cited task.
        `references` stands in for the input_refs of a brief that is not written yet (planning-scene, RSV3-05).
        """
        loader = lambda record: self._registered_contract_payload(record, kind)  # noqa: E731
        memory = author_reserved.memory_from_records(state.get("artifacts", {}), kind, loader)
        for records, include_current_bytes in self._seeded_containers(state, kind, task_id, references=references):
            memory = memory.union(
                author_reserved.memory_from_records(records, kind, loader, include_current_bytes=include_current_bytes)
            )
        return memory

    @staticmethod
    def _ever_of_kind(container: Any, kind: str) -> bool:
        """The ledger container holds a record of `kind`, current or in its history (RSV3-01). A container whose history
        is not a list counts too, so memory_from_records refuses it (AUTHOR_RESERVED_MEMORY_INVALID) instead of the
        citation being skipped."""
        if not isinstance(container, dict):
            return False
        history = container.get("history", [])
        if not isinstance(history, list):
            return True
        return any(isinstance(record, dict) and record.get("kind") == kind for record in [container.get("current"), *history])

    @staticmethod
    def _citation_chain(start: str, last: str, cited_by: dict[str, str]) -> str:
        """`start → … → last` along the walk's citations (both ends and the tasks next to `last` stay visible)."""
        chain = [last]
        while chain[-1] != start and len(chain) <= SEED_TASK_LIMIT + 1:
            chain.append(cited_by.get(chain[-1], start))
        chain.reverse()
        shown = chain if len(chain) <= 6 else [*chain[:2], "…", *chain[-3:]]
        return "→".join(shown) + f"（共 {len(chain)} 個任務）"

    def _seeded_containers(
        self, state: dict[str, Any], kind: str, task_id: str | None = None, *, references: list[str] | None = None,
    ) -> list[tuple[dict[str, Any], bool]]:
        """Ledger records of other tasks that seed the memory of `task_id` (default: this task) for `kind`.

        Memory is task-level per contract kind (SPEC §2.2). A brief input_ref that cites another task's file that task's
        ledger registered as `kind` (its current record or, after a kind change, a history record: RSV3-01) seeds that
        task's whole memory for `kind`: all of its ledger's records (every path, current and history; legacy current
        bytes as for its own registrations) and, transitively, the tasks its own brief cites under the same rule. The
        cited container is also read with its current bytes, as seeding always did. A visited set holding the starting
        task ends citation cycles and keeps the walk linear (each ledger and brief is read once per call); more than
        SEED_TASK_LIMIT other tasks fail closed with AUTHOR_RESERVED_SEED_LIMIT, and any unreadable or drifted ledger or
        brief on the way with AUTHOR_RESERVED_MEMORY_UNREADABLE (malformed records in a seeded ledger:
        AUTHOR_RESERVED_MEMORY_INVALID, as for this task's own records). `references` replaces the starting task's
        brief input_refs (a scene task checked before its brief exists, RSV3-05).
        Returns (records, include_current_bytes) pairs for author_reserved.memory_from_records.
        """
        start = self.task_id if task_id is None else task_id
        visited = {start}
        cited_by: dict[str, str] = {}  # each seeded task → the task whose brief cited it (names the chain)
        ledgers: dict[str, dict[str, Any] | None] = {}
        found: list[tuple[dict[str, Any], bool]] = []
        pending: deque[tuple[str, dict[str, Any]]] = deque([(start, state)])
        while pending:
            citing, citing_state = pending.popleft()
            if citing == start and references is not None:
                cited = [item for item in references if isinstance(item, str)]
            else:
                cited = self._seed_references(citing_state, citing)
            for reference in cited:
                target = self._seed_target(reference, citing)
                if target is None or target[1] == start:
                    continue  # a task's own files are already its own memory
                normalized, other = target
                if other not in ledgers:
                    ledgers[other] = self._other_task_state(other)
                other_state = ledgers[other]
                artifacts = other_state.get("artifacts", {}) if other_state is not None else {}
                container = artifacts.get(normalized)
                if not self._ever_of_kind(container, kind):
                    continue
                found.append(({normalized: container}, True))
                if other in visited:
                    continue
                if len(visited) > SEED_TASK_LIMIT:
                    chain = self._citation_chain(start, citing, cited_by)
                    raise StudioCoreError(
                        f"作者保留紀錄的引用鏈過長：{start} 的輸入引用（含舊任務簡報再引用的任務）帶入 {kind} 作者保留紀錄的"
                        f"其他任務超過 {SEED_TASK_LIMIT} 個，無法在檢查上限內完整核對；引用鏈 {chain}再引用 {other}。"
                        "請以新的任務代號重新規劃：先建立一個不引用舊契約的任務，把仍未決定的欄位重新標為「作者保留」並登錄"
                        "契約，之後的任務改以 prior-contract 引用這份較新的契約，引用鏈就從那裡重新開始",
                        code=author_reserved.SEED_LIMIT,
                    )
                visited.add(other)
                cited_by[other] = citing
                found.append((artifacts, False))
                pending.append((other, other_state))
        return found

    def reservation_memory(self, state: dict[str, Any], kind: str) -> "author_reserved.ReservationMemory":
        """M(task, K) and RP(task, K) of this task: every record of `kind` in it plus what its brief seeds."""
        return self.task_reservation_memory(self.task_id, state, kind)

    def _contract_registration_keys(
        self, state: dict[str, Any], normalized: str, kind: str, payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Transition rules 1–4 and the project-aware hook for a new record; returns the system-computed record keys."""
        memory = self.reservation_memory(state, kind)
        issues = author_reserved.check_transition(kind, payload, memory.reserved, memory.resolved)
        if issues:
            raise StudioCoreError(f"{normalized}：" + "；".join(message for _code, message in issues), code=issues[0][0])
        # Rule 4 (every author_resolutions source_ref), source_refs, research_refs, affected_tabs and candidate
        # statuses against the author's setting master; a no-op without authorSources.
        from runtime.studio import author_sources

        problems = author_sources.project_contract_problems(self.project_root, self._project_config(), kind, payload)
        if problems:
            raise StudioCoreError(
                f"{normalized} 不符合 {kind} 契約：" + "；".join(problem["message"] for problem in problems[:8]),
                code=problems[0]["code"],
            )
        return author_reserved.record_reservation_keys(kind, payload)

    def _check_reserved_kind_change(
        self, state: dict[str, Any], current: dict[str, Any], kind: str, normalized: str, path: Path, raw: bytes | None,
    ) -> None:
        """Refuse moving a path that still holds 「作者保留」 fields to another kind (AUTHOR_RESERVED_KIND_CHANGE).

        The reserved fields come from the file's current bytes read as the old kind and, fail closed, from the old
        record's system-computed author_reserved key, so new bytes without markers cannot hop kinds either. Defence in
        depth (RSV3-01): bytes that fill a field this task's memory for the old kind reserves (another path of the
        task, or a task its brief cites) without an author decision cannot leave the kind either, so tasks citing the
        file keep its task's reservations whatever later happens to the record.
        """
        previous = current.get("kind")
        if previous not in author_reserved.CONTRACT_KINDS or previous == kind:
            return
        if raw is None:
            try:
                raw = read_contract_bytes(path) if path.is_file() and not path.is_symlink() else None
            except OSError:
                raw = None
        parsed = decode_contract_payload(previous, raw)[0] if raw is not None else None
        issue = author_reserved.kind_change_issue(current, kind, parsed)
        if issue is None and parsed is not None and current.get(author_reserved.RECORD_RESERVED_KEY):
            issue = author_reserved.kind_change_issue(current, kind, None)
        if issue is None and parsed is not None:
            memory = self.reservation_memory(state, previous)
            issues = author_reserved.check_transition(previous, parsed, memory.reserved, memory.resolved)
            if any(code == author_reserved.FILLED_WITHOUT_DECISION for code, _message in issues):
                kept = set(author_reserved.reserved_fields(previous, parsed))
                decided = set(author_reserved.resolution_fields(previous, parsed))
                filled = sorted(memory.reserved - kept - decided)
                issue = (
                    author_reserved.KIND_CHANGE,
                    f"此檔目前以 {previous} 登錄，內容填入了本任務作者保留紀錄（含輸入引用的舊契約）中的欄位卻沒有作者決定："
                    f"{'、'.join(filled)}；不能改以 {kind} 登錄。請先記錄作者決定（author_resolutions 的 field 與 source_ref）"
                    f"並以 {previous} 登錄新修訂",
                )
        if issue is not None:
            raise StudioCoreError(f"{normalized}：{issue[1]}", code=issue[0])

    def check_contract_candidate(
        self, relative_path: str, *, kind: str, role: str, revision: str, raw: bytes,
    ) -> None:
        """Apply record_artifact's owner, content and 「作者保留」 rules to candidate bytes that are not written yet.

        Workbench staging creates files exclusively, so it calls this first: a candidate that record_artifact would
        refuse never reaches the disk.
        """
        if kind not in ARTIFACT_KINDS:
            raise StudioCoreError(f"Unknown artifact kind: {kind}", code="INVALID_ARTIFACT_KIND")
        owners = artifact_kind_owners(kind)
        if role not in ROLES or (owners is not None and role not in owners):
            raise StudioCoreError(f"Role {role} cannot own artifact kind {kind}", code="ARTIFACT_OWNER_MISMATCH")
        state = self.load(create=False)
        self._ensure_mutable(state)
        path = confined(self.project_root, relative_path)
        normalized = path.relative_to(self.project_root).as_posix()
        if not normalized.startswith(f".studio-work/{self.task_id}/"):
            raise StudioCoreError("Task artifacts must live inside the task workspace", code="ARTIFACT_OUTSIDE_WORKSPACE")
        refuse_system_generated_artifact(normalized, kind)
        if kind not in CONTRACT_ARTIFACT_VALIDATORS:
            return
        issue = contract_payload_issue(kind, raw, self.task_id, task_mode=self.mode, role=role)
        if issue is not None:
            raise StudioCoreError(f"{normalized} 不符合 {kind} 契約：" + "；".join(issue["errors"][:8]), code=issue["code"])
        if kind not in author_reserved.CONTRACT_KINDS:
            return
        container = state.get("artifacts", {}).get(normalized)
        current = container.get("current") if isinstance(container, dict) else None
        if isinstance(current, dict):
            if current.get("revision") == revision:
                return  # an idempotent replay or a revision conflict; record_artifact decides
            self._check_reserved_kind_change(state, current, kind, normalized, path, None)
        payload, _ = decode_contract_payload(kind, raw)
        self._contract_registration_keys(state, normalized, kind, payload)

    def record_artifact(
        self,
        relative_path: str,
        *,
        kind: str,
        role: str,
        revision: str,
        context_id: str | None = None,
    ) -> dict[str, Any]:
        if kind not in ARTIFACT_KINDS:
            raise StudioCoreError(f"Unknown artifact kind: {kind}", code="INVALID_ARTIFACT_KIND")
        if role not in ROLES:
            raise StudioCoreError(f"Unknown role: {role}", code="INVALID_ROLE")
        owners = artifact_kind_owners(kind)
        if owners is not None and role not in owners:
            raise StudioCoreError(f"Role {role} cannot own artifact kind {kind}", code="ARTIFACT_OWNER_MISMATCH")
        if not revision:
            raise StudioCoreError("Artifact revision is required", code="INVALID_ARTIFACT_REVISION")
        # 只有 start_task 建立帳本（先寫初始狀態再登錄簡報）；登錄產物不得隱式開始任務。
        state = self.load(create=False)
        self._ensure_mutable(state)
        path = confined(self.project_root, relative_path)
        try:
            regular = path.is_file() and not path.is_symlink()
        except OSError as exc:  # e.g. a name longer than the file system allows: a refusal, not a traceback
            raise StudioCoreError(
                f"Artifact path cannot be read ({exc.strerror or type(exc).__name__}): {relative_path[:200]}",
                code="ARTIFACT_NOT_FOUND",
            ) from exc
        if not regular:
            raise StudioCoreError(f"Artifact is not a regular file: {relative_path}", code="ARTIFACT_NOT_FOUND")
        workspace_prefix = f".studio-work/{self.task_id}/"
        normalized = path.relative_to(self.project_root).as_posix()
        if not normalized.startswith(workspace_prefix):
            raise StudioCoreError("Task artifacts must live inside the task workspace", code="ARTIFACT_OUTSIDE_WORKSPACE")
        # C-02: the ledger and recovery snapshots are system-generated, refused before content checks and any write.
        refuse_system_generated_artifact(normalized, kind)

        raw: bytes | None = None
        payload: dict[str, Any] | None = None
        if kind == "narrative-evidence":
            self._validate_narrative_evidence_record(
                state=state,
                path=path,
                normalized=normalized,
                revision=revision,
                context_id=context_id,
            )
        elif kind in CONTRACT_ARTIFACT_VALIDATORS:
            issue, payload, raw = contract_artifact_check(kind, path, self.task_id, task_mode=self.mode, role=role)
            if issue is not None:
                hint = contract_repair_hint(
                    kind, normalized, brief_deliverable=(normalized, kind) in self._brief_deliverable_pairs(state),
                )
                raise StudioCoreError(
                    f"{normalized} 不符合 {kind} 契約：" + "；".join(issue["errors"][:8] + ([hint] if hint else [])),
                    code=issue["code"],
                )

        # Contract kinds register exactly the bytes they were validated against.
        digest = sha256_file(path) if raw is None else hashlib.sha256(raw).hexdigest()
        record = {
            "path": normalized,
            "kind": kind,
            "role": role,
            "revision": revision,
            "sha256": digest,
            "size_bytes": path.stat().st_size if raw is None else len(raw),
            "context_id": context_id,
        }
        container = state["artifacts"].get(normalized)
        if container:
            current = container["current"]
            if current["revision"] == revision:
                if current["sha256"] == digest:
                    if current.get("kind") != kind:
                        raise StudioCoreError(
                            f"{normalized} 已在修訂 {revision} 以 {current.get('kind')} 種類登錄；改用 {kind} 種類時請換新的修訂號",
                            code="ARTIFACT_REVISION_CONFLICT",
                        )
                    return {"idempotent": True, "record": current, "state_revision": state["state_revision"]}
                raise StudioCoreError(
                    f"Artifact {normalized} changed without a revision change",
                    code="ARTIFACT_REVISION_CONFLICT",
                )
            self._check_reserved_kind_change(state, current, kind, normalized, path, raw)
            history = list(container.get("history", [])) + [current]
        else:
            history = []
        if kind == "draft" and role == "editor":
            # SPEC §3.7e／RESERVED-04: an editor's draft is a language／dialogue revision that could settle a style field
            # the author reserved, in every mode (copy edits, finalization release candidates, review and setting-room
            # tasks alike), so it gets revision staging's refusal on every path that registers it (CLI／MCP
            # record-artifact, the workbench record_artifact tool, file exchange, workbench stage). Idempotent replays
            # above add nothing and stay possible; text another role registers is not an editor's revision.
            from runtime.studio.revision_candidates import refuse_reserved_style

            refuse_reserved_style(self)
        if kind in author_reserved.CONTRACT_KINDS:
            # System-computed audit keys (author_reserved / author_resolved), only when non-empty; legacy records
            # lack them and count as unknown.
            record.update(self._contract_registration_keys(state, normalized, kind, payload))
        state["artifacts"][normalized] = {"current": record, "history": history}
        state["state_revision"] += 1
        self._save(state)
        return {"idempotent": False, "record": record, "state_revision": state["state_revision"]}

    def record_handoff(self, handoff: dict[str, Any]) -> dict[str, Any]:
        required = {"handoff_id", "task_id", "from_role", "to_role", "primary_mode", "status", "inputs", "outputs", "blockers", "next_action"}
        missing = sorted(required - set(handoff))
        if missing:
            raise StudioCoreError(f"Handoff missing required fields: {missing}", code="INVALID_HANDOFF")
        if handoff.get("task_id") != self.task_id or handoff.get("primary_mode") != self.mode:
            raise StudioCoreError("Handoff task/mode mismatch", code="HANDOFF_IDENTITY_MISMATCH")
        from_role = handoff.get("from_role")
        to_role = handoff.get("to_role")
        # Type guards first: an unhashable value (list/dict) must be a structured error, not a crash.
        if not isinstance(from_role, str) or from_role not in ROLES or (
            to_role is not None and (not isinstance(to_role, str) or to_role not in ROLES)
        ):
            raise StudioCoreError("Handoff contains invalid role", code="INVALID_HANDOFF_ROLE")
        status = handoff.get("status")
        if not isinstance(status, str) or status not in {"ready", "needs-decision", "blocked", "completed"}:
            raise StudioCoreError("Handoff status is invalid", code="INVALID_HANDOFF_STATUS")
        contract = validate_handoff_contract(handoff)
        if not contract.ok:
            raise StudioCoreError("交接不符合 handoff 契約：" + "；".join(contract.errors[:8]), code="INVALID_HANDOFF")
        if "contract_revisions" in handoff and handoff["contract_revisions"]["task"] != self.task_revision:
            raise StudioCoreError("交接的 contract_revisions.task 不是目前任務修訂版", code="HANDOFF_IDENTITY_MISMATCH")
        self._check_canon_delta_authority(handoff)

        # 交接只接續 start_task 已建立的帳本，不得隱式建立未開始的任務。
        state = self.load(create=False)
        self._ensure_mutable(state)
        digest = payload_sha256(handoff)
        handoff_id = handoff["handoff_id"]
        for existing in state["handoffs"]:
            if existing["handoff_id"] == handoff_id:
                if existing["sha256"] == digest:
                    return {"idempotent": True, "handoff": existing, "state_revision": state["state_revision"]}
                raise StudioCoreError("handoff_id reused with different content", code="HANDOFF_ID_CONFLICT")

        expected_role = state.get("expected_role")
        if expected_role and from_role != expected_role:
            raise StudioCoreError(
                f"Expected handoff from {expected_role}, received {from_role}",
                code="UNEXPECTED_HANDOFF_ROLE",
            )

        for idx, artifact in enumerate(handoff.get("inputs", [])):
            if not isinstance(artifact, dict):
                raise StudioCoreError(f"handoff input {idx} is not an object", code="INVALID_HANDOFF_INPUT")
            if not artifact.get("required", False):
                continue
            rel = artifact.get("path")
            revision = artifact.get("revision")
            ledger_entry = state["artifacts"].get(rel)
            if not ledger_entry:
                raise StudioCoreError(f"Required handoff input is not in artifact ledger: {rel}", code="MISSING_HANDOFF_INPUT")
            current = ledger_entry["current"]
            if revision is not None and current.get("revision") != revision:
                raise StudioCoreError(f"Required handoff input revision mismatch: {rel}", code="STALE_HANDOFF_INPUT")
            if artifact.get("kind") is not None and artifact["kind"] != current.get("kind"):
                raise StudioCoreError(f"Required handoff input kind differs from the ledger: {rel}", code="HANDOFF_ARTIFACT_KIND_MISMATCH")
            path = confined(self.project_root, rel)
            if not path.is_file() or sha256_file(path) != current.get("sha256"):
                raise StudioCoreError(f"Required handoff input bytes changed: {rel}", code="STALE_HANDOFF_INPUT")

        for idx, artifact in enumerate(handoff.get("outputs", [])):
            if not isinstance(artifact, dict):
                raise StudioCoreError(f"handoff output {idx} is not an object", code="INVALID_HANDOFF_OUTPUT")
            if not artifact.get("required", False):
                continue
            rel = artifact.get("path")
            revision = artifact.get("revision")
            ledger_entry = state["artifacts"].get(rel)
            if not ledger_entry:
                raise StudioCoreError(f"Required handoff output is not in artifact ledger: {rel}", code="MISSING_HANDOFF_OUTPUT")
            current = ledger_entry["current"]
            if revision is not None and current.get("revision") != revision:
                raise StudioCoreError(f"Required handoff output revision mismatch: {rel}", code="STALE_HANDOFF_OUTPUT")
            if artifact.get("kind") is not None and artifact["kind"] != current.get("kind"):
                raise StudioCoreError(f"Required handoff output kind differs from the ledger: {rel}", code="HANDOFF_ARTIFACT_KIND_MISMATCH")
            path = confined(self.project_root, rel)
            if not path.is_file() or sha256_file(path) != current.get("sha256"):
                raise StudioCoreError(f"Required handoff output bytes changed: {rel}", code="STALE_HANDOFF_OUTPUT")

        blockers = handoff.get("blockers", [])
        entry = {
            "handoff_id": handoff_id,
            "sha256": digest,
            "from_role": from_role,
            "to_role": to_role,
            "status": handoff["status"],
            "next_action": handoff["next_action"],
            "blocker_count": len(blockers),
        }
        if handoff["status"] == "completed" and to_role is not None:
            raise StudioCoreError("completed handoff must return control to the host", code="INVALID_HANDOFF_STATUS")
        state["handoffs"].append(entry)
        state["handoff_tip"] = handoff_id
        state["expected_role"] = to_role or "director"
        state["blockers"] = blockers
        if blockers or handoff["status"] in {"blocked", "needs-decision"}:
            state["status"] = "BLOCKED"
        elif handoff["status"] == "completed" and to_role is None:
            state["status"] = "READY_TO_COMPLETE"
        else:
            state["status"] = "ACTIVE"
        state["state_revision"] += 1
        self._save(state)
        return {"idempotent": False, "handoff": entry, "state_revision": state["state_revision"]}

    @staticmethod
    def _check_canon_delta_authority(handoff: dict[str, Any]) -> None:
        """Only the canon reviewer may accept a canon change, and only with a recorded basis (approval separation)."""
        reviewer = role_registry.load_registry()["approval_separation"]["canon"]["reviewer"]
        seen: set[str] = set()
        for delta in handoff.get("canon_delta") or []:
            delta_id = delta["delta_id"]
            if delta_id in seen:
                raise StudioCoreError(f"交接中的設定變更 ID 重複：{delta_id}", code="INVALID_HANDOFF")
            seen.add(delta_id)
            if delta["status"] != "accepted":
                continue
            if handoff["from_role"] != reviewer:
                raise StudioCoreError(
                    f"設定變更 {delta_id} 只能由 {reviewer} 標為 accepted；提出變更的角色不得自行核准",
                    code="CANON_DELTA_APPROVAL_FORBIDDEN",
                )
            if not delta["authority_refs"]:
                raise StudioCoreError(
                    f"設定變更 {delta_id} 標為 accepted 時必須在 authority_refs 附上核准依據",
                    code="CANON_DELTA_APPROVAL_FORBIDDEN",
                )

    def pause_task(self, reason: str) -> dict[str, Any]:
        if not isinstance(reason, str) or not reason.strip():
            raise StudioCoreError("Pause reason is required", code="INVALID_PAUSE_REASON")
        state = self.load(create=False)
        if state["status"] == "COMPLETED":
            raise StudioCoreError("Completed task cannot be paused", code="TASK_COMPLETED")
        if state["status"] == "PAUSED":
            if state.get("pause_reason") == reason.strip():
                revalidation = self.revalidate(state=state)
                recovery = revalidation.get("recovery_manifest")
                if not revalidation["artifact_ledger"]["ok"] or recovery is None or not recovery.get("exact"):
                    raise StudioCoreError("Paused task recovery state has drifted", code="RECOVERY_MANIFEST_MISMATCH")
                return {
                    "idempotent": True,
                    "state_revision": state["state_revision"],
                    "status": "PAUSED",
                    "recovery_manifest": recovery,
                }
            raise StudioCoreError("Task is already paused for a different reason", code="PAUSE_CONFLICT")
        artifact_integrity = self.verify_artifact_ledger(state)
        if not artifact_integrity["ok"]:
            raise StudioCoreError("Artifact ledger changed before pause", code="ARTIFACT_LEDGER_DRIFT")
        previous = json.loads(json.dumps(state))
        state["paused_from_status"] = state["status"]
        state["pause_reason"] = reason.strip()
        state["status"] = "PAUSED"
        state["state_revision"] += 1
        try:
            self._save(state)
            manifest_path = write_workspace_manifest(self.project_root, self.task_id)
            recovery = verify_workspace_manifest(
                self.project_root,
                json.loads(manifest_path.read_text(encoding="utf-8")),
            )
            if not recovery.get("exact"):
                raise StudioCoreError("Pause recovery manifest is not exact", code="RECOVERY_MANIFEST_MISMATCH")
        except Exception:
            self._save(previous)
            try:
                write_workspace_manifest(self.project_root, self.task_id)
            except Exception:
                pass
            raise
        return {
            "idempotent": False,
            "state_revision": state["state_revision"],
            "status": state["status"],
            "pause_reason": state["pause_reason"],
            "recovery_manifest": recovery,
        }

    def resume_task(self) -> dict[str, Any]:
        state = self.load(create=False)
        if state["status"] != "PAUSED":
            raise StudioCoreError("Only a paused task can be resumed", code="TASK_NOT_PAUSED")
        revalidation = self.revalidate(state=state)
        if not revalidation["artifact_ledger"]["ok"]:
            raise StudioCoreError("Artifact ledger changed while paused", code="ARTIFACT_LEDGER_DRIFT")
        recovery = revalidation.get("recovery_manifest")
        if recovery is None or not recovery.get("exact"):
            raise StudioCoreError("Recovery manifest no longer matches the task workspace", code="RECOVERY_MANIFEST_MISMATCH")
        restored = state.get("paused_from_status") or "ACTIVE"
        if restored not in {"ACTIVE", "BLOCKED", "READY_TO_COMPLETE"}:
            restored = "ACTIVE"
        state["status"] = restored
        state["pause_reason"] = None
        state["paused_from_status"] = None
        state["state_revision"] += 1
        self._save(state)
        return {"idempotent": False, "state_revision": state["state_revision"], "status": state["status"], "revalidation": revalidation}

    def _deliverable_readiness(
        self,
        state: dict[str, Any],
        brief: dict[str, Any],
        artifact_integrity: dict[str, Any],
        recovery: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """驗證宣告交付的帳本證據；不把檔案存在當成內容品質驗收。"""
        from runtime.studio.work_recipes import get_recipe

        owners = {}
        if "recipe" in brief:
            # 簡報已通過配方目錄的版本與雜湊綁定驗證。
            recipe = get_recipe(brief["recipe"]["recipe_id"])
            owners = {
                (item["path_template"].replace("{task_id}", self.task_id), item["kind"]): item["owner_role"]
                for item in recipe["deliverables"]
            }
        drifted = set(artifact_integrity["missing"]) | {item["path"] for item in artifact_integrity["mismatched"]}
        issues: list[dict[str, Any]] = []
        pending: list[str] = []
        ready_count = 0
        for item in brief["deliverables"]:
            relative = Path(item["path"].replace("\\", "/")).as_posix()
            kind = item["kind"]
            record = state.get("artifacts", {}).get(relative, {}).get("current")
            owner = owners.get((relative, kind))
            code = None
            if self.mode == "finalization" and kind == "recovery-manifest" and relative == f".studio-work/{self.task_id}/recovery-manifest.json":
                # 宿主在既有可回復交易內，先寫完成狀態再寫快照。
                # 若將快照登錄進該狀態，會形成狀態與快照的循環雜湊。
                if record is not None:
                    code = "HOST_GENERATED_DELIVERABLE_REGISTERED"
                elif state["status"] != "COMPLETED":
                    pending.append(relative)
                    continue
                elif recovery is None or recovery.get("exact") is not True:
                    code = "RECOVERY_MANIFEST_MISMATCH"
            elif record is None:
                # 工作區外的路徑、系統檔或系統種類的交付永遠無法登錄（舊任務的簡報可能仍列著）：給專屬代碼與處理方式，
                # 不讓人一再重試登錄。
                unregistrable = unregistrable_deliverable(self.task_id, self.mode, relative, kind)
                if unregistrable is not None:
                    code, reason = unregistrable
                    issues.append({
                        "path": relative, "kind": kind, "owner_role": owner, "code": code,
                        "message": f"{reason}。{UNREGISTRABLE_DELIVERABLE_AFTER_START[code]}",
                    })
                    continue
                code = "UNREGISTERED_DELIVERABLE"
            elif record.get("kind") != kind:
                code = "DELIVERABLE_KIND_MISMATCH"
            elif owner is not None and record.get("role") != owner:
                code = "DELIVERABLE_OWNER_MISMATCH"
            elif relative in drifted:
                code = "DELIVERABLE_DRIFT"
            elif not isinstance(record.get("size_bytes"), int) or record["size_bytes"] <= 0:
                code = "EMPTY_DELIVERABLE"
            if code:
                issues.append({"path": relative, "kind": kind, "owner_role": owner, "code": code})
            else:
                ready_count += 1
        return {
            "required_count": len(brief["deliverables"]),
            "ready_count": ready_count,
            "ready_for_completion": not issues,
            "pending_host_outputs": pending,
            "issues": issues,
        }

    def _task_brief_registered(self, state: dict[str, Any]) -> bool:
        """帳本是否登錄過任務簡報：任一工作產物的 current 或 history 紀錄種類為 task-brief。

        start_task 開始任務時一定在標準路徑登錄簡報；完全沒有任務簡報紀錄的帳本是舊版隱式建立的，不是已開始的任務。
        有紀錄的帳本交給既有規則判斷：舊版以其他檔名登錄簡報的任務照常由 _validated_task_brief 檢查；簡報路徑之後
        被改登錄成其他種類時，start_task 的紀錄仍在 history，由 AMBIGUOUS_REQUIRED_ARTIFACT（目前沒有恰好一份
        task-brief）回報，不回報成未開始。
        """
        artifacts = state.get("artifacts")
        for container in artifacts.values() if isinstance(artifacts, dict) else ():
            if not isinstance(container, dict):
                continue
            history = container.get("history")
            for record in (container.get("current"), *(history if isinstance(history, list) else ())):
                if isinstance(record, dict) and record.get("kind") == "task-brief":
                    return True
        return False

    def revalidate(self, *, state: dict[str, Any] | None = None) -> dict[str, Any]:
        state = state or self.load(create=False)
        artifact_integrity = self.verify_artifact_ledger(state)
        current_kinds = {
            container["current"]["kind"]
            for container in state.get("artifacts", {}).values()
            if isinstance(container, dict) and isinstance(container.get("current"), dict)
        }
        missing_groups = missing_mode_groups(self.mode, current_kinds)
        # Flat list of every kind of each missing group, de-duplicated in group order (public payload shape).
        missing_kinds = list(dict.fromkeys(kind for group in missing_groups for kind in group))
        manifest_path = self.workspace / "recovery-manifest.json"
        recovery: dict[str, Any] | None = None
        if manifest_path.is_file():
            try:
                recovery = verify_workspace_manifest(
                    self.project_root,
                    json.loads(manifest_path.read_text(encoding="utf-8")),
                )
            except Exception as exc:
                recovery = {"ok": False, "exact": False, "errors": [str(exc)]}
        completion_blockers: list[dict[str, str]] = []
        brief_registered = self._task_brief_registered(state)
        if not brief_registered and state["status"] != "COMPLETED":
            # 已完成的任務不追溯阻擋（與 INVALID_REGISTERED_ARTIFACT 相同）：complete-task 的重送仍冪等回報 COMPLETED。
            completion_blockers.append({"code": "TASK_BRIEF_NOT_REGISTERED", "message": TASK_BRIEF_NOT_REGISTERED_MESSAGE})
        if not artifact_integrity["ok"]:
            completion_blockers.append({"code": "ARTIFACT_LEDGER_DRIFT", "message": "工作產物與帳本雜湊不符。"})
        if missing_groups:
            labels = "；".join(requirement_group_label(group) for group in missing_groups)
            completion_blockers.append({
                "code": "MISSING_COMPLETION_ARTIFACTS",
                "message": f"缺少工作流程要求的產物類型：{labels}。",
            })
        if state.get("blockers"):
            completion_blockers.append({"code": "TASK_BLOCKED", "message": "任務仍有未解決的阻塞項。"})
        brief = None
        deliverables: dict[str, Any] = {
            "required_count": None, "ready_count": 0, "ready_for_completion": False,
            "pending_host_outputs": [], "issues": [],
        }
        try:
            brief = self._validated_task_brief(state)
            deliverables = self._deliverable_readiness(state, brief, artifact_integrity, recovery)
        except StudioCoreError as exc:
            issue = {"code": exc.code, "message": str(exc)}
            deliverables["issues"].append(issue)
            completion_blockers.append(issue)
        else:
            if not deliverables["ready_for_completion"]:
                completion_blockers.append({"code": "MISSING_COMPLETION_DELIVERABLES", "message": "任務契約的交付路徑、類型、角色或有效產物尚未齊備；請檢視 deliverable_readiness。"})
        finalization_gate = None
        if self.mode == "finalization" and not completion_blockers and state["status"] in {"READY_TO_COMPLETE", "COMPLETED"}:
            try:
                finalization_gate = self._validate_finalization_gate(state, brief)
                if state["status"] == "COMPLETED" and (recovery is None or recovery.get("exact") is not True):
                    raise StudioCoreError("定稿恢復快照缺少或不再吻合。", code="RECOVERY_MANIFEST_MISMATCH")
            except StudioCoreError as exc:
                completion_blockers.append({"code": exc.code, "message": str(exc)})
        reserved_payloads: list[tuple[str, str, dict[str, Any]]] = []
        contract_artifacts = self._contract_artifact_issues(state, artifact_integrity, brief, reserved_payloads)
        reserved_report = self._author_reserved_report(state, reserved_payloads)
        if reserved_report["blocks_completion"]:
            completion_blockers.append({
                "code": "AUTHOR_RESERVED_UNRESOLVED",
                "message": reserved_report["message"],
            })
        # A completed task is terminal and its artifacts can no longer be replaced, so problems found afterwards
        # (e.g. in files registered before record-time validation existed) are reported but do not block replay.
        if contract_artifacts and state["status"] != "COMPLETED":
            first = contract_artifacts[0]
            more = f"等 {len(contract_artifacts)} 項" if len(contract_artifacts) > 1 else ""
            completion_blockers.append({
                "code": "INVALID_REGISTERED_ARTIFACT",
                "message": f"已登錄的契約產物內容不符合契約：{first['path']}（{first['code']}）{more}；錯誤與修正方式見 contract_artifacts。",
            })
        status = state["status"]
        if not brief_registered and status in {"ACTIVE", "READY_TO_COMPLETE"}:
            # 舊版可能隱式建立帳本並停在這兩種狀態；只改回報，不改寫既有帳本。
            status = "BLOCKED"
        return {
            "task_id": self.task_id,
            "primary_mode": self.mode,
            "task_revision": self.task_revision,
            "status": status,
            "artifact_ledger": artifact_integrity,
            "missing_expected_artifact_kinds": missing_kinds,
            "missing_expected_artifact_groups": [list(group) for group in missing_groups],
            "deliverable_readiness": deliverables,
            "contract_artifacts": contract_artifacts,
            "author_reserved": {key: value for key, value in reserved_report.items() if key != "message"},
            "completion_blockers": completion_blockers,
            "finalization_gate": finalization_gate,
            "recovery_manifest": recovery,
            "can_resume": state["status"] == "PAUSED" and artifact_integrity["ok"] and recovery is not None and recovery.get("exact") is True,
            "can_complete": status == "READY_TO_COMPLETE" and not completion_blockers,
        }

    def adoption_reserved_config_fields(self) -> list[str] | None:
        """writingContract fields reserved at adoption (.studio/adoption.json); None when the project was not adopted.

        A receipt the filesystem refuses to probe (for example an unsearchable `.studio/`, EACCES) is reported as
        ADOPTION_RECEIPT_INVALID like an unreadable one, never as a raw OSError (RSV3-08).
        """
        path = self.project_root / ADOPTION_RECEIPT_PATH
        try:
            if not path.exists() and not path.is_symlink():
                return None
            not_regular = path.is_symlink() or not path.is_file()
        except OSError as exc:
            raise StudioCoreError(
                f"接入收據 {ADOPTION_RECEIPT_PATH} 無法讀取（{type(exc).__name__}），無法確認接入時保留的文風欄位",
                code="ADOPTION_RECEIPT_INVALID",
            ) from exc
        problem = None
        receipt: Any = None
        if not_regular:
            problem = "不是一般檔案"
        else:
            try:
                raw = read_contract_bytes(path)
                if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES:
                    problem = "超過讀取上限"
                else:
                    receipt = json.loads(raw.decode("utf-8"))
            except (OSError, UnicodeError, ValueError, RecursionError) as exc:
                problem = type(exc).__name__
        fields = receipt.get("reserved_config_fields", []) if isinstance(receipt, dict) else None
        if problem is None and (
            not isinstance(fields, list)
            or not all(isinstance(item, str) and item.startswith("writingContract.") and author_reserved.is_field_path(item) for item in fields)
        ):
            problem = "reserved_config_fields 格式不正確"
        if problem is not None:
            raise StudioCoreError(
                f"接入收據 {ADOPTION_RECEIPT_PATH} 無法讀取（{problem}），無法確認接入時保留的文風欄位",
                code="ADOPTION_RECEIPT_INVALID",
            )
        return list(fields)

    def writing_contract_reservations(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """「作者保留」 state of novel.project.json writingContract, computed from the current config bytes.

        reserved: fields still 「作者保留」; unrecorded_adoption_fields: fields reserved at adoption that are no longer
        reserved and have no writingContract.authorResolutions entry; marker_errors: malformed markers or invalid
        resolutions; errors: unreadable config or adoption receipt. blocking is true when any list is non-empty.
        A caller that already read novel.project.json (generation preflight) passes that object as `config`, so the
        check covers exactly the writingContract it puts in the prompt.
        """
        report: dict[str, Any] = {
            "reserved": [], "unrecorded_adoption_fields": [], "marker_errors": [], "errors": [], "blocking": False,
        }
        try:
            if config is None:
                config = self._project_config()
            elif not isinstance(config, dict):
                raise StudioCoreError("專案設定的根節點必須是物件", code="INVALID_EXTERNAL_PROJECT")
            writing = config.get("writingContract")
            report["reserved"] = author_reserved.reserved_config_fields(writing)
            report["marker_errors"] = author_reserved.marker_errors(author_reserved.WRITING_CONTRACT, writing)
            report["marker_errors"] += author_reserved.validate_resolutions(author_reserved.WRITING_CONTRACT, writing)
            entries = writing.get(author_reserved.CONFIG_RESOLUTIONS_KEY) if isinstance(writing, dict) else None
            # Only a list holds author decisions; any other value (1, true, 2.5, …) is reported by validate_resolutions
            # as 「writingContract.authorResolutions 必須是陣列」 instead of escaping as a raw TypeError (RESERVED-02).
            refs = [
                entry["source_ref"] for entry in entries
                if isinstance(entry, dict) and isinstance(entry.get("source_ref"), str)
            ] if isinstance(entries, list) else []
            if refs:
                # An author decision cannot rest on a source the author excluded (a no-op without authorSources).
                from runtime.studio import author_sources

                author_sources.check_references(
                    self.project_root, config, refs, use="writingContract.authorResolutions source_ref",
                )
            adoption = self.adoption_reserved_config_fields()
            if adoption:
                report["unrecorded_adoption_fields"] = author_reserved.unresolved_config_fields(writing, adoption)
        except StudioCoreError as exc:
            report["errors"].append({"code": exc.code, "message": str(exc)})
        report["blocking"] = bool(
            report["reserved"] or report["unrecorded_adoption_fields"] or report["marker_errors"] or report["errors"]
        )
        return report

    def _author_reserved_report(
        self, state: dict[str, Any], payloads: list[tuple[str, str, dict[str, Any]]],
    ) -> dict[str, Any]:
        """SPEC §3.7c: reserved fields from the current bytes of current contract records (never from record keys).

        Drafting tasks that are not COMPLETED cannot complete while a story-contract or spoiler-boundary field is
        reserved in some current record and resolved in none, or while writingContract is reserved or lost an
        adoption reservation without an author decision. Line-copy-edit tasks that are not COMPLETED cannot complete
        while writingContract blocks (RESERVED-04: a copy edit must not settle reserved style fields). Planning
        contracts are listed and never block.
        """
        contracts: list[dict[str, Any]] = []
        grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in sorted(author_reserved.CONTRACT_KINDS)}
        errors: list[dict[str, Any]] = []
        for rel, kind, payload in payloads:
            try:
                reserved = author_reserved.reserved_fields(kind, payload)
                resolved = author_reserved.resolution_fields(kind, payload)
            except StudioCoreError as exc:
                errors.append({"path": rel, "kind": kind, "code": exc.code, "message": str(exc)})
                continue
            grouped[kind].append(payload)
            if reserved or resolved:
                contracts.append({"path": rel, "kind": kind, "reserved": reserved, "resolved": resolved})
        unresolved = {kind: author_reserved.unresolved_reserved_fields(kind, items) for kind, items in grouped.items()}
        writing = self.writing_contract_reservations()
        applies = self.mode == "drafting" and state.get("status") != "COMPLETED"
        blocking_kinds = [
            kind for kind in (author_reserved.STORY_CONTRACT, author_reserved.SPOILER_BOUNDARY) if unresolved[kind]
        ]
        blocking_errors = [item for item in errors if item["kind"] != author_reserved.PLANNING_CONTRACT]
        blocks = applies and bool(blocking_kinds or blocking_errors or writing["blocking"])
        if self.mode == "line-copy-edit" and state.get("status") != "COMPLETED":
            # RESERVED-04: a copy edit changes prose, so a reserved (or incompletely recorded) writingContract blocks
            # its completion too, whatever path staged the edited draft; contract reservations stay listed only.
            blocking_kinds, blocking_errors = [], []
            blocks = writing["blocking"]
        parts = [f"{kind}：{'、'.join(unresolved[kind][:12])}" for kind in blocking_kinds]
        parts += [f"{item['path']}：{item['message']}" for item in blocking_errors]
        if writing["reserved"]:
            parts.append("文風契約（writingContract）：" + "、".join(writing["reserved"][:12]))
        # RSV3-07 (the COMPAT-10 order): malformed markers or decision records come before the request to record
        # decisions, because a decision recorded under a wrong field path is the reason it does not count.
        parts += writing["marker_errors"][:4]
        if writing["unrecorded_adoption_fields"]:
            parts.append(
                "接入時保留、未記錄作者決定（writingContract.authorResolutions）的欄位："
                + "、".join(writing["unrecorded_adoption_fields"][:12])
            )
        parts += [item["message"] for item in writing["errors"][:2]]
        return {
            "contracts": contracts,
            "unresolved": unresolved,
            "errors": errors,
            "writing_contract": writing,
            "blocks_completion": blocks,
            "evidence": "caller-recorded-not-independent-human-verification",
            "message": (
                "作者保留欄位尚未由作者決定，不能完成正文任務：" + "；".join(parts)
                + "。請由作者決定後記錄作者決定（契約的 author_resolutions 或 writingContract.authorResolutions，附 source_ref）再重新登錄；詳見 author_reserved。"
            ),
        }

    def _contract_artifact_issues(
        self,
        state: dict[str, Any],
        artifact_integrity: dict[str, Any],
        brief: dict[str, Any] | None,
        reserved_payloads: list[tuple[str, str, dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Re-check current contract artifacts with the record-time rules, e.g. ones registered before those rules.

        Valid story-contract, planning-contract and spoiler-boundary payloads from the same read are appended to
        reserved_payloads as (path, kind, payload) for the 「作者保留」 completion check.
        """
        drifted = set(artifact_integrity.get("missing", [])) | {
            item.get("path") for item in artifact_integrity.get("mismatched", []) if isinstance(item, dict)
        }
        bound = self._deliverable_pairs(brief) if brief is not None else set()
        status = state.get("status")
        issues: list[dict[str, Any]] = []
        for rel, container in sorted(state.get("artifacts", {}).items()):
            current = container.get("current") if isinstance(container, dict) else None
            kind = current.get("kind") if isinstance(current, dict) else None
            if kind not in COMPLETION_CONTENT_VALIDATORS or rel in drifted:
                continue
            issue, payload, _raw = contract_artifact_check(
                kind, confined(self.project_root, rel), self.task_id, task_mode=self.mode, role=current.get("role"),
            )
            if issue is None and reserved_payloads is not None and kind in author_reserved.CONTRACT_KINDS:
                reserved_payloads.append((rel, kind, payload))
            if issue is not None:
                # The next step depends on the task state: record_artifact refuses PAUSED and COMPLETED tasks, and
                # rewriting a registered file in either state makes resume or completion replay fail on drift.
                if status == "COMPLETED":
                    next_step = COMPLETED_TASK_NOTE
                else:
                    next_step = contract_repair_hint(kind, rel, brief_deliverable=(rel, kind) in bound, registered=True)
                    if status == "PAUSED":
                        next_step = PAUSED_TASK_NOTE + next_step
                issue["errors"].append(next_step)
                issues.append({"path": rel, "kind": kind, **issue})
        return issues

    @staticmethod
    def _deliverable_pairs(brief: dict[str, Any]) -> set[tuple[str, str]]:
        """(path, kind) pairs a validated task brief declares, with the path spelled as _deliverable_readiness does."""
        return {(Path(item["path"].replace("\\", "/")).as_posix(), item["kind"]) for item in brief["deliverables"]}

    def _brief_deliverable_pairs(self, state: dict[str, Any]) -> set[tuple[str, str]]:
        """Deliverable pairs of the current task brief, or none when it cannot be validated (only used for hints)."""
        try:
            return self._deliverable_pairs(self._validated_task_brief(state))
        except StudioCoreError:
            return set()

    def _current_artifact_by_kind(self, state: dict[str, Any], kind: str) -> tuple[str, dict[str, Any]]:
        matches = [
            (rel, container["current"])
            for rel, container in state.get("artifacts", {}).items()
            if isinstance(container, dict)
            and isinstance(container.get("current"), dict)
            and container["current"].get("kind") == kind
        ]
        if len(matches) != 1:
            raise StudioCoreError(f"Expected exactly one current {kind} artifact", code="AMBIGUOUS_REQUIRED_ARTIFACT")
        return matches[0]

    def _validated_task_brief(self, state: dict[str, Any]) -> dict[str, Any]:
        brief_rel, brief_record = self._current_artifact_by_kind(state, "task-brief")
        try:
            brief = json.loads(confined(self.project_root, brief_rel).read_text(encoding="utf-8"))
        except Exception as exc:
            raise StudioCoreError(f"Task brief is unreadable: {exc}", code="INVALID_TASK_BRIEF") from exc
        if not isinstance(brief, dict):
            raise StudioCoreError("任務簡報必須為 JSON 物件。", code="INVALID_TASK_BRIEF")
        validation = validate_task_brief(brief)
        if not validation.ok:
            raise StudioCoreError("; ".join(validation.errors), code="INVALID_TASK_BRIEF")
        if (
            brief.get("task_id") != self.task_id
            or brief.get("primary_mode") != self.mode
            or brief.get("contract_revisions", {}).get("task") != self.task_revision
            or brief_record.get("revision") != self.task_revision
        ):
            raise StudioCoreError("Task brief is bound to another task revision", code="STALE_TASK_BRIEF")
        return brief

    def _validate_finalization_gate(self, state: dict[str, Any], brief: dict[str, Any]) -> dict[str, Any]:
        from runtime.studio.reader_trust import strict_json, verification_scope
        from runtime.studio.task_lock import regular_project_path

        for path in state.get("artifacts", {}):
            regular_project_path(self.project_root, path)
        if not self.verify_artifact_ledger(state)["ok"]:
            raise StudioCoreError("工作產物與帳本雜湊不符。", code="ARTIFACT_LEDGER_DRIFT")
        if brief.get("permissions", {}).get("finalize") is not True:
            raise StudioCoreError("Task brief does not authorize finalization", code="FINALIZATION_NOT_AUTHORIZED")

        gate_rel, gate_record = self._current_artifact_by_kind(state, "release-gate")
        gate = strict_json(confined(self.project_root, gate_rel))
        validation = validate_release_gate(gate)
        if not validation.ok:
            raise StudioCoreError("; ".join(validation.errors), code="INVALID_RELEASE_GATE")
        if gate.get("task_id") != self.task_id or gate.get("contract_revisions", {}).get("task") != self.task_revision:
            raise StudioCoreError("Release gate is bound to another task revision", code="STALE_RELEASE_GATE")
        if gate.get("overall_status") != "pass":
            raise StudioCoreError("Release gate has not passed", code="RELEASE_GATE_BLOCKED")

        candidate = gate["candidate"]
        from runtime.studio.revision_candidates import assert_candidate_active
        assert_candidate_active(self.project_root, candidate["path"], task_id=self.task_id)
        candidate_container = state.get("artifacts", {}).get(candidate["path"], {})
        candidate_entry = candidate_container.get("current")
        if not candidate_entry or candidate_entry.get("revision") != candidate.get("revision"):
            raise StudioCoreError("Release candidate revision is not current in the artifact ledger", code="STALE_RELEASE_CANDIDATE")
        if candidate_entry.get("kind") not in {"draft", "accepted-prose"}:
            raise StudioCoreError("Release candidate must be a prose artifact", code="INVALID_RELEASE_CANDIDATE")
        if candidate.get("sha256") != candidate_entry.get("sha256"):
            raise StudioCoreError("Release gate candidate SHA-256 is stale", code="STALE_RELEASE_CANDIDATE")

        canon_rel, canon_record = self._current_artifact_by_kind(state, "canon-snapshot")
        if gate.get("contract_revisions", {}).get("canon_snapshot") != canon_record.get("revision"):
            raise StudioCoreError("Release gate canon snapshot revision is stale", code="STALE_CANON_SNAPSHOT")
        from runtime.studio.reader_trust import canon_state_dependency
        canon_state_dependency(self, state, validate_current=True)

        editorial_rel, editorial_record = self._current_artifact_by_kind(state, "editorial-report")
        try:
            editorial = strict_json(confined(self.project_root, editorial_rel))
        except Exception as exc:
            raise StudioCoreError(f"Editorial report is unreadable: {exc}", code="INVALID_EDITORIAL_REPORT") from exc
        editorial_validation = validate_editorial_report(editorial)
        if not editorial_validation.ok:
            raise StudioCoreError("; ".join(editorial_validation.errors), code="INVALID_EDITORIAL_REPORT")
        if editorial.get("task_id") != self.task_id or editorial.get("mode") != "finalization":
            raise StudioCoreError("Editorial report is bound to another task or mode", code="STALE_EDITORIAL_REPORT")
        if editorial.get("candidate") != {
            "path": candidate["path"],
            "revision": candidate["revision"],
            "sha256": candidate_entry.get("sha256"),
        }:
            raise StudioCoreError("Editorial report does not match the current release candidate", code="STALE_EDITORIAL_REPORT")
        if editorial.get("blockers"):
            raise StudioCoreError("Editorial report still contains blockers", code="EDITORIAL_GATE_BLOCKED")
        if editorial_record.get("context_id") != editorial.get("editor_context_id"):
            raise StudioCoreError("Editorial context does not match its ledger record", code="EDITOR_CONTEXT_MISMATCH")

        reader_context = gate["evaluation_context"]["context_id"]
        if gate_record.get("context_id") != reader_context:
            raise StudioCoreError("Release gate context does not match its ledger record", code="READER_CONTEXT_MISMATCH")
        producers = [candidate_entry, *candidate_container.get("history", []), editorial_record,
                     *state["artifacts"][editorial_rel].get("history", [])]
        if any(not isinstance(row, dict) or not isinstance(row.get("context_id"), str) or not row["context_id"].strip() for row in producers):
            raise StudioCoreError("創作或編輯歷史缺少執行脈絡，不能證明完整隔離。", code="READER_CONTEXT_NOT_ISOLATED")
        authoring_contexts = {row["context_id"] for row in producers}
        excluded = set(gate["evaluation_context"].get("excluded_context_ids", []))
        if not authoring_contexts or reader_context in authoring_contexts or not authoring_contexts.issubset(excluded):
            raise StudioCoreError("Reader context is not isolated from all candidate authoring contexts", code="READER_CONTEXT_NOT_ISOLATED")
        attestation = gate.get("host_attestation")
        expected_attestation = verification_scope(self, state, gate, authoring_contexts)
        if not isinstance(attestation, dict) or self.reader_attestation_verifier is None:
            raise StudioCoreError(
                "Independent Reader QA pass requires a trusted host attestation verifier",
                code="HOST_READER_ATTESTATION_REQUIRED",
            )
        if (
            attestation.get("candidate_sha256") != expected_attestation["candidate_sha256"]
            or attestation.get("evaluator_context_id") != expected_attestation["evaluator_context_id"]
            or sorted(attestation.get("producer_context_ids", [])) != expected_attestation["producer_context_ids"]
            or attestation.get("observed_artifacts") != expected_attestation["observed_artifacts"]
        ):
            raise StudioCoreError(
                "Reader QA attestation does not match the candidate or execution lineage",
                code="READER_ATTESTATION_SCOPE_MISMATCH",
            )
        try:
            attestation_result = self.reader_attestation_verifier(attestation, expected_attestation)
        except Exception as exc:
            raise StudioCoreError(
                "Reader QA 宿主驗章失敗；不回傳驗證器內部資料。",
                code="READER_ATTESTATION_UNVERIFIED",
            ) from exc
        if not isinstance(attestation_result, dict) or attestation_result.get("verified") is not True:
            raise StudioCoreError(
                "Reader QA host attestation is not verified",
                code="READER_ATTESTATION_UNVERIFIED",
            )
        return {
            "release_gate": {
                "path": gate_rel,
                "revision": gate_record["revision"],
                "sha256": gate_record["sha256"],
                "context_id": reader_context,
                "attestation_receipt_id": attestation.get("receipt_id"),
            },
            "editorial_report": {
                "path": editorial_rel,
                "revision": editorial_record["revision"],
                "sha256": editorial_record["sha256"],
                "context_id": editorial["editor_context_id"],
            },
            "canon_snapshot": {"path": canon_rel, "revision": canon_record["revision"]},
        }

    def complete_task(self) -> dict[str, Any]:
        state = self.load(create=False)
        if state["status"] == "ACTIVE" and not self._task_brief_registered(state):
            # 舊版隱式建立的帳本：直接說明它不是已開始的任務，不先請操作者補一份終端交接。
            raise StudioCoreError(TASK_BRIEF_NOT_REGISTERED_MESSAGE, code="TASK_BRIEF_NOT_REGISTERED")
        if state["status"] not in {"READY_TO_COMPLETE", "COMPLETED"}:
            raise StudioCoreError("Task must receive a completed terminal handoff first", code="TASK_NOT_READY_TO_COMPLETE")
        revalidation = self.revalidate(state=state)
        if revalidation["completion_blockers"]:
            issue = revalidation["completion_blockers"][0]
            raise StudioCoreError(issue["message"], code=issue["code"])
        if state["status"] == "COMPLETED":
            return {"idempotent": True, "state_revision": state["state_revision"], "status": "COMPLETED", "completion": state.get("completion")}
        finalization_gate = revalidation["finalization_gate"]

        previous = json.loads(json.dumps(state))
        state["status"] = "COMPLETED"
        state["expected_role"] = None
        state["completion"] = {
            "task_revision": self.task_revision,
            "release_gate": finalization_gate["release_gate"] if finalization_gate else None,
            "editorial_report": finalization_gate["editorial_report"] if finalization_gate else None,
            "recovery_required": self.mode == "finalization",
        }
        state["state_revision"] += 1
        recovery: dict[str, Any] | None = None
        try:
            self._save(state)
            if self.mode == "finalization":
                manifest_path = write_workspace_manifest(self.project_root, self.task_id)
                recovery = verify_workspace_manifest(
                    self.project_root,
                    json.loads(manifest_path.read_text(encoding="utf-8")),
                )
                if not recovery.get("exact"):
                    raise StudioCoreError("Final recovery manifest is not exact", code="RECOVERY_MANIFEST_MISMATCH")
        except Exception:
            self._save(previous)
            try:
                write_workspace_manifest(self.project_root, self.task_id)
            except Exception:
                pass
            raise
        return {
            "idempotent": False,
            "state_revision": state["state_revision"],
            "status": state["status"],
            "completion": state["completion"],
            "recovery_manifest": recovery,
        }

    def resume_plan(self) -> dict[str, Any]:
        state = self.load(create=False)
        revalidation = self.revalidate(state=state)
        return {
            "task_id": self.task_id,
            "primary_mode": self.mode,
            "task_revision": self.task_revision,
            "state_revision": state["state_revision"],
            "status": revalidation["status"],
            "expected_role": state["expected_role"],
            "handoff_tip": state["handoff_tip"],
            "blockers": state.get("blockers", []),
            "artifact_count": len(state.get("artifacts", {})),
            "missing_expected_artifact_kinds": revalidation["missing_expected_artifact_kinds"],
            "missing_expected_artifact_groups": revalidation["missing_expected_artifact_groups"],
            "deliverable_readiness": revalidation["deliverable_readiness"],
            "contract_artifacts": revalidation["contract_artifacts"],
            "author_reserved": revalidation["author_reserved"],
            "completion_blockers": revalidation["completion_blockers"],
            "recovery_manifest": revalidation["recovery_manifest"],
            "artifact_ledger": revalidation["artifact_ledger"],
            "can_resume": revalidation["can_resume"],
            "can_complete": revalidation["can_complete"],
        }

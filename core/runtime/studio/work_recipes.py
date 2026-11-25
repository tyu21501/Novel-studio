#!/usr/bin/env python3
"""Deterministic V2.9 writing-recipe catalog and task-brief binding.

Recipe inputs are references only.  This module never reads manuscript bytes and
never stores prose in the repository or in a task brief; for a re-plan's
prior-contract input it only reads the cited task's ledger record and hashes the
cited contract file to confirm it is the registered version.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from runtime.studio.role_registry import role_contract_binding

from runtime.studio import author_reserved
from runtime.studio.capability_adapters import CAPABILITY_IDS
from runtime.studio.studio_core import (
    ARTIFACT_KINDS,
    CONTRACT_ARTIFACT_MAX_BYTES,
    MODE_EXPECTED_ARTIFACTS,
    PRIMARY_MODES,
    ROLES,
    SEED_TASK_STATE_MAX_BYTES,
    StudioCoreError,
    ValidationResult,
    artifact_kind_owners,
    atomic_write_json,
    check_brief_input_references,
    confined,
    mode_requirement_groups,
    payload_sha256,
    read_contract_bytes,
    refuse_unregistrable_deliverables,
    safe_relative_path,
    validate_external_project_root,
    validate_task_brief,
    workspace_citation,
)


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / ".agents/skills/novel-studio/references/work-recipes.json"
CATALOG_SCHEMA_PATH = ROOT / ".agents/skills/novel-studio/contracts/work-recipe.schema.json"
RECIPE_SCHEMA_VERSION = 1
RECIPE_CATALOG_VERSION = "2.9.0"
RECIPE_AUTHORITY = "workflow-candidate-only"
PERMISSION_KEYS = {
    "read_project",
    "external_research",
    "create_prose",
    "modify_prose",
    "propose_canon",
    "commit_canon",
    "finalize",
}
INPUT_AUTHORITIES = {
    "user-instruction",
    "accepted-prose",
    "project-canon",
    "approved-outline",
    "style-contract",
    "task-contract",
    "external-requirement",
    "candidate-support",
}
OPTIONAL_CAPABILITIES = CAPABILITY_IDS
REFERENCE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\r\n]{1,480}$")
TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
HASH_DRIFT_ERROR = "recipe definition hash drifted"
# Errors that only restate what a recipe update changed; shown only while the bound recipe hash still matches.
HASH_DRIFT_SUPPRESSED_ERRORS = (
    "recipe acceptance criteria were removed",
    "recipe hard constraints were removed",
    "recipe deliverables are missing",
)
PLANNING_RECIPE_ID = "project-planning"
# Optional input of every recipe that assigns the story architect: a re-plan cites the old task's contract here, so the
# existing seeding of brief input_refs (SPEC §2.2) carries its 「作者保留」 memory; every required input keeps its slot.
PRIOR_CONTRACT_INPUT = "prior-contract"
PRIOR_CONTRACT_INVALID = "INVALID_PRIOR_CONTRACT"
PRIOR_CONTRACT_KIND_MISMATCH = "PRIOR_CONTRACT_KIND_MISMATCH"
PRIOR_CONTRACT_RULE = (
    "prior-contract 只接受 project:.studio-work/<舊任務>/<契約檔>：另一個任務帳本已登錄、目前內容與登錄 sha256 相符的 "
    "story-contract、planning-contract 或 spoiler-boundary，且須是本任務登錄的契約種類（作者保留紀錄只在同種契約之間帶入）"
)
# DOCREG-01: where the cited path holds no registered contract, say how to proceed without one.
PRIOR_CONTRACT_OMIT_HINT = "沒有可引用的舊契約時請省略 prior-contract"
# DOCREG-01: the D-20 texts come from the pure brief validator, which cannot read the old task's ledger, so the ledger
# sentence and every citation are conditional (a never-started task has no ledger; an unregistered contract is refused).
LEDGER_KEPT = "舊任務帳本保留可查（僅限已開始、已有帳本的舊任務）"
PRIOR_CONTRACT_KIND_CHANGED = (
    "舊任務契約（prior-contract）{path} 是 {kind}，本任務（{recipe_id}）登錄的是 {kinds}：作者保留紀錄只在同種契約之間帶入，"
    "引用它帶不過任何保留紀錄。請不要引用此檔，改由作者在新契約中把仍未決定的欄位重新標為「作者保留」；舊任務帳本保留可查"
)
# D-20 upgrade guidance: a separate error element next to 'recipe definition hash drifted'. The text is chosen by
# comparing the contract kinds the bound brief delivers with the current recipe's (reservation memory only carries
# within one contract kind), so a carry-over is promised only where citing the old contract can work.
PLANNING_DRIFT_GUIDANCE = (
    "技能配方已更新：此企劃任務簡報綁定舊版配方；企劃查詢、保存與首場交接照常，只有完成此企劃任務需以新任務代號重新規劃。"
    "舊任務帳本已登錄 {contract_path}（或其他同種契約檔）時，以 "
    "`planning-start --task <新任務> --prior-contract project:{contract_path}`（MCP planning_start 的 prior_contract；"
    "登錄的是其他檔名時改引用該檔）引用，新任務登錄 {kind} 時會帶入舊契約的作者保留紀錄；舊任務從未開始（沒有帳本）"
    "或沒有登錄 {kind} 時沒有紀錄可帶入，請不加 --prior-contract，直接以 `planning-start --task <新任務>` 重新規劃。"
    + LEDGER_KEPT
)
PLANNING_KIND_CHANGED_GUIDANCE = (
    "技能配方已更新：此企劃任務簡報綁定舊版配方；企劃查詢、保存與首場交接照常，只有完成此企劃任務需以新任務代號重新規劃"
    "（`planning-start --task <新任務>`）。舊任務交付 {old_kinds}，目前配方改交付 {new_kinds}：作者保留紀錄只在同種契約之間帶入，"
    "舊契約的保留紀錄帶不到新契約，請作者在新契約中把仍未決定的欄位重新標為「作者保留」；" + LEDGER_KEPT
)
PLANNING_REPLAN_GUIDANCE = (
    "技能配方已更新：此企劃任務簡報綁定舊版配方；企劃查詢、保存與首場交接照常，只有完成此企劃任務需以新任務代號重新規劃"
    "（`planning-start --task <新任務>`）；" + LEDGER_KEPT
)
RECIPE_DRIFT_GUIDANCE = (
    "技能配方已更新：此任務簡報綁定舊版 {recipe_id} 配方；已寫入的簡報不可覆寫，請以新的任務代號依目前配方重新規劃，"
    "必要輸入照常各自填入。舊任務帳本已登錄 {contract_path}（或其他同種契約檔）時，另以 "
    "`--input prior-contract=project:{contract_path}`（MCP build_task_brief 的 input_refs 鍵 prior-contract；"
    "登錄的是其他檔名時改引用該檔）引用舊任務的 {kind}，新任務登錄同種契約時會帶入其作者保留紀錄；舊任務從未開始"
    "（沒有帳本）或沒有登錄 {kind} 時沒有紀錄可帶入，請不加 prior-contract 直接重新規劃。" + LEDGER_KEPT
)
RECIPE_KIND_CHANGED_GUIDANCE = (
    "技能配方已更新：此任務簡報綁定舊版 {recipe_id} 配方；已寫入的簡報不可覆寫，請以新的任務代號依目前配方重新規劃。"
    "舊任務交付 {old_kinds}，目前配方改交付 {new_kinds}：作者保留紀錄只在同種契約之間帶入，舊契約的保留紀錄帶不到新契約，"
    "請作者在新契約中把仍未決定的欄位重新標為「作者保留」；" + LEDGER_KEPT
)
RECIPE_REPLAN_GUIDANCE = (
    "技能配方已更新：此任務簡報綁定舊版 {recipe_id} 配方；已寫入的簡報不可覆寫，請以新的任務代號依目前配方重新規劃；"
    + LEDGER_KEPT
)
_CONTRACT_PATH_PLACEHOLDER = ".studio-work/<舊任務>/<契約檔>"


def contract_kinds(deliverables: Any) -> list[str]:
    """The contract kinds (story-contract, planning-contract, spoiler-boundary) of deliverables, in their order."""
    kinds: list[str] = []
    for item in deliverables if isinstance(deliverables, list) else []:
        kind = item.get("kind") if isinstance(item, Mapping) else None
        if isinstance(kind, str) and kind in author_reserved.CONTRACT_KINDS and kind not in kinds:
            kinds.append(kind)
    return kinds


def _kinds_text(kinds: list[str]) -> str:
    return "、".join(kinds) if kinds else "（無契約）"


def _bound_contract_path(payload: Mapping[str, Any], kind: str) -> str:
    """The bound brief's deliverable path of `kind` (the old task's contract), or a placeholder."""
    deliverables = payload.get("deliverables")
    for item in deliverables if isinstance(deliverables, list) else []:
        if not isinstance(item, Mapping) or item.get("kind") != kind:
            continue
        path = item.get("path")
        if isinstance(path, str) and len(path) <= 300 and safe_relative_path(path) \
                and REFERENCE_PATTERN.fullmatch("project:" + path) is not None:
            return path
    return _CONTRACT_PATH_PLACEHOLDER


def recipe_drift_guidance(recipe: Mapping[str, Any], payload: Mapping[str, Any]) -> str:
    """D-20 upgrade guidance for a brief whose recipe hash drifted (shown as its own error element).

    Same contract kind in the bound brief and the current recipe: name the citation (`--input prior-contract=…`, for
    project-planning `planning-start --prior-contract …`). Kind changed (story-contract became planning-contract or
    spoiler-boundary): memory does not cross contract kinds, so the author re-marks undecided fields 「作者保留」.
    """
    recipe_id = str(recipe.get("recipe_id"))
    planning = recipe_id == PLANNING_RECIPE_ID
    current = contract_kinds(recipe.get("deliverables"))
    bound = contract_kinds(payload.get("deliverables") if isinstance(payload, Mapping) else None)
    citable = any(isinstance(item, Mapping) and item.get("input_id") == PRIOR_CONTRACT_INPUT for item in recipe.get("inputs", []))
    shared = [kind for kind in bound if kind in current]
    if current and not shared:
        template = PLANNING_KIND_CHANGED_GUIDANCE if planning else RECIPE_KIND_CHANGED_GUIDANCE
        return template.format(recipe_id=recipe_id, old_kinds=_kinds_text(bound), new_kinds=_kinds_text(current))
    if shared and citable:
        template = PLANNING_DRIFT_GUIDANCE if planning else RECIPE_DRIFT_GUIDANCE
        return template.format(recipe_id=recipe_id, kind=shared[0], contract_path=_bound_contract_path(payload, shared[0]))
    return PLANNING_REPLAN_GUIDANCE if planning else RECIPE_REPLAN_GUIDANCE.format(recipe_id=recipe_id)


def _nonempty_strings(value: Any, *, allow_empty: bool = False) -> bool:
    return (
        isinstance(value, list)
        and (allow_empty or bool(value))
        and all(isinstance(item, str) and bool(item.strip()) for item in value)
    )


def _unique(values: list[Any]) -> bool:
    try:
        return len(values) == len(set(values))
    except TypeError:
        return False


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise StudioCoreError(f"Unable to read recipe catalog {path}: {exc}", code="INVALID_RECIPE_CATALOG") from exc
    if not isinstance(payload, dict):
        raise StudioCoreError("Recipe catalog root must be an object", code="INVALID_RECIPE_CATALOG")
    return payload


def validate_recipe_catalog(payload: dict[str, Any]) -> ValidationResult:
    """Validate catalog semantics without optional third-party schema packages."""
    errors: list[str] = []
    expected_root = {"schema_version", "catalog_version", "authority", "recipes"}
    if set(payload) != expected_root:
        errors.append(f"catalog fields must be exactly {sorted(expected_root)}")
    if payload.get("schema_version") != RECIPE_SCHEMA_VERSION:
        errors.append(f"schema_version must be {RECIPE_SCHEMA_VERSION}")
    if payload.get("catalog_version") != RECIPE_CATALOG_VERSION:
        errors.append(f"catalog_version must be {RECIPE_CATALOG_VERSION}")
    if payload.get("authority") != RECIPE_AUTHORITY:
        errors.append(f"authority must be {RECIPE_AUTHORITY}")

    recipes = payload.get("recipes")
    if not isinstance(recipes, list) or not recipes:
        errors.append("recipes must be a non-empty array")
        recipes = []
    recipe_ids: list[str] = []
    required_recipe_fields = {
        "recipe_id",
        "title_zh_tw",
        "purpose_zh_tw",
        "primary_mode",
        "inputs",
        "permissions",
        "assigned_roles",
        "deliverables",
        "acceptance_criteria",
        "hard_constraints",
        "optional_capabilities",
        "recovery",
    }

    for index, recipe in enumerate(recipes):
        prefix = f"recipes[{index}]"
        if not isinstance(recipe, dict):
            errors.append(f"{prefix} must be an object")
            continue
        if set(recipe) != required_recipe_fields:
            errors.append(f"{prefix} fields must be exactly {sorted(required_recipe_fields)}")
        recipe_id = recipe.get("recipe_id")
        if not isinstance(recipe_id, str) or re.fullmatch(r"[a-z0-9][a-z0-9-]*", recipe_id) is None:
            errors.append(f"{prefix}.recipe_id is invalid")
        else:
            recipe_ids.append(recipe_id)
        for key in ("title_zh_tw", "purpose_zh_tw"):
            if not isinstance(recipe.get(key), str) or not recipe[key].strip():
                errors.append(f"{prefix}.{key} must be non-empty")

        mode = recipe.get("primary_mode")
        if mode not in PRIMARY_MODES:
            errors.append(f"{prefix}.primary_mode is invalid")

        inputs = recipe.get("inputs")
        if not isinstance(inputs, list) or not inputs:
            errors.append(f"{prefix}.inputs must be non-empty")
            inputs = []
        input_ids: list[str] = []
        for input_index, item in enumerate(inputs):
            item_prefix = f"{prefix}.inputs[{input_index}]"
            if not isinstance(item, dict) or set(item) != {"input_id", "required", "authority", "description_zh_tw"}:
                errors.append(f"{item_prefix} has invalid fields")
                continue
            input_id = item.get("input_id")
            if not isinstance(input_id, str) or re.fullmatch(r"[a-z0-9][a-z0-9-]*", input_id) is None:
                errors.append(f"{item_prefix}.input_id is invalid")
            else:
                input_ids.append(input_id)
            if not isinstance(item.get("required"), bool):
                errors.append(f"{item_prefix}.required must be boolean")
            if item.get("authority") not in INPUT_AUTHORITIES:
                errors.append(f"{item_prefix}.authority is invalid")
            if not isinstance(item.get("description_zh_tw"), str) or not item["description_zh_tw"].strip():
                errors.append(f"{item_prefix}.description_zh_tw must be non-empty")
        if not _unique(input_ids):
            errors.append(f"{prefix}.inputs contains duplicate input_id")
        required_user_instruction = any(
            item.get("input_id") == "user-instruction" and item.get("required") is True
            for item in inputs
            if isinstance(item, dict)
        )
        if not required_user_instruction:
            errors.append(f"{prefix} must require user-instruction")

        permissions = recipe.get("permissions")
        if not isinstance(permissions, dict) or set(permissions) != PERMISSION_KEYS:
            errors.append(f"{prefix}.permissions must declare the complete permission set")
            permissions = {}
        elif not all(isinstance(value, bool) for value in permissions.values()):
            errors.append(f"{prefix}.permissions values must be boolean")
        if permissions.get("commit_canon") is not False:
            errors.append(f"{prefix} must not grant commit_canon")

        roles = recipe.get("assigned_roles")
        if not isinstance(roles, list) or not roles:
            errors.append(f"{prefix}.assigned_roles must be non-empty")
            roles = []
        elif roles[0] != "director" or not _unique(roles) or set(roles) - ROLES:
            errors.append(f"{prefix}.assigned_roles must be unique, valid, and begin with director")

        deliverables = recipe.get("deliverables")
        if not isinstance(deliverables, list) or not deliverables:
            errors.append(f"{prefix}.deliverables must be non-empty")
            deliverables = []
        required_kinds: set[str] = set()
        paths: list[str] = []
        for deliverable_index, item in enumerate(deliverables):
            item_prefix = f"{prefix}.deliverables[{deliverable_index}]"
            if not isinstance(item, dict) or set(item) != {"path_template", "kind", "owner_role", "required"}:
                errors.append(f"{item_prefix} has invalid fields")
                continue
            path_template = item.get("path_template")
            expanded = path_template.replace("{task_id}", "TASK") if isinstance(path_template, str) else ""
            if not expanded.startswith(".studio-work/TASK/") or not safe_relative_path(expanded):
                errors.append(f"{item_prefix}.path_template is unsafe")
            else:
                paths.append(path_template)
            kind = item.get("kind")
            owner = item.get("owner_role")
            if kind not in ARTIFACT_KINDS:
                errors.append(f"{item_prefix}.kind is invalid")
            owners = artifact_kind_owners(kind) if isinstance(kind, str) else None
            if owner not in ROLES:
                errors.append(f"{item_prefix}.owner_role is invalid")
            elif owners is not None and owner not in owners:
                errors.append(f"{item_prefix}.owner_role cannot own {kind}")
            if not isinstance(item.get("required"), bool):
                errors.append(f"{item_prefix}.required must be boolean")
            elif item["required"] and isinstance(kind, str):
                required_kinds.add(kind)
        if not _unique(paths):
            errors.append(f"{prefix}.deliverables contains duplicate path_template")
        if mode in MODE_EXPECTED_ARTIFACTS:
            # Each lifecycle group must be covered by a required deliverable of exactly one kind of the group, so a
            # recipe may not require both a story contract and a spoiler boundary. Which kind a recipe uses is not
            # checked here: swapping a scene recipe's story contract for a spoiler boundary passes this validator, and
            # only the pinned recipe-to-contract mapping test (test_planning_contracts) catches it.
            groups = [group for group in mode_requirement_groups(mode) if group != ("task-brief",)]
            missing_groups = sorted(" or ".join(group) for group in groups if not required_kinds.intersection(group))
            if missing_groups:
                errors.append(f"{prefix} lacks required lifecycle artifacts: {missing_groups}")
            doubled_groups = sorted(" or ".join(group) for group in groups if len(required_kinds.intersection(group)) > 1)
            if doubled_groups:
                errors.append(f"{prefix} requires more than one kind of one lifecycle group: {doubled_groups}")

        if not _nonempty_strings(recipe.get("acceptance_criteria")):
            errors.append(f"{prefix}.acceptance_criteria must be non-empty strings")
        if not _nonempty_strings(recipe.get("hard_constraints")):
            errors.append(f"{prefix}.hard_constraints must be non-empty strings")
        capabilities = recipe.get("optional_capabilities")
        if not isinstance(capabilities, list) or not _unique(capabilities) or set(capabilities) - OPTIONAL_CAPABILITIES:
            errors.append(f"{prefix}.optional_capabilities is invalid")

        recovery = recipe.get("recovery")
        if not isinstance(recovery, dict) or set(recovery) != {"checkpoint_required", "snapshot_required"}:
            errors.append(f"{prefix}.recovery must declare both booleans")
            recovery = {}
        elif not all(isinstance(value, bool) for value in recovery.values()):
            errors.append(f"{prefix}.recovery values must be boolean")

        if mode == "developmental-review" and permissions.get("modify_prose"):
            errors.append(f"{prefix} developmental-review cannot modify prose")
        if mode == "line-copy-edit" and ("editor" not in roles or not permissions.get("modify_prose")):
            errors.append(f"{prefix} line-copy-edit requires editor and modify_prose")
        if mode == "drafting" and "scene-writer" in roles and not permissions.get("create_prose"):
            errors.append(f"{prefix} drafting with scene-writer requires create_prose")
        if mode == "finalization" and (
            "canon-steward" not in roles
            or "reader-qa" not in roles
            or permissions.get("finalize") is not True
            or recovery.get("snapshot_required") is not True
        ):
            errors.append(f"{prefix} finalization gate is incomplete")

    if not _unique(recipe_ids):
        errors.append("recipe_id values must be unique")
    return ValidationResult(not errors, tuple(errors))


def load_recipe_catalog(path: Path = CATALOG_PATH) -> dict[str, Any]:
    payload = _read_json(path)
    result = validate_recipe_catalog(payload)
    if not result.ok:
        raise StudioCoreError("; ".join(result.errors), code="INVALID_RECIPE_CATALOG")
    return payload


def recipe_fingerprint(recipe: dict[str, Any]) -> str:
    return payload_sha256(recipe)


def get_recipe(recipe_id: str, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    active = catalog or load_recipe_catalog()
    for recipe in active["recipes"]:
        if recipe.get("recipe_id") == recipe_id:
            return copy.deepcopy(recipe)
    raise StudioCoreError(f"Unknown work recipe: {recipe_id}", code="UNKNOWN_WORK_RECIPE")


def recipe_summaries(catalog: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    active = catalog or load_recipe_catalog()
    return [
        {
            "recipe_id": recipe["recipe_id"],
            "title_zh_tw": recipe["title_zh_tw"],
            "primary_mode": recipe["primary_mode"],
            "required_inputs": [item["input_id"] for item in recipe["inputs"] if item["required"]],
            "optional_capabilities": list(recipe["optional_capabilities"]),
        }
        for recipe in active["recipes"]
    ]


def _normalize_input_refs(recipe: dict[str, Any], input_refs: Mapping[str, str]) -> list[dict[str, Any]]:
    declared = {item["input_id"]: item for item in recipe["inputs"]}
    unknown = sorted(set(input_refs) - set(declared))
    if unknown:
        raise StudioCoreError(f"Unknown input references for recipe {recipe['recipe_id']}: {unknown}", code="UNKNOWN_RECIPE_INPUT")
    missing = sorted(
        item["input_id"]
        for item in recipe["inputs"]
        if item["required"] and item["input_id"] not in input_refs
    )
    if missing:
        raise StudioCoreError(f"Missing required input references: {missing}", code="MISSING_RECIPE_INPUT")
    normalized: list[dict[str, Any]] = []
    for item in recipe["inputs"]:
        if item["input_id"] not in input_refs:
            continue
        reference = input_refs[item["input_id"]]
        if not isinstance(reference, str) or REFERENCE_PATTERN.fullmatch(reference) is None:
            raise StudioCoreError(
                f"Input {item['input_id']} must be a bounded scheme:reference without newlines",
                code="INVALID_RECIPE_INPUT_REFERENCE",
            )
        normalized.append(
            {
                "input_id": item["input_id"],
                "reference": reference,
                "authority": item["authority"],
                "required": item["required"],
            }
        )
    return normalized


def build_task_brief(
    recipe_id: str,
    *,
    task_id: str,
    task_revision: str,
    input_refs: Mapping[str, str],
    project_revision: str | None,
    style_revision: str | None,
    canon_revision: str | None = None,
    story_revision: str | None = None,
    hard_constraints: list[str] | None = None,
    soft_constraints: list[str] | None = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    active = catalog or load_recipe_catalog()
    recipe = get_recipe(recipe_id, active)
    if not isinstance(task_id, str) or TASK_ID_PATTERN.fullmatch(task_id) is None:
        raise StudioCoreError("task_id must be portable and contain only letters, digits, dot, underscore, or hyphen", code="INVALID_TASK_ID")
    if not isinstance(task_revision, str) or not task_revision.strip():
        raise StudioCoreError("task_revision is required", code="INVALID_TASK_REVISION")
    for name, value in (("project_revision", project_revision), ("style_revision", style_revision), ("canon_revision", canon_revision), ("story_revision", story_revision)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise StudioCoreError(f"{name} must be null or a non-empty string", code="INVALID_CONTRACT_REVISION")
    extra_hard = hard_constraints or []
    extra_soft = soft_constraints or []
    if not _nonempty_strings(extra_hard, allow_empty=True) or not _nonempty_strings(extra_soft, allow_empty=True):
        raise StudioCoreError("Additional constraints must be arrays of non-empty strings", code="INVALID_TASK_CONSTRAINT")

    deliverables = [
        {
            "path": item["path_template"].replace("{task_id}", task_id),
            "kind": item["kind"],
        }
        for item in recipe["deliverables"]
        if item["required"]
    ]
    brief = {
        "schema_version": 1,
        "task_id": task_id,
        "primary_mode": recipe["primary_mode"],
        "recipe": {
            "recipe_id": recipe["recipe_id"],
            "catalog_version": active["catalog_version"],
            "recipe_sha256": recipe_fingerprint(recipe),
        },
        "input_refs": _normalize_input_refs(recipe, input_refs),
        "contract_revisions": {
            "project": project_revision,
            "task": task_revision,
            "style": style_revision,
            "canon_snapshot": canon_revision,
            "story": story_revision,
        },
        "permissions": copy.deepcopy(recipe["permissions"]),
        "assigned_roles": list(recipe["assigned_roles"]),
        "role_contract": role_contract_binding(list(recipe["assigned_roles"])),
        "deliverables": deliverables,
        "acceptance_criteria": list(recipe["acceptance_criteria"]),
        "constraints": {
            "hard": [*recipe["hard_constraints"], *extra_hard],
            "soft": list(extra_soft),
        },
        "recovery": copy.deepcopy(recipe["recovery"]),
    }
    result = validate_task_brief(brief)
    if not result.ok:
        raise StudioCoreError("; ".join(result.errors), code="INVALID_RECIPE_TASK_BRIEF")
    binding = validate_recipe_bound_task_brief(brief, active)
    if not binding.ok:
        raise StudioCoreError("; ".join(binding.errors), code="INVALID_RECIPE_BINDING")
    return brief


def validate_recipe_bound_task_brief(
    payload: dict[str, Any], catalog: dict[str, Any] | None = None
) -> ValidationResult:
    """Validate an optional recipe binding; legacy unbound task briefs remain valid."""
    recipe_binding = payload.get("recipe")
    input_refs = payload.get("input_refs")
    if recipe_binding is None and input_refs is None:
        return ValidationResult(True, ())
    errors: list[str] = []
    if not isinstance(recipe_binding, dict) or set(recipe_binding) != {"recipe_id", "catalog_version", "recipe_sha256"}:
        return ValidationResult(False, ("recipe binding has invalid fields",))
    try:
        active = catalog or load_recipe_catalog()
        recipe = get_recipe(recipe_binding.get("recipe_id"), active)
    except StudioCoreError as exc:
        return ValidationResult(False, (str(exc),))
    if recipe_binding.get("catalog_version") != active.get("catalog_version"):
        errors.append("recipe catalog version drifted")
    hash_drifted = recipe_binding.get("recipe_sha256") != recipe_fingerprint(recipe)
    if hash_drifted:
        errors.append(HASH_DRIFT_ERROR)
        errors.append(recipe_drift_guidance(recipe, payload))
    if payload.get("primary_mode") != recipe["primary_mode"]:
        errors.append("task primary_mode differs from bound recipe")
    if payload.get("permissions") != recipe["permissions"]:
        errors.append("task permissions differ from bound recipe")
    if payload.get("assigned_roles") != recipe["assigned_roles"]:
        errors.append("task role chain differs from bound recipe")
    if payload.get("recovery") != recipe["recovery"]:
        errors.append("task recovery policy differs from bound recipe")

    if not isinstance(input_refs, list):
        errors.append("input_refs must be an array for a recipe-bound task")
        input_refs = []
    normalized_map: dict[str, str] = {}
    seen_inputs: set[str] = set()
    declared = {item["input_id"]: item for item in recipe["inputs"]}
    for index, item in enumerate(input_refs):
        if not isinstance(item, dict) or set(item) != {"input_id", "reference", "authority", "required"}:
            errors.append(f"input_refs[{index}] has invalid fields")
            continue
        input_id = item.get("input_id")
        if input_id in seen_inputs:
            errors.append(f"duplicate input reference: {input_id}")
            continue
        seen_inputs.add(input_id)
        declaration = declared.get(input_id)
        if declaration is None:
            errors.append(f"unknown input reference: {input_id}")
            continue
        if item.get("authority") != declaration["authority"] or item.get("required") is not declaration["required"]:
            errors.append(f"input reference metadata drifted: {input_id}")
        reference = item.get("reference")
        if not isinstance(reference, str) or REFERENCE_PATTERN.fullmatch(reference) is None:
            errors.append(f"input reference is invalid: {input_id}")
        else:
            normalized_map[input_id] = reference
    missing_inputs = sorted(
        input_id for input_id, declaration in declared.items() if declaration["required"] and input_id not in normalized_map
    )
    if missing_inputs:
        errors.append(f"required recipe inputs are missing: {missing_inputs}")

    actual_deliverables = {
        (item.get("path"), item.get("kind"))
        for item in payload.get("deliverables", [])
        if isinstance(item, dict)
    }
    expected_deliverables = {
        (item["path_template"].replace("{task_id}", payload.get("task_id", "")), item["kind"])
        for item in recipe["deliverables"]
        if item["required"]
    }
    missing_deliverables = sorted(expected_deliverables - actual_deliverables)
    if missing_deliverables:
        errors.append(f"recipe deliverables are missing: {missing_deliverables}")
    missing_acceptance = [
        criterion for criterion in recipe["acceptance_criteria"] if criterion not in payload.get("acceptance_criteria", [])
    ]
    if missing_acceptance:
        errors.append("recipe acceptance criteria were removed")
    missing_constraints = [
        constraint for constraint in recipe["hard_constraints"] if constraint not in payload.get("constraints", {}).get("hard", [])
    ]
    if missing_constraints:
        errors.append("recipe hard constraints were removed")
    if hash_drifted:
        # A recipe update changes deliverables, criteria and constraints together; the drift guidance covers them.
        errors = [error for error in errors if not error.startswith(HASH_DRIFT_SUPPRESSED_ERRORS)]
    return ValidationResult(not errors, tuple(errors))


def prior_contract_reference(brief: Any) -> str | None:
    """The reference of the brief's prior-contract input, or None when the brief has none."""
    items = brief.get("input_refs") if isinstance(brief, Mapping) else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping) and item.get("input_id") == PRIOR_CONTRACT_INPUT:
            reference = item.get("reference")
            return reference if isinstance(reference, str) else ""
    return None


def _prior_refusal(message: str, code: str = PRIOR_CONTRACT_INVALID) -> StudioCoreError:
    return StudioCoreError(message, code=code)


def _shown(value: str, limit: int = 200) -> str:
    return value if len(value) <= limit else value[:limit] + "…"


def _prior_task_state(root: Path, task: str, reference: str) -> dict[str, Any]:
    """The cited task's task-state.json (bounded read); every problem refuses the citation."""
    shown = _shown(reference)
    try:
        path = confined(root, f".studio-work/{task}/task-state.json")
        if not path.exists() and not path.is_symlink():
            raise _prior_refusal(f"舊任務 {_shown(task, 80)} 沒有任務帳本，無法確認引用的檔案已登錄為契約：{shown}；"
                                 f"{PRIOR_CONTRACT_RULE}；{PRIOR_CONTRACT_OMIT_HINT}")
        if path.is_symlink() or not path.is_file():
            raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本不是一般檔案，無法核對引用的契約：{shown}")
        with path.open("rb") as stream:
            raw = stream.read(SEED_TASK_STATE_MAX_BYTES + 1)
    except StudioCoreError as exc:
        if exc.code == PRIOR_CONTRACT_INVALID:
            raise
        raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本路徑無效，無法核對引用的契約：{shown}") from exc
    except OSError as exc:
        raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本無法讀取（{type(exc).__name__}），無法核對引用的契約：{shown}") from exc
    if len(raw) > SEED_TASK_STATE_MAX_BYTES:
        raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本超過讀取上限，無法核對引用的契約：{shown}")
    try:
        state = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本不是可解析的 JSON，無法核對引用的契約：{shown}") from exc
    if not isinstance(state, dict):
        raise _prior_refusal(f"舊任務 {_shown(task, 80)} 的帳本根節點不是物件，無法核對引用的契約：{shown}")
    return state


def _prior_file_sha256(root: Path, relative: str) -> str | None:
    """sha256 of a regular, non-symlink project file within the contract cap; None when it cannot be verified."""
    try:
        path = confined(root, relative)
        if path.is_symlink() or not path.is_file():
            return None
        raw = read_contract_bytes(path)
    except (OSError, StudioCoreError):
        return None
    if len(raw) > CONTRACT_ARTIFACT_MAX_BYTES:
        return None
    return hashlib.sha256(raw).hexdigest()


def check_prior_contract(project_root: Path, brief: Mapping[str, Any]) -> dict[str, Any] | None:
    """Validate the re-plan citation in the brief's prior-contract input; None when the brief has no such input.

    The reference must name a file in ANOTHER task's workspace (studio_core.workspace_citation, the spelling rules the
    reservation seeding uses) that the other task's ledger registered as story-contract, planning-contract or
    spoiler-boundary, whose current bytes still match the registered sha256 (an @pin must prefix it), and whose kind is
    a contract kind this recipe's deliverables register: 「作者保留」 memory only carries within one contract kind
    (SPEC §2.2), and the existing seeding of brief input_refs then carries that record's memory. Fails closed with
    StudioCoreError; called when a brief is written (write_task_brief) and when a task starts from it (start_task).
    """
    reference = prior_contract_reference(brief)
    if reference is None:
        return None
    root = Path(project_root).resolve()
    shown = _shown(reference)
    target = workspace_citation(root, reference) if reference else None
    if target is None:
        raise _prior_refusal(f"舊任務契約（prior-contract）不是任務工作區內的契約檔：{shown}；{PRIOR_CONTRACT_RULE}")
    normalized, other, _fragment, pin = target
    if other == brief.get("task_id"):
        raise _prior_refusal(
            f"舊任務契約（prior-contract）必須是另一個任務的契約，不能引用本任務自己的檔案：{shown}；{PRIOR_CONTRACT_RULE}")
    state = _prior_task_state(root, other, reference)
    artifacts = state.get("artifacts")
    container = artifacts.get(normalized) if isinstance(artifacts, dict) else None
    record = container.get("current") if isinstance(container, dict) else None
    if not isinstance(record, dict):
        raise _prior_refusal(f"舊任務 {_shown(other, 80)} 的帳本沒有登錄 {_shown(normalized)}；{PRIOR_CONTRACT_RULE}；"
                             f"{PRIOR_CONTRACT_OMIT_HINT}")
    kind = record.get("kind")
    if not isinstance(kind, str) or kind not in author_reserved.CONTRACT_KINDS:
        raise _prior_refusal(
            f"{_shown(normalized)} 在舊任務 {_shown(other, 80)} 登錄為 {_shown(str(kind), 40)}，不是契約；{PRIOR_CONTRACT_RULE}；"
            f"{PRIOR_CONTRACT_OMIT_HINT}")
    binding = brief.get("recipe")
    recipe_id = binding.get("recipe_id") if isinstance(binding, Mapping) else None
    deliverables = get_recipe(recipe_id)["deliverables"] if isinstance(recipe_id, str) else brief.get("deliverables")
    kinds = contract_kinds(deliverables)
    if kind not in kinds:
        raise _prior_refusal(
            PRIOR_CONTRACT_KIND_CHANGED.format(path=_shown(normalized), kind=kind, recipe_id=_shown(str(recipe_id), 80),
                                               kinds=_kinds_text(kinds)),
            PRIOR_CONTRACT_KIND_MISMATCH,
        )
    recorded = record.get("sha256")
    if not isinstance(recorded, str) or _prior_file_sha256(root, normalized) != recorded.casefold():
        raise _prior_refusal(
            f"{_shown(normalized)} 目前內容與舊任務 {_shown(other, 80)} 帳本登錄的 sha256 不符（已漂移、缺檔或不是一般檔案）；"
            "請先恢復該檔，或在舊任務重新登錄後再引用")
    if pin is not None and not recorded.casefold().startswith(pin):
        raise _prior_refusal(
            f"引用的版本 @{pin} 不是舊任務 {_shown(other, 80)} 目前登錄的 {_shown(normalized)}；請引用目前登錄的版本，或去掉 @ 版本")
    return {"reference": reference, "path": normalized, "task": other, "kind": kind, "sha256": recorded.casefold()}


def write_task_brief(project_root: Path, brief: dict[str, Any]) -> dict[str, Any]:
    """Publish a recipe-bound task brief to an external project without clobbering."""
    root = validate_external_project_root(project_root)
    result = validate_task_brief(brief)
    binding = validate_recipe_bound_task_brief(brief)
    if not result.ok or not binding.ok:
        raise StudioCoreError("; ".join((*result.errors, *binding.errors)), code="INVALID_RECIPE_TASK_BRIEF")
    # SPEC §2.4: refuse input references to sources the author excluded before anything is written.
    check_brief_input_references(root, brief, use="task-brief input_refs (write_task_brief)")
    destination = root / ".studio-work" / brief["task_id"] / "task-brief.json"
    desired = json.dumps(brief, ensure_ascii=False, indent=2) + "\n"
    if destination.exists():
        try:
            current = destination.read_text(encoding="utf-8")
        except Exception as exc:
            raise StudioCoreError(f"Existing task brief is unreadable: {exc}", code="TASK_BRIEF_CONFLICT") from exc
        if current == desired:
            return {"path": destination.relative_to(root).as_posix(), "idempotent": True}
        raise StudioCoreError("Task brief already exists with different bytes", code="TASK_BRIEF_CONFLICT")
    # A deliverable record-artifact always refuses is rejected before a new brief is written: a published brief is
    # never replaced, so start-task's own refusal would otherwise leave the task name unusable. A byte-identical
    # replay of an earlier brief stays idempotent above.
    refuse_unregistrable_deliverables(brief["task_id"], brief["primary_mode"], brief)
    # A re-plan's prior contract is checked when the brief is created; a written brief (and its citation) never changes.
    check_prior_contract(root, brief)
    atomic_write_json(destination, brief)
    return {"path": destination.relative_to(root).as_posix(), "idempotent": False}

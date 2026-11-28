#!/usr/bin/env python3
"""Typed local tool facade over the deterministic Studio core."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import Any, Callable
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.studio.studio_core import StudioCoreError  # noqa: E402
from runtime.studio.application import StudioApplication, read_json  # noqa: E402
from runtime.studio.reader_trust import verifier_from_environment  # noqa: E402
from runtime.mcp.tool_contracts import ToolArgumentError, validate_tool_arguments  # noqa: E402

APPLICATION = StudioApplication(reader_attestation_verifier=verifier_from_environment())


class ToolApiError(RuntimeError):
    """Safe, user-correctable MCP tool failure."""


def _load_novel_agents() -> Any:
    path = ROOT / ".agents" / "skills" / "novel-studio" / "scripts" / "novel_agents.py"
    spec = importlib.util.spec_from_file_location("novel_studio_project_tools", path)
    if spec is None or spec.loader is None:
        raise ToolApiError(f"unable to load project tools: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def envelope(data: Any, *, status: str = "ok", warnings: list[str] | None = None, receipts: list[Any] | None = None) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "request_id": str(uuid4()),
        "status": status,
        "data": data,
        "receipts": receipts or [],
        "warnings": warnings or [],
    }


def _identity(arguments: dict[str, Any]) -> tuple[Path, str, str, str]:
    required = ("project", "task", "mode", "task_revision")
    missing = [key for key in required if not isinstance(arguments.get(key), str) or not arguments[key]]
    if missing:
        raise ToolApiError(f"missing required arguments: {missing}")
    return Path(arguments["project"]), arguments["task"], arguments["mode"], arguments["task_revision"]


def system_check(_: dict[str, Any]) -> dict[str, Any]:
    module = _load_novel_agents()
    return envelope(module.system_check())


def list_recipes(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.list_recipes(arguments.get("scope", "writing")))


def build_research_task(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.build_research_task(arguments["recipe"], task_id=arguments["task"], revision=arguments["task_revision"], input_refs=arguments["input_refs"])
    return envelope({"research_task": result}, warnings=result["warnings"])


def init_research_workspace(arguments: dict) -> dict:
    return envelope({"workspace": APPLICATION.init_research_workspace(Path(arguments["workspace"]))})


def start_research_task(arguments: dict) -> dict:
    result = APPLICATION.start_research_task(Path(arguments["workspace"]), arguments["task"],
        Path(arguments["contract"]), Path(arguments["sources"]), arguments["idempotency_key"])
    return envelope(result, receipts=[result["receipt"]])


def get_research_task(arguments: dict) -> dict:
    result = APPLICATION.get_research_task(Path(arguments["workspace"]), arguments["task"])
    return envelope(result, status="blocked" if result["status"] == "BLOCKED" else "ok")


def research_operation(action: str, arguments: dict) -> dict:
    result = APPLICATION.research_operation(Path(arguments["workspace"]), arguments["task"], action,
        arguments["idempotency_key"], arguments["expected_revision"])
    return envelope(result, status="blocked" if result["status"] == "BLOCKED" else "ok", receipts=[result["receipt"]])


def authorize_research_commit(arguments: dict) -> dict:
    result = APPLICATION.authorize_research_commit(Path(arguments["workspace"]), arguments["task"],
        Path(arguments["bundle"]), arguments["expected_manifest_sha256"], arguments["idempotency_key"], arguments["expected_revision"])
    return envelope(result, status="blocked" if result["status"] == "BLOCKED" else "ok", receipts=[result["receipt"]])


def list_roles(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.list_roles(arguments.get("group", "all")))


def show_role(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.show_role(arguments["role"]))


def show_recipe(arguments: dict[str, Any]) -> dict[str, Any]:
    recipe_id = arguments.get("recipe")
    if not isinstance(recipe_id, str) or not recipe_id:
        raise ToolApiError("recipe is required")
    return envelope(APPLICATION.show_recipe(recipe_id))


def route_task(arguments: dict[str, Any]) -> dict[str, Any]:
    mode = arguments.get("mode")
    task = arguments.get("task")
    if not isinstance(mode, str) or not mode:
        raise ToolApiError("mode is required")
    if task is not None and not isinstance(task, str):
        raise ToolApiError("task must be a string")
    module = _load_novel_agents()
    return envelope(module.route_task(mode, task))


def build_brief(arguments: dict[str, Any]) -> dict[str, Any]:
    required = ("recipe", "task", "task_revision", "input_refs")
    missing = [key for key in required if key not in arguments]
    if missing:
        raise ToolApiError(f"missing required arguments: {missing}")
    if not isinstance(arguments["input_refs"], dict):
        raise ToolApiError("input_refs must be an object of input-id to reference")
    brief = APPLICATION.build_task_brief(
        arguments["recipe"],
        task_id=arguments["task"],
        task_revision=arguments["task_revision"],
        input_refs=arguments["input_refs"],
        project_revision=arguments.get("project_revision"),
        style_revision=arguments.get("style_revision"),
        canon_revision=arguments.get("canon_revision"),
        story_revision=arguments.get("story_revision"),
        hard_constraints=arguments.get("hard_constraints", []),
        soft_constraints=arguments.get("soft_constraints", []),
    )
    return envelope({"task_brief": brief})


def project_status(arguments: dict[str, Any]) -> dict[str, Any]:
    project = arguments.get("project")
    if not isinstance(project, str) or not project:
        raise ToolApiError("project is required")
    module = _load_novel_agents()
    # Each load has its own CommandFailure class, so catch this module's (R-07); never kill the stdio server.
    try:
        return envelope(module.project_status(project))
    except module.CommandFailure as exc:
        raise ToolApiError(str(exc)) from exc


AUTHOR_SOURCE_ARGUMENTS = ("setting_master", "tabs", "excluded", "exclude_reason", "round_size", "status_notes")
CONSENTED_WRITE_ARGUMENTS = ("write", "consent_ref", "expected_plan_sha256")


def _project_tool_envelope(result: dict[str, Any]) -> dict[str, Any]:
    status = "ok" if result.get("ok") else "blocked"
    return envelope(result, status=status, warnings=[*result.get("warnings", []), *result.get("errors", [])])


def project_adopt(arguments: dict[str, Any]) -> dict[str, Any]:
    """Host-level adopt (dry run unless write=true); not exposed to hosted models through the workbench."""
    project = arguments.get("project")
    if not isinstance(project, str) or not project:
        raise ToolApiError("project is required")
    module = _load_novel_agents()
    options = {key: arguments[key] for key in ("title", "language", "project_id", *AUTHOR_SOURCE_ARGUMENTS,
                                               "existing_folders", "resume_cleanup", *CONSENTED_WRITE_ARGUMENTS)
               if key in arguments}
    try:
        return _project_tool_envelope(module.adopt_project(project, **options))
    except module.CommandFailure as exc:
        raise ToolApiError(str(exc)) from exc


def project_author_sources(arguments: dict[str, Any]) -> dict[str, Any]:
    project = arguments.get("project")
    if not isinstance(project, str) or not project:
        raise ToolApiError("project is required")
    module = _load_novel_agents()
    options = {key: arguments[key] for key in (*AUTHOR_SOURCE_ARGUMENTS, *CONSENTED_WRITE_ARGUMENTS) if key in arguments}
    try:
        return _project_tool_envelope(module.update_author_sources(project, **options))
    except module.CommandFailure as exc:
        raise ToolApiError(str(exc)) from exc


def _project_argument(arguments: dict[str, Any]) -> Path:
    project = arguments.get("project")
    if not isinstance(project, str) or not project:
        raise ToolApiError("project is required")
    return Path(project)


def setting_scan(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.setting_scan(_project_argument(arguments))
    return envelope(result, warnings=[issue["message"] for issue in result["issues"] if issue["severity"] == "error"])


def setting_register(arguments: dict[str, Any]) -> dict[str, Any]:
    """Host-level registry write (dry run unless write=true); bounds are checked by setting_registry before any read."""
    result = APPLICATION.setting_register(
        _project_argument(arguments), round_label=arguments.get("round"), keys=arguments.get("keys"),
        baseline=arguments.get("baseline", False), acknowledge=arguments.get("acknowledge"),
        write=arguments.get("write", False), source_ref=arguments.get("source_ref"), reason=arguments.get("reason"),
        expected_plan_sha256=arguments.get("expected_plan_sha256"),
    )
    warnings = ["預覽模式：沒有寫入任何檔案"] if result.get("mode") == "dry-run" else []
    warnings.extend(result.get("write_warnings", []))
    receipts = [{"type": "setting-registration", "path": result["receipt_path"], "sha256": result["receipt_sha256"]}] if result.get("written") else []
    return envelope(result, warnings=warnings, receipts=receipts)


def setting_history(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.setting_history(_project_argument(arguments), arguments.get("key")))


def setting_search(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.setting_search(
        _project_argument(arguments), text=arguments.get("text"), tab=arguments.get("tab"), status=arguments.get("status"),
        round_label=arguments.get("round"), similar_to=arguments.get("similar_to"),
        include_registered=arguments.get("include_registered", False)))


def start_task(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.start_task(
        Path(arguments["project"]), Path(arguments["task_brief"]), context_id=arguments.get("context_id"),
    )
    return envelope(result, receipts=[{"type": "task-state", "path": result["state_path"]}])


def pause_task(arguments: dict[str, Any]) -> dict[str, Any]:
    project, task, mode, revision = _identity(arguments)
    reason = arguments.get("reason")
    if not isinstance(reason, str) or not reason:
        raise ToolApiError("reason is required")
    return envelope(APPLICATION.pause_task(project, task, mode, revision, reason))


def resume_task(arguments: dict[str, Any]) -> dict[str, Any]:
    project, task, mode, revision = _identity(arguments)
    return envelope(APPLICATION.resume_task(project, task, mode, revision))


def resume_plan(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.resume_plan(*_identity(arguments)))


def revalidate_task(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.revalidate_task(*_identity(arguments))
    return envelope(result, status="ok" if result["artifact_ledger"]["ok"] else "blocked")


def record_artifact(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.record_artifact(
        *_identity(arguments), arguments["path"], kind=arguments["kind"],
        role=arguments["role"], revision=arguments["revision"], context_id=arguments.get("context_id"),
    )
    return envelope(result)


def snapshot(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.snapshot(Path(arguments["project"]), arguments["task"], write=arguments.get("write", False)))


def verify_recovery(arguments: dict[str, Any]) -> dict[str, Any]:
    manifest = Path(arguments["manifest"]) if "manifest" in arguments else None
    result = APPLICATION.verify_recovery(Path(arguments["project"]), arguments["task"], manifest)
    return envelope(result, status="ok" if result["ok"] else "blocked")


def register_handoff(arguments: dict[str, Any]) -> dict[str, Any]:
    project, task, mode, revision = _identity(arguments)
    handoff_path = arguments.get("handoff")
    if not isinstance(handoff_path, str) or not handoff_path:
        raise ToolApiError("handoff is required")
    return envelope(APPLICATION.register_handoff(project, task, mode, revision, Path(handoff_path)))


def complete_task(arguments: dict[str, Any]) -> dict[str, Any]:
    project, task, mode, revision = _identity(arguments)
    result = APPLICATION.complete_task(project, task, mode, revision)
    return envelope(result, warnings=["finalization still requires a host-verifiable independent Reader QA receipt"])


def validate_artifact(arguments: dict[str, Any]) -> dict[str, Any]:
    kind, path = arguments["kind"], arguments["path"]
    result = APPLICATION.validate_artifact(kind, Path(path))
    return envelope({"ok": result.ok, "kind": kind, "path": str(Path(path).resolve()), "errors": list(result.errors)}, status="ok" if result.ok else "blocked")


def research_query(arguments: dict[str, Any]) -> dict[str, Any]:
    view_path = ROOT / ".agents" / "research" / "reports" / "UNIFIED_RESEARCH_VIEW.json"
    if not view_path.is_file():
        return envelope(None, status="unavailable", warnings=["optional derived research pack is not installed"])
    view = read_json(view_path)
    selectors = {
        "work_id": ("works", "work_id"),
        "source_id": ("drive_sources", "source_id"),
        "task_id": ("analysis_tasks", "task_id"),
        "rule_id": ("knowledge_claims", "rule_id"),
    }
    chosen = [(key, value) for key, value in arguments.items() if key in selectors and isinstance(value, str) and value]
    if len(chosen) > 1:
        raise ToolApiError("provide at most one research selector")
    if not chosen:
        summary = view.get("summary") or view.get("counts") or {
            key: len(value) for key, value in view.items() if isinstance(value, list)
        }
        return envelope({"summary": summary, "source": ".agents/research/reports/UNIFIED_RESEARCH_VIEW.json"})
    selector, expected = chosen[0]
    collection, field = selectors[selector]
    rows = view.get(collection, [])
    if not isinstance(rows, list):
        rows = []
    matches = [row for row in rows if isinstance(row, dict) and row.get(field) == expected]
    return envelope({"selector": selector, "value": expected, "matches": matches, "match_count": len(matches)})


def prepare_exchange(arguments: dict[str, Any]) -> dict[str, Any]:
    packet = APPLICATION.prepare_exchange(*_identity(arguments), arguments["exchange_id"],
                                          arguments["operation"], Path(arguments["arguments"]))
    return envelope({"packet": packet})


def apply_exchange(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.apply_exchange(Path(arguments["project"]), Path(arguments["request"]))
    return envelope(result, receipts=[result["receipt"]], warnings=["收據只證明本機帳本操作；不代表獨立 Reader QA 或模型執行。"])


def verify_reader(arguments: dict[str, Any]) -> dict[str, Any]:
    return envelope(APPLICATION.verify_reader(*_identity(arguments)))


def export_final(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.export_final(*_identity(arguments), arguments["export_id"])
    return envelope(result, receipts=[result["receipt"]])


def planning_start(arguments: dict) -> dict:
    result = APPLICATION.start_planning(Path(arguments["project"]), task=arguments.get("task", "PLAN"),
        title=arguments.get("title", "未命名企劃"), language=arguments.get("language", "zh-Hant-TW"), source_ref=arguments["source_ref"],
        prior_contract=arguments.get("prior_contract"))
    return envelope(result, warnings=list(result.get("warnings", [])))


def planning_status(arguments: dict) -> dict:
    return envelope(APPLICATION.planning_status(Path(arguments["project"]), arguments.get("task", "PLAN")))


def planning_set(arguments: dict) -> dict:
    return envelope(APPLICATION.update_planning(Path(arguments["project"]), arguments.get("task", "PLAN"),
        base_version=arguments["base_version"], key=arguments["key"], value=arguments["value"],
        decision_status=arguments.get("status", "candidate"), source_ref=arguments.get("source_ref", ""), reason=arguments["reason"],
        replace=arguments.get("replace", False)))


def planning_require(arguments: dict) -> dict:
    return envelope(APPLICATION.update_planning(Path(arguments["project"]), arguments.get("task", "PLAN"),
        base_version=arguments["base_version"], required=arguments["keys"], source_ref=arguments["source_ref"], reason=arguments["reason"]))


def planning_scene(arguments: dict) -> dict:
    return envelope(APPLICATION.prepare_first_scene(Path(arguments["project"]), arguments.get("task", "PLAN"),
        arguments["scene_task"], Path(arguments["notes"])))


def planning_finalize(arguments: dict) -> dict:
    result = APPLICATION.finalize_planning(Path(arguments["project"]), arguments.get("task", "PLAN"),
        source_ref=arguments["source_ref"])
    return envelope(result, warnings=list(result.get("warnings", [])))


def prepare_generation(arguments: dict[str, Any]) -> dict[str, Any]:
    result = APPLICATION.prepare_generation(
        Path(arguments["project"]), arguments["task"], arguments["task_revision"], Path(arguments["request"]),
        record=arguments.get("record", False))
    return envelope(result, warnings=list(result.get("warnings", [])) if isinstance(result, dict) else None)


def style_decide(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import style_decisions
    result = style_decisions.decide(
        Path(arguments["project"]), sets=arguments["set"], source_ref=arguments["source_ref"], note=arguments.get("note"),
        write=arguments.get("write", False), expected_plan_sha256=arguments.get("expected_plan_sha256"))
    return envelope(result)


def continuity_record(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import continuity
    result = continuity.record(
        Path(arguments["project"]), input_path=Path(arguments["input"]), write=arguments.get("write", False),
        source_ref=arguments.get("source_ref"), expected_plan_sha256=arguments.get("expected_plan_sha256"))
    return envelope(result)


def continuity_brief(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import continuity
    result = continuity.brief(
        Path(arguments["project"]), chapter=arguments.get("chapter"), story_time=arguments.get("story_time"),
        actor=arguments.get("actor"), about=arguments.get("about"), limit=arguments.get("limit"),
        max_chars=arguments.get("max_chars"), focus=arguments.get("focus"))
    return envelope(result)


def continuity_status(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import continuity
    return envelope(continuity.status(Path(arguments["project"]), graph=arguments.get("graph", False)))


def proofread(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import proofread as proofread_module
    return envelope(proofread_module.proofread(Path(arguments["project"]), path=arguments["path"]))


def author_signoff(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import author_signoff as signoff_module
    result = signoff_module.signoff(
        Path(arguments["project"]), chapters=arguments.get("chapters", []), author=arguments.get("author"),
        output_name=arguments.get("output_name"), write=arguments.get("write", False),
        decision_ref=arguments.get("decision_ref"), expected_plan_sha256=arguments.get("expected_plan_sha256"))
    return envelope(result)


def author_signoff_status(arguments: dict[str, Any]) -> dict[str, Any]:
    from runtime.studio import author_signoff as signoff_module
    return envelope(signoff_module.status(Path(arguments["project"])))


def project_export(arguments: dict[str, Any]) -> dict[str, Any]:
    project = arguments.get("project")
    if not isinstance(project, str) or not project:
        raise ToolApiError("project is required")
    module = _load_novel_agents()
    try:
        return _project_tool_envelope(module.export_project(
            project, arguments.get("format", "both"), arguments.get("author"), arguments.get("output_name"),
            arguments.get("force", False)))
    except module.CommandFailure as exc:
        raise ToolApiError(str(exc)) from exc


HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "planning_start": planning_start,
    "planning_status": planning_status,
    "planning_set": planning_set,
    "planning_require": planning_require,
    "planning_scene": planning_scene,
    "planning_finalize": planning_finalize,
    "init_research_workspace": init_research_workspace,
    "start_research_task": start_research_task,
    "get_research_task": get_research_task,
    "authorize_research_commit": authorize_research_commit,
    **{f"{action}_research_task": (lambda args, action=action: research_operation(action, args))
       for action in ("run", "review", "adjudicate", "pause", "resume", "commit", "reconcile")},
    "list_roles": list_roles,
    "show_role": show_role,
    "build_research_task": build_research_task,
    "verify_reader": verify_reader,
    "export_final": export_final,
    "prepare_exchange": prepare_exchange,
    "apply_exchange": apply_exchange,
    "system_check": system_check,
    "list_recipes": list_recipes,
    "show_recipe": show_recipe,
    "route_task": route_task,
    "build_task_brief": build_brief,
    "project_status": project_status,
    "project_adopt": project_adopt,
    "project_author_sources": project_author_sources,
    "setting_scan": setting_scan,
    "setting_register": setting_register,
    "setting_history": setting_history,
    "setting_search": setting_search,
    "start_task": start_task,
    "pause_task": pause_task,
    "resume_task": resume_task,
    "resume_plan": resume_plan,
    "revalidate_task": revalidate_task,
    "record_artifact": record_artifact,
    "snapshot": snapshot,
    "verify_recovery": verify_recovery,
    "register_handoff": register_handoff,
    "complete_task": complete_task,
    "validate_artifact": validate_artifact,
    "research_query": research_query,
    "prepare_generation": prepare_generation,
    "style_decide": style_decide,
    "author_signoff": author_signoff,
    "author_signoff_status": author_signoff_status,
    "project_export": project_export,
    "continuity_record": continuity_record,
    "continuity_brief": continuity_brief,
    "continuity_status": continuity_status,
    "proofread": proofread,
}


def call_tool(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(name, str):
        raise ToolApiError("工具名稱必須是字串。")
    handler = HANDLERS.get(name)
    if handler is None:
        raise ToolApiError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolApiError("tool arguments must be an object")
    try:
        validate_tool_arguments(name, arguments)
        return handler(arguments)
    except ToolArgumentError as exc:
        raise ToolApiError(str(exc)) from exc
    except StudioCoreError as exc:
        raise ToolApiError(f"{getattr(exc, 'code', 'STUDIO_CORE_ERROR')}: {exc}") from exc

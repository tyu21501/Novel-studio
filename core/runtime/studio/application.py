"""供應商中立的 Studio 應用層；所有入口沿用同一份配方與狀態帳本。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from runtime.studio.studio_core import (
    ReaderAttestationVerifier,
    StudioCoreError,
    TaskStateLedger,
    ValidationResult,
    build_workspace_manifest,
    confined,
    validate_editorial_report,
    validate_external_project_root,
    validate_narrative_evidence,
    validate_new_task_brief,
    validate_planning_contract,
    validate_release_gate,
    validate_spoiler_boundary,
    validate_story_contract,
    verify_workspace_manifest,
    write_workspace_manifest,
)
from runtime.studio import work_recipes
from runtime.studio import file_exchange
from runtime.studio import role_registry
from runtime.studio import research_recipes
from runtime.studio import research_tasks
from runtime.studio.task_lock import task_write_lock


ARTIFACT_VALIDATORS = {
    # validate-task／validate_artifact also report deliverables that start-task refuses (never registrable).
    "task-brief": validate_new_task_brief,
    "story-contract": validate_story_contract,
    "planning-contract": validate_planning_contract,
    "spoiler-boundary": validate_spoiler_boundary,
    "editorial-report": validate_editorial_report,
    "narrative-evidence": validate_narrative_evidence,
    "release-gate": validate_release_gate,
}


def read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise StudioCoreError(f"無法讀取 JSON：{path}", code="INVALID_JSON") from exc
    if not isinstance(payload, dict):
        raise StudioCoreError(f"JSON 根節點必須是物件：{path}", code="INVALID_JSON_ROOT")
    return payload


class StudioApplication:
    """不建立第二套工作流；模型執行交由注入宿主，不自行產生隔離證明。

    Reader QA 驗證器只能由受信宿主組裝時注入，不能由 CLI／MCP
    參數、角色自述或檔案交換內容設定。預設沒有驗證器，仍拒絕正式定稿。
    """

    def __init__(self, *, reader_attestation_verifier: ReaderAttestationVerifier | None = None,
                 research_host: research_tasks.ResearchHost | None = None) -> None:
        self._reader_attestation_verifier = reader_attestation_verifier
        self._research_host = research_host

    def start_planning(self, project: Path, **kwargs) -> dict:
        from runtime.studio.planning import start
        return start(project, **kwargs)

    def planning_status(self, project: Path, task: str = 'PLAN') -> dict:
        from runtime.studio.planning import status
        return status(project, task)

    def update_planning(self, project: Path, task: str, **kwargs) -> dict:
        from runtime.studio.planning import update
        return update(project, task, **kwargs)

    def prepare_first_scene(self, project: Path, task: str, scene_task: str, notes: Path) -> dict:
        from runtime.studio.planning import prepare_first_scene
        _, path = self._project_input(project, notes, code='INVALID_PLANNING_NOTES')
        return prepare_first_scene(project, task, scene_task=scene_task, notes=read_json(path))

    def finalize_planning(self, project: Path, task: str = 'PLAN', *, source_ref: str) -> dict:
        from runtime.studio.planning import finalize
        return finalize(project, task, source_ref=source_ref)

    # 設定主檔的讀入、登錄與查詢（SPEC §5.3／§5.4）：專案層級，不需要企劃任務；登錄寫入只由宿主（CLI／MCP）執行。
    def setting_scan(self, project: Path) -> dict[str, Any]:
        from runtime.studio import setting_registry
        return setting_registry.scan(project)

    def setting_register(self, project: Path, *, round_label: str | None = None, keys: list[str] | None = None,
                         baseline: bool = False, acknowledge: list[str] | None = None, write: bool = False,
                         source_ref: str | None = None, reason: str | None = None,
                         expected_plan_sha256: str | None = None) -> dict[str, Any]:
        from runtime.studio import setting_registry
        return setting_registry.register(
            project, round_label=round_label, keys=keys, baseline=baseline, acknowledge=acknowledge, write=write,
            source_ref=source_ref, reason=reason, expected_plan_sha256=expected_plan_sha256,
        )

    def setting_history(self, project: Path, key: str) -> dict[str, Any]:
        from runtime.studio import setting_registry
        return setting_registry.history(project, key)

    def setting_search(self, project: Path, *, text: str | None = None, tab: str | None = None, status: str | None = None,
                       round_label: str | None = None, similar_to: list[str] | None = None,
                       include_registered: bool = False) -> dict[str, Any]:
        from runtime.studio import setting_registry
        return setting_registry.search(project, text=text, tab=tab, status=status, round_label=round_label,
                                       similar_to=similar_to, include_registered=include_registered)

    def research_rule_brief(self, catalog: Path, query: Path, *, include_fixtures: bool = False) -> dict[str, Any]:
        from runtime.studio.research_rules import select_rules
        payload, selection = read_json(catalog), read_json(query)
        if payload.get("usage") == "research-only" and isinstance(payload.get("rules"), dict):
            from runtime.studio.stage34_rules import select_stage34
            return select_stage34(payload, selection)
        return select_rules(payload, selection, include_fixtures=include_fixtures)

    def prepare_generation(self, project: Path, task: str, task_revision: str,
                           request: Path, task_input: str = "", *, record: bool = False) -> dict[str, Any]:
        from runtime.studio.generation_preflight import prepare
        from runtime.studio.research_rules import digest
        from runtime.studio.studio_core import atomic_write_json
        with task_write_lock(project, task):
            result = prepare(project, task, task_revision, request, task_input)
            if record:
                revision = digest(result["receipt"])
                relative = f".studio-work/{task}/generation-preflight-{revision}.json"
                target = confined(project, relative)
                if target.exists() and read_json(target) != result["receipt"]:
                    raise StudioCoreError("既有生成收據衝突", code="GENERATION_BLOCKED")
                if not target.exists():
                    atomic_write_json(target, result["receipt"])
                self._ledger(project, task, "drafting", task_revision).record_artifact(
                    relative, kind="tool-report", role="director", revision=revision)
                result["receipt_path"] = relative
                from runtime.studio.research_application import store_handoff
                handoff_path = store_handoff(self._ledger(project, task, "drafting", task_revision),
                                             request.as_posix(), result)
                if result['writer_handoff'] is not None:
                    result['writer_handoff']['artifact_path'] = handoff_path
            return result

    def apply_scene_feedback(self, project: Path, task: str, task_revision: str,
                             request: str, feedback: Path) -> dict[str, Any]:
        from runtime.studio.scene_feedback import apply_feedback
        _, path = self._project_input(project, feedback, code="INVALID_FEEDBACK_PATH")
        with task_write_lock(project, task):
            return apply_feedback(project, task, task_revision, request, read_json(path))

    def inherit_scene_feedback(self, project: Path, source_task: str, source_revision: str,
                               source_request: str, task: str, task_revision: str,
                               request: str, feedback_id: str, user_reference: str) -> dict[str, Any]:
        from runtime.studio.scene_feedback import inherit_feedback
        if source_task == task:
            raise StudioCoreError("不能將任務回饋繼承回自己", code="FEEDBACK_BLOCKED")
        first, second = sorted((source_task, task))
        with task_write_lock(project, first), task_write_lock(project, second):
            return inherit_feedback(project, source_task, source_revision, source_request,
                                    task, task_revision, request, feedback_id, user_reference)

    def record_experience(self, project: Path, task: str, task_revision: str, input_path: Path) -> dict[str, Any]:
        from runtime.studio.narrative_memory import record
        from runtime.studio.generation_preflight import read_object
        _, path = self._project_input(project, input_path, code="INVALID_EXPERIENCE_PATH")
        with task_write_lock(project, task):
            return record(project, task, task_revision, read_object(path))

    def experience_brief(self, project: Path, refs: list[str], *, model_version=None, workflow_version=None) -> dict[str, Any]:
        from runtime.studio.narrative_memory import brief
        root = validate_external_project_root(project)
        return brief(root, refs, model_version=model_version, workflow_version=workflow_version)

    def assist_scene(self, project: Path, task: str, revision: str, request: str, notes: Path, *, legacy_unassessed: bool = False) -> dict[str, Any]:
        from runtime.studio.host_workflow import prepare_scene
        from runtime.studio.generation_preflight import read_object
        _, path = self._project_input(project, notes, code="INVALID_HOST_NOTES")
        return prepare_scene(project, task, revision, request, read_object(path), legacy_unassessed=legacy_unassessed)

    def import_manual_research(self, project: Path, task: str, revision: str, packet_directory: Path) -> dict[str, Any]:
        """Host-only intake; private source paths are never exposed as model tools."""
        from runtime.studio.manual_research import import_candidate
        return import_candidate(project, task, revision, packet_directory)

    def assist_experience(self, project: Path, task: str, revision: str, notes: Path) -> dict[str, Any]:
        from runtime.studio.host_workflow import record_experience
        from runtime.studio.generation_preflight import read_object
        _, path = self._project_input(project, notes, code="INVALID_HOST_NOTES")
        return record_experience(project, task, revision, **read_object(path))

    def list_roles(self, group: str = "all") -> dict[str, Any]:
        try:
            return role_registry.list_roles(group)
        except role_registry.RoleRegistryError as exc:
            raise StudioCoreError(str(exc), code="INVALID_ROLE_REGISTRY") from exc

    def show_role(self, role_id: str) -> dict[str, Any]:
        try:
            return role_registry.show_role(role_id)
        except role_registry.RoleRegistryError as exc:
            raise StudioCoreError(str(exc), code="INVALID_ROLE_REGISTRY") from exc

    def _ledger(self, project: Path, task: str, mode: str, task_revision: str) -> TaskStateLedger:
        return TaskStateLedger(
            project, task, mode, task_revision,
            reader_attestation_verifier=self._reader_attestation_verifier,
        )

    @staticmethod
    def _project_input(project: Path, path: Path, *, code: str) -> tuple[Path, Path]:
        # 先驗證專案與實際解析範圍，才容許呼叫端讀取 JSON。
        root = validate_external_project_root(project)
        resolved = path.expanduser().resolve()
        if not resolved.is_relative_to(root):
            raise StudioCoreError("輸入檔必須位於指定的外部小說專案內。", code=code)
        return root, resolved

    def list_recipes(self, scope: str = "writing") -> dict[str, Any]:
        if scope not in {"writing", "research", "all"}:
            raise StudioCoreError("配方範圍只接受 writing、research 或 all。", code="INVALID_RECIPE_SCOPE")
        catalog = work_recipes.load_recipe_catalog()
        result = {
            "catalog_version": catalog["catalog_version"],
            "authority": catalog["authority"],
            "recipe_count": len(catalog["recipes"]),
            "recipes": work_recipes.recipe_summaries(catalog),
        }
        if scope == "writing":
            return result
        research = research_recipes.load_catalog()
        research_summaries = [
            {"recipe_id": item["recipe_id"], "title_zh_tw": item["title_zh_tw"], "scope": "research", "required_inputs": item["required_inputs"], "roles": item["roles"]}
            for item in research["recipes"]
        ]
        rows = research_summaries if scope == "research" else [{**item, "scope": "writing"} for item in result["recipes"]] + research_summaries
        return {"scope": scope, "catalog_versions": {"writing": catalog["catalog_version"], "research": research["catalog_version"]}, "recipe_count": len(rows), "recipes": rows}

    def show_recipe(self, recipe_id: str) -> dict[str, Any]:
        catalog = work_recipes.load_recipe_catalog()
        if recipe_id not in {item["recipe_id"] for item in catalog["recipes"]}:
            research = research_recipes.load_catalog()
            recipe = research_recipes.get_recipe(recipe_id)
            return {"scope": "research", "catalog_version": research["catalog_version"], "recipe_sha256": role_registry.digest(recipe), "recipe": recipe}
        recipe = work_recipes.get_recipe(recipe_id, catalog)
        return {
            "catalog_version": catalog["catalog_version"],
            "recipe_sha256": work_recipes.recipe_fingerprint(recipe),
            "recipe": recipe,
        }

    def build_research_task(self, recipe_id: str, *, task_id: str, revision: str, input_refs: Mapping[str, str]) -> dict[str, Any]:
        return research_recipes.build_task(recipe_id, task_id=task_id, revision=revision, input_refs=input_refs)

    def init_research_workspace(self, workspace: Path) -> dict:
        return research_tasks.initialize(workspace)

    def start_research_task(self, workspace: Path, task: str, contract: Path, sources: Path,
                            idempotency_key: str) -> dict:
        return research_tasks.ResearchLedger(workspace, task, host=self._research_host).start(contract, sources, idempotency_key)

    def get_research_task(self, workspace: Path, task: str) -> dict:
        return research_tasks.ResearchLedger(workspace, task, host=self._research_host).status()

    def research_operation(self, workspace: Path, task: str, operation: str,
                           idempotency_key: str, expected_revision: int) -> dict:
        return research_tasks.ResearchLedger(workspace, task, host=self._research_host).operate(operation, idempotency_key, expected_revision)

    def authorize_research_commit(self, workspace: Path, task: str, bundle: Path,
                                  expected_manifest_sha256: str, idempotency_key: str, expected_revision: int) -> dict:
        return research_tasks.ResearchLedger(workspace, task, host=self._research_host).authorize_commit(
            bundle, expected_manifest_sha256, idempotency_key, expected_revision)

    def build_task_brief(
        self, recipe_id: str, *, task_id: str, task_revision: str,
        input_refs: Mapping[str, str], project_revision: str | None = None,
        style_revision: str | None = None, canon_revision: str | None = None,
        story_revision: str | None = None, hard_constraints: list[str] | None = None,
        soft_constraints: list[str] | None = None,
    ) -> dict[str, Any]:
        return work_recipes.build_task_brief(
            recipe_id, task_id=task_id, task_revision=task_revision,
            input_refs=input_refs, project_revision=project_revision,
            style_revision=style_revision, canon_revision=canon_revision,
            story_revision=story_revision, hard_constraints=hard_constraints,
            soft_constraints=soft_constraints,
        )

    def write_task_brief(self, project: Path, brief: dict[str, Any]) -> dict[str, Any]:
        with task_write_lock(project, brief.get("task_id")):
            return work_recipes.write_task_brief(project, brief)

    def validate_artifact(self, kind: str, path: Path) -> ValidationResult:
        validator = ARTIFACT_VALIDATORS.get(kind)
        if validator is None:
            raise StudioCoreError("不支援的工作產物類型。", code="UNSUPPORTED_ARTIFACT_KIND")
        return validator(read_json(path))

    def start_task(self, project: Path, task_brief: Path, *, context_id: str | None = None) -> dict[str, Any]:
        root, path = self._project_input(project, task_brief, code="INVALID_TASK_BRIEF_PATH")
        brief = read_json(path)
        task, mode = brief.get("task_id"), brief.get("primary_mode")
        revisions = brief.get("contract_revisions")
        revision = revisions.get("task") if isinstance(revisions, dict) else None
        if not all(isinstance(value, str) and value.strip() for value in (task, mode, revision)):
            raise StudioCoreError("任務簡報必須包含身分、模式與任務版本。", code="INVALID_TASK_BRIEF")
        ledger = self._ledger(root, task, mode, revision)
        with task_write_lock(root, task):
            result = ledger.start_task(path.relative_to(root).as_posix(), context_id=context_id)
        return {**result, "state_path": ledger.state_path.relative_to(root).as_posix()}

    def snapshot(self, project: Path, task: str, *, write: bool = False) -> dict[str, Any]:
        if not write:
            return build_workspace_manifest(project, task)
        with task_write_lock(project, task):
            path = write_workspace_manifest(project, task)
        return {**read_json(path), "manifest_path": path.relative_to(project.resolve()).as_posix()}

    def verify_recovery(self, project: Path, task: str, manifest: Path | None = None) -> dict[str, Any]:
        root = validate_external_project_root(project)
        expected = confined(root, f".studio-work/{task}/recovery-manifest.json")
        _, path = self._project_input(root, manifest or expected, code="INVALID_RECOVERY_MANIFEST_PATH")
        payload = read_json(path)
        if payload.get("task_id") != task:
            raise StudioCoreError("恢復快照不屬於指定任務。", code="RECOVERY_TASK_MISMATCH")
        return verify_workspace_manifest(root, payload)

    def resume_plan(self, project: Path, task: str, mode: str, task_revision: str) -> dict[str, Any]:
        return self._ledger(project, task, mode, task_revision).resume_plan()

    def record_artifact(
        self, project: Path, task: str, mode: str, task_revision: str, path: str,
        *, kind: str, role: str, revision: str, context_id: str | None = None,
    ) -> dict[str, Any]:
        with task_write_lock(project, task):
            return self._ledger(project, task, mode, task_revision).record_artifact(
                path, kind=kind, role=role, revision=revision, context_id=context_id,
            )

    def register_handoff(
        self, project: Path, task: str, mode: str, task_revision: str, handoff: Path,
    ) -> dict[str, Any]:
        root, path = self._project_input(project, handoff, code="INVALID_HANDOFF_PATH")
        ledger = self._ledger(root, task, mode, task_revision)
        with task_write_lock(root, task):
            return ledger.record_handoff(read_json(path))

    def revalidate_task(self, project: Path, task: str, mode: str, task_revision: str) -> dict[str, Any]:
        return self._ledger(project, task, mode, task_revision).revalidate()

    def pause_task(self, project: Path, task: str, mode: str, task_revision: str, reason: str) -> dict[str, Any]:
        with task_write_lock(project, task):
            return self._ledger(project, task, mode, task_revision).pause_task(reason)

    def resume_task(self, project: Path, task: str, mode: str, task_revision: str) -> dict[str, Any]:
        with task_write_lock(project, task):
            return self._ledger(project, task, mode, task_revision).resume_task()

    def complete_task(self, project: Path, task: str, mode: str, task_revision: str) -> dict[str, Any]:
        with task_write_lock(project, task):
            return self._ledger(project, task, mode, task_revision).complete_task()

    def prepare_exchange(self, project: Path, task: str, mode: str, task_revision: str,
                         exchange_id: str, operation: str, arguments: Path) -> dict[str, Any]:
        return file_exchange.prepare(project, task, mode, task_revision, exchange_id, operation, arguments)

    def apply_exchange(self, project: Path, request: Path) -> dict[str, Any]:
        return file_exchange.apply(project, request)

    def verify_reader(self, project: Path, task: str, mode: str, task_revision: str) -> dict[str, Any]:
        from runtime.studio.final_export import verified_finalization
        with task_write_lock(project, task):
            state, result = verified_finalization(self._ledger(project, task, mode, task_revision))
        return {"verified": True, "state_revision": state["state_revision"], **result}

    def export_final(self, project: Path, task: str, mode: str, task_revision: str, export_id: str) -> dict[str, Any]:
        from runtime.studio.final_export import export_final
        try:
            with task_write_lock(project, task):
                return export_final(self._ledger(project, task, mode, task_revision), export_id)
        except OSError as exc:
            raise StudioCoreError("匯出寫入失敗；未覆寫既有交付。", code="FINAL_EXPORT_IO_FAILED") from exc

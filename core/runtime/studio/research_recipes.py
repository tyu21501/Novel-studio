"""研究配方與有界候選交接；不讀原文、不執行模型、不繞過研究交易。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
from typing import Any, Callable, Mapping

from runtime.studio import role_registry
from runtime.studio.studio_core import StudioCoreError

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / ".agents/skills/novel-studio/references/research-recipes.json"
REF = re.compile(r"^(?:https?|file|drive|source|work|chapter|evidence|claim|artifact|contract|conversation|task|scope|policy|registry|transaction|fixture|sha256):[A-Za-z0-9._~%:/?#\[\]@!$&'()*+,;=-]{1,480}$")
TASK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ReviewVerifier = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


def load_catalog(path: Path = CATALOG_PATH) -> dict[str, Any]:
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise StudioCoreError("無法讀取正式研究配方。", code="INVALID_RESEARCH_RECIPE") from exc
    fields = {"schema_version", "catalog_version", "scope", "authority", "recipes"}
    if not isinstance(catalog, dict) or set(catalog) != fields or type(catalog["schema_version"]) is not int or catalog["schema_version"] != 1 or catalog["scope"] != "research" or catalog["authority"] != "candidate-until-reviewed-and-transaction-committed":
        raise StudioCoreError("研究配方根契約無效。", code="INVALID_RESEARCH_RECIPE")
    if not isinstance(catalog["catalog_version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", catalog["catalog_version"]):
        raise StudioCoreError("研究配方版本無效。", code="INVALID_RESEARCH_RECIPE")
    if not isinstance(catalog["recipes"], list) or not catalog["recipes"]:
        raise StudioCoreError("研究配方不得為空。", code="INVALID_RESEARCH_RECIPE")
    registry = role_registry.load_registry()
    ids = role_registry.role_ids(registry)
    owners = role_registry.artifact_owners(registry)
    seen: set[str] = set()
    for recipe in catalog["recipes"]:
        expected = {"recipe_id", "title_zh_tw", "roles", "required_inputs", "deliverables", "acceptance_criteria", "transaction_adapters"}
        if not isinstance(recipe, dict) or set(recipe) != expected:
            raise StudioCoreError("研究配方欄位無效。", code="INVALID_RESEARCH_RECIPE")
        key = recipe["recipe_id"]
        if not isinstance(key, str) or not role_registry.IDENTIFIER.fullmatch(key) or key in seen:
            raise StudioCoreError("研究配方識別碼無效或重複。", code="INVALID_RESEARCH_RECIPE")
        seen.add(key)
        chain = recipe["roles"]
        if not isinstance(chain, list) or len(chain) < 3 or not all(isinstance(role, str) and role in ids for role in chain) or chain[0] != "director" or chain[-1] != "director" or "evidence-reviewer" not in chain:
            raise StudioCoreError("研究配方必須由總導演進出，並具有研究覆核責任。", code="INVALID_RESEARCH_RECIPE")
        for name in ("required_inputs", "acceptance_criteria"):
            if not role_registry._strings(recipe[name]):
                raise StudioCoreError("研究配方缺必要輸入或驗收條件。", code="INVALID_RESEARCH_RECIPE")
        if "user-instruction" not in recipe["required_inputs"] or not isinstance(recipe["title_zh_tw"], str) or not recipe["title_zh_tw"].strip():
            raise StudioCoreError("研究配方缺使用者指示或標題。", code="INVALID_RESEARCH_RECIPE")
        outputs = recipe["deliverables"]
        if not isinstance(outputs, list) or not outputs:
            raise StudioCoreError("研究配方缺必要交付。", code="INVALID_RESEARCH_RECIPE")
        for output in outputs:
            if not isinstance(output, dict) or set(output) != {"kind", "owner"} or not isinstance(output["kind"], str) or not isinstance(output["owner"], str) or output["owner"] not in chain or output["owner"] not in owners.get(output["kind"], set()):
                raise StudioCoreError("研究交付沒有合法負責角色。", code="INVALID_RESEARCH_RECIPE")
        adapters = recipe["transaction_adapters"]
        if not isinstance(adapters, list) or not all(isinstance(item, str) and re.fullmatch(r"scripts/[a-z0-9_]+\.py", item) for item in adapters):
            raise StudioCoreError("交易配接器只接受明列的研究腳本定位。", code="INVALID_RESEARCH_RECIPE")
    return catalog


def get_recipe(recipe_id: str) -> dict[str, Any]:
    for recipe in load_catalog()["recipes"]:
        if recipe["recipe_id"] == recipe_id:
            return copy.deepcopy(recipe)
    raise StudioCoreError("指定研究配方不存在。", code="UNKNOWN_RESEARCH_RECIPE")


def build_task(recipe_id: str, *, task_id: str, revision: str, input_refs: Mapping[str, str]) -> dict[str, Any]:
    catalog = load_catalog()
    recipe = get_recipe(recipe_id)
    if not isinstance(task_id, str) or not TASK.fullmatch(task_id) or not isinstance(revision, str) or not TASK.fullmatch(revision):
        raise StudioCoreError("研究任務識別或修訂版無效。", code="INVALID_RESEARCH_TASK")
    if not isinstance(input_refs, dict) or set(input_refs) != set(recipe["required_inputs"]) or not all(isinstance(value, str) and REF.fullmatch(value) for value in input_refs.values()):
        raise StudioCoreError("研究輸入必須完整、精確，且只含有界來源參照。", code="INVALID_RESEARCH_INPUT")
    return {
        "schema_version": 1, "task_kind": "research", "task_id": task_id, "revision": revision,
        "status": "PLANNED", "execution_performed": False, "release_credit_granted": False,
        "recipe": {"recipe_id": recipe_id, "catalog_version": catalog["catalog_version"], "recipe_sha256": role_registry.digest(recipe)},
        "input_refs": dict(input_refs), "role_chain": list(recipe["roles"]),
        "role_contract": role_registry.role_contract_binding(list(dict.fromkeys(recipe["roles"]))),
        "deliverables": copy.deepcopy(recipe["deliverables"]), "acceptance_criteria": list(recipe["acceptance_criteria"]),
        "permissions": {"create_prose": False, "modify_prose": False, "commit_canon": False, "finalize": False, "commit_research": False, "paid_api_authorized": False},
        "transaction_adapters": list(recipe["transaction_adapters"]),
        "warnings": ["契約建立不代表已讀來源、執行模型、獨立覆核或正式入庫。", "交易腳本定位不是執行授權；正式入庫須另通過原有有界交易。"],
    }


def validate_review_record(target: dict[str, Any], review: dict[str, Any], *, host_verifier: ReviewVerifier | None = None) -> dict[str, Any]:
    """驗證交接綁定；正式語義／來源及交易驗證仍由既有研究門檻負責。

    host_verifier 只能由宿主組裝注入，不能從 MCP、CLI、檔案或角色字串取得。
    宿主須驗證實際生產者與覆核者的來源鏈，不能只驗 caller 的 context 值。
    """
    errors: list[str] = []
    if not isinstance(target, dict) or set(target) != {"task_id", "kind", "producer_role", "producer_contexts", "artifact_sha256", "source_snapshot_sha256", "role_contract"}:
        return {"ok": False, "independent_review_valid": False, "release_credit_granted": False, "errors": ["覆核目標契約無效。"]}
    if not isinstance(review, dict) or set(review) != {"task_id", "role", "reviewer_context", "artifact_sha256", "source_snapshot_sha256", "decision", "findings", "host_attestation"}:
        return {"ok": False, "independent_review_valid": False, "release_credit_granted": False, "errors": ["覆核收據契約無效。"]}
    producer = target["producer_role"]
    registry = role_registry.load_registry()
    rule = registry["approval_separation"]["research"]
    if not isinstance(producer, str) or producer not in rule["producers"] or not isinstance(target["kind"], str) or target["kind"] not in role_registry.artifact_owners(registry) or producer not in role_registry.artifact_owners(registry).get(target["kind"], set()):
        errors.append("研究產物與提出者責任不符。")
    if review["role"] != rule["reviewer"]:
        errors.append("只能由研究覆核員出具此類覆核。")
    for key in ("artifact_sha256", "source_snapshot_sha256"):
        if not isinstance(target[key], str) or not role_registry.SHA256.fullmatch(target[key]) or review[key] != target[key]:
            errors.append("候選或來源快照雜湊缺失／漂移。")
    if not isinstance(target["task_id"], str) or not TASK.fullmatch(target["task_id"]) or review["task_id"] != target["task_id"]:
        errors.append("覆核任務身分不符。")
    if not role_registry._strings(target["producer_contexts"]) or not isinstance(review["reviewer_context"], str) or not review["reviewer_context"].strip():
        errors.append("生產與覆核脈絡缺失。")
    elif review["reviewer_context"] in target["producer_contexts"]:
        errors.append("參與製作的脈絡不得核准自己的研究。")
    if isinstance(producer, str):
        errors.extend(role_registry.validate_binding(target["role_contract"], [producer, rule["reviewer"]]))
    if review["decision"] not in ("pass", "block"):
        errors.append("覆核必須有明確通過或阻擋判讀；未執行不能成為裁決依據。")
    if not isinstance(review["host_attestation"], dict) or not review["host_attestation"]:
        errors.append("宿主覆核收據缺失。")
    findings = review["findings"]
    if not isinstance(findings, list) or not findings:
        errors.append("覆核必須有逐項判讀，不能只填通過。")
    else:
        for finding in findings:
            if not isinstance(finding, dict) or set(finding) != {"criterion", "rationale", "evidence_refs"} or not all(isinstance(finding.get(key), str) and finding[key].strip() for key in ("criterion", "rationale")) or not role_registry._strings(finding.get("evidence_refs")) or not all(REF.fullmatch(value) for value in finding.get("evidence_refs", [])):
                errors.append("逐項覆核缺條件、判讀或證據定位。")
    if host_verifier is None:
        errors.append("缺少宿主可核驗的獨立覆核能力；自填收據不算證據。")
    elif not errors:
        try:
            verified = host_verifier(copy.deepcopy(review), copy.deepcopy(target))
            if not isinstance(verified, dict) or verified.get("ok") is not True:
                errors.append("宿主未能驗證獨立覆核來源鏈。")
        except Exception:
            errors.append("宿主驗證失敗；未授予任何研究資格。")
    return {"ok": not errors, "independent_review_valid": not errors, "release_credit_granted": False, "transaction_committed": False, "errors": errors}


def validate_review(target: dict[str, Any], review: dict[str, Any], *, host_verifier: ReviewVerifier | None = None) -> dict[str, Any]:
    """正式通過門檻不接受 block；負面覆核的真實性另由記錄驗證處理。"""
    result = validate_review_record(target, review, host_verifier=host_verifier)
    if isinstance(review, dict) and review.get("decision") != "pass":
        result["errors"].append("覆核未通過。")
        result.update(ok=False, independent_review_valid=False)
    return result

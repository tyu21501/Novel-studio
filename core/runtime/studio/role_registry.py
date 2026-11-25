"""同源角色契約、權限投影與版本綁定；不呼叫模型或授予使用者權限。"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = ROOT / ".agents/skills/novel-studio"
REGISTRY_PATH = SKILL_ROOT / "references/role-registry.json"
LEGACY_ROLE_IDS = frozenset({"director", "canon-steward", "story-architect", "research-analyst", "scene-writer", "editor", "reader-qa"})
SHA256 = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER = re.compile(r"^[a-z][a-z0-9-]*$")


class RoleRegistryError(ValueError):
    """角色契約缺失、漂移或超出允許能力。"""


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _strings(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value) and len(set(value)) == len(value)


def card_path(card: str, skill_root: Path = SKILL_ROOT) -> Path:
    if not isinstance(card, str) or "\\" in card:
        raise RoleRegistryError("角色卡路徑無效。")
    relative = PurePosixPath(card)
    if relative.is_absolute() or ".." in relative.parts or not card.startswith("references/roles/") or relative.suffix != ".md":
        raise RoleRegistryError("角色卡必須位於正式角色目錄。")
    path = skill_root / card
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to((skill_root / "references/roles").resolve()):
        raise RoleRegistryError("角色卡缺失或路徑越界。")
    for component in (path, *path.parents):
        if component == skill_root:
            break
        if component.is_symlink() or getattr(component.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RoleRegistryError("角色卡與目錄不得透過連結或重新解析點轉向。")
    return path


def validate_registry(payload: Any, skill_root: Path = SKILL_ROOT) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict) or set(payload) != {"schema_version", "registry_version", "entry_role", "roles", "approval_separation"}:
        return ["角色登錄表欄位不符合契約。"]
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        errors.append("角色登錄表 schema 版本不支援。")
    if not isinstance(payload["registry_version"], str) or not re.fullmatch(r"\d+\.\d+\.\d+", payload["registry_version"]):
        errors.append("角色契約版本無效。")
    if payload["entry_role"] != "director":
        errors.append("唯一入口必須是小說總導演。")
    roles = payload["roles"]
    if not isinstance(roles, list) or not roles:
        return [*errors, "角色清單不得為空。"]
    ids: set[str] = set()
    cards: set[str] = set()
    fields = {"role_id", "title_zh_tw", "group", "card", "work_modes", "owns_artifacts", "capabilities"}
    for item in roles:
        if not isinstance(item, dict) or set(item) != fields:
            errors.append("角色欄位不符合契約。")
            continue
        role = item["role_id"]
        if not isinstance(role, str) or not IDENTIFIER.fullmatch(role) or role in ids:
            errors.append("角色識別碼無效或重複。")
            continue
        ids.add(role)
        if item["group"] not in ("creative", "research") or not isinstance(item["title_zh_tw"], str) or not item["title_zh_tw"].strip():
            errors.append(f"角色分組或顯示名稱無效：{role}")
        for key in ("work_modes", "owns_artifacts", "capabilities"):
            if not _strings(item[key]):
                errors.append(f"角色 {role} 的 {key} 必須為不重複的非空字串清單。")
        if item["group"] == "research":
            if _strings(item["owns_artifacts"]) and set(item["owns_artifacts"]) & {"draft", "canon-delta", "canon-snapshot", "release-gate"}:
                errors.append("研究角色不得取得正文、正式設定或小說發布產物的所有權。")
            if _strings(item["capabilities"]) and set(item["capabilities"]) & {"create-prose", "modify-prose", "propose-canon", "commit-canon", "review-canon", "review-release"}:
                errors.append("研究角色不得藉登錄表擴張創作或發布核准權限。")
        try:
            resolved = card_path(item["card"], skill_root)
            resolved.read_text(encoding="utf-8")
            if item["card"] in cards:
                errors.append("不同角色不得共用角色卡。")
            cards.add(item["card"])
        except (RoleRegistryError, OSError, UnicodeError) as exc:
            errors.append(str(exc))
    if not LEGACY_ROLE_IDS.issubset(ids):
        errors.append("不得移除既有七個相容角色識別碼。")
    separation = payload["approval_separation"]
    if not isinstance(separation, dict) or set(separation) != {"canon", "release", "research"}:
        errors.append("設定、發布與研究的核准分離契約缺失。")
    else:
        for name, rule in separation.items():
            if not isinstance(rule, dict) or set(rule) != {"reviewer", "producers", "host_attestation_required"}:
                errors.append(f"核准分離契約無效：{name}")
                continue
            if not isinstance(rule["reviewer"], str) or rule["reviewer"] not in ids or not _strings(rule["producers"]):
                errors.append(f"核准角色或提出者無效：{name}")
                continue
            if rule["reviewer"] in rule["producers"] or not set(rule["producers"]).issubset(ids):
                errors.append(f"核准者不得同時是提出者：{name}")
            if type(rule["host_attestation_required"]) is not bool or (name in {"release", "research"} and rule["host_attestation_required"] is not True):
                errors.append(f"獨立覆核不得以自述替代宿主證據：{name}")
    return errors


def load_registry(path: Path = REGISTRY_PATH, *, skill_root: Path = SKILL_ROOT) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise RoleRegistryError("無法讀取正式角色登錄表。") from exc
    errors = validate_registry(payload, skill_root)
    if errors:
        raise RoleRegistryError("；".join(errors))
    return payload


def role_ids(registry: dict[str, Any] | None = None) -> frozenset[str]:
    return frozenset(item["role_id"] for item in (registry or load_registry())["roles"])


def agent_projection(registry: dict[str, Any] | None = None) -> dict[str, str]:
    return {item["role_id"]: item["card"] for item in (registry or load_registry())["roles"]}


def artifact_owners(registry: dict[str, Any] | None = None) -> dict[str, set[str]]:
    active = registry or load_registry()
    result: dict[str, set[str]] = {"handoff": set(role_ids(active))}
    for item in active["roles"]:
        for kind in item["owns_artifacts"]:
            result.setdefault(kind, set()).add(item["role_id"])
    return result


def role_contract_binding(assigned_roles: list[str], *, registry: dict[str, Any] | None = None, skill_root: Path = SKILL_ROOT) -> dict[str, Any]:
    active = registry or load_registry(skill_root=skill_root)
    if not _strings(assigned_roles) or not set(assigned_roles).issubset(role_ids(active)):
        raise RoleRegistryError("任務角色缺失、重複或不在正式登錄表。")
    cards = agent_projection(active)
    return {
        "registry_version": active["registry_version"],
        "registry_sha256": digest(active),
        "role_card_sha256": {role: hashlib.sha256(card_path(cards[role], skill_root).read_bytes()).hexdigest() for role in sorted(assigned_roles)},
    }


def validate_binding(binding: Any, assigned_roles: list[str]) -> list[str]:
    try:
        expected = role_contract_binding(assigned_roles)
    except RoleRegistryError as exc:
        return [str(exc)]
    return [] if binding == expected else [
        "角色契約版本、角色集合或角色卡 SHA-256 已漂移，須先重新規劃受影響任務；寫作任務以新的任務代號重新規劃，"
        "配方有 prior-contract 輸入時可用它引用舊任務的同種契約，以帶入其作者保留紀錄。"
    ]


def list_roles(group: str = "all") -> dict[str, Any]:
    if not isinstance(group, str) or group not in {"all", "creative", "research"}:
        raise RoleRegistryError("角色分組只接受 all、creative 或 research。")
    active = load_registry()
    selected = [copy.deepcopy(item) for item in active["roles"] if group == "all" or item["group"] == group]
    return {"registry_version": active["registry_version"], "registry_sha256": digest(active), "entry_role": active["entry_role"], "group": group, "role_count": len(selected), "roles": selected}


def show_role(role_id: str) -> dict[str, Any]:
    active = load_registry()
    for item in active["roles"]:
        if item["role_id"] == role_id:
            return {"role": copy.deepcopy(item), "binding": role_contract_binding([role_id], registry=active)}
    raise RoleRegistryError("指定角色不在正式登錄表。")

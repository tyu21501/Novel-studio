#!/usr/bin/env python3
"""Deterministic packaging primitives for the cross-platform Novel Studio skill."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePath
import re
import tempfile
from contextlib import contextmanager
from typing import Iterable, Iterator, Mapping
import zipfile

from package_safety import PackageSafetyError, approved_source_paths, audit_tree, check_payload, safe_relative


ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = ROOT / ".agents" / "skills" / "novel-studio"
PORTABLE_START = "<!-- PORTABLE-CORE-START -->"
PORTABLE_END = "<!-- PORTABLE-CORE-END -->"
MANIFEST_NAME = "INSTALL-MANIFEST.json"
PORTABLE_LEGAL_FILES = ("LICENSE", "LICENSES.md", "NOTICE")
CRAFT_INDEX_PATH = Path("references/optional/generic-craft/RESEARCH-SOURCES.json")
PUBLIC_CRAFT_SCHEMA = "novel-studio-optional-craft-distribution-index/1"
# The module index that decides which research-source sections may be public is
# authenticated by the hash the verified-core manifest records for it (see
# _engine_manifest_records); git membership alone cannot authenticate it in a dirty tree.

PORTABLE_FILES = {
    "agents/openai.yaml",
    "references/authority.md",
    "references/host-execution.md",
    "references/local-core.md",
    "references/first-session.md",
    "references/continuity-record.md",
    "references/single-environment.md",
    "references/planning-checklist.json",
    "references/zero-project-planning.md",
    "references/narrative-naturalness.md",
    "references/narrative-acceptance.md",
    "references/optional/generic-craft/RESEARCH-GUIDE.md",
    "references/optional/generic-craft/RESEARCH-SOURCES.json",
    "references/optional/sepia/DIAGNOSTICS.md",
    "references/optional/sepia/SOURCES.json",
    "references/plugin-adapters.md",
    "references/portable-mode.md",
    "references/reader-finalization.md",
    "references/routing.md",
    "references/setting-master.md",
    "references/style-and-language.md",
    "references/work-recipes.json",
    "references/work-recipes.md",
    "references/role-registry.json",
    "references/research-recipes.json",
    "references/research-recipes.md",
    "references/zh-tw-terminology.md",
}
PORTABLE_DIRS = (
    "assets",
    "contracts",
    "references/roles",
)
PORTABLE_EVIDENCE_FILES = (
    "research-tiers.md", "ranking-evidence.md", "knowledge-promotion.md", "sepia-integration.manifest.json",
    "sepia-integration.pre-20261021.json",
)
# Prompt-only 精簡版：完整版約 46 萬字元，許多宿主放不下。精簡版只收下列文件與
# 角色卡全文，配方與契約改收由機器檔產生的欄位摘要，不收來源紀錄。
COMPACT_PROMPT_MAX_CHARACTERS = 100_000
COMPACT_PROMPT_DOCUMENTS = (
    "references/portable-mode.md",
    "references/authority.md",
    "references/routing.md",
    "references/work-recipes.md",
    "references/research-recipes.md",
)
# 配方必要交付有契約者自動納入；另加角色交接與任務簡報。
COMPACT_PROMPT_EXTRA_CONTRACTS = ("handoff", "task-brief")

CORE_PATHS = (
    ".agents/rules",
    ".agents/skills/novel-studio",
    "engine/verified-core",
    "engine/verified-core.manifest.json",
    "runtime/studio/application.py",
    "runtime/studio/author_reserved.py",
    "runtime/studio/author_signoff.py",
    "runtime/studio/continuity.py",
    "runtime/studio/proofread.py",
    "runtime/studio/author_sources.py",
    "runtime/studio/capability_adapters.py",
    "runtime/studio/file_exchange.py",
    "runtime/studio/main.py",
    "runtime/studio/studio_core.py",
    "runtime/studio/task_lock.py",
    "runtime/studio/reader_trust.py",
    "runtime/studio/final_export.py",
    "runtime/studio/work_recipes.py",
    "runtime/studio/role_registry.py",
    "runtime/studio/research_recipes.py",
    "runtime/studio/research_tasks.py",
    "runtime/studio/model_policy.py",
    "runtime/studio/research_commit.py",
    "runtime/studio/research_rules.py",
    "runtime/studio/research_application.py",
    "runtime/studio/manual_research.py",
    "runtime/studio/drive_candidate_handoff.py",
    "runtime/studio/stage34_rules.py",
    "runtime/studio/generation_preflight.py",
    "runtime/studio/scene_feedback.py",
    "runtime/studio/execution_policy.py",
    "runtime/studio/narrative_memory.py",
    "runtime/studio/narrative_state.py",
    "runtime/studio/narrative_journal.py",
    "runtime/studio/narrative_watch.py",
    "runtime/studio/revision_candidates.py",
    "runtime/studio/comparative_eval.py",
    "runtime/studio/project_checkpoint.py",
    "runtime/studio/upgrade_cli.py",
    "runtime/studio/host_workflow.py",
    "runtime/studio/planning.py",
    "runtime/studio/setting_master.py",
    "runtime/studio/setting_registry.py",
    "runtime/studio/style_decisions.py",
    "runtime/studio/zh_tw.py",
    "runtime/mcp",
    "scripts/anti_ai_style_validator.py",
    "scripts/build_portable_release.py",
    "scripts/install_novel_agents.py",
    "scripts/novel_studio_zh_tw.py",
    "scripts/package_safety.py",
    "scripts/portable_package.py",
    "scripts/validate_portable_skill.py",
    "tests/portable/trigger_cases.json",
    "docs/PORTABLE-INSTALLATION.md",
    "docs/NOVEL-WORKFLOW-QUICKSTART.md",
    "docs/HOST-MEMORY-WORKFLOW.md",
    "docs/SDK-DISPATCH-INTEGRATION.md",
    "AGENTS.md",
    "LICENSE",
    "LICENSES.md",
    "NOTICE",
    "SOURCE-PROVENANCE.json",
    "novel-agents.config.json",
    "package.json",
)

CORE_PACKAGE_SCRIPTS = {
    "agents": "python -B .agents/skills/novel-studio/scripts/novel_agents.py",
    "init": "python -B .agents/skills/novel-studio/scripts/novel_agents.py init",
    "status": "python -B .agents/skills/novel-studio/scripts/novel_agents.py status",
    "stats": "python -B .agents/skills/novel-studio/scripts/novel_agents.py stats",
    "studio": "python -B runtime/studio/main.py",
    "studio:recipes": "python -B runtime/studio/main.py --zh-tw list-recipes",
    "studio:adapters": "python -B runtime/studio/main.py --zh-tw adapter-status",
    "mcp": "python -B runtime/mcp/server.py",
    "portable:install": "python -B scripts/install_novel_agents.py install",
    "portable:doctor": "python -B scripts/install_novel_agents.py doctor",
    "portable:bundle": "python -B scripts/build_portable_release.py --json",
    "portable:validate": "python -B scripts/validate_portable_skill.py --mode source",
    "system:check": "python -B .agents/skills/novel-studio/scripts/novel_agents.py system-check",
    "engine:check": "python -B .agents/skills/novel-studio/scripts/novel_agents.py engine-check",
}


class PortablePackageError(PackageSafetyError):
    """Raised when a deterministic package cannot be built safely."""


@dataclass(frozen=True)
class BuiltArtifact:
    path: Path
    sha256: str
    file_count: int


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_version(root: Path = ROOT) -> str:
    payload = json.loads((root / "package.json").read_text(encoding="utf-8"))
    version = payload.get("version")
    if not isinstance(version, str) or not version:
        raise PortablePackageError("package.json version is missing")
    return version


def _frontmatter(text: str) -> str:
    if not text.startswith("---\n"):
        raise PortablePackageError("canonical SKILL.md has no YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise PortablePackageError("canonical SKILL.md frontmatter is not terminated")
    return text[: end + 5]


def portable_skill_text(text: str) -> str:
    """Extract the canonical portable section without maintaining a second skill."""
    if text.count(PORTABLE_START) != 1 or text.count(PORTABLE_END) != 1:
        raise PortablePackageError("canonical SKILL.md must contain one portable core block")
    start = text.index(PORTABLE_START) + len(PORTABLE_START)
    end = text.index(PORTABLE_END)
    if end <= start:
        raise PortablePackageError("canonical portable core block is malformed")
    body = text[start:end].strip()
    return _frontmatter(text) + "\n# Novel Studio｜跨平台小說工作室\n\n" + body + "\n"


def portable_prompt_text(text: str) -> str:
    """Inline the generated skill dependencies; a lone prompt cannot open files."""
    rendered = portable_skill_text(text)
    _, separator, body = rendered.partition("\n---\n")
    if not separator:
        raise PortablePackageError("generated portable skill frontmatter is malformed")
    header = (
        "# Novel Studio｜Prompt-only 可攜入口\n\n"
        "本檔由 canonical `novel-studio/SKILL.md` 確定性產生。將以下內容作為單一系統／專案指令；"
        "若宿主支援 Agent Skills，應改用完整技能資料夾。\n\n"
        "以下資源已內嵌；同名章節即為原始相對路徑的內容。若宿主無法完整載入，請改用技能包，不得省略角色或驗收契約。\n\n"
    )
    with tempfile.TemporaryDirectory(prefix="novel-studio-prompt-") as temporary:
        skill = Path(temporary) / "novel-studio"
        build_portable_skill(skill)
        # Windows temp paths may use 8.3 aliases; both sides of the boundary
        # check must refer to the same canonical root.
        skill = skill.resolve(strict=True)
        resources = {"SKILL.md": body.lstrip()}
        for path in sorted(skill.rglob("*")):
            relative = path.relative_to(skill).as_posix()
            if path.is_file() and (path.suffix in {".md", ".json"} or relative in PORTABLE_LEGAL_FILES) and path.name not in {"SKILL.md", MANIFEST_NAME}:
                resources[relative] = path.read_text(encoding="utf-8")
        anchors = {name: f"resource-{index}" for index, name in enumerate(resources)}
        sections = []
        for name, content in resources.items():
            def rebase(match: re.Match[str]) -> str:
                target = match.group(2).split("#", 1)[0]
                if not target or target.startswith(("https://", "http://", "mailto:")):
                    return match.group(0)
                resolved = ((skill / name).parent / target).resolve()
                if not resolved.is_relative_to(skill) or resolved.relative_to(skill).as_posix() not in anchors:
                    raise PortablePackageError(f"提示包缺少內嵌資源：{name}")
                return f"[{match.group(1)}](#{anchors[resolved.relative_to(skill).as_posix()]})"
            if name.endswith(".md"):
                content = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", rebase, content)
            elif name.endswith(".json"):
                content = "```json\n" + content.rstrip() + "\n```\n"
            else:
                # Extensionless legal terms are plain text, not JSON. Preserve
                # their complete text, including the original final newline.
                content = "```text\n" + content + ("" if content.endswith("\n") else "\n") + "```\n"
            sections.append(f'<a id="{anchors[name]}"></a>\n\n## {name}\n\n{content}')
        return header + "\n\n".join(sections)


_SCHEMA_TYPE_NAMES = {
    "string": "字串", "integer": "整數", "number": "數字", "boolean": "布林值",
    "array": "陣列", "object": "物件", "null": "`null`",
}
_SCHEMA_CONDITION_KEYS = ("allOf", "anyOf", "oneOf", "if", "not", "dependentRequired", "dependentSchemas")
_COMPACT_SUMMARY_DEPTH = 4


def _schema_value(value: object) -> str:
    return f"`{value}`" if isinstance(value, str) else f"`{json.dumps(value, ensure_ascii=False)}`"


class _SchemaSummary:
    """把一份契約的欄位、型別、必填與列舉值轉成 Markdown 條列；條件規則只標示不展開。"""

    def __init__(self, schema: dict[str, object], name: str) -> None:
        self.name = name
        definitions = schema.get("$defs", schema.get("definitions", {}))
        if not isinstance(definitions, dict):
            raise PortablePackageError(f"契約摘要無法解析定義：{name}")
        self.definitions = definitions

    def resolve(self, node: object) -> object:
        for _ in range(16):
            if not isinstance(node, dict) or "$ref" not in node:
                return node
            reference = node["$ref"]
            key = None
            for prefix in ("#/$defs/", "#/definitions/"):
                if isinstance(reference, str) and reference.startswith(prefix):
                    key = reference[len(prefix):]
            if key not in self.definitions:
                raise PortablePackageError(f"契約摘要不支援這個參照：{self.name} {reference}")
            node = {**self.definitions[key], **{k: v for k, v in node.items() if k != "$ref"}}
        raise PortablePackageError(f"契約摘要的參照層數過深：{self.name}")

    def alternatives(self, node: dict[str, object]) -> list[object]:
        options = node.get("oneOf", node.get("anyOf"))
        if isinstance(options, list) and "type" not in node and "properties" not in node:
            return [self.resolve(item) for item in options]
        return []

    def label(self, node: object) -> str:
        node = self.resolve(node)
        if node is False:
            return "不得出現"
        if not isinstance(node, dict) or not node:
            return "任意值"
        if "const" in node:
            return "固定值 " + _schema_value(node["const"])
        if isinstance(node.get("enum"), list):
            return "／".join(_schema_value(item) for item in node["enum"]) + " 其一"
        options = self.alternatives(node)
        if options:
            values = [item for item in options if item != {"type": "null"}]
            nullable = "，或 `null`" if len(values) < len(options) else ""
            if len(values) == 1:
                return self.label(values[0]) + nullable
            return "以下其一：" + "；".join(self.label(item) for item in values) + nullable
        kind = node.get("type", "object" if "properties" in node else None)
        kinds = kind if isinstance(kind, list) else [kind]
        names = [_SCHEMA_TYPE_NAMES.get(str(item), str(item)) for item in kinds if item]
        text = "".join(
            ("" if index == 0 else "或 " if name.startswith("`") else "或") + name for index, name in enumerate(names)
        ) or "任意值"
        if kind == "string":
            if node.get("minLength") == 1:
                text = "非空字串"
            elif isinstance(node.get("minLength"), int) and node["minLength"] > 1:
                text += f"（至少 {node['minLength']} 字元）"
            if "maxLength" in node:
                text += f"（最多 {node['maxLength']} 字元）"
            pattern = node.get("pattern")
            if isinstance(pattern, str) and pattern != "\\S":
                text += f"，格式 `{pattern}`" if len(pattern) <= 64 else "，另有格式限制（見完整契約）"
            if "format" in node:
                text += f"，格式 {node['format']}"
        if kind in ("integer", "number"):
            for key, word in (("minimum", "最小"), ("maximum", "最大")):
                if key in node:
                    text += f"，{word} {node[key]}"
        if kind == "array":
            if isinstance(node.get("minItems"), int) and node["minItems"] > 0:
                text += f"（至少 {node['minItems']} 項）"
            if "maxItems" in node:
                text += f"（最多 {node['maxItems']} 項）"
            if node.get("uniqueItems"):
                text += "，不可重複"
            item = self.resolve(node.get("items", {}))
            text += "，每項為物件，欄位如下" if self.object_fields(item) else "，每項：" + self.label(item)
        if self.object_fields(node) and node.get("additionalProperties") is False:
            text += "，只收列出的欄位"
        return text

    def object_fields(self, node: object) -> dict[str, object] | None:
        node = self.resolve(node)
        if isinstance(node, dict) and isinstance(node.get("properties"), dict):
            return node
        return None

    def nested(self, node: object) -> dict[str, object] | None:
        node = self.resolve(node)
        if not isinstance(node, dict):
            return None
        if node.get("type") == "array":
            return self.object_fields(node.get("items", {}))
        for option in self.alternatives(node):
            fields = self.object_fields(option)
            if fields:
                return fields
        return self.object_fields(node)

    def lines(self, node: object, depth: int = 0) -> list[str]:
        node = self.object_fields(node)
        if node is None:
            return []
        indent = "  " * depth
        required = set(node.get("required", []))
        rendered: list[str] = []
        for key, value in node["properties"].items():
            rendered.append(f"{indent}- `{key}`（{'必填' if key in required else '選填'}）：{self.label(value)}")
            child = self.nested(value)
            if child is not None:
                if depth + 1 >= _COMPACT_SUMMARY_DEPTH:
                    rendered.append(f"{indent}  - 更深的巢狀欄位未展開。")
                else:
                    rendered.extend(self.lines(child, depth + 1))
        conditions = [key for key in _SCHEMA_CONDITION_KEYS if key in node]
        if conditions:
            rendered.append(f"{indent}- 另有條件規則（{'、'.join(conditions)}），本摘要未展開；以完整契約為準。")
        return rendered


def _compact_contract_names(skill: Path, recipes: dict[str, object]) -> list[str]:
    kinds = {
        str(item["kind"])
        for recipe in recipes["recipes"]
        for item in recipe["deliverables"]
        if item.get("required")
    }
    kinds.update(COMPACT_PROMPT_EXTRA_CONTRACTS)
    return sorted(kind for kind in kinds if (skill / "contracts" / f"{kind}.schema.json").is_file())


def _compact_recipe_summary(recipes: dict[str, object]) -> str:
    lines = [
        "`work-recipes.json` 仍是機器權威；本節只摘出選擇、交付與驗收需要的欄位，配方 ID、角色 ID 與交付種類維持原值。",
    ]
    for recipe in recipes["recipes"]:
        inputs = recipe["inputs"]
        permissions = recipe["permissions"]
        allowed = [key for key, value in permissions.items() if value is True]
        denied = [key for key, value in permissions.items() if value is not True]
        deliverables = [
            f"`{item['kind']}` `{PurePath(item['path_template']).name}`（`{item['owner_role']}`{'' if item.get('required') else '，選填'}）"
            for item in recipe["deliverables"]
        ]
        lines += [
            "",
            f"### `{recipe['recipe_id']}`｜{recipe['title_zh_tw']}",
            "",
            f"- 用途：{recipe['purpose_zh_tw']}",
            f"- 主要模式：`{recipe['primary_mode']}`；角色：" + "、".join(f"`{role}`" for role in recipe["assigned_roles"]),
            "- 必要輸入：" + ("、".join(f"`{item['input_id']}`" for item in inputs if item.get("required")) or "無")
            + "；選填：" + ("、".join(f"`{item['input_id']}`" for item in inputs if not item.get("required")) or "無"),
            "- 交付：" + "、".join(deliverables),
            "- 權限：允許 " + ("、".join(f"`{key}`" for key in allowed) or "無") + "；不允許 " + ("、".join(f"`{key}`" for key in denied) or "無"),
            "- 驗收：" + _sentences(recipe["acceptance_criteria"]),
            "- 硬性限制：" + _sentences(recipe["hard_constraints"]),
        ]
    return "\n".join(lines) + "\n"


def _sentences(items: list[str]) -> str:
    return "；".join(item.rstrip("。") for item in items) + "。" if items else "無"


def portable_prompt_compact_text(text: str) -> str:
    """Prompt-only 精簡版：給只能放幾萬字元指令或脈絡的宿主。

    收 SKILL 可攜核心、權威、路由、配方說明、可攜模式與全部角色卡全文，再加上配方與
    必要契約的欄位摘要及授權文件；不收來源紀錄、研究證據與其他參考。完整內容仍由
    portable_prompt_text 產生，兩者互不影響。
    """
    rendered = portable_skill_text(text)
    _, separator, body = rendered.partition("\n---\n")
    if not separator:
        raise PortablePackageError("generated portable skill frontmatter is malformed")
    with tempfile.TemporaryDirectory(prefix="novel-studio-prompt-") as temporary:
        skill = Path(temporary) / "novel-studio"
        build_portable_skill(skill)
        skill = skill.resolve(strict=True)
        documents = {"SKILL.md": body.lstrip()}
        for relative in COMPACT_PROMPT_DOCUMENTS:
            documents[relative] = (skill / relative).read_text(encoding="utf-8")
        for path in sorted((skill / "references/roles").glob("*.md")):
            documents[path.relative_to(skill).as_posix()] = path.read_text(encoding="utf-8")
        recipes = json.loads((skill / "references/work-recipes.json").read_text(encoding="utf-8"))
        contracts = {
            f"contracts/{name}.schema.json": json.loads((skill / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8"))
            for name in _compact_contract_names(skill, recipes)
        }
        legal = {name: (skill / name).read_text(encoding="utf-8") for name in PORTABLE_LEGAL_FILES}
        anchors = {name: f"resource-{index}" for index, name in enumerate([*documents, *legal])}
        anchors["references/work-recipes.json"] = "recipe-summary"
        anchors.update({name: "contract-" + PurePath(name).name.removesuffix(".schema.json") for name in contracts})

        def rebase(name: str, content: str) -> str:
            def replace(match: re.Match[str]) -> str:
                target = match.group(2).split("#", 1)[0]
                if not target or target.startswith(("https://", "http://", "mailto:")):
                    return match.group(0)
                resolved = ((skill / name).parent / target).resolve()
                if not resolved.is_relative_to(skill) or not resolved.is_file():
                    raise PortablePackageError(f"提示包缺少內嵌資源：{name}")
                relative = resolved.relative_to(skill).as_posix()
                if relative in anchors:
                    return f"[{match.group(1)}](#{anchors[relative]})"
                return f"{match.group(1)}（精簡版未內嵌：`{relative}`）"
            return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace, content)

        sections = [
            f'<a id="{anchors[name]}"></a>\n\n## {name}\n\n{rebase(name, content)}'
            for name, content in documents.items()
        ]
        sections.append(
            '<a id="recipe-summary"></a>\n\n## 工作配方摘要：references/work-recipes.json\n\n'
            + _compact_recipe_summary(recipes)
        )
        for name, schema in contracts.items():
            summary = _SchemaSummary(schema, name)
            heading = [f'<a id="{anchors[name]}"></a>', "", f"## 契約欄位摘要：{name}", ""]
            for key in ("title", "description"):
                if isinstance(schema.get(key), str):
                    heading.append(f"- {'名稱' if key == 'title' else '說明'}：{schema[key]}")
            sections.append("\n".join(heading + summary.lines(schema)) + "\n")
        for name, content in legal.items():
            if name.endswith(".md"):
                content = rebase(name, content)
            else:
                content = "```text\n" + content + ("" if content.endswith("\n") else "\n") + "```\n"
            sections.append(f'<a id="{anchors[name]}"></a>\n\n## {name}\n\n{content}')
    header = (
        "# Novel Studio｜Prompt-only 精簡入口\n\n"
        "本檔由 canonical `novel-studio/SKILL.md` 確定性產生，供只能放入單一系統／專案指令、容量放不下完整提示包的宿主使用；"
        f"全文以 {COMPACT_PROMPT_MAX_CHARACTERS:,} 字元為上限。宿主支援 Agent Skills 時改用技能資料夾，容量足夠時改用完整提示包。\n\n"
        "已內嵌：SKILL 可攜核心、權威規則、角色路由、配方說明、可攜模式、十一張角色卡全文、工作配方摘要、必要契約的欄位摘要與授權文件。"
        "契約只列欄位、型別、必填與列舉值，條件規則未展開；JSON 是否合格以完整契約或 Repository Mode 驗證為準。"
        "不含來源紀錄（provenance）、研究證據檔與其他參考。標為「精簡版未內嵌」的資源沒有載入：需要時如實說明並改用完整提示包或技能資料夾，"
        "不得假稱已讀取，也不得把精簡版當成完整載入。\n\n"
    )
    result = header + "\n\n".join(sections)
    if len(result) > COMPACT_PROMPT_MAX_CHARACTERS:
        raise PortablePackageError(
            f"精簡提示包有 {len(result):,} 字元，超過 {COMPACT_PROMPT_MAX_CHARACTERS:,} 字元上限；請縮短內嵌文件，不得截斷後發布。"
        )
    return result


def _assert_safe_destination(source: Path, destination: Path) -> None:
    source = source.resolve()
    destination = destination.resolve()
    if destination == source or destination in source.parents or source in destination.parents:
        raise PortablePackageError("destination must not overlap the canonical skill")
    if destination == ROOT.resolve():
        raise PortablePackageError("refusing to replace the repository root")


def _read_approved_regular(source: Path, approved: set[Path]) -> bytes:
    if source not in approved:
        raise PortablePackageError(f"來源未列入受控清單：{source.name}")
    if not source.is_file() or source.is_symlink():
        raise PortablePackageError(f"source is missing, not regular, or a symlink: {source}")
    if any(item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()) for item in source.parents):
        raise PortablePackageError("封裝來源不得經過符號連結或目錄接合點。")
    payload = source.read_bytes()
    if source.name != "novel.project.json":
        check_payload(source.name, payload)
    return payload


def _public_craft_index(payload: bytes, module_ids: set[str]) -> bytes:
    """Publish only the module routing required by research_application.index.

    Private source records never become an intermediate output. Accepting the
    same projection also keeps core -> skill/installer rebuilds idempotent.
    """
    try:
        if len(payload) > 1_000_000 or not module_ids or len(module_ids) > 99:
            raise ValueError("invalid bounded index")
        source = json.loads(payload)
        if source.get("schema") not in {"novel-studio-optional-craft-sources/1", PUBLIC_CRAFT_SCHEMA}:
            raise ValueError("unknown source index schema")
        sections = source["sections"]
        if not isinstance(sections, list) or len(sections) != len(module_ids):
            raise ValueError("incomplete module routing")
        routing = [{"module_id": item["module_id"], "section_id": item["section_id"]} for item in sections]
        if {item["module_id"] for item in routing} != module_ids:
            raise ValueError("unknown or duplicate module")
        if {item["section_id"] for item in routing} != {f"S{n:02d}" for n in range(1, len(routing) + 1)}:
            raise ValueError("unknown or duplicate section")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise PortablePackageError("無法建立研究來源分發投影；未輸出私人來源索引。") from exc
    result = {
        "schema": PUBLIC_CRAFT_SCHEMA,
        "distribution_projection": True,
        "authority": "optional_advisory_only_no_R3_R4_promotion",
        "counts": {"sections": len(routing)},
        "sections": sorted(routing, key=lambda item: item["section_id"]),
        "source_evidence": {
            "availability": "OWNER_ONLY_NOT_BUNDLED",
            "verification": "NOT_REVERIFIED",
            "private_registry_modified": False,
        },
        "resolve": [
            "本檔只把模組對應到 RESEARCH-GUIDE.md 的章節，未附私人案例、終選紀錄或來源定位。",
            "手冊可作有界技法參考；本包不能據此重新核對原始證據或宣稱研究信用。",
            "原始資料持有者須在自己的既有授權範圍另行核對私有 registry；本包不提供存取權或查核收據。",
            "歷史來源 manifest 中的原始索引 hash 不是本投影檔 hash；目前分發位元組以 INSTALL-MANIFEST.json 為準。",
        ],
        "limitations": {
            "private_source_metadata_included": False,
            "novel_text_included": False,
            "source_bytes_included": False,
            "new_original_read": False,
            "reader_effect_test": False,
            "R3_R4_promotion": False,
        },
    }
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# ---- 來源與鎖定紀錄的分發投影 ------------------------------------------------------------------------------
# 這幾份紀錄是為維護倉庫寫的：上游位址、維護歷史、只供倉庫閘門使用的清單，都不是安裝包使用者需要的內容。
# 每一次建置都依結構改寫（不是選項，也不靠任何名單）：位址依角色換成中性代稱，歷史與清單不附，
# 受影響的雜湊依實際輸出的位元組重算。已投影的輸入原樣通過，所以核心重建自己時結果不變。
DISTRIBUTION_PROJECTION_SCHEMA = "novel-studio-distribution-projection/1"
NEUTRAL_RESOURCE_SOURCE = "private-upstream:resource-library-source"
NEUTRAL_ENGINE_SOURCE = "private-upstream:verified-engine-source"
NEUTRAL_ENGINE_SKILL_FOLDER = "skill-distribution"
PROVENANCE_NAME = "SOURCE-PROVENANCE.json"
PROVENANCE_DISTRIBUTED_KEYS = ("schemaVersion", "sources", "candidateSnapshotsActivated", "licenseNote")
CORE_CONFIG_NAME = "novel-agents.config.json"
CONFIG_MAINTAINER_ISOLATION_KEYS = ("deniedContentSignatures", "deniedSourceBlobSha1")
RESOURCE_MANIFEST_NAME = "resource-library.manifest.json"
RESOURCE_MANIFEST_TAIL = ("references", "source-derived", RESOURCE_MANIFEST_NAME)
SEPIA_MANIFEST_NAMES = frozenset({"sepia-integration.manifest.json", "sepia-integration.pre-20261021.json"})
SEPIA_HISTORY_KEYS = ("integrationWiringMaintenance",)
ENGINE_MANIFEST_TAIL = ("engine", "verified-core.manifest.json")
_ENGINE_SKILL_FOLDER_RE = re.compile(r"^skill-[0-9a-f]{32}(?=/|$)")
# 引擎備份代號的開頭是維護者私人備份的名稱；公開時換成中性名稱，結尾的版本片段保留。
NEUTRAL_ENGINE_BACKUP_STEM = "verified-engine"
NEUTRAL_ENGINE_BACKUP_TITLE = "Verified Engine"
_ENGINE_BACKUP_ID_RE = re.compile(r"^(?P<stem>[A-Za-z0-9][A-Za-z0-9._-]*?)-full-(?P<suffix>[0-9a-f]{7,40})$")
# 引擎裡為分發而改寫的檔案：引擎清單改記實際出貨的位元組的雜湊（不留原始檔的雜湊，見 _project_engine_manifest）。
ENGINE_ROOT_TAIL = ("engine", "verified-core")
ENGINE_BACKUP_SCRIPT = "scripts/standalone_backup.py"
# 只給維護者看的段落：來源文件用這一對註解包起來，安裝包裡整段不附。
MAINTAINER_ONLY_START = "<!-- MAINTAINER-ONLY-START -->"
MAINTAINER_ONLY_END = "<!-- MAINTAINER-ONLY-END -->"
# 只描述維護者自己環境的參考文件：安裝包裡換成一段說明，連結仍然有效。
MAINTAINER_REFERENCE_STUBS = {
    "single-environment.md": (
        "# 單一環境整合（不隨安裝包提供）\n\n"
        "這份安裝包不含「單一環境」整合：把 Novel Studio 接上雲端宿主與外部寫作程式的那一組程式、設定與驗收紀錄，"
        "只存在維護者的完整倉庫裡，這裡沒有，也做不了。\n\n"
        "- 在這份安裝包裡，照 [本機核心接入](local-core.md) 與 [第一次使用與接續](first-session.md) 工作即可，不需要這份文件。\n"
        "- 其他文件提到「單一環境」「整合候選」或要求完整倉庫的步驟，在這裡都做不了；如實告訴作者，不要嘗試重建或安裝任何東西。\n"
    ),
}
CONFIG_MAINTAINER_TOP_LEVEL_KEYS = ("v3Release",)
ENGINE_RESEARCH_PREFIX = "references/"
# 除了 references/ 底下的研究資料，建置期間還可以換掉的引擎程式（公開版把寫死的非官方網站網址換成收回標記）。
ENGINE_OVERRIDE_FILES = frozenset({"scripts/chapter_research_db.py"})
# 文字檔的副檔名：引擎檢查算雜湊前會把這些檔案的 CRLF 換成 LF（壓縮檔等二進位檔案裡碰巧有 0D 0A 不算換行）。
ENGINE_TEXT_SUFFIXES = frozenset({".json", ".md", ".txt", ".py", ".yaml", ".yml", ".csv"})
CORE_MODULE_INDEX_RELATIVE = "references/internalized-craft-system.json"
# 建置期間要換掉的引擎研究資料：引擎資料夾（絕對路徑）→ 相對路徑 → 投影後的位元組。只由 engine_file_overrides 設定。
_ENGINE_FILE_OVERRIDES: dict[Path, dict[str, bytes]] = {}


@contextmanager
def engine_file_overrides(root: Path, files: Mapping[str, bytes] | None) -> Iterator[None]:
    """建置期間，把 `root` 的引擎研究資料換成呼叫端給的內容（公開版的研究資料投影）。

    只接受引擎 `references/` 底下的檔案與 `ENGINE_OVERRIDE_FILES` 列出的程式；換掉的每個檔案，引擎清單都改記實際出貨的位元組的雜湊
    （不留原始檔的雜湊：原始檔的雜湊可以拿來確認對來源檔名的猜測），引擎檢查照出貨的位元組核對。離開時還原，不影響之後的建置。
    """
    engine = (Path(root).resolve() / Path(*ENGINE_ROOT_TAIL))
    files = dict(files or {})
    for relative, payload in files.items():
        parts = Path(relative).parts
        if (not (relative.startswith(ENGINE_RESEARCH_PREFIX) or relative in ENGINE_OVERRIDE_FILES) or ".." in parts
                or Path(relative).is_absolute() or not isinstance(payload, bytes)):
            raise PortablePackageError(f"引擎覆寫只接受 references/ 底下的檔案與指定的引擎程式：{relative}")
        if not (engine / relative).is_file():
            raise PortablePackageError(f"引擎覆寫指向不存在的檔案：{relative}")
        if (Path(relative).suffix.casefold() in ENGINE_TEXT_SUFFIXES and b"\r\n" in payload
                and b"\r\n" not in (engine / relative).read_bytes()):
            # 引擎的檢查算雜湊前會把 CRLF 換成 LF；出貨的檔案帶 CRLF，清單記的（實際位元組的）雜湊就對不上。
            raise PortablePackageError(f"引擎覆寫的內容帶 CRLF 換行，原檔卻是 LF：{relative}")
    previous = _ENGINE_FILE_OVERRIDES.get(engine)
    if files:
        _ENGINE_FILE_OVERRIDES[engine] = files
    try:
        yield
    finally:
        if previous is None:
            _ENGINE_FILE_OVERRIDES.pop(engine, None)
        else:
            _ENGINE_FILE_OVERRIDES[engine] = previous


def _engine_override(source: Path) -> bytes | None:
    """這個來源檔若是建置中被換掉的引擎研究資料，回傳要寫出的內容。"""
    if not _ENGINE_FILE_OVERRIDES:
        return None
    resolved = source.resolve()
    for engine, files in _ENGINE_FILE_OVERRIDES.items():
        if resolved.is_relative_to(engine):
            return files.get(resolved.relative_to(engine).as_posix())
    return None


def _projection_dump(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _projection_marker(*, withheld_keys: int = 0, withheld_entries: int = 0, rewritten: Iterable[str] = ()) -> dict[str, object]:
    return {
        "schema": DISTRIBUTION_PROJECTION_SCHEMA,
        "distribution_projection": True,
        "availability": "MAINTAINER_ONLY_NOT_BUNDLED",
        "withheldTopLevelKeyCount": withheld_keys,
        "withheldHistoryEntryCount": withheld_entries,
        "rewrittenFields": list(rewritten),
        "resolve": [
            "本檔是分發投影：維護倉庫的上游位址以中性代稱取代，維護歷史與只供維護倉庫使用的清單不隨包散布。",
            "紀錄裡互相指向的雜湊，依本安裝包實際附帶的位元組重算；目前分發位元組以 INSTALL-MANIFEST.json 為準。",
            "原始紀錄由維護者保管；本包不提供存取權，也不能據此重新核對維護倉庫的歷史。",
        ],
    }


def is_distribution_projection(value: object) -> bool:
    marker = value.get("distributionProjection") if isinstance(value, dict) else None
    return isinstance(marker, dict) and marker.get("schema") == DISTRIBUTION_PROJECTION_SCHEMA


def _load_record(payload: bytes) -> dict[str, object]:
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("record is not an object")
    return value


# 公開版不帶原始備份與私人上游的「釘選」（雜湊與提交代號）：它們指向的備份與紀錄不在安裝包裡，
# 而其中一部分（還原用的輔助程式、整個壓縮檔、整棵樹）是原始、沒有中性化的內容的雜湊，可以拿來驗證對私人名稱的猜測。
# 引擎檢查只要求這幾個欄位的格式與彼此一致，所以全部換成同一個中性值（同一句話的 SHA-256 與 SHA-1）。
WITHHELD_PIN_PHRASE = b"withheld by the distribution projection"
WITHHELD_DIGEST = hashlib.sha256(WITHHELD_PIN_PHRASE).hexdigest()
WITHHELD_REVISION = hashlib.sha1(WITHHELD_PIN_PHRASE).hexdigest()  # 不是安全用的雜湊：這是 40 位的提交代號的形狀
# 備份代號：名稱與版本片段都是中性的（版本片段原本是私人提交代號的前 12 碼）。
NEUTRAL_ENGINE_BACKUP_ID = f"{NEUTRAL_ENGINE_BACKUP_STEM}-full-{WITHHELD_REVISION[:12]}"
_OFFSET_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(\.\d+)?)?([+-])(\d{2}):(\d{2})$")


def _withhold(container: object, key: str, neutral: str) -> bool:
    """`container[key]` 若存在且不是中性值就換掉；回傳有沒有改。"""
    if isinstance(container, dict) and isinstance(container.get(key), str) and container[key] != neutral:
        container[key] = neutral
        return True
    return False


def _withhold_manifest_pins(value: dict[str, object]) -> bool:
    changed = False
    for key in ("active_revision", "expected_git_tree", "expected_skill_commit"):
        changed |= _withhold(value, key, WITHHELD_REVISION)
    changed |= _withhold(value, "integrity_gate_output_sha256", WITHHELD_DIGEST)
    changed |= _withhold(value.get("local_restore_drill"), "actual_git_tree", WITHHELD_REVISION)
    helpers = value.get("helper_files")
    for entry in helpers.values() if isinstance(helpers, dict) else ():
        changed |= _withhold(entry, "sha256", WITHHELD_DIGEST)
    archive = value.get("archive")
    if isinstance(archive, dict):
        changed |= _withhold(archive, "decoded_sha256", WITHHELD_DIGEST)
        for part in archive.get("parts") if isinstance(archive.get("parts"), list) else ():
            changed |= _withhold(part, "sha256", WITHHELD_DIGEST)
    return changed


def _withhold_resource_pins(source: dict[str, object]) -> bool:
    """資源庫上游（私人倉庫）的提交與樹：公開版只留中性值。"""
    changed = False
    for key in ("commit", "tree"):
        changed |= _withhold(source, key, WITHHELD_REVISION)
    return changed


def _withhold_provenance_pins(source: dict[str, object]) -> bool:
    changed = False
    for key in ("commit", "activeRevision", "expectedTree"):
        changed |= _withhold(source, key, WITHHELD_REVISION)
    for key in ("latestPointerSha256", "activeVerificationSha256"):
        changed |= _withhold(source, key, WITHHELD_DIGEST)
    changed |= _withhold(source.get("archive"), "decodedSha256", WITHHELD_DIGEST)
    candidate = source.get("inactiveCandidate")
    for key in ("revision", "tree"):
        changed |= _withhold(candidate, key, WITHHELD_REVISION)
    for key in ("pointerSha256", "manifestSha256"):
        changed |= _withhold(candidate, key, WITHHELD_DIGEST)
    return changed


def _utc_timestamps(value: object) -> int:
    """帶本地時區位移的時間改成同一時刻的 UTC（Z）：本地時間與時區位移會透露作者的作息與所在地。回傳改了幾個。"""
    changed = 0
    if isinstance(value, dict):
        children = list(value.items())
    elif isinstance(value, list):
        children = list(enumerate(value))
    else:
        return 0
    for key, child in children:
        if isinstance(child, str):
            match = _OFFSET_TIMESTAMP_RE.match(child)
            if match and (match.group(9), match.group(10)) != ("00", "00"):
                year, month, day, hour, minute, second = (int(match.group(i)) if match.group(i) else 0 for i in range(1, 7))
                offset = timedelta(hours=int(match.group(9)), minutes=int(match.group(10)))
                zone = timezone(offset if match.group(8) == "+" else -offset)
                utc = datetime(year, month, day, hour, minute, second, tzinfo=zone).astimezone(timezone.utc)
                value[key] = utc.strftime("%Y-%m-%dT%H:%M:%S") + (match.group(7) or "") + "Z"
                changed += 1
        else:
            changed += _utc_timestamps(child)
    return changed


def _project_resource_manifest(payload: bytes) -> bytes:
    value = _load_record(payload)
    if is_distribution_projection(value):
        return payload
    source = value["source"]
    if not isinstance(source, dict) or not isinstance(source.get("repository"), str) or not source["repository"]:
        raise ValueError("resource manifest has no source repository")
    source["repository"] = NEUTRAL_RESOURCE_SOURCE
    rewritten = ["source.repository"]
    if _withhold_resource_pins(source):
        rewritten.append("source.pins")
    blobs = value.get("sanitizedSourceBlobs")
    changed_blobs = False
    for blob in blobs if isinstance(blobs, list) else ():
        changed_blobs |= _withhold(blob, "blobSha1", WITHHELD_REVISION)
    if changed_blobs:
        rewritten.append("sanitizedSourceBlobs[].blobSha1")
    value["distributionProjection"] = _projection_marker(rewritten=rewritten)
    return _projection_dump(value)


def _project_sepia_manifest(payload: bytes) -> bytes:
    value = _load_record(payload)
    if is_distribution_projection(value):
        return payload
    entries = 0
    for key in SEPIA_HISTORY_KEYS:
        if key not in value:
            continue
        if not isinstance(value[key], list):
            raise ValueError("maintenance history is not a list")
        entries += len(value[key])
        value[key] = []
    rewritten = ["timestamps"] if _utc_timestamps(value) else []
    value["distributionProjection"] = _projection_marker(withheld_entries=entries, rewritten=rewritten)
    return _projection_dump(value)


def _git_blob_sha1(payload: bytes) -> str:
    """Git 物件代號（blob）：引擎清單同時記著它；這是檔案身分，不是安全用的雜湊。"""
    return hashlib.sha1(b"blob %d\0" % len(payload) + payload).hexdigest()


def _project_engine_manifest(payload: bytes, engine_files: Mapping[str, tuple[bytes, bytes]] | None = None,
                             transformed: object = None, excluded: object = None) -> bytes:
    """來源備份清單：技能資料夾代號（帳號範圍）換成中性標籤；為分發而改寫的引擎檔，改記實際出貨的位元組。

    原始檔的雜湊、大小與 Git 物件代號不留：拿它們可以驗證對來源檔名的猜測（用公開的資料還原、再比對雜湊）。
    `engine_files` 是被改寫的引擎檔（相對路徑 → 原始位元組、出貨位元組）；`transformed` 是倉庫設定檔登記的
    transformedSourceFiles（倉庫自己已改寫過的檔案，清單裡記的是更早的上游版本）。清單記的檔案對不上就拒絕。
    """
    value = _load_record(payload)
    tracked = value["tracked_files"]
    if not isinstance(tracked, list) or not isinstance(value.get("skill_path"), str):
        raise ValueError("engine manifest has an unexpected shape")
    changed = False

    def neutral(text: object) -> str:
        nonlocal changed
        if not isinstance(text, str):
            raise ValueError("engine manifest path is not text")
        result = _ENGINE_SKILL_FOLDER_RE.sub(NEUTRAL_ENGINE_SKILL_FOLDER, text)
        changed = changed or result != text
        return result

    value["skill_path"] = neutral(value["skill_path"])
    entries: dict[str, dict[str, object]] = {}
    for item in tracked:
        if not isinstance(item, dict):
            raise ValueError("engine manifest entry is not an object")
        item["path"] = neutral(item.get("path"))
        entries[str(item["path"]).partition("/")[2]] = item
    repository_transformed = {item.get("path"): item for item in transformed or [] if isinstance(item, dict)}
    for relative, (original, projected) in sorted((engine_files or {}).items()):
        if projected == original:
            continue
        entry = entries.get(relative)
        if entry is None:
            raise ValueError("a rewritten engine file is absent from the engine manifest")
        known = repository_transformed.get(relative)
        if known is not None:
            if known.get("materializedSha256") != sha256_bytes(original):
                raise ValueError("a repository-transformed engine file does not match its recorded hash")
            recorded = known.get("sourceSha256")
        else:
            recorded = sha256_bytes(original)
        if entry.get("sha256") != recorded:
            raise ValueError("the engine manifest does not record the file that was rewritten")
        entry.update({"sha256": sha256_bytes(projected), "bytes": len(projected), "git_object_sha": _git_blob_sha1(projected)})
        changed = True
    _engine_backup_identity(value)  # 認不出寫法就拒絕
    if value.get("backup_id") != NEUTRAL_ENGINE_BACKUP_ID:
        # 版本片段是原始私人提交代號的前 12 碼：不留，換成與其他釘選一樣的中性值。
        value["backup_id"] = NEUTRAL_ENGINE_BACKUP_ID
        changed = True
    # 原始備份與私人上游的釘選（還原輔助程式、整個壓縮檔與各分段、整棵樹、提交代號）：安裝包裡沒有它們指向的東西。
    changed |= _withhold_manifest_pins(value)
    # 上游有、但沒有以原樣出貨的檔案（不具現化的三個，與倉庫自己改寫過的）：清單與設定檔記的是上游那一版的雜湊，
    # 公開版沒有東西可以對它核對，兩邊都換成同一個中性值（引擎檢查只要求兩邊一致）。
    rewritten_paths = {relative for relative, (original, projected) in (engine_files or {}).items() if projected != original}
    upstream_only = {item.get("path") for item in excluded or [] if isinstance(item, dict)}
    upstream_only |= {item.get("path") for item in transformed or [] if isinstance(item, dict)} - rewritten_paths
    for relative in sorted(path for path in upstream_only if isinstance(path, str)):
        entry = entries.get(relative)
        if entry is not None:
            changed |= _withhold(entry, "sha256", WITHHELD_DIGEST)
            changed |= _withhold(entry, "git_object_sha", WITHHELD_REVISION)
    return _projection_dump(value) if changed else payload


def _engine_backup_identity(manifest: dict[str, object]) -> tuple[str, str]:
    """備份代號拆成名稱與版本片段；認不出寫法就拒絕，不猜哪一段是私人名稱。"""
    backup_id = manifest.get("backup_id")
    match = _ENGINE_BACKUP_ID_RE.fullmatch(backup_id) if isinstance(backup_id, str) else None
    if match is None:
        raise ValueError("engine manifest backup id has an unexpected shape")
    return match.group("stem"), match.group("suffix")


def _project_engine_backup_script(payload: bytes, engine_manifest: bytes) -> bytes:
    """引擎的備份程式裡寫著同一個私人名稱（連字號與首字大寫兩種寫法）：照備份代號認出它，換成中性名稱。"""
    stem, _ = _engine_backup_identity(_load_record(engine_manifest))
    if stem == NEUTRAL_ENGINE_BACKUP_STEM:
        return payload
    text = payload.decode("utf-8")
    title = stem.replace("-", " ").replace("_", " ").title()
    projected = text.replace(stem, NEUTRAL_ENGINE_BACKUP_STEM).replace(title, NEUTRAL_ENGINE_BACKUP_TITLE)
    if re.search(re.escape(stem).replace("\\-", "[-_ ]?"), projected, flags=re.IGNORECASE):
        raise ValueError("the engine backup script still names the private backup after projection")
    return projected.encode("utf-8")


def _strip_maintainer_only(payload: bytes) -> bytes:
    """拿掉來源文件裡標成只給維護者看的段落；標記不成對時拒絕，不輸出半段。"""
    text = payload.decode("utf-8")
    if MAINTAINER_ONLY_START not in text and MAINTAINER_ONLY_END not in text:
        return payload
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        marker = line.strip()
        if marker == MAINTAINER_ONLY_START:
            if inside:
                raise ValueError("nested maintainer-only marker")
            inside = True
        elif marker == MAINTAINER_ONLY_END:
            if not inside:
                raise ValueError("maintainer-only end marker without a start")
            inside = False
        elif MAINTAINER_ONLY_START in line or MAINTAINER_ONLY_END in line:
            raise ValueError("maintainer-only markers must stand on their own lines")
        elif not inside:
            kept.append(line)
    if inside:
        raise ValueError("maintainer-only start marker without an end")
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).encode("utf-8")


def _project_core_config(payload: bytes, engine_files: dict[str, tuple[bytes, bytes]] | None = None) -> bytes:
    """設定檔的分發投影。

    倉庫閘門用來拒絕特定內容的兩份清單與發布進度區塊只對維護倉庫有意義，安裝包裡沒有程式讀它們。
    `engine_files` 是被投影改寫的引擎檔（相對路徑 → 原始位元組、投影後位元組）：引擎清單改記出貨的位元組的雜湊，
    所以倉庫設定檔裡原本登記為「已改寫」的那一筆（來源雜湊→改寫雜湊）在安裝包裡拿掉；其餘登記照舊。
    """
    value = _load_record(payload)
    isolation = value["isolation"]
    if not isinstance(isolation, dict):
        raise ValueError("core config has no isolation block")
    changed = False
    for key in [key for key in CONFIG_MAINTAINER_ISOLATION_KEYS if key in isolation]:
        del isolation[key]
        changed = True
    for key in [key for key in CONFIG_MAINTAINER_TOP_LEVEL_KEYS if key in value]:
        del value[key]
        changed = True
    for key in ("sourceRevision", "sourceTree"):
        changed |= _withhold(value.get("engine"), key, WITHHELD_REVISION)
    for relative, (original, projected) in sorted((engine_files or {}).items()):
        if projected == original:
            continue
        transformed = value["engine"]["transformedSourceFiles"]
        if not isinstance(transformed, list) or any(not isinstance(item, dict) for item in transformed):
            raise ValueError("engine transformed list has an unexpected shape")
        # 倉庫裡已經改寫過的引擎檔，為分發再改寫一次之後：引擎清單改記出貨的位元組，這一筆「來源→改寫」就不再需要。
        known = [item for item in transformed if item.get("path") == relative]
        if known:
            if len(known) != 1 or known[0].get("materializedSha256") != sha256_bytes(original):
                raise ValueError("a repository-transformed engine file does not match its recorded hash")
            value["engine"]["transformedSourceFiles"] = [item for item in transformed if item.get("path") != relative]
            changed = True
    # 上游有、但沒有以原樣出貨的檔案（不具現化的、與倉庫自己改寫過的）：記的是上游那一版的雜湊，公開版沒有東西可以對它核對。
    # 引擎清單的對應項目換成同一個中性值（引擎檢查只要求兩邊一致）。
    engine = value.get("engine")
    if isinstance(engine, dict):
        for item in engine.get("excludedSourceFiles") or []:
            changed |= _withhold(item, "sha256", WITHHELD_DIGEST)
        for item in engine.get("transformedSourceFiles") or []:
            changed |= _withhold(item, "sourceSha256", WITHHELD_DIGEST)
    return _projection_dump(value) if changed else payload


def _engine_distribution_files(root: Path, approved: set[Path]) -> dict[str, tuple[bytes, bytes]]:
    """被分發投影改寫的引擎檔：相對於引擎資料夾的路徑 → （原始位元組、投影後位元組）。"""
    manifest = _read_approved_regular(root / "engine/verified-core.manifest.json", approved)
    engine = root / Path(*ENGINE_ROOT_TAIL)
    script = _read_approved_regular(engine / ENGINE_BACKUP_SCRIPT, approved)
    files = {ENGINE_BACKUP_SCRIPT: (script, _project_engine_backup_script(script, manifest))}
    for relative, projected in sorted(_ENGINE_FILE_OVERRIDES.get(engine.resolve(), {}).items()):
        files[relative] = (_read_approved_regular(engine / relative, approved), projected)
    return files


def _engine_projection_inputs(root: Path, approved: set[Path]) -> tuple[dict[str, tuple[bytes, bytes]], object, object]:
    """引擎清單與設定檔的投影共用的輸入：被改寫的引擎檔，以及倉庫設定檔登記的 transformedSourceFiles 與 excludedSourceFiles。"""
    files = _engine_distribution_files(root, approved)
    engine = _load_record(_read_approved_regular(root / CORE_CONFIG_NAME, approved))["engine"]
    return files, engine["transformedSourceFiles"], engine["excludedSourceFiles"]


def _project_provenance(payload: bytes, *, resource_manifest: bytes, sepia_manifest: bytes, engine_manifest: bytes,
                        core_config: bytes | None = None) -> bytes:
    value = _load_record(payload)
    sources = value["sources"]
    if not isinstance(sources, list):
        raise ValueError("provenance sources are not a list")
    rewritten: list[str] = []
    roles: list[str] = []
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise ValueError("provenance source is not an object")
        if "resourceManifest" in source:
            roles.append("resource")
            source["repository"] = NEUTRAL_RESOURCE_SOURCE
            source["resourceManifestSha256"] = sha256_bytes(resource_manifest)
            rewritten += [f"sources[{index}].repository", f"sources[{index}].resourceManifestSha256"]
            if _withhold_resource_pins(source):
                rewritten.append(f"sources[{index}].pins")
        elif "activeRevision" in source:
            roles.append("engine")
            source["repository"] = NEUTRAL_ENGINE_SOURCE
            source["manifestSha256"] = sha256_bytes(engine_manifest)
            rewritten += [f"sources[{index}].repository", f"sources[{index}].manifestSha256"]
            if _withhold_provenance_pins(source):
                rewritten.append(f"sources[{index}].pins")
            if core_config is not None:
                # 引擎檢查要求這兩個數字與設定檔一致；設定檔的投影登記了為分發而改寫的引擎檔。
                engine = _load_record(core_config)["engine"]
                coverage = source["coverage"]
                transformed = len(engine["transformedSourceFiles"])
                if not isinstance(coverage, dict) or type(engine["materializedFileCount"]) is not int:
                    raise ValueError("engine coverage has an unexpected shape")
                counts = {"transformedFiles": transformed, "unchangedFiles": engine["materializedFileCount"] - transformed}
                if any(coverage.get(key) != number for key, number in counts.items()):
                    coverage.update(counts)
                    rewritten.append(f"sources[{index}].coverage")
        elif "integrationManifest" in source:
            # 第三方上游的公開位址與授權聲明照原樣保留。
            roles.append("integration")
            source["integrationManifestSha256"] = sha256_bytes(sepia_manifest)
            rewritten.append(f"sources[{index}].integrationManifestSha256")
        else:
            # 認不出角色的來源不猜：維護者先替它決定公開時的寫法。
            raise ValueError("provenance source has no known role")
    if sorted(roles) != ["engine", "integration", "resource"]:
        raise ValueError("provenance sources do not have exactly the three known roles")
    projected = {key: value[key] for key in PROVENANCE_DISTRIBUTED_KEYS}
    if _utc_timestamps(projected):
        rewritten.append("timestamps")
    withheld = [key for key in value if key not in PROVENANCE_DISTRIBUTED_KEYS]
    projected["distributionProjection"] = _projection_marker(withheld_keys=len(withheld), rewritten=rewritten)
    return _projection_dump(projected)


def _distribution_projection(source: Path, payload: bytes, approved: set[Path]) -> bytes:
    """安裝包只附來源與鎖定紀錄的分發投影：不帶維護倉庫的位址、維護歷史與只供倉庫閘門使用的清單。"""
    try:
        override = _engine_override(source)
        if override is not None:
            return override
        if source.parts[-3:] == RESOURCE_MANIFEST_TAIL:
            return _project_resource_manifest(payload)
        if source.name in SEPIA_MANIFEST_NAMES and source.parent.name in {"research", "portable-evidence"}:
            return _project_sepia_manifest(payload)
        if source.parts[-2:] == ENGINE_MANIFEST_TAIL:
            return _project_engine_manifest(payload, *_engine_projection_inputs(source.parents[1], approved))
        if source.parts[-4:] == (*ENGINE_ROOT_TAIL, *ENGINE_BACKUP_SCRIPT.split("/")):
            return _project_engine_backup_script(
                payload, _read_approved_regular(source.parents[2] / "verified-core.manifest.json", approved))
        if source.name == CORE_CONFIG_NAME:
            return _project_core_config(payload, _engine_distribution_files(source.parent, approved))
        if source.name == PROVENANCE_NAME:
            if is_distribution_projection(_load_record(payload)):
                return payload
            root = source.parent
            references = root / ".agents/skills/novel-studio/references"
            return _project_provenance(
                payload,
                resource_manifest=_project_resource_manifest(
                    _read_approved_regular(references / "source-derived" / RESOURCE_MANIFEST_NAME, approved)),
                sepia_manifest=_project_sepia_manifest(
                    _read_approved_regular(references / "research/sepia-integration.manifest.json", approved)),
                engine_manifest=_project_engine_manifest(
                    _read_approved_regular(root / "engine/verified-core.manifest.json", approved),
                    *_engine_projection_inputs(root, approved)),
                core_config=_project_core_config(
                    _read_approved_regular(root / CORE_CONFIG_NAME, approved), _engine_distribution_files(root, approved)),
            )
        if source.parent.name == "references" and source.name in MAINTAINER_REFERENCE_STUBS:
            return MAINTAINER_REFERENCE_STUBS[source.name].encode("utf-8")
        if source.suffix == ".md":
            return _strip_maintainer_only(payload)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise PortablePackageError("無法建立來源紀錄的分發投影；未輸出維護倉庫的來源紀錄。") from exc
    return payload


def _engine_manifest_records(root: Path, relative: str, payload: bytes, approved: set[Path]) -> bool:
    """引擎清單（倉庫的，或已是分發投影的）記著這個檔案的雜湊，且與手上的內容相符。

    模組索引靠這個認定「這是已驗核心的那一份」：不在程式裡寫死原始索引的雜湊（那會讓出貨的程式帶著原始檔的雜湊），
    清單本身則由來源紀錄鎖定、引擎檢查逐檔核對。
    """
    try:
        tracked = _load_record(_read_approved_regular(root / "engine/verified-core.manifest.json", approved))["tracked_files"]
    except (KeyError, TypeError, ValueError, OSError, PackageSafetyError):
        return False
    digest = sha256_bytes(payload)
    return isinstance(tracked, list) and any(
        isinstance(item, dict) and str(item.get("path", "")).partition("/")[2] == relative and item.get("sha256") == digest
        for item in tracked)


def _copy_regular(source: Path, destination: Path, approved: set[Path]) -> None:
    payload = _read_approved_regular(source, approved)
    if source.parts[-len(CRAFT_INDEX_PATH.parts):] == CRAFT_INDEX_PATH.parts:
        # Both a checkout and an extracted core keep this canonical layout.
        root = source.parents[3].parents[2]
        module_path = root / "engine/verified-core/references/internalized-craft-system.json"
        try:
            module_bytes = _read_approved_regular(module_path, approved)
            if not _engine_manifest_records(root, CORE_MODULE_INDEX_RELATIVE, module_bytes, approved):
                raise PortablePackageError("核心模組索引雜湊與已驗核心不符；未輸出私人來源索引。")
            modules = json.loads(module_bytes)["module_shards"]
            module_ids = {item["id"] for item in modules}
            if len(module_ids) != len(modules) or not all(isinstance(item, str) for item in module_ids):
                raise ValueError("invalid canonical modules")
        except (KeyError, TypeError, ValueError) as exc:
            raise PortablePackageError("缺少受控核心模組索引，不能建立來源分發投影。") from exc
        payload = _public_craft_index(payload, module_ids)
    payload = _distribution_projection(source, payload, approved)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)


def _copy_tree(source: Path, destination: Path, approved: set[Path]) -> None:
    if not source.is_dir() or source.is_symlink():
        raise PortablePackageError(f"source directory is missing or unsafe: {source}")
    for item in sorted(path for path in approved if path.is_relative_to(source)):
        if "__pycache__" in item.parts or item.suffix.casefold() in {".pyc", ".pyo"}:
            continue
        if item.is_symlink():
            raise PortablePackageError(f"symlinks are forbidden in packages: {item}")
        _copy_regular(item, destination / item.relative_to(source), approved)


def _file_inventory(root: Path, *, exclude_manifest: bool = True) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    # 以相對路徑的各段文字排序：Windows 上直接比較 Path 不分大小寫，會讓同一批來源得到不同的清單順序。
    for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: item.relative_to(root).parts):
        relative = path.relative_to(root).as_posix()
        if exclude_manifest and relative == MANIFEST_NAME:
            continue
        records.append({"path": relative, "size": path.stat().st_size, "sha256": sha256_file(path)})
    return records


def write_install_manifest(
    destination: Path,
    *,
    artifact_type: str,
    version: str,
    source_skill_sha256: str,
    platforms: Iterable[str] = (),
    scope: str | None = None,
) -> dict[str, object]:
    safety = audit_tree(destination)
    files = _file_inventory(destination)
    manifest: dict[str, object] = {
        "schema_version": "1.0.0",
        "artifact_type": artifact_type,
        "name": "novel-studio",
        "version": version,
        "source": {
            "canonical_skill": ".agents/skills/novel-studio/SKILL.md",
            "canonical_skill_sha256": source_skill_sha256,
            "generated_from_single_entry": True,
        },
        "platforms": sorted(set(platforms)),
        "scope": scope,
        "private_manuscript_included": False,
        "raw_research_source_included": False,
        "safety_validation": safety,
        "files": files,
    }
    rendered = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (destination / MANIFEST_NAME).write_text(rendered, encoding="utf-8", newline="\n")
    return manifest


def build_portable_skill(
    destination: Path,
    *,
    source: Path = SKILL_ROOT,
    platforms: Iterable[str] = (),
    scope: str | None = None,
) -> dict[str, object]:
    source = source.resolve()
    destination = destination.resolve()
    _assert_safe_destination(source, destination)
    canonical = source / "SKILL.md"
    approved = approved_source_paths(source.parents[2])
    if canonical not in approved:
        raise PortablePackageError("技能入口未列入受控來源清單。")
    if not canonical.is_file():
        raise PortablePackageError(f"canonical SKILL.md is missing: {canonical}")
    _create_empty_destination(destination)

    (destination / "SKILL.md").write_text(
        portable_skill_text(canonical.read_text(encoding="utf-8")),
        encoding="utf-8",
        newline="\n",
    )
    for relative in sorted(PORTABLE_FILES):
        _copy_regular(source / relative, destination / relative, approved)
    for name in PORTABLE_LEGAL_FILES:
        _copy_regular(source.parents[2] / name, destination / name, approved)
    for relative in PORTABLE_DIRS:
        _copy_tree(source / relative, destination / relative, approved)
    source_derived = source / "references" / "source-derived"
    for item in sorted(source_derived.glob("*.md")):
        if item in approved:
            _copy_regular(item, destination / "references" / "source-derived" / item.name, approved)
    for name in PORTABLE_EVIDENCE_FILES:
        _copy_regular(source / "references/research" / name, destination / "references/portable-evidence" / name, approved)
    for path in destination.rglob("*.md"):
        if path.relative_to(destination).as_posix() in PORTABLE_LEGAL_FILES:
            continue
        content = path.read_text(encoding="utf-8")
        content = content.replace("](" + "research/", "](portable-evidence/").replace("](../research/", "](../portable-evidence/")
        path.write_text(content, encoding="utf-8", newline="\n")

    return write_install_manifest(
        destination,
        artifact_type="PORTABLE_AGENT_SKILL",
        version=package_version(),
        source_skill_sha256=sha256_file(canonical),
        platforms=platforms,
        scope=scope,
    )


def deterministic_zip(source: Path, archive: Path, *, prefix: str | None = None) -> BuiltArtifact:
    source = source.resolve()
    archive = archive.resolve()
    archive.parent.mkdir(parents=True, exist_ok=True)
    if archive.is_relative_to(source):
        raise PortablePackageError("封存檔不得位於來源資料夾內。")
    audit_tree(source)
    prefix = safe_relative(prefix or source.name)
    files = sorted((item for item in source.rglob("*") if item.is_file()), key=lambda item: item.relative_to(source).parts)
    manifest_path = source / MANIFEST_NAME
    if not manifest_path.is_file():
        raise PortablePackageError("封裝前缺少安裝清單。")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("files") != _file_inventory(source):
        raise PortablePackageError("封裝前檔案清單或雜湊已漂移。")
    with tempfile.TemporaryDirectory(prefix=".novel-archive-", dir=archive.parent) as temporary:
        staged = Path(temporary) / "candidate.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
            for path in files:
                relative = path.relative_to(source).as_posix()
                payload = path.read_bytes()
                check_payload(relative, payload)
                info = zipfile.ZipInfo(f"{prefix}/{relative}", date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                zipped.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        with zipfile.ZipFile(staged) as zipped:
            if zipped.testzip() is not None:
                raise PortablePackageError("封存檔完整性驗證失敗。")
            for name in zipped.namelist():
                check_payload(name, zipped.read(name))
            for record in manifest["files"]:
                if sha256_bytes(zipped.read(f"{prefix}/{record['path']}")) != record["sha256"]:
                    raise PortablePackageError("封存檔內容與清單不符。")
        os.replace(staged, archive)
    return BuiltArtifact(archive, sha256_file(archive), len(files))


def _create_empty_destination(destination: Path) -> None:
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise PortablePackageError("建置目的地必須為空；不會刪除既有檔案。")
    destination.mkdir(parents=True, exist_ok=True)


def build_core_tree(destination: Path, root: Path = ROOT) -> dict[str, object]:
    root = root.resolve()
    destination = destination.resolve()
    if destination == root.resolve() or destination in root.resolve().parents:
        raise PortablePackageError("unsafe core bundle destination")
    approved = approved_source_paths(root)
    _create_empty_destination(destination)
    for relative in CORE_PATHS:
        source = root / relative
        target = destination / relative
        if source.is_dir():
            _copy_tree(source, target, approved)
        else:
            _copy_regular(source, target, approved)
    package_path = destination / "package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    package["scripts"] = CORE_PACKAGE_SCRIPTS
    package["bundle_profile"] = "LOCAL_PROVIDER_NEUTRAL_CORE_WITHOUT_RESEARCH_PACK"
    package_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (destination / "CORE-BUNDLE.md").write_text(
        "# 小說 AI Agents 本機核心包\n\n"
        "本工件包含供應商中立技能、Studio 執行層、stdio MCP、安裝器及唯讀核心。"
        "不包含維護者研究腳本、舊模型執行器、可選 SDK、測試套件或 `.agents/research`；"
        "需要衍生研究支援時，另行核對雜湊並載入研究包。"
        "核心包含本機手動研究候選驗證與寫手投影；私人封包仍依原有 POSIX 與 Git 外私人根條件檢查。"
        "可選雲端宿主及 Hermes／ainovel 整合來源不在本核心包，該路徑需完整 Git checkout。"
        "維護者研究與正式發布門檻仍需完整 Git checkout 與研究資料樹。\n",
        encoding="utf-8",
        newline="\n",
    )
    return write_install_manifest(
        destination,
        artifact_type="LOCAL_PROVIDER_NEUTRAL_CORE",
        version=package_version(root),
        source_skill_sha256=sha256_file(root / ".agents/skills/novel-studio/SKILL.md"),
        platforms=("antigravity", "chatgpt", "claude", "codex", "generic"),
    )


def build_research_tree(destination: Path, root: Path = ROOT) -> dict[str, object]:
    root = root.resolve()
    destination = destination.resolve()
    if destination == root or destination in root.parents or destination.is_relative_to(root / ".agents/research"):
        raise PortablePackageError("研究包目的地不得與來源重疊。")
    approved = approved_source_paths(root)
    _create_empty_destination(destination)
    _copy_tree(root / ".agents/research", destination / ".agents/research", approved)
    for relative in ("LICENSE", "LICENSES.md", "NOTICE", "SOURCE-PROVENANCE.json"):
        source = root / relative
        if source.is_file():
            _copy_regular(source, destination / relative, approved)
    return write_install_manifest(
        destination,
        artifact_type="OPTIONAL_DERIVED_RESEARCH_PACK",
        version=package_version(root),
        source_skill_sha256=sha256_file(root / ".agents/skills/novel-studio/SKILL.md"),
    )

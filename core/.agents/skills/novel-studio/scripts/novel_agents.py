#!/usr/bin/env python3
"""Deterministic CLI for the clean, single-entry Novel Studio Agents system."""

from __future__ import annotations

import argparse
import copy
import errno
import functools
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any, Iterable
import unicodedata


SCRIPT_PATH = Path(__file__).resolve()
sys.dont_write_bytecode = True
SKILL_ROOT = SCRIPT_PATH.parents[1]
REPO_ROOT = SCRIPT_PATH.parents[4]
CONFIG_PATH = REPO_ROOT / "novel-agents.config.json"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from runtime.studio.role_registry import agent_projection, load_registry, RoleRegistryError
EXPECTED_CONTRACTS = ("handoff.schema.json", "release-gate.schema.json")
FORBIDDEN_PROFILE_KEYS = {"activeProfile", "profiles"}
FORBIDDEN_PROFILE_TERMS = ("legacy-web", "adaptive-verified")
HOUSE_RULES = {
    "prose.zh.no-em-dash": "em_dash",
    "prose.zh.no-short-complete-sentence": "short_sentence",
    "rhetoric.no-three-beat": "three_part_structure",
    "prose.no-standalone-aphorism": "quotable_line",
}
CONTRACT_SCHEMA_NAMES = {
    "handoff": "handoff.schema.json",
    "release-gate": "release-gate.schema.json",
}
PROJECT_DIRECTORY_KEYS = ("canon", "outlines", "chapters", "reviews", "exports")
PROJECT_FILE_KEYS = ("stateLedger", "styleContract", "foreshadowingLedger")
OPTIONAL_PROJECT_PATH_DEFAULTS = {
    "exports": "exports",
    "foreshadowingLedger": "canon/FORESHADOWING.md",
}
INTERNAL_TAG_PATTERN = re.compile(r"@(hook|resolve)\{([^{}\r\n]+)\}", re.IGNORECASE)
FORESHADOWING_STATUSES = {"candidate", "planned", "planted", "resolved", "revised", "retired"}
CJK_NUMERAL_DIGITS = {
    "〇": 0, "○": 0, "◯": 0, "零": 0,
    "一": 1, "壹": 1, "二": 2, "兩": 2, "两": 2, "貳": 2, "贰": 2,
    "三": 3, "參": 3, "叁": 3, "参": 3, "四": 4, "肆": 4, "五": 5, "伍": 5,
    "六": 6, "陸": 6, "陆": 6, "七": 7, "柒": 7, "八": 8, "捌": 8, "九": 9, "玖": 9,
}
CJK_NUMERAL_UNITS = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}
CJK_NUMERAL_TENS = {"廿": 20, "卅": 30, "卌": 40}
CJK_NUMERAL_MYRIADS = {"萬": 10_000, "万": 10_000, "億": 100_000_000, "亿": 100_000_000}
NATURAL_CJK_CHARACTERS = frozenset((*CJK_NUMERAL_DIGITS, *CJK_NUMERAL_UNITS, *CJK_NUMERAL_TENS, *CJK_NUMERAL_MYRIADS))
CJK_FINANCIAL_ONLY_NUMERALS = frozenset("壹貳贰參叁参肆伍陸陆柒捌玖拾佰仟")
CJK_CIRCLE_ZEROS = frozenset("○◯")
# Ordinary and financial numerals are separate runs so that a word ending in 伍 or 陸 (入伍, 大陸)
# does not swallow the chapter numeral written right after it (入伍十二 is 入伍 + 12).
NATURAL_NUMBER_PATTERN = re.compile(
    r"\d+|["
    + "".join(sorted(NATURAL_CJK_CHARACTERS - CJK_FINANCIAL_ONLY_NUMERALS))
    + "]+|["
    + "".join(sorted(NATURAL_CJK_CHARACTERS - frozenset("一二兩两三四五六七八九十百千廿卅卌")))
    + "]+"
)
# A Chinese numeral followed by another Han character is part of a word (一切, 十年) unless that
# character closes a chapter number (章, 回, 卷 …) or starts the next one (第, 之).
NUMERAL_BOUNDARY_CHARACTERS = frozenset("章回節节卷部集篇話话幕冊册第之")
# A financial numeral (壹, 拾 …) also ends ordinary words (大陸, 收拾), so it counts only right after one of
# these characters (第壹章, 卷伍, 番外篇壹, 番外之壹) or between non-Han neighbours (壹、序章).
NUMERAL_OPENER_CHARACTERS = NUMERAL_BOUNDARY_CHARACTERS
HAN_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x3134F))
HAN_CHARACTER_PATTERN = re.compile("[" + "".join(f"{chr(first)}-{chr(last)}" for first, last in HAN_RANGES) + "]")

ROUTES: dict[str, dict[str, Any]] = {
    "setting": {
        "primaryMode": "setting-room",
        "roles": ["director", "canon-steward", "story-architect", "canon-steward", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "planning-contract.json", "canon-delta.json"],
    },
    "planning": {
        "primaryMode": "setting-room",
        "roles": ["director", "canon-steward", "story-architect", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "planning-contract.json"],
    },
    "research": {
        "primaryMode": "setting-room",
        "roles": ["director", "research-analyst", "director"],
        "artifacts": ["task-brief.json", "research-brief.md"],
    },
    "drafting": {
        "primaryMode": "drafting",
        "roles": ["director", "canon-steward", "story-architect", "scene-writer", "canon-steward", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "story-contract.json", "draft.md", "canon-delta.json"],
    },
    "continuation": {
        "primaryMode": "drafting",
        "roles": ["director", "canon-steward", "story-architect", "scene-writer", "canon-steward", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "story-contract.json", "draft.md", "canon-delta.json"],
    },
    # Title-and-blurb, submission-summary and promotional-copy: the story architect delivers only a spoiler boundary.
    "copy": {
        "primaryMode": "drafting",
        "roles": ["director", "canon-steward", "story-architect", "scene-writer", "editor", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "spoiler-boundary.json", "draft.md", "editorial-report.json"],
    },
    "developmental-review": {
        "primaryMode": "developmental-review",
        "roles": ["director", "canon-steward", "editor", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "editorial-report.json"],
    },
    "line-edit": {
        "primaryMode": "line-copy-edit",
        "roles": ["director", "canon-steward", "editor", "canon-steward", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "editorial-report.json", "canon-delta.json"],
    },
    "continuity-audit": {
        "primaryMode": "developmental-review",
        "roles": ["director", "canon-steward", "editor", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "editorial-report.json"],
    },
    "reader-qa": {
        "primaryMode": "finalization",
        "roles": ["director", "reader-qa", "director"],
        "artifacts": ["task-brief.json", "release-gate.json"],
        "requiresIndependentContext": True,
    },
    "finalization": {
        "primaryMode": "finalization",
        "roles": ["director", "canon-steward", "editor", "canon-steward", "reader-qa", "canon-steward", "director"],
        "artifacts": ["task-brief.json", "canon-snapshot.json", "editorial-report.json", "release-gate.json", "canon-delta.json"],
        "requiresIndependentContext": True,
    },
}

# 研究路由投影自同一配方，不再把通用研究偽裝成設定／小說專案任務。
from runtime.studio.research_recipes import load_catalog as load_research_recipes
for research_recipe in load_research_recipes()["recipes"]:
    ROUTES[research_recipe["recipe_id"]] = {
        "primaryMode": "research",
        "taskKind": "research",
        "recipeId": research_recipe["recipe_id"],
        "roles": research_recipe["roles"],
        "artifacts": [item["kind"] for item in research_recipe["deliverables"]],
        "requiresIndependentResearchReview": True,
    }
ROUTES["research"] = dict(ROUTES["domain-research"])


class CommandFailure(RuntimeError):
    """A user-facing deterministic command failure."""


def envelope(command: str, *, data: Any = None, warnings: Iterable[str] = (), errors: Iterable[str] = ()) -> dict[str, Any]:
    error_list = list(errors)
    return {
        "ok": not error_list,
        "command": command,
        "data": data if data is not None else {},
        "warnings": list(warnings),
        "errors": error_list,
    }


def emit(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return
    label = "PASS" if result["ok"] else "FAIL"
    print(f"[{label}] {result['command']}")
    data = result.get("data")
    if data:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    for warning in result.get("warnings", []):
        print(f"warning: {warning}")
    for error in result.get("errors", []):
        print(f"error: {error}", file=sys.stderr)


def read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CommandFailure(f"{label} does not exist: {path}") from exc
    except UnicodeDecodeError as exc:
        raise CommandFailure(f"{label} is not UTF-8: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CommandFailure(f"{label} is invalid JSON at line {exc.lineno}: {path}") from exc


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_system_config() -> dict[str, Any]:
    value = read_json(CONFIG_PATH, "system config")
    if not isinstance(value, dict):
        raise CommandFailure("system config root must be an object")
    return value


def is_absolute_any_platform(value: str) -> bool:
    return Path(value).is_absolute() or PureWindowsPath(value).is_absolute()


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def confined(base: Path, value: str, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise CommandFailure(f"{label} must be a non-empty relative path")
    if is_absolute_any_platform(value):
        raise CommandFailure(f"{label} must be relative: {value}")
    candidate = (base / value).resolve()
    if not is_within(candidate, base):
        raise CommandFailure(f"{label} escapes its allowed root: {value}")
    return candidate


def safe_subprocess(arguments: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        arguments,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        check=False,
    )


def output_tail(process: subprocess.CompletedProcess[str], limit: int = 1600) -> str:
    combined = "\n".join(part.strip() for part in (process.stdout, process.stderr) if part.strip())
    return combined[-limit:]


def engine_paths(config: dict[str, Any]) -> tuple[Path, Path]:
    engine = config.get("engine")
    if not isinstance(engine, dict):
        raise CommandFailure("config.engine must be an object")
    return (
        confined(REPO_ROOT, engine.get("root"), "engine.root"),
        confined(REPO_ROOT, engine.get("manifest"), "engine.manifest"),
    )


def sha256_file(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.casefold() in {".gz", ".png", ".jpg", ".zip", ".pdf"}:
        return hashlib.sha256(raw).hexdigest()
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def publish_text_outputs(outputs: dict[Path, str], *, overwrite: bool) -> None:
    staged: dict[Path, Path] = {}
    published: list[tuple[Path, Path]] = []
    backups: dict[Path, Path] = {}
    try:
        for destination, text in outputs.items():
            destination.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                dir=destination.parent,
                prefix=f".{destination.name}.stage-",
                suffix=".tmp",
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
                    descriptor = -1
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                if descriptor >= 0:
                    os.close(descriptor)
                temporary.unlink(missing_ok=True)
                raise
            staged[destination] = temporary

        if overwrite:
            for destination in staged:
                if os.path.lexists(destination) and (destination.is_symlink() or not destination.is_file()):
                    raise CommandFailure(f"force export target must be a regular file: {destination}")
            for destination in staged:
                if not destination.exists():
                    continue
                backup_descriptor, backup_name = tempfile.mkstemp(
                    dir=destination.parent,
                    prefix=f".{destination.name}.backup-",
                    suffix=".tmp",
                )
                os.close(backup_descriptor)
                backup = Path(backup_name)
                try:
                    os.replace(destination, backup)
                except BaseException:
                    backup.unlink(missing_ok=True)
                    raise
                backups[destination] = backup

        for destination, temporary in staged.items():
            try:
                os.link(temporary, destination)
            except FileExistsError as exc:
                raise CommandFailure(f"output already exists; pass --force to replace it: {destination}") from exc
            except OSError as exc:
                raise CommandFailure(f"atomic no-clobber publish failed for {destination}: {exc}") from exc
            published.append((destination, temporary))
        for backup in backups.values():
            try:
                backup.unlink()
            except OSError:
                pass
        backups.clear()
    except BaseException:
        for destination, temporary in reversed(published):
            try:
                if destination.exists() and os.path.samefile(destination, temporary):
                    destination.unlink()
            except OSError:
                pass
        for destination, backup in reversed(list(backups.items())):
            if not backup.exists():
                continue
            try:
                if not os.path.lexists(destination):
                    os.replace(backup, destination)
            except OSError:
                pass
        raise
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)


def resource_paths(config: dict[str, Any]) -> tuple[dict[str, Any], Path, Path]:
    library = config.get("resourceLibrary")
    if not isinstance(library, dict):
        raise CommandFailure("config.resourceLibrary must be an object")
    return (
        library,
        confined(REPO_ROOT, library.get("root"), "resourceLibrary.root"),
        confined(REPO_ROOT, library.get("manifest"), "resourceLibrary.manifest"),
    )


def resource_check(config: dict[str, Any] | None = None) -> dict[str, Any]:
    errors: list[str] = []
    try:
        active_config = config or load_system_config()
        library, root, manifest_path = resource_paths(active_config)
    except CommandFailure as exc:
        return envelope("resource-check", errors=[str(exc)])

    if library.get("mode") != "read-only-candidate-support":
        errors.append("resourceLibrary.mode must be read-only-candidate-support")
    if library.get("authority") != "candidate-only":
        errors.append("resourceLibrary.authority must be candidate-only")
    if not root.is_dir():
        errors.append(f"resource library root is missing: {root}")
    if not manifest_path.is_file():
        errors.append(f"resource manifest is missing: {manifest_path}")

    topics = library.get("topics")
    resolved_topics: dict[str, list[str]] = {}
    if not isinstance(topics, dict) or not topics:
        errors.append("resourceLibrary.topics must be a non-empty object")
        topics = {}
    for topic, values in topics.items():
        if not isinstance(topic, str) or not topic.strip():
            errors.append("resource topic names must be non-empty strings")
            continue
        if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
            errors.append(f"resource topic {topic} must contain one or more relative paths")
            continue
        resolved_topics[topic] = []
        for value in values:
            try:
                resource = confined(root, value, f"resourceLibrary.topics.{topic}")
                if not resource.is_file():
                    errors.append(f"resource topic file is missing: {resource}")
                resolved_topics[topic].append(resource.relative_to(REPO_ROOT).as_posix())
            except CommandFailure as exc:
                errors.append(str(exc))

    outputs: list[dict[str, Any]] = []
    source: dict[str, Any] = {}
    source_blob_count = 0
    classification: dict[str, Any] = {}
    known_source_ids: set[str] = set()
    derived_source_ids: set[str] = set()
    if manifest_path.is_file():
        try:
            manifest = read_json(manifest_path, "resource manifest")
            if not isinstance(manifest, dict):
                raise CommandFailure("resource manifest root must be an object")
            if manifest.get("authority") != "candidate-only":
                errors.append("resource manifest authority must be candidate-only")
            source_value = manifest.get("source")
            if not isinstance(source_value, dict):
                errors.append("resource manifest source must be an object")
            else:
                source = source_value
                if source.get("trackedFileCount") != 47:
                    errors.append("resource source trackedFileCount must be 47")
                for key in ("repository", "commit", "tree"):
                    if not isinstance(source.get(key), str) or not source[key]:
                        errors.append(f"resource manifest source.{key} must be a non-empty string")
            classification_value = manifest.get("classification")
            if not isinstance(classification_value, dict):
                errors.append("resource manifest classification must be an object")
            else:
                classification = classification_value
                classification_total = sum(
                    classification.get(key, -1000)
                    for key in ("directCopies", "sanitizedInputs", "superseded", "isolated")
                    if isinstance(classification.get(key), int)
                )
                if classification.get("directCopies") != 0 or classification_total != 47:
                    errors.append("resource classification must cover all 47 source files with zero direct copies")
                if classification.get("sanitizedInputs") != 36 or classification.get("isolated") != 8:
                    errors.append("resource classification counts do not match the audited source tree")
                if classification.get("superseded") != 3 or classification.get("projectFilesExcluded") != 7:
                    errors.append("resource classification superseded and project-exclusion counts are invalid")
                if classification.get("parallelInstructionFilesNotActivated") != 7:
                    errors.append("all seven parallel instruction files must remain inactive")
            expected_breakdown = {
                "knowledge": 16,
                "legacyInstructionFiles": 7,
                "projectFiles": 7,
                "genericTemplates": 6,
                "scripts": 8,
                "rootAndReleaseMetadata": 3,
            }
            if manifest.get("sourceBreakdown") != expected_breakdown:
                errors.append("resource sourceBreakdown does not cover the audited 47-file tree")
            blobs = manifest.get("sanitizedSourceBlobs")
            if not isinstance(blobs, list) or len(blobs) != 36:
                errors.append("resource manifest must record 36 sanitized source blobs")
                blobs = []
            for index, blob in enumerate(blobs):
                if not isinstance(blob, dict):
                    errors.append(f"sanitized source blob {index} must be an object")
                    continue
                identifier = blob.get("id")
                digest = blob.get("blobSha1")
                if not isinstance(identifier, str) or not identifier or identifier in known_source_ids:
                    errors.append(f"sanitized source blob {index} has an invalid or duplicate id")
                    continue
                known_source_ids.add(identifier)
                if re.fullmatch(r"[0-9a-f]{40}", str(digest)) is None:
                    errors.append(f"sanitized source blob {identifier} has an invalid Git blob SHA-1")
            source_blob_count = len(known_source_ids)
            output_value = manifest.get("outputs")
            if not isinstance(output_value, list) or len(output_value) != 11:
                errors.append("resource manifest must record exactly 11 sanitized output files")
                output_value = []
            seen_outputs: set[str] = set()
            for index, item in enumerate(output_value):
                if not isinstance(item, dict):
                    errors.append(f"resource manifest output {index} must be an object")
                    continue
                relative = item.get("path")
                digest = item.get("sha256")
                if not isinstance(relative, str):
                    errors.append(f"resource manifest output {index} path must be a string")
                    continue
                if relative in seen_outputs:
                    errors.append(f"duplicate resource manifest output: {relative}")
                    continue
                seen_outputs.add(relative)
                try:
                    output_path = confined(REPO_ROOT, relative, f"resource manifest output {index}")
                except CommandFailure as exc:
                    errors.append(str(exc))
                    continue
                template_root = SKILL_ROOT / "assets" / "project-template"
                if not (
                    is_within(output_path, root)
                    or is_within(output_path, template_root / "canon")
                    or is_within(output_path, template_root / "outlines")
                ):
                    errors.append(f"resource manifest output is outside managed resource roots: {relative}")
                if not output_path.is_file():
                    errors.append(f"resource manifest output is missing: {relative}")
                elif not isinstance(digest, str) or digest != sha256_file(output_path):
                    errors.append(f"resource manifest output hash mismatch: {relative}")
                derived_from = item.get("derivedFrom")
                if not isinstance(derived_from, list) or not derived_from or not all(
                    isinstance(identifier, str) and identifier in known_source_ids for identifier in derived_from
                ):
                    errors.append(f"resource manifest output has invalid source IDs: {relative}")
                else:
                    derived_source_ids.update(derived_from)
                if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                    errors.append(f"resource manifest output has no transformation reason: {relative}")
                outputs.append(item)
            isolation = manifest.get("isolation")
            if not isinstance(isolation, dict) or any(
                isolation.get(key) is not False
                for key in ("projectContentMaterialized", "legacySkillsActivated", "historicalRankingClaimsTrusted", "realWorldPsychologyOrMedicalClaimsTrusted")
            ):
                errors.append("resource manifest isolation flags must all remain false")
            tooling = manifest.get("toolingTransformation")
            tooling_sources = tooling.get("derivedFrom") if isinstance(tooling, dict) else None
            if not isinstance(tooling_sources, list) or not all(
                isinstance(identifier, str) and identifier in known_source_ids for identifier in tooling_sources
            ):
                errors.append("resource toolingTransformation has invalid source IDs")
            else:
                derived_source_ids.update(tooling_sources)
            tooling_target = tooling.get("targetPath") if isinstance(tooling, dict) else None
            try:
                tooling_path = confined(REPO_ROOT, tooling_target, "resource toolingTransformation.targetPath")
                if tooling_path.resolve() != SCRIPT_PATH.resolve():
                    errors.append("resource toolingTransformation must target the unified CLI")
                elif tooling.get("materializedSha256") != sha256_file(tooling_path):
                    errors.append("resource toolingTransformation hash mismatch")
            except CommandFailure as exc:
                errors.append(str(exc))
            if derived_source_ids != known_source_ids:
                errors.append(f"sanitized source blobs are not fully mapped to outputs: {sorted(known_source_ids - derived_source_ids)}")
        except CommandFailure as exc:
            errors.append(str(exc))

    registered = {
        item.get("path")
        for item in outputs
        if isinstance(item, dict) and isinstance(item.get("path"), str)
    }
    if root.is_dir():
        managed_roots = (
            root,
            SKILL_ROOT / "assets" / "project-template" / "canon",
            SKILL_ROOT / "assets" / "project-template" / "outlines",
        )
        actual_resources = {
            path.relative_to(REPO_ROOT).as_posix()
            for managed_root in managed_roots
            if managed_root.is_dir()
            for path in managed_root.glob("*.md")
            if path.is_file()
        }
        unregistered = sorted(actual_resources - registered)
        if unregistered:
            errors.append(f"unregistered managed resource files: {unregistered}")
    topic_files = {path for values in resolved_topics.values() for path in values}
    if not topic_files.issubset(registered):
        errors.append("every configured topic file must be registered and hash-verified")

    try:
        provenance = read_json(REPO_ROOT / "SOURCE-PROVENANCE.json", "source provenance")
        provenance_sources = provenance.get("sources") if isinstance(provenance, dict) else None
        matches = [
            item
            for item in provenance_sources
            if isinstance(item, dict) and item.get("repository") == source.get("repository")
        ] if isinstance(provenance_sources, list) else []
        if len(matches) != 1 or any(matches[0].get(key) != source.get(key) for key in ("commit", "tree", "trackedFileCount")):
            errors.append("resource source identity does not match SOURCE-PROVENANCE.json")
        elif matches[0].get("resourceManifestSha256") != sha256_file(manifest_path):
            errors.append("resource manifest SHA-256 does not match SOURCE-PROVENANCE.json")
    except CommandFailure as exc:
        errors.append(str(exc))

    return envelope(
        "resource-check",
        data={
            "authority": library.get("authority"),
            "mode": library.get("mode"),
            "source": source,
            "topics": resolved_topics,
            "outputCount": len(outputs),
            "sanitizedSourceBlobs": source_blob_count,
            "classification": classification,
        },
        errors=errors,
    )


def list_resources(topic: str | None) -> dict[str, Any]:
    check = resource_check()
    if not check["ok"]:
        return envelope("resources", data=check.get("data"), errors=check["errors"])
    topics = check["data"]["topics"]
    if topic is not None and topic not in topics:
        raise CommandFailure(f"unknown resource topic {topic!r}; choose from {sorted(topics)}")
    selected = {topic: topics[topic]} if topic is not None else topics
    return envelope(
        "resources",
        data={
            "authority": "candidate-only",
            "topics": selected,
            "instruction": "Load only the selected pack and treat every mechanism as a project-adaptive candidate.",
        },
        warnings=["Source-derived guidance cannot override user instructions, canon, accepted prose, or the project contract."],
    )


def iter_skill_files() -> list[Path]:
    return sorted(
        path
        for path in REPO_ROOT.rglob("SKILL.md")
        if path.is_file() and ".git" not in {part.casefold() for part in path.relative_to(REPO_ROOT).parts}
    )


def system_check() -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        config = load_system_config()
    except CommandFailure as exc:
        return envelope("system-check", errors=[str(exc)])

    serialized = json.dumps(config, ensure_ascii=False)
    for key in FORBIDDEN_PROFILE_KEYS:
        if key in config:
            errors.append(f"forbidden legacy profile key: {key}")
    for term in FORBIDDEN_PROFILE_TERMS:
        if term.casefold() in serialized.casefold():
            errors.append(f"forbidden legacy profile term: {term}")

    try:
        entry = confined(REPO_ROOT, config.get("entrySkill"), "entrySkill")
        if not entry.is_file():
            errors.append(f"entry skill is missing: {entry}")
    except CommandFailure as exc:
        entry = SKILL_ROOT / "SKILL.md"
        errors.append(str(exc))

    skill_files = iter_skill_files()
    if len(skill_files) != 1:
        errors.append("expected exactly one formal SKILL.md entry")
    if not entry.is_file():
        errors.append(f"entry skill is missing: {entry}")
    elif entry.resolve() not in [s.resolve() for s in skill_files]:
        errors.append(f"configured entry skill is not found among repository skills: {entry}")

    roles = config.get("agents")
    try:
        registry = load_registry(SKILL_ROOT / "references/role-registry.json", skill_root=SKILL_ROOT)
        if not isinstance(roles, dict) or roles != agent_projection(registry):
            errors.append("agents 必須與正式角色登錄表完全一致。")
            roles = {}
    except RoleRegistryError as exc:
        errors.append(str(exc))
        roles = {}
    resolved_roles: set[Path] = set()
    for role, value in roles.items():
        try:
            role_path = confined(entry.parent, value, f"agents.{role}")
            if not role_path.is_file():
                errors.append(f"role file is missing: {role_path}")
            resolved_roles.add(role_path)
        except CommandFailure as exc:
            errors.append(str(exc))
    if roles and len(resolved_roles) != len(roles):
        errors.append("each agent role must resolve to a distinct file")

    required_skill_files = [
        entry.parent / "references" / "authority.md",
        entry.parent / "references" / "routing.md",
        entry.parent / "references" / "engine-map.md",
        entry.parent / "references" / "style-and-language.md",
        entry.parent / "agents" / "openai.yaml",
        entry.parent / "assets" / "project-template" / "novel.project.json",
        entry.parent / "assets" / "project-template" / "STYLE_CONTRACT.md",
    ]
    required_skill_files.extend(entry.parent / "contracts" / name for name in EXPECTED_CONTRACTS)
    for path in required_skill_files:
        if not path.is_file():
            errors.append(f"required skill resource is missing: {path.relative_to(REPO_ROOT).as_posix()}")
    for name in EXPECTED_CONTRACTS:
        path = entry.parent / "contracts" / name
        if path.is_file():
            try:
                schema = read_json(path, name)
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    errors.append(f"contract schema must describe an object: {name}")
            except CommandFailure as exc:
                errors.append(str(exc))

    resource_result = resource_check(config)
    if not resource_result["ok"]:
        errors.extend(resource_result["errors"])

    try:
        engine_root, manifest_path = engine_paths(config)
        if config.get("engine", {}).get("mode") != "read-only-support":
            errors.append("engine.mode must be read-only-support")
        if not engine_root.is_dir():
            errors.append(f"engine root is missing: {engine_root}")
        if not manifest_path.is_file():
            errors.append(f"engine manifest is missing: {manifest_path}")
    except CommandFailure as exc:
        engine_root = REPO_ROOT / "engine" / "verified-core"
        manifest_path = REPO_ROOT / "engine" / "verified-core.manifest.json"
        errors.append(str(exc))

    isolation = config.get("isolation")
    if not isinstance(isolation, dict) or isolation.get("embeddedProjectContent") != "forbidden":
        errors.append("isolation.embeddedProjectContent must be forbidden")
    if not isinstance(isolation, dict) or isolation.get("projectsMustBeExternal") is not True:
        errors.append("isolation.projectsMustBeExternal must be true")
    if not isinstance(isolation, dict) or isolation.get("engineMutation") != "forbidden":
        errors.append("isolation.engineMutation must be forbidden")

    return envelope(
        "system-check",
        data={
            "systemId": config.get("systemId"),
            "entrySkill": entry.relative_to(REPO_ROOT).as_posix() if is_within(entry, REPO_ROOT) else str(entry),
            "repositorySkillCount": len(skill_files),
            "roleCount": len(roles),
            "contracts": list(EXPECTED_CONTRACTS),
            "resourceTopics": sorted(resource_result.get("data", {}).get("topics", {})),
            "resourceOutputs": resource_result.get("data", {}).get("outputCount", 0),
            "engineRoot": engine_root.relative_to(REPO_ROOT).as_posix() if is_within(engine_root, REPO_ROOT) else str(engine_root),
            "manifest": manifest_path.relative_to(REPO_ROOT).as_posix() if is_within(manifest_path, REPO_ROOT) else str(manifest_path),
        },
        warnings=warnings,
        errors=errors,
    )


def engine_check() -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    results: list[dict[str, Any]] = []
    try:
        config = load_system_config()
        engine_config = config["engine"]
        engine_root, manifest_path = engine_paths(config)
        manifest = read_json(manifest_path, "engine manifest")
        provenance = read_json(REPO_ROOT / "SOURCE-PROVENANCE.json", "source provenance")
    except (CommandFailure, KeyError) as exc:
        return envelope("engine-check", errors=[str(exc)])
    if not isinstance(engine_config, dict) or not isinstance(manifest, dict) or not isinstance(provenance, dict):
        return envelope("engine-check", errors=["engine config, manifest, and provenance must be objects"])

    source_records = provenance.get("sources")
    matching_sources = [
        source
        for source in source_records
        if isinstance(source_records, list)
        and isinstance(source, dict)
        and source.get("activeRevision") == engine_config.get("sourceRevision")
    ] if isinstance(source_records, list) else []
    if len(matching_sources) != 1:
        errors.append("source provenance must contain exactly one record for the active engine revision")
    else:
        source_lock = matching_sources[0]
        expected_manifest_hash = source_lock.get("manifestSha256")
        actual_manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        if expected_manifest_hash != actual_manifest_hash:
            errors.append("engine manifest SHA-256 does not match source provenance")
        coverage = source_lock.get("coverage")
        expected_coverage = {
            "repositoryTrackedFiles": 137,
            "activeSnapshotTrackedFiles": engine_config.get("sourceTrackedFileCount"),
            "unchangedFiles": engine_config.get("materializedFileCount", 0) - len(engine_config.get("transformedSourceFiles", [])),
            "transformedFiles": len(engine_config.get("transformedSourceFiles", [])),
            "excludedFiles": len(engine_config.get("excludedSourceFiles", [])),
            "materializedFiles": engine_config.get("materializedFileCount"),
            "hashMismatches": 0,
        }
        if coverage != expected_coverage:
            errors.append("engine coverage lock does not match the active materialization")
        for key in ("latestPointerSha256", "activeVerificationSha256"):
            if re.fullmatch(r"[0-9a-f]{64}", str(source_lock.get(key, ""))) is None:
                errors.append(f"source provenance {key} is not a SHA-256 digest")
        archive = source_lock.get("archive")
        if not isinstance(archive, dict) or archive.get("materialized") is not False:
            errors.append("backup archive must remain provenance-only and unmaterialized")
        inactive_candidate = source_lock.get("inactiveCandidate")
        if not isinstance(inactive_candidate, dict) or inactive_candidate.get("latestPointerUpdateAllowed") is not False:
            errors.append("inactive candidate must remain blocked by its promotion gate")
        if provenance.get("candidateSnapshotsActivated") is not False:
            errors.append("candidateSnapshotsActivated must remain false")
    if manifest.get("status") != "locally_verified_standalone_restore":
        errors.append("engine manifest is not a locally verified standalone restore")

    identity_pairs = (
        ("sourceRevision", "active_revision"),
        ("sourceTree", "expected_git_tree"),
        ("sourceTrackedFileCount", "tracked_file_count"),
    )
    for config_key, manifest_key in identity_pairs:
        if engine_config.get(config_key) != manifest.get(manifest_key):
            errors.append(f"engine identity mismatch: {config_key} != manifest.{manifest_key}")

    tracked = manifest.get("tracked_files")
    if not isinstance(tracked, list):
        return envelope("engine-check", errors=errors + ["manifest.tracked_files must be an array"])
    source_entries: dict[str, dict[str, Any]] = {}
    for item in tracked:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            errors.append("manifest contains an invalid tracked file entry")
            continue
        parts = item["path"].split("/", 1)
        if len(parts) != 2 or not parts[0].startswith("skill-"):
            errors.append(f"unexpected manifest skill path: {item['path']}")
            continue
        source_entries[parts[1]] = item

    excluded_raw = engine_config.get("excludedSourceFiles")
    excluded: dict[str, dict[str, Any]] = {}
    if not isinstance(excluded_raw, list):
        errors.append("engine.excludedSourceFiles must be an array")
        excluded_raw = []
    for item in excluded_raw:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            errors.append("invalid excludedSourceFiles entry")
            continue
        excluded[item["path"]] = item
    for relative, exclusion in excluded.items():
        source = source_entries.get(relative)
        if source is None:
            errors.append(f"excluded source path is absent from manifest: {relative}")
            continue
        if exclusion.get("sha256") != source.get("sha256"):
            errors.append(f"excluded source hash does not match manifest: {relative}")
        if (engine_root / Path(relative)).exists():
            errors.append(f"excluded source file was materialized: {relative}")

    transformed_raw = engine_config.get("transformedSourceFiles")
    transformed: dict[str, dict[str, Any]] = {}
    if not isinstance(transformed_raw, list):
        errors.append("engine.transformedSourceFiles must be an array")
        transformed_raw = []
    for item in transformed_raw:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            errors.append("invalid transformedSourceFiles entry")
            continue
        relative = item["path"]
        if relative in transformed:
            errors.append(f"duplicate transformed source path: {relative}")
            continue
        transformed[relative] = item
    for relative, transformation in transformed.items():
        source = source_entries.get(relative)
        if source is None:
            errors.append(f"transformed source path is absent from manifest: {relative}")
            continue
        if relative in excluded:
            errors.append(f"source path cannot be both excluded and transformed: {relative}")
        if transformation.get("sourceSha256") != source.get("sha256"):
            errors.append(f"transformed source hash does not match manifest: {relative}")
        materialized_hash = transformation.get("materializedSha256")
        if not isinstance(materialized_hash, str) or re.fullmatch(r"[0-9a-f]{64}", materialized_hash) is None:
            errors.append(f"transformed materialized hash is invalid: {relative}")
        if not isinstance(transformation.get("reason"), str) or not transformation["reason"].strip():
            errors.append(f"transformed source reason is missing: {relative}")

    expected = {relative: item for relative, item in source_entries.items() if relative not in excluded}
    if len(expected) != engine_config.get("materializedFileCount"):
        errors.append("materialized file count in config does not match manifest minus exclusions")
    actual = {
        path.relative_to(engine_root).as_posix(): path
        for path in engine_root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix.casefold() != ".pyc"
    }
    for relative in sorted(set(expected) - set(actual)):
        errors.append(f"missing engine file: {relative}")
    for relative in sorted(set(actual) - set(expected)):
        errors.append(f"unexpected engine file: {relative}")
    hash_mismatches = 0
    for relative in sorted(set(expected) & set(actual)):
        digest = sha256_file(actual[relative])
        expected_digest = (
            transformed[relative].get("materializedSha256")
            if relative in transformed
            else expected[relative].get("sha256")
        )
        if digest != expected_digest:
            hash_mismatches += 1
            errors.append(f"engine SHA-256 mismatch: {relative}")

    configured_commands = engine_config.get("verificationCommands")
    manifest_commands = manifest.get("verification_commands")
    if not isinstance(configured_commands, list) or not isinstance(manifest_commands, list):
        errors.append("verification command lists are missing")
        configured_commands = []
    elif len(configured_commands) != len(manifest_commands) or any(
        list(configured[1:]) != list(source[1:])
        for configured, source in zip(configured_commands, manifest_commands)
        if isinstance(configured, list) and isinstance(source, list)
    ):
        errors.append("configured verification commands differ from the verified manifest")

    if not errors:
        for index, command in enumerate(configured_commands, start=1):
            if not isinstance(command, list) or len(command) < 2 or not all(isinstance(part, str) for part in command):
                errors.append(f"invalid verification command at index {index}")
                break
            process = safe_subprocess([sys.executable, *command[1:]], cwd=engine_root)
            result = {"index": index, "command": command, "exitCode": process.returncode}
            if process.returncode != 0:
                result["outputTail"] = output_tail(process)
                errors.append(f"verification command {index} failed with exit {process.returncode}")
            results.append(result)

    return envelope(
        "engine-check",
        data={
            "revision": manifest.get("active_revision"),
            "sourceTree": manifest.get("expected_git_tree"),
            "sourceFiles": len(source_entries),
            "excludedFiles": sorted(excluded),
            "transformedFiles": sorted(transformed),
            "materializedFiles": len(actual),
            "hashMismatches": hash_mismatches,
            "verificationCommands": results,
            "testsPassed": sum(item["exitCode"] == 0 for item in results),
            "candidateSnapshotsActivated": provenance.get("candidateSnapshotsActivated"),
        },
        warnings=warnings,
        errors=errors,
    )


def slugify(title: str) -> str:
    normalized = unicodedata.normalize("NFKD", title)
    ascii_title = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")
    return slug or f"novel-{hashlib.sha256(title.encode('utf-8')).hexdigest()[:10]}"


def _overlaps_guarded(resolved: Path, guarded: Path) -> bool:
    """Same rule as overlaps_protected_root in runtime/studio/studio_core.py; keep the two alike.

    The spelling is compared first; folders that exist are also compared by identity, because on a file system that
    ignores letter case (the default on macOS) the same folder typed another way has a different spelling.
    """
    if resolved == guarded or guarded in resolved.parents or resolved in guarded.parents:
        return True
    for candidate in (resolved, *resolved.parents):
        try:
            if os.path.samefile(candidate, guarded):
                return True
        except OSError:
            continue
    for ancestor in guarded.parents:
        try:
            if os.path.samefile(ancestor, resolved):
                return True
        except OSError:
            continue
    return False


def ensure_external_project(path: Path, for_init: bool = False) -> Path:
    try:
        resolved = path.expanduser().resolve()
    except (RuntimeError, OSError) as exc:  # for example ~name for a user that does not exist
        raise CommandFailure(f"project path cannot be resolved: {path}") from exc
    # Inside a host package (the folder above the core holds skills/novel-studio/LOCAL-CORE.json) the whole package
    # folder is protected, not only the core; same rule as protected_root in runtime/studio/studio_core.py.
    package = REPO_ROOT.parent
    guarded = package if os.path.lexists(package / "skills" / "novel-studio" / "LOCAL-CORE.json") else REPO_ROOT
    if _overlaps_guarded(resolved, guarded):
        raise CommandFailure(f"project path must not overlap with the agents repository: {resolved}")
    return resolved


def engine_init_ledger(project_id: str, title: str, ledger: Path) -> subprocess.CompletedProcess[str]:
    """Create a fresh Studio state ledger with the read-only engine (shared by init and adopt).

    Values are passed as ``--option=value`` so that a title or project ID starting with '-' is never read as an
    option by the engine's argument parser.
    """
    system_config = load_system_config()
    engine_root, _ = engine_paths(system_config)
    state_script = engine_root / "scripts" / "project_state.py"
    return safe_subprocess(
        [sys.executable, str(state_script), "init", f"--project-id={project_id}", f"--title={title}", "--output", str(ledger)],
        cwd=engine_root,
    )


def initialize_project(project_arg: str, title: str, language: str) -> dict[str, Any]:
    if not title.strip():
        raise CommandFailure("--title must not be empty")
    if not language.strip():
        raise CommandFailure("--language must not be empty")
    project_root = ensure_external_project(Path(project_arg), for_init=True)
    if project_root.exists():
        if not project_root.is_dir():
            raise CommandFailure(f"project path is not a directory: {project_root}")
        if any(project_root.iterdir()):
            raise CommandFailure(f"project directory must be empty: {project_root}")
    else:
        project_root.mkdir(parents=True)

    template_root = SKILL_ROOT / "assets" / "project-template"
    project_config = read_json(template_root / "novel.project.json", "project template")
    if not isinstance(project_config, dict):
        raise CommandFailure("project template root must be an object")
    project_id = slugify(title)
    project_config["projectId"] = project_id
    project_config["title"] = title
    project_config["language"] = language
    contract = project_config.get("writingContract")
    if isinstance(contract, dict):
        contract["status"] = "provisional"
        contract["source"] = "system-default-until-user-confirmed"

    paths = project_config.get("paths")
    if not isinstance(paths, dict):
        raise CommandFailure("project template paths must be an object")
    for key in PROJECT_DIRECTORY_KEYS:
        confined(project_root, paths.get(key), f"project.paths.{key}").mkdir(parents=True, exist_ok=True)
    ledger = confined(project_root, paths.get("stateLedger"), "project.paths.stateLedger")
    style = confined(project_root, paths.get("styleContract"), "project.paths.styleContract")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(template_root / "STYLE_CONTRACT.md", style)
    for directory in ("canon", "outlines"):
        source_directory = template_root / directory
        destination = confined(project_root, paths.get(directory), f"project.paths.{directory}")
        for source in sorted(source_directory.glob("*.md")):
            shutil.copyfile(source, destination / source.name)
    write_json(project_root / "novel.project.json", project_config)

    process = engine_init_ledger(project_id, title, ledger)
    if process.returncode != 0:
        raise CommandFailure(f"project state initialization failed: {output_tail(process)}")
    return envelope(
        "init",
        data={
            "projectRoot": str(project_root),
            "projectId": project_id,
            "title": title,
            "language": language,
            "config": str(project_root / "novel.project.json"),
            "stateLedger": str(ledger),
            "templates": sorted(
                str(path.relative_to(project_root)).replace("\\", "/")
                for key in ("canon", "outlines")
                for path in confined(project_root, paths.get(key), f"project.paths.{key}").glob("*.md")
            ),
            "contractStatus": "provisional",
        },
        warnings=["Default writing choices are provisional until the user confirms the project style contract."],
    )


def load_project(project_arg: str) -> tuple[Path, dict[str, Any], dict[str, Path]]:
    project_root = ensure_external_project(Path(project_arg))
    if not project_root.is_dir():
        raise CommandFailure(f"project directory does not exist: {project_root}")
    config = read_json(project_root / "novel.project.json", "project config")
    if not isinstance(config, dict):
        raise CommandFailure("project config root must be an object")
    paths_value = config.get("paths")
    if not isinstance(paths_value, dict):
        raise CommandFailure("project config paths must be an object")
    paths = {
        key: confined(
            project_root,
            paths_value.get(key, OPTIONAL_PROJECT_PATH_DEFAULTS.get(key)),
            f"project.paths.{key}",
        )
        for key in (*PROJECT_DIRECTORY_KEYS, *PROJECT_FILE_KEYS)
    }
    return project_root, config, paths


def parse_writing_contract(project: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    contract_value = project.get("writingContract")
    if contract_value is None:
        contract: dict[str, Any] = {}
    elif not isinstance(contract_value, dict):
        raise CommandFailure("project writingContract must be an object")
    else:
        contract = contract_value
    length_value = contract.get("chapterLength")
    if length_value is None:
        chapter_length: dict[str, Any] = {}
    elif not isinstance(length_value, dict):
        raise CommandFailure("project writingContract.chapterLength must be an object")
    else:
        chapter_length = length_value

    for key in ("minimumCharacters", "targetCharacters"):
        value = chapter_length.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
        ):
            raise CommandFailure(f"project writingContract.chapterLength.{key} must be null or a positive integer")
    minimum_hard = chapter_length.get("minimumIsHardGate", False)
    if not isinstance(minimum_hard, bool):
        raise CommandFailure("project writingContract.chapterLength.minimumIsHardGate must be a boolean")
    minimum = chapter_length.get("minimumCharacters")
    target = chapter_length.get("targetCharacters")
    if minimum_hard and minimum is None:
        raise CommandFailure("a hard chapter minimum requires minimumCharacters")
    if isinstance(minimum, int) and isinstance(target, int) and target < minimum:
        raise CommandFailure("targetCharacters must not be below minimumCharacters")

    hard_rules_value = contract.get("hardRules", [])
    if not isinstance(hard_rules_value, list) or not all(isinstance(rule, str) and rule for rule in hard_rules_value):
        raise CommandFailure("project writingContract.hardRules must be an array of non-empty strings")
    if len(set(hard_rules_value)) != len(hard_rules_value):
        raise CommandFailure("project writingContract.hardRules must not contain duplicates")
    return contract, chapter_length, hard_rules_value


def project_status(project_arg: str) -> dict[str, Any]:
    incomplete = _adopt_incomplete_status(project_arg)
    if incomplete is not None:
        return incomplete
    try:
        project_root, project, paths = load_project(project_arg)
    except CommandFailure as exc:
        # e.g. a novel.project.json torn by a crash during an interrupted adopt: say where the journal is (ADOPT-01)
        hint = _journal_leftover_hint(project_arg)
        if hint is None:
            raise
        raise CommandFailure(f"{exc}；{hint}") from exc
    errors: list[str] = []
    warnings: list[str] = []
    for key in ("canon", "outlines", "chapters", "reviews"):
        if not paths[key].is_dir():
            errors.append(f"project directory is missing: {key}")
    for key in ("stateLedger", "styleContract"):
        if not paths[key].is_file():
            errors.append(f"project file is missing: {key}")
    if not paths["exports"].is_dir():
        warnings.append("exports directory is absent; the export command will create it when first used.")
    if not paths["foreshadowingLedger"].is_file():
        warnings.append("foreshadowing registry is absent; validate-lore is unavailable until one is supplied.")
    try:
        parse_writing_contract(project)
    except CommandFailure as exc:
        errors.append(str(exc))

    validation: dict[str, Any] = {}
    system_config = load_system_config()
    engine_root, _ = engine_paths(system_config)
    state_script = engine_root / "scripts" / "project_state.py"
    if paths["stateLedger"].is_file():
        validate_process = safe_subprocess(
            [sys.executable, str(state_script), "validate", "--ledger", str(paths["stateLedger"])], cwd=engine_root
        )
        status_process = safe_subprocess(
            [sys.executable, str(state_script), "status", "--ledger", str(paths["stateLedger"])], cwd=engine_root
        )
        validation["validateExitCode"] = validate_process.returncode
        validation["statusExitCode"] = status_process.returncode
        if validate_process.returncode != 0:
            errors.append(f"state ledger validation failed: {output_tail(validate_process)}")
        if status_process.returncode != 0:
            errors.append(f"state ledger status failed: {output_tail(status_process)}")
        else:
            try:
                validation["ledger"] = json.loads(status_process.stdout)
            except json.JSONDecodeError:
                validation["ledger"] = status_process.stdout.strip()

    author_sources_report, source_warnings = _status_author_sources(project_root, project)
    reservations, reservation_warnings = _status_writing_reservations(project_root, project)
    warnings.extend(source_warnings)
    warnings.extend(reservation_warnings)
    stray = _author_sources_temps(project_root)
    if stray:
        warnings.append(_author_sources_temps_warning(stray))
    data: dict[str, Any] = {
        "projectRoot": str(project_root),
        "projectId": project.get("projectId"),
        "title": project.get("title"),
        "language": project.get("language"),
        "writingContractStatus": project.get("writingContract", {}).get("status") if isinstance(project.get("writingContract"), dict) else None,
        "paths": {key: str(value) for key, value in paths.items()},
        "state": validation,
        "authorSources": author_sources_report,
        "writingContractReservations": reservations,
    }
    existing_folders, existing_warnings = _status_existing_folders(project_root)
    warnings.extend(existing_warnings)
    if existing_folders is not None:
        data["existingFolders"] = existing_folders
    leftover = _journal_leftover(project_root)
    if leftover is not None:
        hint, refusal = leftover
        warnings.append(hint)
        if refusal is not None:
            # A journal next to a novel.project.json it did not write or complete: resume-cleanup refuses, so status
            # says so in adoptIncomplete too, not only in the warning (ADST-03, DOCREG-03).
            data["adoptIncomplete"] = {
                "journal": ADOPT_PENDING_PATH, "automatic_cleanup": False, "refusal": refusal,
                "next_step": (f"人工核對 {ADOPT_PENDING_PATH} 紀錄中的項目與 novel.project.json，確認哪些是接入留下的"
                              "系統項目後自行處理；adopt <path> --resume-cleanup 不會自動清理"),
            }

    return envelope("status", data=data, warnings=warnings, errors=errors)


# ---------------------------------------------------------------------------
# adopt：就地接入既有資料夾（SPEC §4）。
#
# 作者原檔一律唯讀（不修改、不移動、不刪除）；只新增系統設定、帳本與空資料夾，缺文風契約時另建中性模板
# STYLE_CONTRACT.md。預設只預覽；寫入需要同意定位（--consent-ref）與預覽時的計畫雜湊
# （--expected-plan-sha256），並在寫入前重新掃描比對。同意定位是呼叫端記錄
# （caller-recorded-not-independent-human-verification），不是獨立的人工驗證。

ADOPT_PENDING_PATH = ".studio/adoption-pending.json"
# 每一版暫存紀錄都先以隨機名稱、O_EXCL 寫進暫存檔，再改名成 ADOPT_PENDING_PATH：最終名稱上永遠是完整的一版，
# 寫到一半中斷只會留下暫存檔。清理也認得舊版固定名稱 adoption-pending.json.tmp。
ADOPT_JOURNAL_TEMP_PATTERN = re.compile(r"adoption-pending\.json(?:\.[0-9a-f]{16})?\.tmp")
ADOPT_RECEIPT_PATH = ".studio/adoption.json"
ADOPT_CONSENT_EVIDENCE = "caller-recorded-not-independent-human-verification"
ADOPT_WRITING_SOURCE = "author-style-contract-not-summarized"
ADOPT_CONSENT_PLACEHOLDER = "<consent_ref>"
ADOPT_RESERVED_VALUE = "作者保留"
ADOPT_PROJECT_MARKERS = ("novel.project.json", ".studio", ".studio-work")
ADOPT_DESCENDANT_MARKERS = frozenset(name.casefold() for name in ("novel.project.json", "novel.research.json", ".studio", ".studio-work"))
ADOPT_WALK_MAX_DEPTH = 6
ADOPT_WALK_MAX_ENTRIES = 20_000
# Version-control, dependency and sync metadata folders are never walked (their contents are not author files).
ADOPT_SKIPPED_NAMES = frozenset(name.casefold() for name in (
    ".git", ".hg", ".svn", "node_modules", ".dropbox", ".dropbox.cache", ".stfolder", ".stversions", ".sync",
    ".tmp.drivedownload", ".tmp.driveupload", ".trash", ".trashes", "$recycle.bin", "system volume information",
    ".spotlight-v100", ".fseventsd", ".synologyworkingdirectory", "@eadir",
))
ADOPT_SYNC_MARKERS = (".dropbox", ".dropbox.cache", ".stfolder", ".sync", ".tmp.drivedownload", ".tmp.driveupload",
                      ".synologyworkingdirectory")
ADOPT_SYNC_COMPONENTS = frozenset(("dropbox", "onedrive", "google drive", "googledrive", "my drive", "icloud drive",
                                   "mobile documents", "cloudstorage", "nextcloud", "owncloud", "pcloud drive", "box sync"))
ADOPT_SYNC_PREFIXES = ("onedrive - ", "googledrive-", "dropbox (")
ADOPT_LIMITS = {"title": 200, "language": 35, "heading": 500, "ref": 1_000, "reason": 2_000, "path": 1_000,
                "project_id": 128, "status_note": 40}
ADOPT_MAX_ITEMS = 64
ADOPT_ROUND_SIZE_RANGE = (1, 1_000)
ADOPT_JOURNAL_MAX_BYTES = 1_000_000
ADOPT_CONFIG_MAX_BYTES = 2_000_000
ADOPT_STAGE_PATTERN = re.compile(r"\.studio/\.adopt-stage-[0-9a-f]{16}\.tmp")
ADOPT_TAB_CODE_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,15}")
ADOPT_PROJECT_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
ADOPT_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
# --existing-folder：作者宣告沿用的既有系統名稱資料夾（例如已有定稿章節的 chapters）。內容維持唯讀：接入只盤點
# （不跟隨連結）並計算內容雜湊，寫入、失敗復原與 --resume-cleanup 都不會碰其中任何項目，也不會移除資料夾本身。
ADOPT_EXISTING_MAX_BYTES = 1 << 30
ADOPT_EXISTING_LISTED = 12
ADOPT_EXISTING_OPTION_HINT = (
    "；若這是作者既有的資料夾（例如已定稿的章節），請加 --existing-folder {name}（MCP 為 existing_folders）宣告沿用，"
    "內容維持唯讀"
)
ADOPT_EXISTING_READONLY_NOTE = (
    "宣告沿用的作者既有資料夾（{names}）內容維持唯讀：接入、失敗復原與 --resume-cleanup 都不會建立、修改、移動或刪除"
    "其中任何項目，也不會移除資料夾本身"
)
ADOPT_EXISTING_CHAPTERS_LEDGER_NOTE = (
    "既有章節早於狀態帳本：帳本從 version 0／latest_chapter 0 開始，這些章節的敘事狀態沒有記錄；"
    "之後可由設定與連續性管理員做一次連續性整理，經作者同意後補記"
)
ADOPT_EXISTING_CHAPTERS_SCENE_NOTE = (
    "零作品的首場交接（planning-scene）不適用於這個專案：章回資料夾已有作品，請使用既有的場景與狀態流程"
)
ADOPT_REBIND_NOTICE = (
    "novel.project.json 的 SHA-256 會改變：綁定舊設定的檔案交換封包、敘事候選 journal、讀者驗證與定稿匯出收據"
    "須重新建立"
)


def _adopt_checkpoint(step: str) -> None:
    """Called after each adopt write step; tests replace it to simulate a failure at that point."""


def _command_errors(function):
    """Turn every failure of an adopt-family entry point into CommandFailure (MCP handlers catch only that)."""

    @functools.wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except CommandFailure:
            raise
        except Exception as exc:
            code = getattr(exc, "code", None)
            label = code if isinstance(code, str) and code else type(exc).__name__
            raise CommandFailure(f"{label}：{exc}") from exc

    return wrapper


def _fail(code: str, message: str) -> CommandFailure:
    return CommandFailure(f"{code}：{message}")


def _has_control_characters(value: str) -> bool:
    return any(
        character in ("\u2028", "\u2029") or unicodedata.category(character) in ("Cc", "Cs")
        for character in value
    )


def _bounded_text(value: Any, label: str, limit: int, *, required: bool = True) -> str | None:
    """Config-bound text: non-blank, at most `limit` characters, no C0/C1 controls or U+2028/U+2029 (INT-14)."""
    if value is None:
        if required:
            raise _fail("ADOPT_INPUT_INVALID", f"缺少 {label}")
        return None
    if not isinstance(value, str) or not value.strip():
        raise _fail("ADOPT_INPUT_INVALID", f"{label} 必須是非空白字串")
    if len(value) > limit:
        raise _fail("ADOPT_INPUT_INVALID", f"{label} 超過 {limit} 字上限")
    if _has_control_characters(value):
        raise _fail("ADOPT_INPUT_INVALID", f"{label} 不得含控制字元或 U+2028／U+2029")
    return value


def _bounded_list(values: Any, label: str) -> list[Any] | None:
    if values is None:
        return None
    if not isinstance(values, list):
        raise _fail("ADOPT_INPUT_INVALID", f"{label} 必須是陣列")
    if len(values) > ADOPT_MAX_ITEMS:
        raise _fail("ADOPT_INPUT_INVALID", f"{label} 最多 {ADOPT_MAX_ITEMS} 項")
    return values


def parse_tab_option(text: Any) -> dict[str, Any]:
    """CLI `--tab CODE=HEADING` or `--tab CODE@LINE` → {code, heading} or {code, line}."""
    value = _bounded_text(text, "--tab", ADOPT_LIMITS["heading"] + 17)
    match = re.fullmatch(r"([0-9A-Za-z][0-9A-Za-z-]{0,15})=(.+)", value, flags=re.DOTALL)
    if match is not None:
        return {"code": match.group(1), "heading": match.group(2)}
    match = re.fullmatch(r"([0-9A-Za-z][0-9A-Za-z-]{0,15})@([0-9]{1,9})", value)
    if match is not None:
        return {"code": match.group(1), "line": int(match.group(2))}
    raise _fail("ADOPT_INPUT_INVALID", "--tab 須寫成 CODE=HEADING 或 CODE@LINE（代號為英數字與連字號，最多 16 字）")


def parse_exclude_option(text: Any) -> dict[str, Any]:
    """CLI `--exclude REL[#TAB]` → {path} or {path, tab}."""
    value = _bounded_text(text, "--exclude", ADOPT_LIMITS["path"] + 17)
    path, separator, tab = value.rpartition("#")
    if not separator:
        return {"path": value}
    if not path or ADOPT_TAB_CODE_PATTERN.fullmatch(tab) is None:
        raise _fail("ADOPT_INPUT_INVALID", "--exclude 須寫成 REL 或 REL#TAB（TAB 為已宣告的頁籤代號）")
    return {"path": path, "tab": tab}


def _tab_inputs(values: Any) -> list[dict[str, Any]] | None:
    values = _bounded_list(values, "tabs")
    if values is None:
        return None
    result: list[dict[str, Any]] = []
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict) or "code" not in item or set(item) - {"code", "heading", "line"}:
            raise _fail("ADOPT_INPUT_INVALID", f"tabs 第 {index} 項必須是含 code 與 heading 或 line 的物件")
        code = item["code"]
        if not isinstance(code, str) or ADOPT_TAB_CODE_PATTERN.fullmatch(code) is None:
            raise _fail("ADOPT_INPUT_INVALID", f"tabs 第 {index} 項的頁籤代號格式不正確（英數字與連字號，最多 16 字）")
        has_heading = item.get("heading") is not None
        has_line = item.get("line") is not None
        if has_heading == has_line:
            raise _fail("ADOPT_INPUT_INVALID", f"頁籤 {code} 須只指定 heading 或 line 其中之一")
        if has_heading:
            heading = _bounded_text(item["heading"], f"頁籤 {code} 的標題", ADOPT_LIMITS["heading"])
            result.append({"code": code, "heading": heading.rstrip()})
        else:
            line = item["line"]
            if type(line) is not int or not 1 <= line <= 999_999_999:
                raise _fail("ADOPT_INPUT_INVALID", f"頁籤 {code} 的行號必須是正整數")
            result.append({"code": code, "line": line})
    return result


def _excluded_inputs(values: Any) -> list[dict[str, Any]] | None:
    values = _bounded_list(values, "excluded")
    if values is None:
        return None
    result: list[dict[str, Any]] = []
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict) or "path" not in item or set(item) - {"path", "tab"}:
            raise _fail("ADOPT_INPUT_INVALID", f"excluded 第 {index} 項必須是含 path（與選填 tab）的物件")
        path = _bounded_text(item["path"], f"excluded 第 {index} 項的 path", ADOPT_LIMITS["path"])
        entry: dict[str, Any] = {"path": path}
        tab = item.get("tab")
        if tab is not None:
            if not isinstance(tab, str) or ADOPT_TAB_CODE_PATTERN.fullmatch(tab) is None:
                raise _fail("ADOPT_INPUT_INVALID", f"excluded 第 {index} 項的 tab 必須是頁籤代號")
            entry["tab"] = tab
        result.append(entry)
    return result


def _status_note_inputs(values: Any) -> list[str] | None:
    values = _bounded_list(values, "status_notes")
    if values is None:
        return None
    return [_bounded_text(value, f"status_notes 第 {index} 項", ADOPT_LIMITS["status_note"]) for index, value in enumerate(values, start=1)]


def _round_size_input(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,7}", value.strip()):
        value = int(value.strip())
    low, high = ADOPT_ROUND_SIZE_RANGE
    if type(value) is not int or not low <= value <= high:
        raise _fail("ADOPT_INPUT_INVALID", f"round_size 必須是 {low} 到 {high} 的整數")
    return value


def _write_inputs(write: Any, consent_ref: Any, expected_plan_sha256: Any) -> tuple[bool, str | None, str | None]:
    if type(write) is not bool:
        raise _fail("ADOPT_INPUT_INVALID", "write 必須是布林值")
    if not write:
        if consent_ref is not None or expected_plan_sha256 is not None:
            raise _fail("ADOPT_INPUT_INVALID", "--consent-ref 與 --expected-plan-sha256 只用於 --write；預覽不需要")
        return False, None, None
    consent = _bounded_text(consent_ref, "--consent-ref（實際同意紀錄的定位）", ADOPT_LIMITS["ref"])
    if not isinstance(expected_plan_sha256, str) or ADOPT_SHA256_PATTERN.fullmatch(expected_plan_sha256.strip().lower()) is None:
        raise _fail("ADOPT_INPUT_INVALID", "--expected-plan-sha256 必須是預覽輸出的 64 位十六進位 plan_sha256")
    return True, consent, expected_plan_sha256.strip().lower()


def _canonical_sha256(value: Any) -> str:
    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8", "surrogatepass")).hexdigest()


def _json_text(value: Any) -> bytes:
    """Same json.dumps settings as init's write_json."""
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _is_link_or_reparse(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _entry_state(path: Path) -> str:
    """absent / empty-dir / non-empty-dir / file / link / other / unreadable (lstat; never follows links)."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unreadable"
    if _is_link_or_reparse(info):
        return "link"
    if stat.S_ISDIR(info.st_mode):
        try:
            with os.scandir(path) as iterator:
                return "non-empty-dir" if next(iterator, None) is not None else "empty-dir"
        except OSError:
            return "unreadable"
    if stat.S_ISREG(info.st_mode):
        return "file"
    return "other"


def _open_regular(path: Path) -> tuple[int, os.stat_result]:
    """Open a regular file read-only without following a final link; the opened identity must equal lstat's."""
    info = os.lstat(path)
    if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        raise _fail("ADOPT_PATH_NOT_REGULAR", f"不是一般檔案：{printable_name(path.name)}")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
        os.close(descriptor)
        raise _fail("ADOPT_PATH_NOT_REGULAR", f"讀取時檔案被替換：{printable_name(path.name)}")
    return descriptor, opened


def _regular_file_digest(path: Path) -> tuple[int, int, str]:
    """(st_dev, st_ino, sha256) of a regular file, hashed in chunks from the identity-checked descriptor."""
    descriptor, opened = _open_regular(path)
    digest = hashlib.sha256()
    try:
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    finally:
        os.close(descriptor)
    return opened.st_dev, opened.st_ino, digest.hexdigest()


def _file_sha256(path: Path) -> str:
    return _regular_file_digest(path)[2]


def _read_regular_file(path: Path, *, limit: int | None = None) -> bytes:
    """Read a regular file without following a final symlink; refuses links, reparse points and oversized files."""
    descriptor, _opened = _open_regular(path)
    try:
        chunks = []
        remaining = None if limit is None else limit + 1
        while True:
            chunk = os.read(descriptor, 1 << 20 if remaining is None else min(1 << 20, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            if remaining is not None:
                remaining -= len(chunk)
                if remaining <= 0:
                    break
    finally:
        os.close(descriptor)
    raw = b"".join(chunks)
    if limit is not None and len(raw) > limit:
        raise _fail("ADOPT_PATH_TOO_LARGE", f"檔案超過 {limit} 位元組上限：{printable_name(path.name)}")
    return raw


def _home_directories() -> set[Path]:
    homes: set[Path] = set()
    for value in (os.path.expanduser("~"), os.environ.get("HOME"), os.environ.get("USERPROFILE")):
        if value and value != "~":
            try:
                homes.add(Path(value).resolve())
            except (OSError, RuntimeError, ValueError):
                continue
    return homes


def _unreadable_target_reason(adopting: bool, exc: OSError, shown: str) -> str:
    """zh-TW reason for a target path the OS refuses to look up, never the raw English strerror (ADST-06)."""
    label = "接入目標" if adopting else "專案路徑"
    if isinstance(exc, NotADirectoryError):
        return f"{label}的上層不是資料夾：{shown}"
    if getattr(exc, "errno", None) == errno.ENAMETOOLONG:
        return f"{'接入目標路徑' if adopting else '專案路徑'}過長，檔案系統無法處理：{shown}"
    return f"{label}無法讀取（{type(exc).__name__}）：{shown}"


def _adopt_root(project_arg: Any, *, adopting: bool = True) -> Path:
    """§4.2 checks 1–2: no overlap with the agents repository, an existing real folder, not home or a drive root.

    The overlap refusal (ensure_external_project) runs first, before anything is scanned. author-sources
    (adopting=False) only needs that refusal and an existing folder.
    """
    label = "接入目標" if adopting else "專案路徑"
    if not isinstance(project_arg, (str, os.PathLike)) or not str(project_arg).strip() or "\x00" in str(project_arg):
        raise _fail("ADOPT_TARGET_INVALID", "缺少要接入的既有資料夾路徑" if adopting else "缺少專案資料夾路徑")
    try:
        root = ensure_external_project(Path(project_arg))
    except CommandFailure as exc:
        raise _fail("ADOPT_TARGET_INVALID", f"{label}不得與本 Agent 倉庫重疊或包含本倉庫（{exc}）") from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise _fail("ADOPT_TARGET_INVALID", f"{label}無法解析（{type(exc).__name__}）") from exc
    if not adopting:
        try:
            exists = root.is_dir()
        except OSError as exc:  # e.g. a name longer than the filesystem allows (ADST-06)
            raise _fail("ADOPT_TARGET_INVALID", _unreadable_target_reason(False, exc, printable_name(str(root)))) from None
        if not exists:
            raise _fail("ADOPT_TARGET_INVALID", f"專案資料夾不存在：{printable_name(str(root))}")
        return root
    lexical = Path(os.path.abspath(os.path.expanduser(str(project_arg))))
    shown = printable_name(str(root))
    try:
        info = os.lstat(lexical)
    except FileNotFoundError:
        raise _fail("ADOPT_TARGET_INVALID", f"接入目標資料夾不存在：{shown}；新專案請改用 init") from None
    except OSError as exc:  # a parent that is a file, a name that is too long, … (ADST-06)
        raise _fail("ADOPT_TARGET_INVALID", _unreadable_target_reason(True, exc, shown)) from None
    if _is_link_or_reparse(info):
        raise _fail("ADOPT_TARGET_INVALID", f"接入目標不能是符號連結或接合點：{printable_name(str(lexical))}")
    if not stat.S_ISDIR(info.st_mode) or not root.is_dir():
        raise _fail("ADOPT_TARGET_INVALID", f"接入目標不是資料夾：{shown}")
    if root in _home_directories():
        raise _fail("ADOPT_TARGET_INVALID", f"不能接入使用者家目錄本身：{shown}；請指定其中的作品資料夾")
    if root.parent == root:
        raise _fail("ADOPT_TARGET_INVALID", f"不能接入檔案系統或磁碟根目錄：{shown}")
    return root


def _adopt_template() -> tuple[dict[str, Any], bytes, dict[str, str]]:
    """The formal template config, the neutral STYLE_CONTRACT.md bytes and the system layout adopt creates."""
    template_root = SKILL_ROOT / "assets" / "project-template"
    config = read_json(template_root / "novel.project.json", "project template")
    paths = config.get("paths") if isinstance(config, dict) else None
    if not isinstance(paths, dict) or not isinstance(config.get("writingContract"), dict):
        raise _fail("ADOPT_TEMPLATE_INVALID", "正式專案模板缺少 paths 或 writingContract")
    layout: dict[str, str] = {}
    for key in (*PROJECT_DIRECTORY_KEYS, "styleContract"):
        value = paths.get(key)
        if not isinstance(value, str) or not value or "/" in value or "\\" in value or value in (".", ".."):
            raise _fail("ADOPT_TEMPLATE_INVALID", f"adopt 只支援模板頂層路徑：paths.{key}")
        layout[key] = value
    ledger = paths.get("stateLedger")
    if not isinstance(ledger, str) or not ledger.startswith(".studio/") or "/" in ledger[len(".studio/"):]:
        raise _fail("ADOPT_TEMPLATE_INVALID", "adopt 只支援 .studio/ 下的狀態帳本路徑")
    layout["stateLedger"] = ledger
    style_bytes = (template_root / "STYLE_CONTRACT.md").read_bytes()
    return config, style_bytes, layout


def _system_names(layout: dict[str, str]) -> list[str]:
    return ["novel.project.json", layout["styleContract"], *(layout[key] for key in PROJECT_DIRECTORY_KEYS), ".studio", ".studio-work"]


def _alias_key(name: str) -> str:
    return name.rstrip(". ").casefold() or name.casefold()


def _relative_parts(relative: str) -> list[str]:
    return [part for part in relative.replace("\\", "/").split("/") if part not in ("", ".")]


def _first_segment(relative: str) -> str:
    text = unicodedata.normalize("NFKC", relative).replace("\\", "/")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    return parts[0] if parts else ""


def _skill_template_config(root: Path, relative: str) -> bool:
    """A copy of this skill kept in a sub-folder ships a project template: <X>/assets/project-template/novel.project.json
    next to a regular <X>/SKILL.md. That file is not a nested project. The adopt target itself is never <X>."""
    parts = relative.split("/")
    return (len(parts) > 3 and parts[-3:] == ["assets", "project-template", "novel.project.json"]
            and _entry_state(root.joinpath(*parts[:-3], "SKILL.md")) == "file")


def _adopt_walk(root: Path, skip_top: Iterable[str]) -> dict[str, Any]:
    """Bounded author-file walk: followlinks False, VCS/sync folders skipped, at most 20,000 entries (then partial).

    Returns stat signatures for the before/after snapshot, the descendant project markers found within
    ADOPT_WALK_MAX_DEPTH levels and display totals. File contents are never read here.
    """
    skipped_top = {name.casefold() for name in skip_top}
    entries: dict[str, tuple[Any, ...]] = {}
    markers: list[str] = []
    skipped: list[str] = []
    unreadable: list[str] = []
    files = 0
    total_bytes = 0
    count = 0
    truncated = False
    pending: list[tuple[str, str, int]] = [(str(root), "", 1)]
    while pending and not truncated:
        directory, prefix, level = pending.pop()
        try:
            with os.scandir(directory) as iterator:
                children = sorted(iterator, key=lambda item: item.name)
        except OSError:
            unreadable.append(prefix.rstrip("/") or ".")
            continue
        for child in children:
            name = child.name
            relative = prefix + name
            folded = name.casefold()
            if level == 1 and folded in skipped_top:
                continue
            if folded in ADOPT_SKIPPED_NAMES:
                skipped.append(relative)
                continue
            count += 1
            if count > ADOPT_WALK_MAX_ENTRIES:
                truncated = True
                break
            if (level >= 2 and level <= ADOPT_WALK_MAX_DEPTH + 1 and folded in ADOPT_DESCENDANT_MARKERS
                    and not _skill_template_config(root, relative)):
                markers.append(relative)
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                entries[relative] = ("unreadable",)
                continue
            if _is_link_or_reparse(info):
                entries[relative] = ("link", info.st_dev, info.st_ino, info.st_mtime_ns)
            elif stat.S_ISDIR(info.st_mode):
                entries[relative] = ("dir", info.st_dev, info.st_ino)
                pending.append((child.path, relative + "/", level + 1))
            elif stat.S_ISREG(info.st_mode):
                entries[relative] = ("file", info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                files += 1
                total_bytes += info.st_size
            else:
                entries[relative] = ("other", info.st_mode)
    return {
        "entries": entries, "markers": sorted(markers), "skipped": sorted(skipped), "unreadable": sorted(unreadable),
        "files": files, "bytes": total_bytes, "count": min(count, ADOPT_WALK_MAX_ENTRIES), "truncated": truncated,
    }


def _snapshot_digest(walk: dict[str, Any], read_files: dict[str, str]) -> str:
    listing = [[name, list(signature)] for name, signature in sorted(walk["entries"].items())]
    return _canonical_sha256({"entries": listing, "read_files": read_files, "partial": walk["truncated"]})


def _snapshot_changes(before: dict[str, Any], after: dict[str, Any], before_hashes: dict[str, str],
                      after_hashes: dict[str, str]) -> list[str]:
    changed = set()
    for name in set(before["entries"]) | set(after["entries"]):
        if before["entries"].get(name) != after["entries"].get(name):
            changed.add(name)
    for name in set(before_hashes) | set(after_hashes):
        if before_hashes.get(name) != after_hashes.get(name):
            changed.add(name)
    return sorted(printable_name(name) for name in changed)


def _environment_warnings(root: Path) -> list[str]:
    warnings: list[str] = []
    chain = [root, *root.parents]
    if any(os.path.lexists(directory / ".git") for directory in chain):
        warnings.append(
            "此資料夾位於 Git 版本庫內：建議把 .studio/operation-locks/ 與 .studio-work/ 加入忽略清單；"
            "adopt 不會修改 .gitignore"
        )
    synced = any(os.path.lexists(directory / marker) for directory in chain for marker in ADOPT_SYNC_MARKERS)
    for part in root.parts:
        folded = part.casefold()
        if folded in ADOPT_SYNC_COMPONENTS or folded.startswith(ADOPT_SYNC_PREFIXES):
            synced = True
    if synced:
        warnings.append(
            "此資料夾可能位於雲端同步資料夾內：同步程式可能複製或衝突 .studio/operation-locks/ 的鎖檔與 .studio-work/，"
            "建議把這兩處排除同步"
        )
    return warnings


def _author_sources_module() -> Any:
    from runtime.studio import author_sources

    return author_sources


def _compose_block(root: Path, base: Any, *, setting_master: str | None, tabs: list[dict[str, Any]] | None,
                   excluded: list[dict[str, Any]] | None, exclude_reason: str | None, round_size: int | None,
                   status_notes: list[str] | None, decision_ref: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Replace the given families of an authorSources block (the rest is kept) and resolve CODE@LINE tabs.

    Returns (block, tab_resolution, problems); every problem makes a write impossible.
    """
    author_sources = _author_sources_module()
    block: dict[str, Any] = {"readOnly": True}
    if isinstance(base, dict):
        for key, value in base.items():
            if key != "readOnly":
                block[key] = copy.deepcopy(value)
    problems: list[dict[str, Any]] = []
    resolution: list[dict[str, Any]] = []
    if setting_master is not None:
        block["settingMaster"] = setting_master
    master_rel = block.get("settingMaster")
    if tabs is not None:
        master_text = None
        resolved: list[dict[str, Any]] = []
        for tab in tabs:
            code = tab["code"]
            if "heading" in tab:
                resolved.append({"code": code, "heading": tab["heading"]})
                resolution.append({"code": code, "via": "heading", "heading": tab["heading"]})
                continue
            if not isinstance(master_rel, str):
                problems.append({"code": "TAB_HEADING_NOT_FOUND", "message": f"頁籤 {code} 以行號宣告，但沒有設定主檔（--setting-master）"})
                continue
            try:
                if master_text is None:
                    master_text = author_sources.read_master_text(root, master_rel)
                heading = author_sources.heading_at_line(master_text, tab["line"])
            except Exception as exc:  # StudioCoreError: MASTER_UNREADABLE or TAB_HEADING_NOT_FOUND
                problems.append({"code": getattr(exc, "code", "TAB_HEADING_NOT_FOUND"), "message": f"頁籤 {code}：{exc}"})
                continue
            resolved.append({"code": code, "heading": heading})
            resolution.append({"code": code, "via": "line", "line": tab["line"], "heading": heading})
        block["tabs"] = resolved
    if excluded is not None:
        if excluded and exclude_reason is None:
            raise _fail("ADOPT_INPUT_INVALID", "排除來源須以 --exclude-reason 說明理由")
        block["excluded"] = [
            {"path": item["path"], **({"tab": item["tab"]} if item.get("tab") else {}), "reason": exclude_reason,
             "decisionRef": decision_ref}
            for item in excluded
        ]
    if round_size is not None:
        block["roundSize"] = round_size
    if status_notes is not None:
        block["statusNotes"] = list(status_notes)
    return block, resolution, problems


def _block_problems(root: Path, block: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[str]]:
    """Validate a composed block with the same functions setting_master uses (§2.3) plus system-path refusals.

    Only the system-owned config and workspaces (novel.project.json, .studio, .studio-work and their aliases) are
    refused as author sources; an excluded file may live under canon/ or outlines/ (SPEC §2.4, workbench.project_read).
    """
    author_sources = _author_sources_module()
    sources, problems = author_sources.evaluate_block(root, block)
    problems = [{"code": item["code"], "message": item["message"], **({"lines": item["lines"]} if item.get("lines") else {})}
                for item in problems]
    system_keys = {_alias_key(name) for name in ADOPT_PROJECT_MARKERS}
    candidates = []
    if isinstance(block.get("settingMaster"), str):
        candidates.append(("settingMaster", block["settingMaster"]))
    for item in block.get("excluded", []) if isinstance(block.get("excluded"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            candidates.append(("excluded", item["path"]))
    for label, value in candidates:
        if _alias_key(_first_segment(value)) in system_keys:
            problems.append({"code": "AUTHOR_SOURCE_SYSTEM_PATH", "message": f"作者來源（{label}）不能指向系統設定或系統工作區（novel.project.json、.studio、.studio-work）：{printable_name(value)}"})
    warnings = [f"{item['code']}：{item['message']}" for item in (sources or {}).get("warnings", [])]
    for item in block.get("excluded", []) if isinstance(block.get("excluded"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and not item.get("tab"):
            if not os.path.lexists(root / item["path"]):
                warnings.append(f"排除的路徑目前不存在（仍會記錄為排除）：{printable_name(item['path'])}")
    return sources, problems, warnings


def _sources_display(sources: dict[str, Any] | None, block: dict[str, Any], resolution: list[dict[str, Any]]) -> dict[str, Any]:
    master = (sources or {}).get("master")
    return {
        "block": block,
        "master": {"path": master["path"], "sha256": master["sha256"], "bytes": master["bytes"], "lines": master["lines"],
                   "bom": master["bom"]} if isinstance(master, dict) else None,
        "tabs": [{key: tab.get(key) for key in ("code", "heading", "heading_line", "start", "end", "excluded")}
                 for tab in (sources or {}).get("tabs", [])],
        "tab_resolution": resolution,
        "excluded_ranges": list((sources or {}).get("excluded_ranges", [])),
        "preamble": (sources or {}).get("preamble"),
    }


def _fill_consent(block: dict[str, Any] | None, consent_ref: str) -> dict[str, Any] | None:
    if block is None:
        return None
    filled = copy.deepcopy(block)
    for item in filled.get("excluded", []) if isinstance(filled.get("excluded"), list) else []:
        if isinstance(item, dict) and item.get("decisionRef") == ADOPT_CONSENT_PLACEHOLDER:
            item["decisionRef"] = consent_ref
    return filled


def _existing_folder_inputs(values: Any) -> list[str]:
    """`--existing-folder NAME` / `existing_folders`: exact system folder names, each at most once, in system order."""
    values = _bounded_list(values, "existing_folders")
    if values is None:
        return []
    layout = _adopt_template()[2]
    allowed = [layout[key] for key in PROJECT_DIRECTORY_KEYS]
    names: list[str] = []
    for index, value in enumerate(values, start=1):
        name = _bounded_text(value, f"existing_folders 第 {index} 項", ADOPT_LIMITS["path"])
        if name not in allowed:
            raise _fail("ADOPT_INPUT_INVALID", f"--existing-folder 只能是系統資料夾名稱（{'、'.join(allowed)}）：{printable_name(name)}")
        if name in names:
            raise _fail("ADOPT_INPUT_INVALID", f"--existing-folder 重複宣告：{name}")
        names.append(name)
    return [name for name in allowed if name in names]


def _existing_folder_scan(root: Path, name: str) -> dict[str, Any]:
    """Read-only inventory of a declared existing folder: the bounded author-file walk (links never followed) plus
    the sha256 of every regular file, read from identity-checked descriptors.

    `content_sha256` covers relative paths, types, sizes and file digests (no inode or mtime), so it is what the plan
    digest, the consent and the receipt bind. `entries` (stat signatures) and `hashes` are compared around the write.
    `problems` lists what makes the folder unusable: a link, a special file, something unreadable or too much content.
    """
    folder = root / name
    # Only a real folder is walked (lstat, never a link): anything else counts as unreadable.
    walk = _adopt_walk(folder, ()) if _entry_state(folder) in ("empty-dir", "non-empty-dir") else {
        "entries": {}, "skipped": [], "unreadable": ["."], "files": 0, "bytes": 0, "count": 0, "truncated": False}
    links = sorted(relative for relative, signature in walk["entries"].items() if signature[0] == "link")
    special = sorted(relative for relative, signature in walk["entries"].items() if signature[0] == "other")
    unreadable = sorted({*walk["unreadable"], *(relative for relative, signature in walk["entries"].items()
                                                if signature[0] == "unreadable")})
    too_large = walk["truncated"] or walk["bytes"] > ADOPT_EXISTING_MAX_BYTES
    hashes: dict[str, str] = {}
    if not too_large:
        for relative, signature in sorted(walk["entries"].items()):
            if signature[0] != "file":
                continue
            try:
                hashes[relative] = _file_sha256(folder.joinpath(*_relative_parts(relative)))
            except (CommandFailure, OSError):
                unreadable.append(relative)
    unreadable = sorted(set(unreadable))
    problems: list[str] = []

    def listed(names: list[str]) -> str:
        return describe_names([printable_name(f"{name}/{item}" if item != "." else name) for item in names], ADOPT_EXISTING_LISTED)

    if links:
        problems.append(f"含連結（不跟隨、不沿用）：{listed(links)}")
    if special:
        problems.append(f"含特殊檔案（不是一般檔案或資料夾）：{listed(special)}")
    if unreadable:
        problems.append(f"含無法讀取的項目：{listed(unreadable)}")
    if walk["truncated"]:
        problems.append(f"項目超過 {ADOPT_WALK_MAX_ENTRIES} 項，無法完整盤點")
    elif too_large:
        problems.append(f"內容超過 {ADOPT_EXISTING_MAX_BYTES} 位元組，無法完整核對")
    listing = [[relative, signature[0], signature[3] if signature[0] == "file" else None, hashes.get(relative)]
               for relative, signature in sorted(walk["entries"].items())]
    return {
        "entries": walk["entries"], "hashes": hashes, "count": walk["count"], "files": walk["files"],
        "bytes": walk["bytes"], "skipped": walk["skipped"], "links": links, "special": special, "unreadable": unreadable,
        "problems": problems,
        "content_sha256": None if problems else _canonical_sha256({"kind": "adopt-existing-folder", "listing": listing}),
    }


def _existing_folder_entry(name: str, scan: dict[str, Any]) -> dict[str, Any]:
    """The reuse-list entry (dry run, receipt) of a declared existing folder."""
    entry: dict[str, Any] = {"path": name, "type": "directory", "existing_content": True, "entries": scan["count"],
                             "files": scan["files"], "bytes": scan["bytes"], "content_sha256": scan["content_sha256"]}
    for key, label in (("links", "links"), ("special", "special"), ("unreadable", "unreadable_entries"), ("skipped", "skipped")):
        if scan[key]:
            entry[label] = [printable_name(item) for item in scan[key][:ADOPT_EXISTING_LISTED]]
    return entry


def _existing_folder_notes(names: Iterable[str], layout: dict[str, str]) -> list[str]:
    names = list(names)
    if not names:
        return []
    notes = [ADOPT_EXISTING_READONLY_NOTE.format(names="、".join(names))]
    if layout["chapters"] in names:
        notes += [ADOPT_EXISTING_CHAPTERS_LEDGER_NOTE, ADOPT_EXISTING_CHAPTERS_SCENE_NOTE]
    return notes


def _existing_folders_changed(root: Path, existing: dict[str, dict[str, Any]]) -> list[str]:
    """What differs from the plan-time inventory of the declared existing folders: an entry that appeared, vanished
    or changed its type, identity, size or mtime, or a file whose bytes changed. A folder that was itself replaced
    shows as its entries (their identities differ, or they are gone)."""
    changed: set[str] = set()
    for name, before in existing.items():
        after = _existing_folder_scan(root, name)
        for relative in set(before["entries"]) | set(after["entries"]):
            if (before["entries"].get(relative) != after["entries"].get(relative)
                    or before["hashes"].get(relative) != after["hashes"].get(relative)):
                changed.add(f"{name}/{relative}")
    return sorted(printable_name(item) for item in changed)


def _adopt_options(*, title: Any, language: Any, project_id: Any, setting_master: Any, tabs: Any, excluded: Any,
                   exclude_reason: Any, round_size: Any, status_notes: Any, existing_folders: Any = None) -> dict[str, Any]:
    options = {
        "title": _bounded_text(title, "--title", ADOPT_LIMITS["title"]),
        "language": _bounded_text("zh-Hant-TW" if language is None else language, "--language", ADOPT_LIMITS["language"]),
        "project_id": None,
        "setting_master": _bounded_text(setting_master, "--setting-master", ADOPT_LIMITS["path"], required=False),
        "tabs": _tab_inputs(tabs),
        "excluded": _excluded_inputs(excluded),
        "exclude_reason": _bounded_text(exclude_reason, "--exclude-reason", ADOPT_LIMITS["reason"], required=False),
        "round_size": _round_size_input(round_size),
        "status_notes": _status_note_inputs(status_notes),
        "existing_folders": _existing_folder_inputs(existing_folders),
    }
    if project_id is not None:
        value = _bounded_text(project_id, "--project-id", ADOPT_LIMITS["project_id"])
        if ADOPT_PROJECT_ID_PATTERN.fullmatch(value) is None:
            raise _fail("ADOPT_INPUT_INVALID", "--project-id 只能用英數字、點、底線與連字號，且以英數字開頭（最多 128 字）")
        options["project_id"] = value
    if options["exclude_reason"] is not None and not options["excluded"]:
        raise _fail("ADOPT_INPUT_INVALID", "--exclude-reason 只能搭配 --exclude 使用")
    return options


def _source_families_given(options: dict[str, Any]) -> bool:
    return any(options[key] is not None for key in ("setting_master", "tabs", "excluded", "round_size", "status_notes"))


def _pending_journal_paths(root: Path) -> list[str]:
    """Best-effort list of the paths an interrupted adopt journaled (for messages only; never trusted for removal)."""
    try:
        journal = json.loads(_read_regular_file(root / ADOPT_PENDING_PATH, limit=ADOPT_JOURNAL_MAX_BYTES).decode("utf-8"))
    except Exception:
        return []
    steps = journal.get("steps") if isinstance(journal, dict) else None
    if not isinstance(steps, list):
        return []
    return [printable_name(step["path"]) for step in steps[:64]
            if isinstance(step, dict) and isinstance(step.get("path"), str) and step.get("type") in ("directory", "file")]


def _only_journal_temps(root: Path) -> list[str]:
    """Journal temps when the real `.studio` holds only those regular files and no journal, else [].

    That is an adopt interrupted while writing its first journal version, before it created anything else.
    """
    if _entry_state(root / ".studio") != "non-empty-dir" or os.path.lexists(root / ADOPT_PENDING_PATH):
        return []
    names = _studio_names(root)
    for name in names:
        try:
            info = os.lstat(root / ".studio" / name)
        except OSError:
            return []
        if (ADOPT_JOURNAL_TEMP_PATTERN.fullmatch(name) is None or _is_link_or_reparse(info)
                or not stat.S_ISREG(info.st_mode)):
            return []
    return [f".studio/{name}" for name in names]


def _journal_temps_only_message(temps: list[str]) -> str:
    return (f"接入在寫入第一份暫存紀錄時中斷：.studio 只有未完成的暫存檔（{describe_names(temps, 4)}），"
            f"沒有接入紀錄 {ADOPT_PENDING_PATH}，adopt <path> --resume-cleanup 無法自動清理；這時接入還沒有建立"
            "其他項目，確認 .studio 只含這些暫存檔後，可手動刪除整個 .studio 資料夾，再重新預覽 adopt")


# A `.studio` with content but neither novel.project.json nor a journal: what a rollback or cleanup that kept an item
# inside it leaves behind. The adopt dry run (SYSTEM_FILES_EXIST) and status (ADOPT_INCOMPLETE) say the same.
ADOPT_STUDIO_LEFTOVER_HINT = (
    ".studio 有內容，但沒有 novel.project.json 也沒有接入暫存紀錄，adopt <path> --resume-cleanup 無法自動清理；"
    "若是上次接入或清理時保留的項目，請依當時的清理報告人工核對 .studio 後處理"
)


def _manual_cleanup_message(root: Path, refusal: str, listed: str = "") -> str:
    names = describe_names([printable_name(name) for name in _studio_names(root)], 12)
    return (f"上次接入未完成（找到 {ADOPT_PENDING_PATH}，沒有 novel.project.json）{listed}，但無法以 adopt <path> "
            f"--resume-cleanup 自動清理（{refusal}）；請人工核對 .studio（目前有：{names}）與紀錄中的項目，"
            "確認是接入留下的系統項目後自行處理，再重新預覽 adopt")


def _resume_cleanup_refusal(root: Path, layout: dict[str, str] | None = None) -> str | None:
    """Why `adopt --resume-cleanup` would refuse here (the same read-only checks), or None when it can preview.

    status and the adopt dry run use it so that they never send the user to a cleanup that refuses (ADOPT-02).
    """
    try:
        _cleanup_plan(root, layout if layout is not None else _adopt_template()[2])
    except CommandFailure as exc:
        return str(exc)
    except Exception as exc:  # a hint must never break status or the dry run
        return f"{type(exc).__name__}：{exc}"
    return None


def _adopt_plan(project_arg: Any, options: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """§4.2: the dry-run plan (public) and the material the write needs (internal). Writes nothing."""
    template, style_template, layout = _adopt_template()
    root = _adopt_root(project_arg)
    system_names = _system_names(layout)
    system_dirs = [layout[key] for key in PROJECT_DIRECTORY_KEYS]
    style_name = layout["styleContract"]
    conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []

    def conflict(code: str, message: str, path: str | None = None) -> None:
        conflicts.append({"code": code, "message": message, **({"path": path} if path is not None else {})})

    for directory in root.parents:
        for marker in ADOPT_PROJECT_MARKERS:
            if os.path.lexists(directory / marker):
                conflict("NESTED_PROJECT", f"上層資料夾已是 Studio 專案（含 {marker}），不能在其中再接入專案：{printable_name(str(directory))}")
    try:
        with os.scandir(root) as iterator:
            names = sorted(entry.name for entry in iterator)
    except OSError as exc:
        raise _fail("ADOPT_TARGET_INVALID", f"無法列出接入目標資料夾（{type(exc).__name__}）") from exc
    states = {name: _entry_state(root / name) for name in system_names}

    # 3. system files that already exist
    if any(states[name] != "absent" for name in ("novel.project.json", ".studio", ".studio-work")):
        pending = states[".studio"] == "non-empty-dir" and os.path.lexists(root / ADOPT_PENDING_PATH)
        temps_only = _only_journal_temps(root) if states["novel.project.json"] == "absent" and not pending else []
        if states["novel.project.json"] == "absent" and pending:
            journaled = _pending_journal_paths(root)
            listed = f"；紀錄中的項目：{describe_names(journaled, 12)}" if journaled else ""
            refusal = _resume_cleanup_refusal(root, layout)
            if refusal is None:
                message = (f"上次接入未完成（找到 {ADOPT_PENDING_PATH}，沒有 novel.project.json）{listed}；"
                           "請先執行 adopt <path> --resume-cleanup 預覽清理")
            else:
                message = _manual_cleanup_message(root, refusal, listed)
            conflict("ADOPT_INCOMPLETE", message, ADOPT_PENDING_PATH)
        elif temps_only:
            conflict("ADOPT_INCOMPLETE", _journal_temps_only_message(temps_only), ".studio")
        else:
            present = [name for name in ("novel.project.json", ".studio", ".studio-work") if states[name] != "absent"]
            hint = ""
            if states["novel.project.json"] == "absent" and states[".studio"] == "empty-dir" and states[".studio-work"] == "absent":
                hint = "；.studio 是沒有接入紀錄的空資料夾（可能是接入在建立暫存紀錄前中斷），確認後可手動刪除這個空資料夾再重新預覽"
            elif states["novel.project.json"] == "absent" and states[".studio"] == "non-empty-dir":
                hint = "；" + ADOPT_STUDIO_LEFTOVER_HINT
            elif states["novel.project.json"] != "absent" and pending:
                refusal = _resume_cleanup_refusal(root, layout)
                hint = (f"；另有上次接入留下的暫存紀錄 {ADOPT_PENDING_PATH}，可用 adopt <path> --resume-cleanup 清理"
                        if refusal is None else
                        f"；另有上次接入留下的暫存紀錄 {ADOPT_PENDING_PATH}，但無法以 adopt <path> --resume-cleanup "
                        f"自動清理（{refusal}），請人工核對後處理")
            conflict("SYSTEM_FILES_EXIST", f"已有系統檔（{'、'.join(present)}）；已接入的專案請改用 status／author-sources{hint}")
    # 4. differently-cased (or trailing dot/space) aliases of system names
    aliases: list[dict[str, str]] = []
    keys = {_alias_key(name): name for name in system_names}
    for name in names:
        system = keys.get(_alias_key(name))
        if system is not None and name != system:
            aliases.append({"name": printable_name(name), "system": system, "state": _entry_state(root / name)})
            conflict("SYSTEM_NAME_ALIAS", f"與系統名稱只差大小寫或結尾符號：{printable_name(name)}（系統名稱 {system}）", printable_name(name))
        if _alias_key(name) == "novel.research.json":
            conflict("RESEARCH_WORKSPACE", "此資料夾是研究工作區（novel.research.json），不能接入為小說專案", printable_name(name))
    # 5. system folders: absent → create; real empty folder → reuse; anything else → conflict
    # A declared existing folder (--existing-folder) must be a real, non-empty folder: it is kept read-only as the
    # author's own, never created, journaled or removed by adopt.
    declared: list[str] = options["existing_folders"]
    for name in declared:
        if states[name] in ("absent", "empty-dir"):
            reason = "不存在" if states[name] == "absent" else "是空資料夾，接入本來就會沿用"
            raise _fail("ADOPT_INPUT_INVALID", f"--existing-folder {name}：資料夾{reason}，沒有需要宣告沿用的既有內容；請移除這個宣告")
    create_dirs: list[str] = []
    reuse: list[dict[str, Any]] = []
    existing: dict[str, dict[str, Any]] = {}
    for name in system_dirs:
        state = states[name]
        if state == "absent":
            create_dirs.append(name)
        elif state == "empty-dir":
            reuse.append({"path": name, "type": "directory"})
        elif state == "non-empty-dir" and name in declared:
            scan = _existing_folder_scan(root, name)
            existing[name] = scan
            reuse.append(_existing_folder_entry(name, scan))
            for problem in scan["problems"]:
                conflict("EXISTING_FOLDER_UNSUPPORTED", f"宣告沿用的既有資料夾 {name} {problem}；請先處理後再接入", name)
        else:
            hint = ADOPT_EXISTING_OPTION_HINT.format(name=name) if state == "non-empty-dir" else ""
            conflict("SYSTEM_PATH_CONFLICT", f"系統資料夾已存在但不是空的實體資料夾（{state}）：{name}{hint}", name)
    # 6. STYLE_CONTRACT.md: a regular non-link file is reused; absent → the neutral template is created
    style_state = states[style_name]
    style_sha256: str | None = None
    read_files: dict[str, str] = {}
    if style_state == "file":
        try:
            style_sha256 = _file_sha256(root / style_name)
        except (CommandFailure, OSError) as exc:
            style_decision = "conflict"
            conflict("STYLE_CONTRACT_NOT_REGULAR", f"{style_name} 無法以一般檔案讀取（{exc}）", style_name)
        else:
            read_files[style_name] = style_sha256
            reuse.append({"path": style_name, "type": "file", "sha256": style_sha256})
            style_decision = "reuse"
    elif style_state == "absent":
        style_decision = "create"
    else:
        style_decision = "conflict"
        conflict("STYLE_CONTRACT_NOT_REGULAR", f"{style_name} 已存在但不是一般檔案（{style_state}）；請改為一般檔案或移開後再接入", style_name)
    # descendant project markers (bounded walk) and the author-file display
    # A declared existing folder holds author files, so the walk (and the snapshot around the write) covers it.
    walk_skip = [name for name in system_names if name not in existing]
    walk = _adopt_walk(root, walk_skip)
    for marker in walk["markers"]:
        conflict("DESCENDANT_PROJECT_MARKER", f"子資料夾已含專案或研究工作區標記，接入後會失效：{printable_name(marker)}", printable_name(marker))
    if walk["truncated"]:
        warnings.append(f"作者檔案超過 {ADOPT_WALK_MAX_ENTRIES} 項：快照與子資料夾標記檢查只涵蓋前 {ADOPT_WALK_MAX_ENTRIES} 項（partial）")
    if walk["unreadable"]:
        warnings.append("部分子資料夾無法列出，快照與子資料夾標記檢查未涵蓋："
                        + describe_names([printable_name(name) for name in walk["unreadable"]], 8))
    # 7. author sources: same validation as setting_master (§2.3)
    block = None
    resolution: list[dict[str, Any]] = []
    sources = None
    if _source_families_given(options):
        block, resolution, problems = _compose_block(
            root, None, setting_master=options["setting_master"], tabs=options["tabs"], excluded=options["excluded"],
            exclude_reason=options["exclude_reason"], round_size=options["round_size"], status_notes=options["status_notes"],
            decision_ref=ADOPT_CONSENT_PLACEHOLDER,
        )
        sources, block_problems, block_warnings = _block_problems(root, block)
        for problem in problems + block_problems:
            conflict(problem["code"], problem["message"])
        warnings.extend(block_warnings)
        if isinstance(block.get("settingMaster"), str) and isinstance((sources or {}).get("master"), dict):
            read_files[block["settingMaster"]] = sources["master"]["sha256"]
    warnings.extend(_environment_warnings(root))

    project_id = options["project_id"] or slugify(options["title"])
    config = copy.deepcopy(template)
    config["projectId"] = project_id
    config["title"] = options["title"]
    config["language"] = options["language"]
    writing = config["writingContract"]
    writing["status"] = "provisional"
    writing["source"] = ADOPT_WRITING_SOURCE
    punctuation = writing.get("punctuation")
    if not isinstance(punctuation, dict) or not punctuation:
        raise _fail("ADOPT_TEMPLATE_INVALID", "正式專案模板缺少 writingContract.punctuation")
    writing["punctuation"] = {key: ADOPT_RESERVED_VALUE for key in punctuation}
    if block is not None:
        config["authorSources"] = block
    from runtime.studio import author_reserved

    reserved = author_reserved.reserved_config_fields(writing)

    create: list[dict[str, Any]] = [
        {"path": ".studio", "type": "directory"},
        {"path": ADOPT_PENDING_PATH, "type": "file", "transient": True},
        {"path": layout["stateLedger"], "type": "file"},
        *({"path": name, "type": "directory"} for name in create_dirs),
        *([{"path": style_name, "type": "file", "author_visible": True}] if style_decision == "create" else []),
        {"path": ADOPT_RECEIPT_PATH, "type": "file"},
        {"path": "novel.project.json", "type": "file"},
    ]
    style_template_sha256 = hashlib.sha256(style_template).hexdigest()
    digest_input = {
        "schema_version": 1,
        "kind": "adopt-plan",
        "project_root": printable_name(str(root)),
        "system_state": {name: states[name] for name in system_names},
        "aliases": aliases,
        "setting_master": (
            {"path": sources["master"]["path"], "sha256": sources["master"]["sha256"], "bytes": sources["master"]["bytes"]}
            if isinstance((sources or {}).get("master"), dict) else None
        ),
        "tabs": [{key: tab.get(key) for key in ("code", "heading", "heading_line", "start", "end", "excluded")}
                 for tab in (sources or {}).get("tabs", [])],
        "exclusions": [{"path": item.get("path"), "tab": item.get("tab"), "reason": item.get("reason")}
                       for item in (block or {}).get("excluded", [])],
        "style_contract": {"decision": style_decision, "sha256": style_sha256 if style_decision == "reuse" else style_template_sha256},
        "config": config,
        "create": create,
    }
    existing_entries = [entry for entry in reuse if entry.get("existing_content")]
    notes = _existing_folder_notes(existing, layout)
    if existing:
        # Only present with a declaration, so every plan without one keeps its digest.
        digest_input["existing_folders"] = [
            {key: entry[key] for key in ("path", "entries", "files", "bytes", "content_sha256")} for entry in existing_entries]
    plan_sha256 = None if conflicts else _canonical_sha256(digest_input)
    top_level = sorted(printable_name(name) for name in names if name not in walk_skip)
    public = {
        "project_root": printable_name(str(root)),
        "project_id": project_id,
        "title": options["title"],
        "language": options["language"],
        "write_possible": not conflicts,
        "conflicts": conflicts,
        "create": create,
        "reuse": reuse,
        "new_author_visible_files": [style_name] if style_decision == "create" else [],
        "author_files": {"entries": walk["count"], "files": walk["files"], "bytes": walk["bytes"], "top_level": top_level,
                         "partial": walk["truncated"], "skipped": [printable_name(name) for name in walk["skipped"]],
                         "unreadable": len(walk["unreadable"])},
        "author_sources": _sources_display(sources, block, resolution) if block is not None else None,
        "config": config,
        "writing_contract": writing,
        "reserved_config_fields": reserved,
        "warnings": warnings,
        "consent_evidence": ADOPT_CONSENT_EVIDENCE,
        "plan_sha256": plan_sha256,
    }
    if existing:
        public["existing_folders"] = existing_entries
        public["existing_folder_notes"] = notes
    internal = {
        "root": root, "layout": layout, "system_names": system_names, "create_dirs": create_dirs,
        "style_decision": style_decision, "style_template": style_template, "config": config, "block": block,
        "reserved": reserved, "walk": walk, "read_files": read_files, "reuse": reuse, "create": create,
        "project_id": project_id, "title": options["title"], "walk_skip": walk_skip, "existing": existing,
        "existing_entries": existing_entries, "existing_notes": notes,
    }
    return public, internal


def _record_identity(root: Path, relative: str, *, directory: bool = False) -> dict[str, int]:
    """(st_dev, st_ino) of an item adopt just created; it must be a real folder or a regular file, never a link."""
    info = os.lstat(root / relative)
    expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if _is_link_or_reparse(info) or not expected:
        raise _fail("ADOPT_WRITE_FAILED", f"建立後的項目型態不符：{relative}")
    return {"dev": info.st_dev, "ino": info.st_ino}


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _create_exclusive(path: Path, data: bytes) -> os.stat_result:
    """O_CREAT|O_EXCL (+fsync); removes its own partial file if writing fails."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o644)
    identity = os.fstat(descriptor)
    try:
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            view = view[written:]
        os.fsync(descriptor)
    except BaseException:
        os.close(descriptor)
        try:
            current = os.lstat(path)
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                os.unlink(path)
        except OSError:
            pass
        raise
    os.close(descriptor)
    _fsync_directory(path.parent)
    return identity


class _AdoptJournal:
    """`.studio/adoption-pending.json`: plan digest, consent ref and every item this run creates.

    Every item is journaled before it is created (identity null) and completed with its (st_dev, st_ino) and
    sha256 right after, so a crash at any point leaves only journaled system items for --resume-cleanup. The first
    step is the `.studio` folder created by this run, which holds the journal itself.
    """

    def __init__(self, root: Path, plan_sha256: str, consent_ref: str, planned: list[dict[str, Any]]):
        self.root = root
        self.path = root / ADOPT_PENDING_PATH
        self.header = {
            "schema_version": 1, "kind": "adoption-pending", "plan_sha256": plan_sha256, "consent_ref": consent_ref,
            "consent_evidence": ADOPT_CONSENT_EVIDENCE, "planned": [item["path"] for item in planned],
        }
        self.steps: list[dict[str, Any]] = []
        self.created = False

    def _bytes(self) -> bytes:
        return _json_text({**self.header, "steps": self.steps})

    def create(self) -> None:
        self._save()
        self.created = True

    def _save(self) -> None:
        """Write this version to a random-named O_EXCL temp, then rename it onto the journal.

        Both live in the `.studio` this run created, so a crash mid-write can only ever leave a temp file, never a
        torn journal at its final name (ADOPT-02); O_EXCL never opens an existing entry such as a planted hard link
        (ADOPT-05). os.replace is used only for the journal, a system file inside that `.studio`.
        """
        temporary = self.root / _journal_temp_name()
        identity = _create_exclusive(temporary, self._bytes())
        try:
            os.replace(temporary, self.path)
        except BaseException:
            try:
                current = os.lstat(temporary)
                if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                    os.unlink(temporary)
            except OSError:
                pass
            raise
        _fsync_directory(self.path.parent)

    def add(self, step: dict[str, Any]) -> int:
        self.steps.append(step)
        self._save()
        return len(self.steps) - 1

    def complete(self, index: int, **fields: Any) -> None:
        self.steps[index].update(fields)
        self._save()

    def withdraw(self, index: int) -> None:
        """Forget an intent whose creation failed because the path already exists: that item is not adopt's."""
        del self.steps[index]
        try:
            self._save()
        except OSError:
            pass  # the in-memory steps drive the rollback; a stale on-disk intent is re-checked by identity

    def discard(self) -> None:
        for relative in (*_journal_temps(self.root), ADOPT_PENDING_PATH):
            path = self.root / relative
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and not _is_link_or_reparse(info):
                os.unlink(path)


def _journal_temp_name() -> str:
    return f".studio/adoption-pending.json.{os.urandom(8).hex()}.tmp"


def _journal_temps(root: Path) -> list[str]:
    """Journal temps in `.studio` (random names; the fixed name of older builds too). Only system names match."""
    return [f".studio/{name}" for name in _studio_names(root) if ADOPT_JOURNAL_TEMP_PATTERN.fullmatch(name)]


def _stage_name() -> str:
    return f".studio/.adopt-stage-{os.urandom(8).hex()}.tmp"


def _adopt_mkdir(root: Path, journal: _AdoptJournal, relative: str, *, label: str) -> None:
    """Journal the folder, mkdir it without exist_ok (an existing path fails closed), then record its identity.

    The identity is recorded right after mkdir: a journaled folder whose identity was never recorded cannot be told
    apart from one somebody else created at that name after a crash, so the cleanup keeps it (ADST-02).
    """
    index = journal.add({"path": relative, "type": "directory", "dev": None, "ino": None})
    _adopt_checkpoint(f"{label}:intent")
    try:
        os.mkdir(root / relative)
    except FileExistsError:
        journal.withdraw(index)
        raise _fail("ADOPT_WRITE_FAILED", f"系統資料夾在預覽後被建立，未沿用也未覆寫：{relative}") from None
    journal.complete(index, **_record_identity(root, relative, directory=True))
    _adopt_checkpoint(f"{label}:created")
    _fsync_directory(root)
    _adopt_checkpoint(label)


def _publish_stage(root: Path, journal: _AdoptJournal, index: int, *, label: str) -> None:
    """Publish a recorded stage with the no-replace rename of task_lock.publish_new_directory.

    On ATOMIC_PUBLISH_UNAVAILABLE the target is created with O_CREAT|O_EXCL instead (journaled first). Never uses
    publish_text_outputs, hard links, os.replace or exist_ok for these files.
    """
    from runtime.studio import task_lock
    from runtime.studio.studio_core import StudioCoreError

    step = journal.steps[index]
    stage, target = root / step["path"], root / step["target"]
    fallback = False
    try:
        task_lock.publish_new_directory(stage, target)
        published = (step["dev"], step["ino"])  # a rename keeps the identity journaled for the stage
    except StudioCoreError as exc:
        if exc.code != "ATOMIC_PUBLISH_UNAVAILABLE":
            raise _fail("ADOPT_WRITE_FAILED", f"目的地已出現同名項目，未覆寫：{step['target']}（{exc.code}）") from exc
        fallback = True
        data = _read_regular_file(stage)
        if hashlib.sha256(data).hexdigest() != step["sha256"]:
            raise _fail("ADOPT_WRITE_FAILED", f"暫存檔內容已改變：{step['target']}") from exc
        target_index = journal.add({"path": step["target"], "type": "file", "dev": None, "ino": None, "sha256": step["sha256"]})
        try:
            identity = _create_exclusive(target, data)
        except FileExistsError:
            journal.withdraw(target_index)
            raise _fail("ADOPT_WRITE_FAILED", f"目的地已出現同名項目，未覆寫：{step['target']}") from None
        # Written in full, identity not journaled yet: the window _config_written reasons about (ADST-01).
        _adopt_checkpoint(f"{label}:written-in-place")
        published = (identity.st_dev, identity.st_ino)
        journal.complete(target_index, dev=identity.st_dev, ino=identity.st_ino)
    _fsync_directory(target.parent)
    _adopt_checkpoint(f"{label}:published")
    dev, ino, sha256 = _regular_file_digest(target)
    if (dev, ino) != published or sha256 != step["sha256"]:
        raise _fail("ADOPT_WRITE_FAILED", f"公開後的檔案已被替換或改動：{step['target']}")
    if fallback:
        reason = _execute_removal(root, {"path": step["path"], "kind": "stage", "dev": step["dev"], "ino": step["ino"],
                                         "sha256": step["sha256"]})
        if reason is not None:
            raise _fail("ADOPT_WRITE_FAILED", f"暫存檔無法移除：{step['path']}（{reason}）")
    else:
        journal.add({"path": step["target"], "type": "file", "dev": dev, "ino": ino, "sha256": sha256})


def _write_staged(root: Path, journal: _AdoptJournal, target: str, *, label: str, data: bytes | None = None,
                  producer: Any = None) -> None:
    """Create a system or author-visible file through a journaled stage inside the `.studio` created by this run.

    The stage is journaled before it exists, written with O_EXCL (or by `producer(stage_path)`, e.g. engine init),
    completed with its identity and sha256, then published without replacing anything.
    """
    expected = hashlib.sha256(data).hexdigest() if data is not None else None
    relative = _stage_name()
    index = journal.add({"path": relative, "type": "stage", "target": target, "dev": None, "ino": None, "sha256": expected})
    _adopt_checkpoint(f"{label}:intent")
    if data is not None:
        _create_exclusive(root / relative, data)
    else:
        producer(root / relative)
    _adopt_checkpoint(f"{label}:staged")
    identity = _record_identity(root, relative)
    dev, ino, sha256 = _regular_file_digest(root / relative)
    if (dev, ino) != (identity["dev"], identity["ino"]) or (expected is not None and sha256 != expected):
        raise _fail("ADOPT_WRITE_FAILED", f"暫存檔與預期不符：{target}")
    journal.complete(index, dev=dev, ino=ino, sha256=sha256)
    _adopt_checkpoint(f"{label}:recorded")
    _publish_stage(root, journal, index, label=label)
    _adopt_checkpoint(label)


def _engine_ledger(project_id: str, title: str, stage: Path) -> None:
    process = engine_init_ledger(project_id, title, stage)
    if process.returncode != 0:
        raise _fail("ADOPT_WRITE_FAILED", f"狀態帳本初始化失敗：{output_tail(process)}")


# ---------------------------------------------------------------------------
# Removal of journaled items, shared by the in-process rollback and --resume-cleanup (§4.3 steps 6–7).
# An item is removed only while what adopt recorded still matches (identity when known, bytes when known);
# folders only when empty; nothing that existed before the run is ever touched.


def _item(relative: str, kind: str, action: str, reason: str | None = None, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"path": relative, "kind": kind, "action": action}
    if reason is not None:
        item["reason"] = reason
    item.update(extra)
    return item


def _check_regular(path: Path, *, dev: Any = None, ino: Any = None, sha256: Any = None) -> tuple[str, str | None, dict[str, Any]]:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "gone", None, {}
    except OSError as exc:
        return "keep", f"無法檢查（{type(exc).__name__}）", {"error": True}
    if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        return "keep", "型態已改變", {}
    if dev is not None and (info.st_dev, info.st_ino) != (dev, ino):
        return "keep", "已被其他檔案取代", {}
    try:
        actual_dev, actual_ino, actual = _regular_file_digest(path)
    except (CommandFailure, OSError) as exc:
        return "keep", f"無法讀取（{type(exc).__name__}）", {"error": True}
    if (actual_dev, actual_ino) != (info.st_dev, info.st_ino):
        return "keep", "讀取時被替換", {"error": True}
    if sha256 is not None and actual != sha256:
        return "keep", "內容已改變", {}
    return "remove", None, {"dev": actual_dev, "ino": actual_ino, "sha256": actual}


def _check_directory(path: Path, *, dev: Any = None, ino: Any = None) -> tuple[str, str | None, dict[str, Any]]:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "gone", None, {}
    except OSError as exc:
        return "keep", f"無法檢查（{type(exc).__name__}）", {"error": True}
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        return "keep", "型態已改變", {}
    if dev is not None and (info.st_dev, info.st_ino) != (dev, ino):
        return "keep", "已被其他項目取代", {}
    state = _entry_state(path)
    if state == "non-empty-dir":
        return "keep", "資料夾不是空的", {}
    if state != "empty-dir":
        return "keep", "無法列出資料夾", {"error": True}
    return "remove", None, {"dev": info.st_dev, "ino": info.st_ino}


def _studio_identity_ok(root: Path, first: dict[str, Any]) -> bool:
    try:
        info = os.lstat(root / ".studio")
    except OSError:
        return False
    return (stat.S_ISDIR(info.st_mode) and not _is_link_or_reparse(info)
            and (info.st_dev, info.st_ino) == (first.get("dev"), first.get("ino")))


ADOPT_UNCONFIRMED_WRITE = "內容與預定寫入的不符（可能是寫入中斷留下的不完整檔，也可能是他人寫入；身分未記錄，不能確認是本次寫入）"
# A journaled folder whose identity never reached the journal (a crash between the intent and the record) may just
# as well be one somebody created at that name afterwards, so it is kept and reported, never removed (ADST-02).
ADOPT_UNRECORDED_DIRECTORY = "身分未記錄，不能確認是本次建立"


def _check_stage(root: Path, step: dict[str, Any]) -> tuple[str, str | None, dict[str, Any]]:
    """A stage is a random, journaled name inside the identity-verified `.studio`: nobody else owns it.

    One whose identity was never recorded (its write was torn by a crash) is therefore adopt's own whatever its
    bytes (ADOPT-02); a recorded stage must still match its identity and bytes.
    """
    expected = None if step.get("dev") is None else step.get("sha256")
    return _check_regular(root / step["path"], dev=step.get("dev"), ino=step.get("ino"), sha256=expected)


def _classify_steps(root: Path, steps: list[dict[str, Any]], *, studio_ok: bool) -> list[dict[str, Any]]:
    """remove / gone / keep for every journaled item after `.studio`, newest first."""
    file_targets = {step["path"] for step in steps if step.get("type") == "file"}
    items: list[dict[str, Any]] = []
    for step in reversed(steps[1:]):
        relative, kind = step["path"], step["type"]
        if relative.startswith(".studio/") and not studio_ok:
            items.append(_item(relative, kind, "keep", ".studio 的身分與紀錄不符，不清理其中的項目"))
            continue
        if kind == "directory":
            action, reason, extra = _check_directory(root / relative, dev=step.get("dev"), ino=step.get("ino"))
            if action == "remove" and step.get("dev") is None:
                action, reason, extra = "keep", ADOPT_UNRECORDED_DIRECTORY, {}
            items.append(_item(relative, kind, action, reason, **extra))
            continue
        if kind == "stage":
            action, reason, extra = _check_stage(root, step)
        else:
            action, reason, extra = _check_regular(root / relative, dev=step.get("dev"), ino=step.get("ino"),
                                                   sha256=step.get("sha256"))
            if action == "keep" and reason == "內容已改變" and step.get("dev") is None:
                reason = ADOPT_UNCONFIRMED_WRITE  # an O_EXCL fallback write whose identity was never recorded
        items.append(_item(relative, kind, action, reason, **extra))
        if kind != "stage":
            continue
        temporary = relative + ".tmp"  # engine init writes `<stage>.tmp` and renames it onto the stage
        if os.path.lexists(root / temporary):
            temp_action, temp_reason, temp_extra = _check_regular(root / temporary)
            items.append(_item(temporary, "engine-temp", temp_action, temp_reason, **temp_extra))
        if action == "gone" and step.get("dev") is not None and step["target"] not in file_targets:
            # Published by rename (same identity) but interrupted before its own journal entry. A target that is
            # no longer adopt's file (replaced or retyped) is never removed, but it is still reported (ADOPT-03).
            target_action, target_reason, target_extra = _check_regular(
                root / step["target"], dev=step["dev"], ino=step["ino"], sha256=step.get("sha256"))
            if target_action != "gone":
                items.append(_item(step["target"], "published", target_action, target_reason, **target_extra))
    return items


def _execute_removal(root: Path, item: dict[str, Any]) -> str | None:
    """Remove one classified item after re-checking it; return why it stays, or None when it is gone."""
    path = root / item["path"]
    if item["kind"] in ("directory", "studio"):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return f"無法檢查（{type(exc).__name__}）"
        if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (item["dev"], item["ino"]):
            return "已被其他項目取代，未刪除"
        try:
            os.rmdir(path)
        except OSError:
            return "資料夾不是空的，未刪除"
        return None
    action, reason, _extra = _check_regular(path, dev=item.get("dev"), ino=item.get("ino"), sha256=item.get("sha256"))
    if action == "gone":
        return None
    if action != "remove":
        return f"{reason}，未刪除"
    try:
        os.unlink(path)
    except OSError as exc:
        return f"刪除失敗（{type(exc).__name__}）"
    return None


def _studio_names(root: Path) -> list[str]:
    try:
        return sorted(os.listdir(root / ".studio"))
    except OSError:
        return []


def _journal_tail(root: Path, *, remove_journal: bool, journal_sha256: str | None = None) -> list[dict[str, Any]]:
    """Leftover journal temps (adopt's own names inside the verified `.studio`, any bytes) and the journal itself."""
    tail: list[dict[str, Any]] = []
    for relative in _journal_temps(root):
        action, reason, extra = _check_regular(root / relative)
        if action != "gone":
            tail.append(_item(relative, "journal-temp", action, reason, **extra))
    if not remove_journal:
        if os.path.lexists(root / ADOPT_PENDING_PATH):
            tail.append(_item(ADOPT_PENDING_PATH, "journal", "keep", "保留，供 adopt --resume-cleanup 使用"))
        return tail
    action, reason, extra = _check_regular(root / ADOPT_PENDING_PATH, sha256=journal_sha256)
    if action != "gone":
        tail.append(_item(ADOPT_PENDING_PATH, "journal", action, reason, **extra))
    return tail


def _studio_tail(root: Path, first: dict[str, Any], items: list[dict[str, Any]], *, remove_journal: bool,
                 journal_sha256: str | None = None) -> list[dict[str, Any]]:
    """The journal temps, the journal and finally `.studio` itself (only when nothing else is left in it)."""
    tail = _journal_tail(root, remove_journal=remove_journal, journal_sha256=journal_sha256)
    removed = {item["path"] for item in [*items, *tail] if item["action"] == "remove"}
    leftovers = [name for name in _studio_names(root) if f".studio/{name}" not in removed]
    if leftovers:
        tail.append(_item(".studio", "studio", "keep", "仍有其他項目：" + describe_names([printable_name(n) for n in leftovers])))
    else:
        tail.append(_item(".studio", "studio", "remove", dev=first["dev"], ino=first["ino"]))
    return tail


def _run_removals(root: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for item in items:
        if item["action"] != "remove":
            result = {"path": item["path"], "result": item["action"]}
            if item.get("reason"):
                result["reason"] = item["reason"]
            if item.get("error"):
                result["error"] = True
            results.append(result)
            continue
        reason = _execute_removal(root, item)
        if reason is None:
            results.append({"path": item["path"], "result": "removed"})
        else:
            results.append({"path": item["path"], "result": "kept", "reason": reason, "error": item["kind"] != "studio"})
    return results


def _adopt_rollback(root: Path, journal: _AdoptJournal) -> list[str]:
    """Undo this run newest first; never raises. Returns what remains (each with its reason)."""
    try:
        steps = journal.steps
        if not steps:
            try:
                os.rmdir(root / ".studio")  # just created by this run and still empty, or rmdir refuses
            except FileNotFoundError:
                pass
            except OSError:
                return [".studio（無法移除）"]
            return []
        first = steps[0]
        studio_ok = _studio_identity_ok(root, first)
        results = _run_removals(root, _classify_steps(root, steps, studio_ok=studio_ok))
        errors = any(result.get("error") for result in results)
        if studio_ok:
            results += _run_removals(root, _studio_tail(root, first, [], remove_journal=not errors))
        else:
            results.append({"path": ".studio", "result": "keep", "reason": "身分與本次建立的資料夾不符，未刪除"})
        return [f"{item['path']}（{item.get('reason', '未刪除')}）" for item in results if item["result"] in ("kept", "keep")]
    except Exception as exc:  # the rollback must never hide the original failure
        return [f"清理中斷（{type(exc).__name__}）；請以 adopt <path> --resume-cleanup 預覽"]


def _adopt_write(public: dict[str, Any], internal: dict[str, Any], consent_ref: str) -> tuple[dict[str, Any], list[str]]:
    """§4.3 steps 2–8. Only paths in the create list are written; any failure rolls back what this run created."""
    root: Path = internal["root"]
    layout = internal["layout"]
    plan_sha256 = public["plan_sha256"]
    block = _fill_consent(internal["block"], consent_ref)
    if block is not None:
        author_sources = _author_sources_module()
        spec = author_sources.parse_block(block)
        if spec.problems:
            raise _fail("ADOPT_INPUT_INVALID", "作者來源設定加入同意定位後無效：" + spec.problems[0]["message"])
        author_sources.check_reference(root, {"authorSources": block}, consent_ref, use="adopt consent_ref")
    config = copy.deepcopy(internal["config"])
    if block is not None:
        config["authorSources"] = block
    config_bytes = _json_text(config)
    before = internal["walk"]
    before_hashes = dict(internal["read_files"])
    snapshot = {"entries": before["count"], "partial": before["truncated"], "sha256": _snapshot_digest(before, before_hashes)}

    journal = _AdoptJournal(root, plan_sha256, consent_ref, internal["create"])
    try:
        # mkdir without exist_ok is the mutual-exclusion point: a concurrent adopt (or any new .studio) fails here.
        os.mkdir(root / ".studio")
    except FileExistsError as exc:
        raise _fail("ADOPT_CONFLICT", ".studio 已存在（可能有另一個 adopt 正在進行）；請重新預覽") from exc
    try:
        journal.steps.append({"path": ".studio", "type": "directory", **_record_identity(root, ".studio", directory=True)})
        _adopt_checkpoint("studio-directory")
        journal.create()
        _adopt_checkpoint("pending-journal")
        # Engine init writes into a stage of the .studio created just above (the invariant that makes its
        # check-then-write safe), then the ledger is published without replacing anything.
        _write_staged(root, journal, layout["stateLedger"], label="state-ledger",
                      producer=lambda stage: _engine_ledger(internal["project_id"], internal["title"], stage))
        for name in internal["create_dirs"]:
            _adopt_mkdir(root, journal, name, label=f"directory:{name}")
        if internal["style_decision"] == "create":
            _write_staged(root, journal, layout["styleContract"], label="style-contract", data=internal["style_template"])
        created = [
            {"path": step["path"], "type": step["type"], **({"sha256": step["sha256"]} if step["type"] == "file" else {})}
            for step in journal.steps if step["type"] in ("directory", "file")
        ]
        receipt = {
            "schema_version": 1,
            "kind": "adoption-receipt",
            "plan_sha256": plan_sha256,
            "consent_ref": consent_ref,
            "consent_evidence": ADOPT_CONSENT_EVIDENCE,
            "created": created + [{"path": "novel.project.json", "type": "file", "sha256": hashlib.sha256(config_bytes).hexdigest()}],
            "reused": internal["reuse"],
            "reserved_config_fields": internal["reserved"],
            "author_sources": block,
            "author_snapshot": snapshot,
            "skill_version": _skill_version(),
        }
        if internal["existing"]:
            receipt["existing_folders"] = [
                {key: entry[key] for key in ("path", "entries", "files", "bytes", "content_sha256")}
                for entry in internal["existing_entries"]]
        _write_staged(root, journal, ADOPT_RECEIPT_PATH, label="adoption-receipt", data=_json_text(receipt))
        if internal["existing"]:
            # The declared existing folders must still be exactly what the plan (and the consent) saw: a changed,
            # added or removed item fails the adoption before it completes; the rollback removes adopt's items only.
            drift = _existing_folders_changed(root, internal["existing"])
            if drift:
                raise _fail("EXISTING_FOLDER_CHANGED", "宣告沿用的既有資料夾在接入期間有變動（系統沒有寫入這些項目）："
                            + describe_names(drift, ADOPT_EXISTING_LISTED) + "；請重新預覽")
            _adopt_checkpoint("existing-folders")
        # novel.project.json is published last: once it exists the adoption is complete.
        _write_staged(root, journal, "novel.project.json", label="project-config", data=config_bytes)
    except BaseException as exc:
        remaining = _adopt_rollback(root, journal)
        if not isinstance(exc, Exception):
            raise
        detail = f"；仍保留：{'、'.join(remaining)}" if remaining else "；本次建立的項目已全部移除"
        raise _fail("ADOPT_WRITE_FAILED", f"接入未完成：{exc}{detail}") from exc

    warnings: list[str] = []
    try:
        journal.discard()
    except OSError as exc:
        warnings.append(f"接入已完成，但暫存紀錄 {ADOPT_PENDING_PATH} 未能刪除（{type(exc).__name__}）；"
                        "可用 adopt <path> --resume-cleanup 清理")
    after = _adopt_walk(root, internal["walk_skip"])
    after_hashes: dict[str, str] = {}
    for relative in before_hashes:
        try:
            after_hashes[relative] = _file_sha256(root.joinpath(*_relative_parts(relative)))
        except (CommandFailure, OSError):
            after_hashes[relative] = "unreadable"
    changed = _snapshot_changes(before, after, before_hashes, after_hashes)
    if changed:
        warnings.append(
            "AUTHOR_FILES_CHANGED_DURING_ADOPT：接入期間作者檔案有變動（系統沒有寫入這些檔案）："
            + describe_names(changed, 12)
        )
    try:
        status = project_status(str(root))
    except (CommandFailure, OSError, ValueError) as exc:
        status = envelope("status", errors=[str(exc)])
    if not status["ok"]:
        warnings.append("接入後的狀態檢查未通過：" + "；".join(status["errors"][:4]))
    return {
        "mode": "write",
        "written": True,
        "project_root": public["project_root"],
        "plan_sha256": plan_sha256,
        "created": [step["path"] for step in journal.steps if step["type"] in ("directory", "file")],
        "reused": [item["path"] for item in internal["reuse"]],
        "new_author_visible_files": public["new_author_visible_files"],
        "reserved_config_fields": internal["reserved"],
        "author_files_changed": changed,
        "author_snapshot": {"entries": after["count"], "partial": after["truncated"]},
        "consent_ref": consent_ref,
        "consent_evidence": ADOPT_CONSENT_EVIDENCE,
        **({"existing_folders": internal["existing_entries"], "existing_folder_notes": internal["existing_notes"]}
           if internal["existing"] else {}),
        "status": status,
    }, warnings


def _skill_version() -> str | None:
    try:
        value = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None
    return value if isinstance(value, str) else None


def _journal_identity_ok(step: dict[str, Any], *, required: bool) -> bool:
    dev, ino = step.get("dev"), step.get("ino")
    if dev is None and ino is None:
        return not required
    return type(dev) is int and type(ino) is int and dev >= 0 and ino >= 0


def _read_pending_journal(root: Path, layout: dict[str, str]) -> tuple[bytes, dict[str, Any]]:
    """Read and strictly validate `.studio/adoption-pending.json` (untrusted input; system paths only)."""
    path = root / ADOPT_PENDING_PATH
    if _entry_state(root / ".studio") not in ("empty-dir", "non-empty-dir") or not os.path.lexists(path):
        temps = _only_journal_temps(root)
        if temps:
            raise _fail("ADOPT_JOURNAL_INVALID", _journal_temps_only_message(temps))
        raise _fail("ADOPT_NOT_PENDING", f"沒有未完成的接入紀錄（{ADOPT_PENDING_PATH}）")
    try:
        raw = _read_regular_file(path, limit=ADOPT_JOURNAL_MAX_BYTES)
        journal = json.loads(raw.decode("utf-8"))
    except (CommandFailure, OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise _fail("ADOPT_JOURNAL_INVALID", f"接入暫存紀錄無法讀取（{type(exc).__name__}）；請人工核對後處理") from exc
    directories = {layout[key] for key in PROJECT_DIRECTORY_KEYS}
    files = {layout["stateLedger"], ADOPT_RECEIPT_PATH, "novel.project.json", layout["styleContract"]}
    keys = {"schema_version", "kind", "plan_sha256", "consent_ref", "consent_evidence", "planned", "steps"}
    valid = (
        isinstance(journal, dict) and set(journal) == keys and journal["schema_version"] == 1
        and journal["kind"] == "adoption-pending" and isinstance(journal["plan_sha256"], str)
        and ADOPT_SHA256_PATTERN.fullmatch(journal["plan_sha256"]) is not None
        and isinstance(journal["consent_ref"], str) and len(journal["consent_ref"]) <= ADOPT_LIMITS["ref"]
        and isinstance(journal["planned"], list) and len(journal["planned"]) <= ADOPT_MAX_ITEMS
        and all(isinstance(item, str) for item in journal["planned"])
        and isinstance(journal["steps"], list) and 0 < len(journal["steps"]) <= ADOPT_MAX_ITEMS
    )
    seen: set[str] = set()
    for position, step in enumerate(journal.get("steps", []) if valid else []):
        if not isinstance(step, dict) or not isinstance(step.get("path"), str) or step["path"] in seen:
            valid = False
            break
        relative, kind = step["path"], step.get("type")
        seen.add(relative)
        if position == 0:
            valid = (relative == ".studio" and kind == "directory" and set(step) == {"path", "type", "dev", "ino"}
                     and _journal_identity_ok(step, required=True))
        elif kind == "directory":
            valid = relative in directories and set(step) == {"path", "type", "dev", "ino"} and _journal_identity_ok(step, required=False)
        elif kind == "file":
            valid = (relative in files and set(step) == {"path", "type", "dev", "ino", "sha256"}
                     and isinstance(step["sha256"], str) and ADOPT_SHA256_PATTERN.fullmatch(step["sha256"]) is not None
                     and _journal_identity_ok(step, required=False))
        elif kind == "stage":
            sha256 = step.get("sha256")
            valid = (ADOPT_STAGE_PATTERN.fullmatch(relative) is not None and step.get("target") in files
                     and set(step) == {"path", "type", "target", "dev", "ino", "sha256"}
                     and (sha256 is None or (isinstance(sha256, str) and ADOPT_SHA256_PATTERN.fullmatch(sha256) is not None))
                     and _journal_identity_ok(step, required=False))
        else:
            valid = False
        if not valid:
            break
    if not valid:
        raise _fail("ADOPT_JOURNAL_INVALID", "接入暫存紀錄格式不符或含非系統路徑；不自動清理，請人工核對")
    return raw, journal


def _config_is_object(root: Path) -> bool:
    """novel.project.json parses as a JSON object. A torn prefix of _json_text output never does (its closing brace
    comes last), so this tells a config written in full — and perhaps edited afterwards — from a torn write."""
    try:
        value = json.loads(_read_regular_file(root / "novel.project.json", limit=ADOPT_CONFIG_MAX_BYTES).decode("utf-8"))
    except (CommandFailure, OSError, UnicodeError, ValueError, RecursionError):
        return False
    return isinstance(value, dict)


def _config_written(root: Path, steps: list[dict[str, Any]]) -> bool | None:
    """Whether this journal finished writing novel.project.json (§4.3 steps 5 and 7).

    True: published by rename (its recorded stage is gone), created in place with its identity recorded, or created
    in place in full before the crash let its identity be recorded: its bytes still match, or it parses as a JSON
    object because the author edited it after the adoption (ADST-01). False: an in-place (O_EXCL fallback) write
    that does not parse — possibly torn — so the adoption did not finish; the unfinished cleanup keeps and reports
    that file and never calls it a finished adoption (ADOPT-01). None: this journal never wrote it.
    The config's current bytes are not compared otherwise: after a finished adoption the author may edit it.
    """
    for step in reversed(steps[1:]):
        if step["type"] == "file" and step["path"] == "novel.project.json":
            if step["dev"] is not None:
                return True
            action, _reason, _extra = _check_regular(root / "novel.project.json", sha256=step["sha256"])
            return action == "remove" or _config_is_object(root)
        if step["type"] == "stage" and step["target"] == "novel.project.json":
            return True if step["dev"] is not None and not os.path.lexists(root / step["path"]) else None
    return None


def _cleanup_plan(root: Path, layout: dict[str, str]) -> dict[str, Any]:
    """§4.3 step 7: what --resume-cleanup would remove, in removal order (journaled items, journal, .studio)."""
    raw, journal = _read_pending_journal(root, layout)
    first = journal["steps"][0]
    if not _studio_identity_ok(root, first):
        raise _fail("ADOPT_CLEANUP_REFUSED", ".studio 的身分與接入暫存紀錄不符（可能已被取代或複製）；不自動清理，請人工核對")
    journal_sha256 = hashlib.sha256(raw).hexdigest()
    config_present = os.path.lexists(root / "novel.project.json")
    finished = False
    if config_present:
        try:
            receipt = json.loads(_read_regular_file(root / ADOPT_RECEIPT_PATH, limit=ADOPT_CONFIG_MAX_BYTES).decode("utf-8"))
        except (CommandFailure, OSError, UnicodeError, ValueError, RecursionError):
            receipt = None
        if not isinstance(receipt, dict) or receipt.get("plan_sha256") != journal["plan_sha256"]:
            raise _fail("ADOPT_CLEANUP_REFUSED", "novel.project.json 已存在，且不是這份暫存紀錄完成的接入；不清理任何項目")
        written = _config_written(root, journal["steps"])
        if written is None:
            raise _fail("ADOPT_CLEANUP_REFUSED", "novel.project.json 已存在，但這份暫存紀錄沒有寫入它（可能是他人建立）；不清理任何項目")
        finished = written
    if finished:
        # A finished adoption whose journal removal was interrupted: only leftover stages and the journal go.
        items = []
        for step in reversed(journal["steps"][1:]):
            if step["type"] == "stage" and os.path.lexists(root / step["path"]):
                action, reason, extra = _check_stage(root, step)
                items.append(_item(step["path"], "stage", action, reason, **extra))
        items += _journal_tail(root, remove_journal=True, journal_sha256=journal_sha256)
    else:
        # Not finished: no config yet, or a possibly torn in-place config, which is kept and reported like any
        # journaled file whose bytes no longer match.
        items = _classify_steps(root, journal["steps"], studio_ok=True)
        errors = any(item.get("error") for item in items)
        items += _studio_tail(root, first, items, remove_journal=not errors, journal_sha256=journal_sha256)
    plan_sha256 = _canonical_sha256({
        "kind": "adopt-resume-cleanup", "project_root": printable_name(str(root)), "journal_sha256": journal_sha256,
        "config_present": config_present, "finished": finished, "items": items,
    })
    return {"journal": journal, "journal_sha256": journal_sha256, "items": items, "plan_sha256": plan_sha256,
            "config_present": config_present, "finished": finished}


def _adopt_resume_cleanup(project_arg: Any, *, write: bool, consent_ref: str | None, expected_plan_sha256: str | None) -> dict[str, Any]:
    _, _, layout = _adopt_template()
    root = _adopt_root(project_arg)
    plan = _cleanup_plan(root, layout)
    shown = [{key: value for key, value in item.items() if key not in ("dev", "ino", "sha256", "error")} for item in plan["items"]]
    data: dict[str, Any] = {
        "mode": "resume-cleanup" if write else "resume-cleanup-dry-run",
        "project_root": printable_name(str(root)),
        "journal": ADOPT_PENDING_PATH,
        "journal_plan_sha256": plan["journal"]["plan_sha256"],
        "adoption_finished": plan["finished"],
        "items": shown,
        "plan_sha256": plan["plan_sha256"],
        "consent_evidence": ADOPT_CONSENT_EVIDENCE,
    }
    if not write:
        data["next_step"] = (
            "確認清理項目後，以 --resume-cleanup --write --consent-ref <實際同意紀錄的定位> --expected-plan-sha256 "
            f"{plan['plan_sha256']} 執行；只刪除紀錄中、能確認是該次接入建立且未被改動的系統項目，其餘保留並列出"
        )
        return envelope("adopt", data=data, warnings=["預覽模式：沒有刪除任何項目"])
    if plan["plan_sha256"] != expected_plan_sha256:
        raise _fail("ADOPT_CLEANUP_PLAN_CHANGED", "清理計畫已改變（與預覽的 plan_sha256 不同）；請重新預覽")
    results = _run_removals(root, plan["items"])
    data["results"] = [{key: value for key, value in item.items() if key != "error"} for item in results]
    data["consent_ref"] = consent_ref
    remaining = [item["path"] for item in results if item["result"] in ("kept", "keep")]
    warnings = ["仍保留的項目需人工核對：" + "、".join(remaining)] if remaining else []
    return envelope("adopt", data=data, warnings=warnings)


@_command_errors
def adopt_project(project: Any, *, title: Any = None, language: Any = None, project_id: Any = None,
                  setting_master: Any = None, tabs: Any = None, excluded: Any = None, exclude_reason: Any = None,
                  round_size: Any = None, status_notes: Any = None, existing_folders: Any = None,
                  resume_cleanup: Any = False, write: Any = False,
                  consent_ref: Any = None, expected_plan_sha256: Any = None) -> dict[str, Any]:
    """`adopt`: preview (default) or write the in-place adoption of an existing folder; shared by CLI and MCP."""
    write, consent, expected = _write_inputs(write, consent_ref, expected_plan_sha256)
    if type(resume_cleanup) is not bool:
        raise _fail("ADOPT_INPUT_INVALID", "resume_cleanup 必須是布林值")
    if resume_cleanup:
        extra = [name for name, value in (("title", title), ("language", language), ("project_id", project_id),
                                          ("setting_master", setting_master), ("tabs", tabs), ("excluded", excluded),
                                          ("exclude_reason", exclude_reason), ("round_size", round_size),
                                          ("status_notes", status_notes),
                                          ("existing_folders", existing_folders)) if value is not None]
        if extra:
            raise _fail("ADOPT_INPUT_INVALID", "--resume-cleanup 不能與接入選項並用：" + "、".join(extra))
        return _adopt_resume_cleanup(project, write=write, consent_ref=consent, expected_plan_sha256=expected)
    options = _adopt_options(title=title, language=language, project_id=project_id, setting_master=setting_master,
                             tabs=tabs, excluded=excluded, exclude_reason=exclude_reason, round_size=round_size,
                             status_notes=status_notes, existing_folders=existing_folders)
    public, internal = _adopt_plan(project, options)
    errors = [f"{item['code']}：{item['message']}" for item in public["conflicts"]]
    if not write:
        data = {"mode": "dry-run", **public}
        if not errors:
            data["next_step"] = (
                "確認建立清單後，以 --write --consent-ref <實際同意紀錄的定位> --expected-plan-sha256 "
                f"{public['plan_sha256']} 寫入；作者原檔不會被修改、移動或刪除"
            )
        return envelope("adopt", data=data, warnings=["預覽模式：沒有寫入任何檔案", *public["warnings"]], errors=errors)
    if errors:
        raise _fail("ADOPT_CONFLICT", "接入計畫有衝突，不能寫入：" + "；".join(errors[:6]))
    if public["plan_sha256"] != expected:
        raise _fail("ADOPT_PLAN_CHANGED", "接入計畫與預覽不同（資料夾或選項已改變）；請重新預覽並確認新的 plan_sha256")
    data, warnings = _adopt_write(public, internal, consent)
    return envelope("adopt", data=data, warnings=[*public["warnings"], *warnings])


# ---------------------------------------------------------------------------
# author-sources：更新已建立或已接入專案的 authorSources（compare-and-swap）


def _read_project_config(root: Path) -> tuple[bytes, dict[str, Any]]:
    path = root / "novel.project.json"
    try:
        raw = _read_regular_file(path, limit=ADOPT_CONFIG_MAX_BYTES)
    except FileNotFoundError as exc:
        raise _fail("PROJECT_CONFIG_INVALID", "找不到 novel.project.json；尚未建立的專案請用 init，既有資料夾請用 adopt") from exc
    try:
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise _fail("PROJECT_CONFIG_INVALID", f"novel.project.json 不是可解析的 UTF-8 JSON（{type(exc).__name__}）") from exc
    if not isinstance(config, dict):
        raise _fail("PROJECT_CONFIG_INVALID", "novel.project.json 的根節點必須是物件")
    return raw, config


# The temp author-sources writes and renames onto novel.project.json; one left behind means that write was cut off
# before the rename, so the config was not replaced by it.
AUTHOR_SOURCES_TEMP_PATTERN = re.compile(r"\.novel\.project\.json\.author-sources-[0-9a-f]{16}\.tmp")


def _author_sources_temps(root: Path) -> list[str]:
    """Temps an interrupted author-sources write left in `.studio` (or the project root without one). They are only
    listed for a manual check (the author-sources dry run and status), never read or removed (ADST-09)."""
    places = [("", root)]
    if _entry_state(root / ".studio") in ("empty-dir", "non-empty-dir"):
        places.insert(0, (".studio/", root / ".studio"))
    found: list[str] = []
    for prefix, directory in places:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        found += [prefix + name for name in sorted(names) if AUTHOR_SOURCES_TEMP_PATTERN.fullmatch(name)]
    return found


def _regular_file_mode(path: Path) -> int | None:
    """Permission bits of a regular, non-link file (lstat), or None (anything else, or it cannot be checked)."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        return None
    return stat.S_IMODE(info.st_mode)


def _author_sources_temps_warning(temps: list[str]) -> str:
    return ("AUTHOR_SOURCES_TEMP_LEFTOVER：找到 author-sources 寫入中斷留下的暫存檔："
            + describe_names([printable_name(name) for name in temps], 8)
            + "；novel.project.json 沒有被這些暫存檔取代，確認設定正確後可手動刪除")


# N9: a re-declared --exclude list carries the consent placeholder, so it never equals the stored one. When the block
# equals the stored one once each placeholder is read as the decisionRef recorded for the same (path, tab, reason),
# only the consent ref can differ: the dry run says so instead of `changed: true`, and a write with the recorded
# consent ref leaves novel.project.json as it is (nothing to rebind).
AUTHOR_SOURCES_DECISION_REF_ONLY = "decision-ref-only"
AUTHOR_SOURCES_SHA_IF_CONSENT_DIFFERS = "if --consent-ref differs"
AUTHOR_SOURCES_CONDITIONAL_REBIND_NOTICE = (
    "只有 --consent-ref 與已記錄的同意定位（decisionRef）不同時，novel.project.json 的 SHA-256 才會改變；改變時，"
    "綁定舊設定的檔案交換封包、敘事候選 journal、讀者驗證與定稿匯出收據須重新建立"
)
AUTHOR_SOURCES_SAME_WRITE_NOTE = (
    "沒有寫入：重新宣告的作者來源設定與同意定位都和目前紀錄相同，novel.project.json 沒有改變，不需重新建立任何綁定"
)


def _with_recorded_decision_refs(block: dict[str, Any], old_block: Any) -> dict[str, Any]:
    """`block` with each excluded item's consent placeholder replaced by the decisionRef recorded in the stored block
    for the same (path, tab, reason) at the same place (N9); the input is not changed."""
    stored = old_block.get("excluded") if isinstance(old_block, dict) else None
    if not isinstance(block.get("excluded"), list) or not isinstance(stored, list):
        return block
    compared = copy.deepcopy(block)
    for item, old in zip(compared["excluded"], stored):
        if (isinstance(item, dict) and isinstance(old, dict) and item.get("decisionRef") == ADOPT_CONSENT_PLACEHOLDER
                and isinstance(old.get("decisionRef"), str)
                and all(item.get(key) == old.get(key) for key in ("path", "tab", "reason"))):
            item["decisionRef"] = old["decisionRef"]
    return compared


def _author_sources_plan(root: Path, options: dict[str, Any]) -> dict[str, Any]:
    raw, config = _read_project_config(root)
    config_sha256 = hashlib.sha256(raw).hexdigest()
    old_block = config.get("authorSources")
    block, resolution, problems = _compose_block(
        root, old_block, setting_master=options["setting_master"], tabs=options["tabs"], excluded=options["excluded"],
        exclude_reason=options["exclude_reason"], round_size=options["round_size"], status_notes=options["status_notes"],
        decision_ref=ADOPT_CONSENT_PLACEHOLDER,
    )
    sources, block_problems, warnings = _block_problems(root, block)
    conflicts = [{"code": item["code"], "message": item["message"]} for item in problems + block_problems]
    changed: bool | str = True
    if block == old_block:
        changed = False
    elif _with_recorded_decision_refs(block, old_block) == old_block:
        changed = AUTHOR_SOURCES_DECISION_REF_ONLY
    digest_input = {
        "kind": "author-sources-plan", "project_root": printable_name(str(root)), "config_sha256": config_sha256,
        "block": block,
        "tabs": [{key: tab.get(key) for key in ("code", "heading", "heading_line", "start", "end", "excluded")}
                 for tab in (sources or {}).get("tabs", [])],
        "setting_master": (
            {"path": sources["master"]["path"], "sha256": sources["master"]["sha256"], "bytes": sources["master"]["bytes"]}
            if isinstance((sources or {}).get("master"), dict) else None
        ),
    }
    return {
        "config": config, "config_sha256": config_sha256, "old_block": old_block, "block": block, "sources": sources,
        "resolution": resolution, "conflicts": conflicts, "warnings": warnings, "changed": changed,
        "plan_sha256": None if conflicts or not changed else _canonical_sha256(digest_input),
    }


@_command_errors
def update_author_sources(project: Any, *, setting_master: Any = None, tabs: Any = None, excluded: Any = None,
                          exclude_reason: Any = None, round_size: Any = None, status_notes: Any = None,
                          write: Any = False, consent_ref: Any = None, expected_plan_sha256: Any = None) -> dict[str, Any]:
    """`author-sources`: each given flag family replaces that part of authorSources; the rest is kept."""
    write, consent, expected = _write_inputs(write, consent_ref, expected_plan_sha256)
    options = {
        "setting_master": _bounded_text(setting_master, "--setting-master", ADOPT_LIMITS["path"], required=False),
        "tabs": _tab_inputs(tabs),
        "excluded": _excluded_inputs(excluded),
        "exclude_reason": _bounded_text(exclude_reason, "--exclude-reason", ADOPT_LIMITS["reason"], required=False),
        "round_size": _round_size_input(round_size),
        "status_notes": _status_note_inputs(status_notes),
    }
    if options["exclude_reason"] is not None and not options["excluded"]:
        raise _fail("ADOPT_INPUT_INVALID", "--exclude-reason 只能搭配 --exclude 使用")
    root = _adopt_root(project, adopting=False)
    plan = _author_sources_plan(root, options)
    errors = [f"{item['code']}：{item['message']}" for item in plan["conflicts"]]
    stray = _author_sources_temps(root)
    if stray:
        plan["warnings"] = [*plan["warnings"], _author_sources_temps_warning(stray)]
    decision_ref_only = plan["changed"] == AUTHOR_SOURCES_DECISION_REF_ONLY
    data: dict[str, Any] = {
        "mode": "write" if write else "dry-run",
        "project_root": printable_name(str(root)),
        "old_block": plan["old_block"],
        "new_block": plan["block"],
        "changed": plan["changed"],
        "author_sources": _sources_display(plan["sources"], plan["block"], plan["resolution"]),
        "config_sha256": plan["config_sha256"],
        "config_sha256_will_change": AUTHOR_SOURCES_SHA_IF_CONSENT_DIFFERS if decision_ref_only else plan["changed"],
        "rebind_notice": (AUTHOR_SOURCES_CONDITIONAL_REBIND_NOTICE if decision_ref_only
                          else ADOPT_REBIND_NOTICE if plan["changed"] else None),
        "conflicts": plan["conflicts"],
        "stray_temp_files": stray,
        "consent_evidence": ADOPT_CONSENT_EVIDENCE,
        "plan_sha256": plan["plan_sha256"],
    }
    if not write:
        if not plan["changed"] and not errors:
            data["next_step"] = "沒有要變更的部分；請以 --setting-master、--tab、--exclude、--round-size 或 --status-note 指定要取代的部分"
        elif decision_ref_only and not errors:
            data["next_step"] = (
                "重新宣告的設定與目前紀錄相同，只有同意定位可能不同：以已記錄的同意定位寫入不會改寫 novel.project.json；"
                f"要改記新的同意定位時，以 --write --consent-ref <新的同意定位> --expected-plan-sha256 {plan['plan_sha256']} 寫入"
            )
        elif not errors:
            data["next_step"] = f"確認後以 --write --consent-ref <實際同意紀錄的定位> --expected-plan-sha256 {plan['plan_sha256']} 寫入"
        return envelope("author-sources", data=data, warnings=["預覽模式：沒有寫入任何檔案", *plan["warnings"]], errors=errors)
    if errors:
        raise _fail("AUTHOR_SOURCES_CONFLICT", "作者來源設定有問題，不能寫入：" + "；".join(errors[:6]))
    if not plan["changed"]:
        raise _fail("AUTHOR_SOURCES_UNCHANGED", "沒有要變更的部分")
    from runtime.studio import task_lock

    with task_lock.project_write_lock(root):
        current = _author_sources_plan(root, options)
        if current["plan_sha256"] != expected or current["plan_sha256"] != plan["plan_sha256"]:
            raise _fail("AUTHOR_SOURCES_PLAN_CHANGED", "設定或主檔已在預覽後改變（compare-and-swap 失敗）；請重新預覽")
        block = _fill_consent(current["block"], consent)
        author_sources = _author_sources_module()
        spec = author_sources.parse_block(block)
        if spec.problems:
            raise _fail("AUTHOR_SOURCES_CONFLICT", "加入同意定位後的作者來源設定無效：" + spec.problems[0]["message"])
        author_sources.check_reference(root, {"authorSources": block}, consent, use="author-sources consent_ref")
        if block == current["old_block"]:
            # N9: the stored sources re-declared with the recorded consent ref change nothing, so novel.project.json
            # is not rewritten and nothing has to be rebound; the compare-and-swap and consent checks above still ran.
            data.update(changed=False, written=False, new_block=block, config_sha256_will_change=False,
                        rebind_notice=None, config_sha256_after=current["config_sha256"], consent_ref=consent)
            return envelope("author-sources", data=data, warnings=[AUTHOR_SOURCES_SAME_WRITE_NOTE, *plan["warnings"]])
        config = dict(current["config"])
        config["authorSources"] = block
        data_bytes = _json_text(config)
        path = root / "novel.project.json"
        staging_dir = root / ".studio" if _entry_state(root / ".studio") in ("empty-dir", "non-empty-dir") else root
        temporary = staging_dir / f".novel.project.json.author-sources-{os.urandom(8).hex()}.tmp"
        _create_exclusive(temporary, data_bytes)
        try:
            after_raw, _ = _read_project_config(root)
            if hashlib.sha256(after_raw).hexdigest() != current["config_sha256"]:
                raise _fail("AUTHOR_SOURCES_PLAN_CHANGED", "novel.project.json 在寫入前被改動；未覆寫")
            # The new file keeps the mode the config had: a config made private (0600; it holds consent refs and
            # exclusion reasons) must not become readable by others through the replace (ADST-09).
            mode = _regular_file_mode(path)
            if mode is not None:
                os.chmod(temporary, mode)
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        _fsync_directory(root)
    written, _ = _read_project_config(root)
    data["written"] = hashlib.sha256(written).hexdigest() == hashlib.sha256(data_bytes).hexdigest()
    data["new_block"] = block
    data["config_sha256_after"] = hashlib.sha256(written).hexdigest()
    data["consent_ref"] = consent
    # The block was rewritten (for a decision-ref-only plan: the consent ref differed from the recorded one).
    data.update(changed=True, config_sha256_will_change=True, rebind_notice=ADOPT_REBIND_NOTICE)
    return envelope("author-sources", data=data, warnings=[ADOPT_REBIND_NOTICE, *plan["warnings"]])


# ---------------------------------------------------------------------------
# status 的接入與作者來源報告（§4.5）


def _adopt_incomplete_status(project_arg: str) -> dict[str, Any] | None:
    """ADOPT_INCOMPLETE instead of a generic 'does not exist' when an interrupted adopt left `.studio` without config.

    It points to --resume-cleanup only when that cleanup can preview. Whenever it cannot (an unusable journal, a
    replaced `.studio`, only an unfinished journal temp, an empty `.studio`, or a `.studio` with content but no
    journal), adoptIncomplete says so with automatic_cleanup false, the refusal resume-cleanup gives and a manual
    next step (ADOPT-02, ADST-03).
    """
    try:
        root = ensure_external_project(Path(project_arg))
        if not root.is_dir() or os.path.lexists(root / "novel.project.json"):
            return None
        studio_state = _entry_state(root / ".studio")
        if studio_state not in ("empty-dir", "non-empty-dir"):
            return None
        pending = studio_state == "non-empty-dir" and os.path.lexists(root / ADOPT_PENDING_PATH)
        temps = [] if pending else _only_journal_temps(root)
        refusal = _resume_cleanup_refusal(root)
        entries = [printable_name(name) for name in _studio_names(root)]
    except (CommandFailure, OSError, RuntimeError, ValueError):
        return None
    shown = printable_name(str(root))
    if temps:
        return envelope(
            "status",
            data={"projectRoot": shown, "adoptIncomplete": {
                "journal": None, "journal_temps": temps, "readable": False, "automatic_cleanup": False,
                "refusal": refusal,
                "next_step": "人工核對 .studio 只含這些暫存檔後手動刪除 .studio，再重新預覽 adopt"}},
            errors=["ADOPT_INCOMPLETE：" + _journal_temps_only_message(temps)],
        )
    if not pending and studio_state == "empty-dir":
        return envelope(
            "status",
            data={"projectRoot": shown, "adoptIncomplete": {
                "journal": None, "readable": False, "automatic_cleanup": False, "refusal": refusal,
                "next_step": "確認 .studio 是空資料夾後手動刪除，再重新預覽 adopt"}},
            errors=[
                "ADOPT_INCOMPLETE：只有空的 .studio 資料夾，沒有 novel.project.json 也沒有接入暫存紀錄（可能是接入在建立暫存紀錄前中斷）；"
                "確認後可手動刪除這個空資料夾，再重新預覽 adopt"
            ],
        )
    if not pending:
        # e.g. a rollback or cleanup that kept an item inside `.studio` (and so removed the journal), or a project
        # whose novel.project.json was moved away (ADST-03)
        return envelope(
            "status",
            data={"projectRoot": shown, "adoptIncomplete": {
                "journal": None, "readable": False, "automatic_cleanup": False, "refusal": refusal,
                "studio_entries": entries,
                "next_step": ("人工核對 .studio：若是上次接入或清理時保留的項目，依當時的清理報告處理後再重新預覽 adopt；"
                              "若這是已建立的專案，請放回 novel.project.json")}},
            errors=[
                f"ADOPT_INCOMPLETE：找不到 novel.project.json；{ADOPT_STUDIO_LEFTOVER_HINT}，再重新預覽 adopt"
                f"（.studio 目前有：{describe_names(entries, 12)}）；若這是已建立的專案，請放回 novel.project.json"
            ],
        )
    summary: dict[str, Any] = {"journal": ADOPT_PENDING_PATH, "readable": False}
    try:
        journal = json.loads(_read_regular_file(root / ADOPT_PENDING_PATH, limit=ADOPT_JOURNAL_MAX_BYTES).decode("utf-8"))
        if isinstance(journal, dict):
            summary.update(readable=True, plan_sha256=journal.get("plan_sha256") if isinstance(journal.get("plan_sha256"), str) else None,
                           created=_pending_journal_paths(root))
    except Exception:
        pass
    if refusal is not None:
        summary.update(automatic_cleanup=False, refusal=refusal,
                       next_step="人工核對 .studio 與紀錄中的項目後自行處理，再重新預覽 adopt")
        return envelope("status", data={"projectRoot": shown, "adoptIncomplete": summary},
                        errors=["ADOPT_INCOMPLETE：" + _manual_cleanup_message(root, refusal)])
    summary.update(automatic_cleanup=True, next_step=f"adopt {shown} --resume-cleanup")
    return envelope(
        "status",
        data={"projectRoot": shown, "adoptIncomplete": summary},
        errors=[
            f"ADOPT_INCOMPLETE：上次接入未完成（找到 {ADOPT_PENDING_PATH}，沒有 novel.project.json）；"
            "請以 adopt <path> --resume-cleanup 預覽清理，確認後再重新接入"
        ],
    )


def _journal_leftover(project_arg: Any) -> tuple[str, str | None] | None:
    """(ADOPT_JOURNAL_LEFTOVER hint, resume-cleanup refusal or None) when a pending journal sits next to
    novel.project.json, else None; never raises."""
    try:
        root = ensure_external_project(Path(project_arg))
        if not os.path.lexists(root / ADOPT_PENDING_PATH):
            return None
        refusal = _resume_cleanup_refusal(root)
    except Exception:
        return None
    if refusal is None:
        return (f"ADOPT_JOURNAL_LEFTOVER：找到上次接入留下的暫存紀錄 {ADOPT_PENDING_PATH}；"
                "請以 adopt <path> --resume-cleanup 預覽並清理"), None
    return (f"ADOPT_JOURNAL_LEFTOVER：找到上次接入留下的暫存紀錄 {ADOPT_PENDING_PATH}，但無法以 adopt <path> "
            f"--resume-cleanup 自動清理（{refusal}）；請人工核對後處理"), refusal


def _journal_leftover_hint(project_arg: Any) -> str | None:
    """ADOPT_JOURNAL_LEFTOVER when a pending journal sits next to novel.project.json; never raises."""
    leftover = _journal_leftover(project_arg)
    return None if leftover is None else leftover[0]


def _status_author_sources(project_root: Path, config: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    if "authorSources" not in config:
        return None, []
    try:
        sources, problems = _author_sources_module().load_author_sources(project_root, config)
    except Exception as exc:
        return {"problems": [{"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}]}, [
            f"AUTHOR_SOURCES_INVALID：{exc}"
        ]
    sources = sources or {}
    master = sources.get("master")
    report = {
        "settingMaster": None if sources.get("settingMaster") is None else {
            "path": sources.get("settingMaster"),
            "present": isinstance(master, dict),
            "bytes": master.get("bytes") if isinstance(master, dict) else None,
            "lines": master.get("lines") if isinstance(master, dict) else None,
            "sha256Prefix": master.get("sha256", "")[:12] if isinstance(master, dict) else None,
            "bom": master.get("bom") if isinstance(master, dict) else None,
        },
        "tabs": [{key: tab.get(key) for key in ("code", "heading_line", "start", "end", "excluded")} for tab in sources.get("tabs", [])],
        "excluded": [{"path": item.get("path"), "tab": item.get("tab")} for item in sources.get("excluded", [])],
        "excludedRanges": list(sources.get("excluded_ranges", [])),
        "roundSize": sources.get("roundSize"),
        "statusNotes": len(sources.get("statusNotes", [])),
        "problems": problems,
    }
    warnings = [f"{item['code']}：{item['message']}" for item in problems]
    warnings += [f"{item['code']}：{item['message']}" for item in sources.get("warnings", [])]
    if problems and _setting_master_missing(project_root, sources.get("settingMaster")):
        # e.g. a folder made by checkpoint-restore: backups never hold the setting master or other author files
        warnings.append(
            "作者來源設定有問題時，需要排除資訊的操作一律拒絕；設定主檔不在專案資料夾內（checkpoint-restore 恢復的新資料夾"
            "不含設定主檔與其他作者檔案）：請先把設定主檔與作者排除的檔案複製或放回原位置，再以 author-sources 檢視；"
            "主檔確實換了位置時才以 author-sources --setting-master 改寫路徑"
        )
    elif problems:
        warnings.append("作者來源設定有問題時，需要排除資訊的操作一律拒絕；請以 author-sources 檢視並修正")
    return report, warnings


def _setting_master_missing(project_root: Path, setting_master: Any) -> bool:
    """The configured settingMaster names a safe relative path at which nothing exists (ADST-10)."""
    if not isinstance(setting_master, str) or not setting_master.strip():
        return False
    parts = [part for part in setting_master.replace("\\", "/").split("/") if part not in ("", ".")]
    if not parts or ".." in parts or is_absolute_any_platform(setting_master):
        return False
    return not os.path.lexists(project_root.joinpath(*parts))


def _adoption_reserved_fields(project_root: Path) -> tuple[list[str] | None, list[str]]:
    """reserved_config_fields of the adoption receipt (None without one), checked like the studio_core reader: every
    item is a writingContract field path (author_reserved.is_field_path), so a positional or malformed path is an
    unusable receipt instead of an error that would stop the other status warnings (ADST-08)."""
    from runtime.studio import author_reserved

    path = project_root / ADOPT_RECEIPT_PATH
    if not os.path.lexists(path):
        return None, []
    try:
        receipt = json.loads(_read_regular_file(path, limit=ADOPT_CONFIG_MAX_BYTES).decode("utf-8"))
    except Exception as exc:
        return None, [f"ADOPTION_RECEIPT_INVALID：接入收據 {ADOPT_RECEIPT_PATH} 無法讀取（{type(exc).__name__}）"]
    fields = receipt.get("reserved_config_fields") if isinstance(receipt, dict) else None
    if not isinstance(fields, list) or not all(
        isinstance(item, str) and item.startswith("writingContract.") and author_reserved.is_field_path(item)
        for item in fields
    ):
        return None, [f"ADOPTION_RECEIPT_INVALID：接入收據 {ADOPT_RECEIPT_PATH} 無法讀取（reserved_config_fields 格式不正確），"
                      "無法確認接入時保留的文風欄位；正文生成與起草結案會被阻擋"]
    return list(fields), []


def _status_existing_folders(project_root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """The existing folders declared at adoption (receipt `existing_folders`), as recorded then, with whether each is
    still a real folder, plus the notes the dry run gave. None when the receipt declares none."""
    path = project_root / ADOPT_RECEIPT_PATH
    if not os.path.lexists(path):
        return None, []
    try:
        receipt = json.loads(_read_regular_file(path, limit=ADOPT_CONFIG_MAX_BYTES).decode("utf-8"))
    except Exception:
        return None, []  # an unreadable receipt is already reported with the reserved fields
    if not isinstance(receipt, dict) or "existing_folders" not in receipt:
        return None, []
    layout = _adopt_template()[2]  # the folder names adopt itself accepts for --existing-folder
    names = [layout[key] for key in PROJECT_DIRECTORY_KEYS]
    declared = receipt["existing_folders"]
    keys = {"path", "entries", "files", "bytes", "content_sha256"}
    valid = isinstance(declared, list) and 0 < len(declared) <= len(PROJECT_DIRECTORY_KEYS) and all(
        isinstance(item, dict) and set(item) == keys and item["path"] in names
        and all(type(item[key]) is int and item[key] >= 0 for key in ("entries", "files", "bytes"))
        and isinstance(item["content_sha256"], str) and ADOPT_SHA256_PATTERN.fullmatch(item["content_sha256"]) is not None
        for item in declared
    ) and len({item["path"] for item in declared}) == len(declared)
    if not valid:
        return None, [f"ADOPTION_RECEIPT_INVALID：接入收據 {ADOPT_RECEIPT_PATH} 的 existing_folders 格式不正確，"
                      "無法顯示接入時宣告沿用的作者既有資料夾"]
    folders = [{**item, "present": _entry_state(project_root / item["path"]) in ("empty-dir", "non-empty-dir")}
               for item in declared]
    return {"declared": folders, "notes": _existing_folder_notes([item["path"] for item in declared], layout)}, []


STATUS_EXCLUDED_SOURCE_CODE = "EXCLUDED_SOURCE_REFERENCE"
# A refused decision record that does not cite an excluded source: it names the setting master in free text or with
# several locators, names it without an unexcluded tab, entry or line, or is not a usable reference
# (AMBIGUOUS_MASTER_REFERENCE, INVALID_SOURCE_REFERENCE, …). The warning starts with the refusal code.
STATUS_UNCLEAR_SOURCE_WARNING = (
    "{code}：下列文風欄位的作者決定紀錄在一般文字或多個定位裡提到設定主檔、沒有指明未排除的頁籤／條目／行號，"
    "或不是可用的引用，不算有效紀錄，正文生成與起草結案仍會被阻擋；請改寫成單一定位「主檔路徑#頁籤／條目／行號」"
    "或不指向設定主檔的引用：{fields}"
)
# The record cannot be checked at all while authorSources itself has problems (also reported as AUTHOR_SOURCES_INVALID).
STATUS_UNCHECKABLE_SOURCE_WARNING = (
    "{code}：作者來源設定（authorSources）有問題，無法核對下列文風欄位的作者決定紀錄，不算有效紀錄，"
    "正文生成與起草結案仍會被阻擋；請先以 author-sources 檢視並修正：{fields}"
)


# Ordinary text that merely contains the four characters 作者保留 (for example a copyright line in hardRules) counts as
# a malformed marker too (SPEC §3.7a defence in depth), so the marker warning says how to fix such text (ADST-05).
# The hint is author_reserved.WRITING_REPHRASE_HINT itself, the text prepare-generation and the editor draft give, so
# the two cannot drift apart (N5). writingContract marker warnings carry only this writingContract-specific hint: the
# generic one author_reserved puts after a malformed-marker message is taken off (STATUS_GENERIC_REWORD_HINT).
from runtime.studio.author_reserved import MALFORMED_REPHRASE_HINT, WRITING_REPHRASE_HINT  # noqa: E402 - stdlib-only module

STATUS_MARKER_REWORD_HINT = "；" + WRITING_REPHRASE_HINT
STATUS_GENERIC_REWORD_HINT = "；" + MALFORMED_REPHRASE_HINT
# Format errors of the decision records themselves (validate_resolutions) have their own code: they are not 作者保留
# markers, and generation and drafting completion stay blocked until they are fixed (ADST-04, DOCREG-05).
STATUS_RECORD_INVALID_WARNING = (
    "AUTHOR_RESOLUTION_INVALID：writingContract.authorResolutions 的作者決定紀錄格式不正確，不算有效紀錄，"
    "正文生成與起草結案仍會被阻擋；每筆只能有 field、source_ref 與選填的 note，同一欄位只記一筆：{errors}"
)


def _valid_resolution_fields(author_reserved: Any, writing: Any) -> set[str]:
    """Fields with at least one writingContract.authorResolutions entry that passes validate_resolutions on its own
    (closed keys, a content field path that is not reserved now, a usable source_ref, a valid note). Each entry is
    checked as a one-entry list, so a field listed twice is only a list error, reported by the
    AUTHOR_RESOLUTION_INVALID warning (ADST-04, DOCREG-05)."""
    entries = writing.get(author_reserved.CONFIG_RESOLUTIONS_KEY) if isinstance(writing, dict) else None
    if not isinstance(entries, list):
        return set()
    valid: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("field"), str):
            continue
        single = {**writing, author_reserved.CONFIG_RESOLUTIONS_KEY: [entry]}
        if not author_reserved.validate_resolutions(author_reserved.WRITING_CONTRACT, single):
            valid.add(entry["field"])
    return valid


def _named_resolution_fields(author_reserved: Any, writing: Any) -> set[str]:
    """The writingContract field paths that writingContract.authorResolutions entries name, read leniently: a field
    written with surrounding whitespace or without the 「writingContract.」 prefix names the prefixed path. A changed
    adoption-reserved field named only by entries that fail validation has a record that does not count, not no
    record: status lists it in resolvedWithInvalidRecord and leaves it out of the without-record warning, and the
    AUTHOR_RESOLUTION_INVALID warning names the format error (N4)."""
    entries = writing.get(author_reserved.CONFIG_RESOLUTIONS_KEY) if isinstance(writing, dict) else None
    if not isinstance(entries, list):
        return set()
    prefix = author_reserved.WRITING_CONTRACT + "."
    named: set[str] = set()
    for entry in entries:
        field = entry.get("field") if isinstance(entry, dict) else None
        if isinstance(field, str):
            field = field.strip()
            named.add(field if field.startswith(prefix) else prefix + field)
    return named


def _status_writing_reservations(project_root: Path, config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    report: dict[str, Any] = {"reserved": [], "adoptionReserved": None, "resolvedWithRecord": [], "resolvedWithoutRecord": [],
                              "resolvedWithInvalidRecord": [], "resolvedWithExcludedSource": [],
                              "resolvedWithUnclearSource": [], "markerErrors": []}
    warnings: list[str] = []
    refused: dict[str, str] = {}
    marker_messages: list[str] = []
    record_errors: list[str] = []
    failure: str | None = None
    try:
        from runtime.studio import author_reserved

        writing = config.get("writingContract")
        report["reserved"] = author_reserved.reserved_config_fields(writing)
        marker_messages = author_reserved.marker_errors(author_reserved.WRITING_CONTRACT, writing)
        record_errors = author_reserved.validate_resolutions(author_reserved.WRITING_CONTRACT, writing)
        report["markerErrors"] = marker_messages + record_errors
        adoption, receipt_warnings = _adoption_reserved_fields(project_root)
        warnings.extend(receipt_warnings)
        report["adoptionReserved"] = adoption
        # A decision whose source_ref the reference check refuses is not a usable record: generation preflight and the
        # drafting completion check refuse every writingContract.authorResolutions source_ref whatever its field and
        # whether or not the project was adopted, so status checks every record too and never presents a refused one
        # as recorded. An excluded source and any other refusal (an unclear master reference, …) are reported apart.
        refused = _refused_resolution_sources(project_root, config, writing)
        report["resolvedWithExcludedSource"] = sorted(
            field for field, code in refused.items() if code == STATUS_EXCLUDED_SOURCE_CODE)
        report["resolvedWithUnclearSource"] = sorted(
            field for field, code in refused.items() if code != STATUS_EXCLUDED_SOURCE_CODE)
        if adoption:
            unrecorded = author_reserved.unresolved_config_fields(writing, adoption)
            # N4: a field named only by malformed entries (written without the writingContract. prefix, without a
            # usable source_ref, …) has an invalid record, not none, so it is not asked to be recorded again.
            named = _named_resolution_fields(author_reserved, writing)
            report["resolvedWithoutRecord"] = [field for field in unrecorded if field not in named]
            decided = set(author_reserved.resolution_fields(author_reserved.WRITING_CONTRACT, writing))
            valid = _valid_resolution_fields(author_reserved, writing)
            recorded = sorted(field for field in adoption if field not in report["reserved"] and field in decided)
            # Only an entry that passes validation is a record (generation preflight refuses the others).
            report["resolvedWithRecord"] = [field for field in recorded if field in valid and field not in refused]
            report["resolvedWithInvalidRecord"] = sorted(
                {field for field in recorded if field not in valid} | {field for field in unrecorded if field in named})
    except Exception as exc:
        # Whatever was computed before the failure is still reported below, with this warning next to it (ADST-08).
        failure = f"文風契約的作者保留欄位無法檢查（{getattr(exc, 'code', type(exc).__name__)}）：{exc}"
    if report["reserved"]:
        warnings.append(
            "文風契約仍有作者保留欄位，正文生成會被阻擋，直到作者決定並記錄在 writingContract.authorResolutions："
            + "、".join(report["reserved"][:12])
        )
    # The format errors come before the request to record decisions (N4; the RSV3-07／COMPAT-10 order of
    # prepare-generation, the editor draft and drafting completion): a decision recorded under a wrong field path is
    # why the field has no usable record. writingContract text gets only the writingContract-specific hint (N5).
    if record_errors:
        warnings.append(STATUS_RECORD_INVALID_WARNING.format(errors="；".join(record_errors[:12])))
    for message in marker_messages[:12]:
        warnings.append(f"MALFORMED_AUTHOR_RESERVED_MARKER：{message.removesuffix(STATUS_GENERIC_REWORD_HINT)}"
                        f"{STATUS_MARKER_REWORD_HINT}")
    if report["resolvedWithoutRecord"]:
        warnings.append(
            "接入時保留的文風欄位已改動，卻沒有作者決定紀錄（writingContract.authorResolutions）："
            + "、".join(report["resolvedWithoutRecord"][:12])
        )
    if report["resolvedWithExcludedSource"]:
        warnings.append(
            "EXCLUDED_SOURCE_REFERENCE：下列文風欄位的作者決定紀錄引用了作者排除的來源，不算有效紀錄，正文生成與起草結案仍會被阻擋；"
            "請改記錄未排除的決定定位：" + "、".join(report["resolvedWithExcludedSource"][:12])
        )
    for code in sorted({refused[field] for field in report["resolvedWithUnclearSource"]}):
        template = STATUS_UNCHECKABLE_SOURCE_WARNING if code == "AUTHOR_SOURCES_INVALID" else STATUS_UNCLEAR_SOURCE_WARNING
        fields = [field for field in report["resolvedWithUnclearSource"] if refused[field] == code]
        warnings.append(template.format(code=code, fields="、".join(fields[:12])))
    if failure is not None:
        warnings.append(failure)
    return report, warnings


def _refused_resolution_sources(project_root: Path, config: dict[str, Any], writing: Any) -> dict[str, str]:
    """{field: refusal code} for every writingContract.authorResolutions entry with a string source_ref that the
    reference check refuses (author_sources.check_reference, as generation preflight and drafting completion check
    every such source_ref, whatever the field and with or without an adoption receipt). An entry whose field is not a
    string is keyed by its position, writingContract.authorResolutions[<index>]. When one field has several refused
    entries, EXCLUDED_SOURCE_REFERENCE wins, otherwise the first entry's code is kept."""
    from runtime.studio import author_sources
    from runtime.studio.studio_core import StudioCoreError

    entries = writing.get("authorResolutions") if isinstance(writing, dict) else None
    if not isinstance(entries, list):
        return {}
    refused: dict[str, str] = {}
    for index, entry in enumerate(entries):
        source_ref = entry.get("source_ref") if isinstance(entry, dict) else None
        if not isinstance(source_ref, str):
            continue
        field = entry.get("field")
        if not isinstance(field, str):
            field = f"writingContract.authorResolutions[{index}]"
        if refused.get(field) == STATUS_EXCLUDED_SOURCE_CODE:
            continue
        try:
            author_sources.check_reference(project_root, config, source_ref, use="writingContract.authorResolutions")
        except StudioCoreError as exc:
            if field not in refused or exc.code == STATUS_EXCLUDED_SOURCE_CODE:
                refused[field] = exc.code
    return refused


def cjk_numeral_value(token: str) -> int | None:
    """Return the value of a Chinese chapter numeral, or None when the token is malformed.

    Handles 十二, 一百零一, 兩千, 廿一, financial forms such as 壹佰貳拾 and digit-by-digit forms
    such as 二〇二四 or 二○二四. A digit written right after 百／千／萬 is the units digit, as in
    classical 章回 tables of contents: 第一百二回 is chapter 102 and 第一百十回 is chapter 110.
    """
    if not token:
        return None
    if all(character in CJK_NUMERAL_DIGITS for character in token):
        return int("".join(str(CJK_NUMERAL_DIGITS[character]) for character in token))
    total = 0
    section = 0
    digit = 0
    smallest_unit: int | None = None
    smallest_myriad: int | None = None
    for character in token:
        if character in CJK_NUMERAL_DIGITS:
            if digit:
                return None
            digit = CJK_NUMERAL_DIGITS[character]
            continue
        if character in CJK_NUMERAL_TENS:
            if digit or (smallest_unit is not None and smallest_unit <= 10):
                return None
            section += CJK_NUMERAL_TENS[character]
            smallest_unit = 10
            continue
        if character in CJK_NUMERAL_UNITS:
            unit = CJK_NUMERAL_UNITS[character]
            if smallest_unit is not None and unit >= smallest_unit:
                return None
            section += (digit or 1) * unit
            digit = 0
            smallest_unit = unit
            continue
        myriad = CJK_NUMERAL_MYRIADS[character]
        if smallest_myriad is not None and myriad >= smallest_myriad:
            return None
        total += (section + digit or 1) * myriad
        section = digit = 0
        smallest_unit = None
        smallest_myriad = myriad
    return total + section + digit


def natural_number_value(text: str, match: re.Match[str]) -> int | None:
    """Arabic digits always count; a Chinese numeral counts only in a chapter-number position."""
    token = match.group(0)
    if token[0] not in NATURAL_CJK_CHARACTERS:
        return int(token)
    start, end = match.span()
    previous = text[start - 1:start]
    following = text[end:end + 1]
    previous_is_han = HAN_CHARACTER_PATTERN.fullmatch(previous) is not None
    following_is_han = HAN_CHARACTER_PATTERN.fullmatch(following) is not None
    if previous != "第" and following_is_han and following not in NUMERAL_BOUNDARY_CHARACTERS:
        return None  # Part of an ordinary word such as 一切, 十年 or 三國.
    if CJK_FINANCIAL_ONLY_NUMERALS.intersection(token) and not (
        previous in NUMERAL_OPENER_CHARACTERS or not (previous_is_han or following_is_han)
    ):
        return None  # Financial numerals also end or start words such as 大陸, 入伍, 收拾 or 拾回.
    if set(token) <= CJK_CIRCLE_ZEROS and previous != "第":
        return None  # A lone ○ is usually a bullet, not chapter zero.
    return cjk_numeral_value(token)


def natural_path_key(path: Path) -> tuple[tuple[tuple[int, Any], ...], str]:
    """Order paths by embedded Arabic or Chinese numbers, then by the exact path as a stable tie-breaker."""
    text = path.as_posix()
    parts: list[tuple[int, Any]] = []
    segment_start = 0
    for match in NATURAL_NUMBER_PATTERN.finditer(text):
        value = natural_number_value(text, match)
        if value is None:
            continue
        parts.append((1, text[segment_start:match.start()].casefold()))
        parts.append((0, value))
        segment_start = match.end()
    parts.append((1, text[segment_start:].casefold()))
    return tuple(parts), text


def chapter_name_label(name: str) -> str | None:
    """Text before the first chapter number of a name; None when no chapter number is recognised."""
    for match in NATURAL_NUMBER_PATTERN.finditer(name):
        if natural_number_value(name, match) is not None:
            return name[:match.start()]
    return None


def printable_name(name: str) -> str:
    """Show undecodable file-name bytes as escapes so warnings and JSON output never fail to print."""
    try:
        return name.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")
    except UnicodeEncodeError:
        return name.encode("utf-8", "backslashreplace").decode("utf-8")


def describe_names(names: list[str], limit: int = 8) -> str:
    shown = "、".join(printable_name(name) for name in names[:limit])
    return shown if len(names) <= limit else f"{shown} 等 {len(names)} 個"


def describe_groups(groups: list[str], limit: int = 5) -> str:
    shown = "；".join(groups[:limit])
    return shown if len(groups) <= limit else f"{shown}；等 {len(groups)} 組"


def chapter_order_warnings(chapters: list[Path], chapters_root: Path) -> list[str]:
    """Explain where chapter numbers do not decide the export order among files or folders on the same level."""
    if len(chapters) < 2:
        return []
    root = chapters_root.resolve()
    relatives = [chapter.relative_to(root) for chapter in chapters]
    levels: dict[tuple[str, ...], dict[str, str]] = {}
    for relative in relatives:
        parts = relative.parts
        for depth, part in enumerate(parts):
            is_file = depth == len(parts) - 1
            display = "/".join(parts[:depth + 1]) + ("" if is_file else "/")
            levels.setdefault(parts[:depth], {})[display] = Path(part).stem if is_file else part
    advice = "若要固定順序，請讓同一層的名稱都用相同格式的數字開頭，例如 000-序章.md、001-第一章.md、…、999-後記.md。"
    unnumbered: list[str] = []
    mixed: list[str] = []
    for entries in levels.values():
        if len(entries) < 2:
            continue
        labels: dict[str, tuple[str, list[str]]] = {}
        for display, name in entries.items():
            label = chapter_name_label(name)
            if label is None:
                unnumbered.append(display)
            else:
                labels.setdefault(label.casefold(), (label, []))[1].append(display)
        if len(labels) > 1:
            mixed.append(describe_groups([
                ("直接以數字開頭" if not label else f"以「{printable_name(label)}」開頭") + f"：{describe_names(names)}"
                for _, (label, names) in sorted(labels.items())
            ]))
    warnings: list[str] = []
    if unnumbered:
        warnings.append(f"下列章節沒有可辨識的章號，位置只依名稱的字元順序決定：{describe_names(unnumbered)}。{advice}")
    for groups in mixed:
        warnings.append(f"同一層的章號前文字不同，彼此先後只依這段文字的字元順序決定，不是依章號——{groups}。{advice}")
    duplicates: dict[tuple[tuple[int, Any], ...], list[str]] = {}
    for relative in relatives:
        duplicates.setdefault(natural_path_key(relative)[0], []).append(relative.as_posix())
    collisions = [describe_names(names) for names in duplicates.values() if len(names) > 1]
    if collisions:
        warnings.append(f"下列章節檔名解析成相同章序，改依原始檔名排序：{describe_groups(collisions)}；請確認是否重複，或改用不同章號。")
    return warnings


def project_chapters(paths: dict[str, Path]) -> list[Path]:
    chapters_root = paths["chapters"].resolve()
    resolved_chapters: list[Path] = []
    seen_files: set[Path] = set()
    seen_directories: set[Path] = {chapters_root}
    pending = [chapters_root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                candidate = Path(entry.path)
                if entry.is_dir(follow_symlinks=True):
                    resolved_directory = candidate.resolve()
                    if not is_within(resolved_directory, chapters_root):
                        raise CommandFailure(f"chapter directory link escapes the configured chapters directory: {candidate}")
                    if resolved_directory in seen_directories:
                        raise CommandFailure(f"chapter directory is reachable through more than one path: {candidate}")
                    seen_directories.add(resolved_directory)
                    pending.append(resolved_directory)
                    continue
                if candidate.suffix.casefold() != ".md" or not entry.is_file(follow_symlinks=True):
                    continue
                resolved = candidate.resolve()
                if not is_within(resolved, chapters_root):
                    raise CommandFailure(f"chapter link escapes the configured chapters directory: {candidate}")
                if resolved in seen_files:
                    raise CommandFailure(f"chapter is reachable through more than one path: {candidate}")
                seen_files.add(resolved)
                resolved_chapters.append(resolved)
    return sorted(
        resolved_chapters,
        key=lambda path: natural_path_key(path.relative_to(chapters_root)),
    )


def chapter_signals(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise CommandFailure(f"chapter is not UTF-8: {path}") from exc
    prose = INTERNAL_TAG_PATTERN.sub("", text)
    non_whitespace = len(re.sub(r"\s+", "", prose))
    dialogue_characters = sum(
        len(re.sub(r"\s+", "", match))
        for match in re.findall(r"「(.*?)」", prose, flags=re.DOTALL)
    )
    paragraphs = [part for part in re.split(r"\r?\n\s*\r?\n", prose) if part.strip()]
    tags = [
        {"kind": match.group(1).casefold(), "id": match.group(2).strip()}
        for match in INTERNAL_TAG_PATTERN.finditer(text)
    ]
    return {
        "charactersNonWhitespace": non_whitespace,
        "paragraphs": len(paragraphs),
        "dialogueCharacters": dialogue_characters,
        "dialogueRatio": round(dialogue_characters / non_whitespace, 4) if non_whitespace else 0.0,
        "hooks": sum(tag["kind"] == "hook" for tag in tags),
        "resolves": sum(tag["kind"] == "resolve" for tag in tags),
        "tags": tags,
        "text": text,
    }


def project_stats(project_arg: str) -> dict[str, Any]:
    project_root, project, paths = load_project(project_arg)
    chapters = project_chapters(paths)
    reports: list[dict[str, Any]] = []
    totals = {
        "chapters": len(chapters),
        "charactersNonWhitespace": 0,
        "paragraphs": 0,
        "dialogueCharacters": 0,
        "hooks": 0,
        "resolves": 0,
    }
    contract, chapter_length, _ = parse_writing_contract(project)
    minimum = chapter_length.get("minimumCharacters")
    minimum_hard = chapter_length.get("minimumIsHardGate", False)
    target = chapter_length.get("targetCharacters")
    below_minimum: list[str] = []

    for chapter in chapters:
        signals = chapter_signals(chapter)
        report = {
            "chapter": chapter.relative_to(paths["chapters"]).as_posix(),
            **{key: value for key, value in signals.items() if key not in {"text", "tags"}},
        }
        reports.append(report)
        for key in ("charactersNonWhitespace", "paragraphs", "dialogueCharacters", "hooks", "resolves"):
            totals[key] += report[key]
        if isinstance(minimum, int) and report["charactersNonWhitespace"] < minimum:
            below_minimum.append(report["chapter"])
    totals["dialogueRatio"] = (
        round(totals["dialogueCharacters"] / totals["charactersNonWhitespace"], 4)
        if totals["charactersNonWhitespace"]
        else 0.0
    )
    contract_report = {
        "status": contract.get("status"),
        "minimumCharacters": minimum,
        "minimumIsHardGate": minimum_hard,
        "targetCharacters": target,
        "belowMinimum": below_minimum,
    }
    errors = (
        [f"hard chapter minimum failed for {len(below_minimum)} chapter(s)"]
        if minimum_hard and below_minimum
        else []
    )
    warnings = []
    if not chapters:
        warnings.append("No Markdown chapters were found; objective counts are zero.")
    if below_minimum and not minimum_hard:
        warnings.append("Some chapters are below the provisional minimum; this is advisory because the contract does not make it a hard gate.")
    return envelope(
        "stats",
        data={
            "projectRoot": str(project_root),
            "title": project.get("title"),
            "totals": totals,
            "contract": contract_report,
            "chapters": reports,
            "excludedMetrics": ["retention", "completion", "engagement", "commercial-performance"],
        },
        warnings=warnings,
        errors=errors,
    )


def parse_foreshadowing_ledger(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CommandFailure(f"foreshadowing registry does not exist: {path}") from exc
    except UnicodeDecodeError as exc:
        raise CommandFailure(f"foreshadowing ledger is not UTF-8: {path}") from exc
    entries: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or cells[0].casefold() == "id" or re.fullmatch(r":?-+:?", cells[0]):
            continue
        identifier = cells[0]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", identifier):
            continue
        if identifier in entries:
            errors.append(f"duplicate foreshadowing ID {identifier} at ledger line {line_number}")
            continue
        status = cells[6].casefold() if len(cells) > 6 else ""
        if status not in FORESHADOWING_STATUSES:
            errors.append(f"foreshadowing ID {identifier} has invalid status {status!r} at ledger line {line_number}")
        entries[identifier] = {"line": line_number, "status": status}
    return entries, errors


def validate_lore(project_arg: str) -> dict[str, Any]:
    project_root, project, paths = load_project(project_arg)
    entries, errors = parse_foreshadowing_ledger(paths["foreshadowingLedger"])
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    first_hook: dict[str, tuple[int, int]] = {}
    resolved_ids: set[str] = set()
    warned_statuses: set[str] = set()
    chapters = project_chapters(paths)
    warnings.extend(chapter_order_warnings(chapters, paths["chapters"]))
    for chapter_index, chapter in enumerate(chapters):
        signals = chapter_signals(chapter)
        for tag_index, tag in enumerate(signals["tags"]):
            identifier = tag["id"]
            event = {
                "chapter": chapter.relative_to(paths["chapters"]).as_posix(),
                "order": tag_index,
                **tag,
            }
            events.append(event)
            if identifier not in entries:
                errors.append(f"unknown {tag['kind']} ID {identifier} in {event['chapter']}")
                continue
            entry_status = entries[identifier]["status"]
            if entry_status == "retired":
                errors.append(f"retired foreshadowing ID {identifier} is used in {event['chapter']}")
                continue
            if entry_status in {"candidate", "planned"} and identifier not in warned_statuses:
                warnings.append(
                    f"{identifier} is tagged in a chapter while its ledger status is {entry_status}; synchronize status after approval."
                )
                warned_statuses.add(identifier)
            location = (chapter_index, tag_index)
            if tag["kind"] == "hook":
                first_hook.setdefault(identifier, location)
            elif identifier not in first_hook:
                errors.append(f"resolve precedes any hook for {identifier} in {event['chapter']}")
            else:
                resolved_ids.add(identifier)

    referenced = {event["id"] for event in events}
    for identifier, entry in entries.items():
        if identifier not in referenced and entry["status"] in {"candidate", "planned", ""}:
            warnings.append(f"{identifier} is registered as {entry['status'] or 'unspecified'} and has no chapter tag yet.")
        if entry["status"] == "resolved" and identifier not in resolved_ids:
            warnings.append(f"{identifier} is marked resolved in the ledger but no resolve tag appears in current chapters.")
        if entry["status"] == "planted" and identifier in resolved_ids:
            warnings.append(f"{identifier} has a resolve tag but the ledger still marks it planted.")
    return envelope(
        "validate-lore",
        data={
            "projectRoot": str(project_root),
            "title": project.get("title"),
            "registered": len(entries),
            "chapterFiles": len(chapters),
            "events": events,
            "resolvedIds": sorted(resolved_ids),
        },
        warnings=warnings,
        errors=errors,
    )


def safe_output_stem(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CommandFailure("output name must be a non-empty filename stem")
    if is_absolute_any_platform(value) or "/" in value or "\\" in value or value.casefold().startswith("file:"):
        raise CommandFailure("output name must be a filename stem, not a path")
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", normalized).strip(" .")
    for suffix in (".md", ".txt"):
        if normalized.casefold().endswith(suffix):
            normalized = normalized[: -len(suffix)].rstrip(" .")
    if not normalized or normalized in {".", ".."}:
        raise CommandFailure("output name does not contain a usable filename")
    return normalized


def export_project(
    project_arg: str,
    export_format: str,
    author: str | None,
    output_name: str | None,
    force: bool,
) -> dict[str, Any]:
    project_root, project, paths = load_project(project_arg)
    chapters = project_chapters(paths)
    if not chapters:
        raise CommandFailure("cannot export a project with no Markdown chapters")
    title = project.get("title")
    if not isinstance(title, str) or not title.strip():
        raise CommandFailure("project title must be a non-empty string")
    project_author = project.get("author")
    selected_author = author if author is not None else project_author if isinstance(project_author, str) else None
    stem = safe_output_stem(output_name if output_name is not None else title)
    formats = ("md", "txt") if export_format == "both" else (export_format,)
    outputs = [paths["exports"] / f"{stem}.{suffix}" for suffix in formats]
    for output in outputs:
        if not is_within(output, paths["exports"]):
            raise CommandFailure("export output escapes the configured exports directory")

    cleaned_chapters: list[tuple[str, str]] = []
    for chapter in chapters:
        text = chapter.read_text(encoding="utf-8")
        text = INTERNAL_TAG_PATTERN.sub("", text).strip()
        cleaned_chapters.append((chapter.stem, text))
    markdown_parts = [f"# {title}"]
    text_parts = [title]
    if selected_author and selected_author.strip():
        markdown_parts.append(f"\n作者：{selected_author.strip()}")
        text_parts.append(f"作者：{selected_author.strip()}")
    for chapter_name, text in cleaned_chapters:
        markdown_parts.append(f"\n\n## {chapter_name}\n\n{text}")
        text_parts.append(f"\n\n{chapter_name}\n\n{text}")
    payloads = {
        "md": "".join(markdown_parts).rstrip() + "\n",
        "txt": "".join(text_parts).rstrip() + "\n",
    }
    publish_text_outputs(
        {output: payloads[suffix] for suffix, output in zip(formats, outputs)},
        overwrite=force,
    )
    chapters_root = paths["chapters"].resolve()
    return envelope(
        "export",
        data={
            "projectRoot": str(project_root),
            "title": title,
            "author": selected_author,
            "chapterCount": len(chapters),
            "chapters": [printable_name(chapter.relative_to(chapters_root).as_posix()) for chapter in chapters],
            "outputs": [str(output) for output in outputs],
            "internalTagsRemoved": True,
        },
        warnings=chapter_order_warnings(chapters, chapters_root),
    )


def route_task(mode: str, task: str | None) -> dict[str, Any]:
    route = dict(ROUTES[mode])
    route["mode"] = mode
    route["task"] = task
    warnings: list[str] = []
    if route.get("requiresIndependentContext"):
        warnings.append("Reader QA must run in a context that did not write or edit the candidate revision; otherwise release remains blocked.")
    if route.get("requiresIndependentResearchReview"):
        warnings.append("研究路由不是來源分析或入庫證明；正式覆核需要宿主可核驗的獨立執行脈絡。")
    return envelope("route", data=route, warnings=warnings)


def _json_path(parent: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{parent}[{key}]"
    if isinstance(key, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return f"{parent}.{key}"
    return f"{parent}[{json.dumps(key, ensure_ascii=False)}]"


def _json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without treating booleans as the numbers 0 and 1."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return set(left) == set(right) and all(_json_equal(left[key], right[key]) for key in left)
    return left == right


def _finite_json_number(value: Any) -> bool:
    # Test ints without converting them to float: arbitrarily large JSON
    # integers are finite and must not cause a conversion overflow here.
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, float) and math.isfinite(value)
    )


def _json_type_matches(value: Any, expected: str) -> bool:
    checks = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "boolean": lambda item: isinstance(item, bool),
        "null": lambda item: item is None,
        "number": _finite_json_number,
        "integer": lambda item: _finite_json_number(item) and (
            isinstance(item, int) or item.is_integer()
        ),
    }
    check = checks.get(expected)
    if check is None:
        raise CommandFailure(f"unsupported JSON Schema type in bundled contract: {expected}")
    return check(value)


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def _resolve_local_ref(root_schema: dict[str, Any], reference: str) -> Any:
    if reference == "#":
        return root_schema
    if not reference.startswith("#/"):
        raise CommandFailure(f"bundled contract contains a non-local $ref: {reference}")
    target: Any = root_schema
    for encoded_part in reference[2:].split("/"):
        part = encoded_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, dict) or part not in target:
            raise CommandFailure(f"bundled contract contains an unresolved $ref: {reference}")
        target = target[part]
    return target


def _validate_schema(
    value: Any,
    schema: Any,
    root_schema: dict[str, Any],
    path: str = "$",
) -> list[str]:
    """Validate the Draft 2020-12 subset used by the bundled contracts."""
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: value is forbidden by schema"]
    if not isinstance(schema, dict):
        raise CommandFailure(f"bundled contract contains an invalid schema at {path}")

    for keyword in ("minimum", "maximum"):
        if keyword in schema and not _finite_json_number(schema[keyword]):
            raise CommandFailure(f"bundled contract contains an invalid {keyword} keyword")
    if "maxLength" in schema and (
        not _json_type_matches(schema["maxLength"], "integer") or schema["maxLength"] < 0
    ):
        raise CommandFailure("bundled contract contains an invalid maxLength keyword")

    errors: list[str] = []
    reference = schema.get("$ref")
    if reference is not None:
        if not isinstance(reference, str):
            raise CommandFailure("bundled contract contains a non-string $ref")
        errors.extend(_validate_schema(value, _resolve_local_ref(root_schema, reference), root_schema, path))

    expected_type = schema.get("type")
    if expected_type is not None:
        expected_types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not all(isinstance(item, str) for item in expected_types):
            raise CommandFailure("bundled contract contains an invalid type keyword")
        if not any(_json_type_matches(value, item) for item in expected_types):
            expected_label = " or ".join(expected_types)
            errors.append(f"{path}: expected type {expected_label}, got {_json_type_name(value)}")
            return errors

    if "const" in schema and not _json_equal(value, schema["const"]):
        errors.append(f"{path}: must equal {json.dumps(schema['const'], ensure_ascii=False)}")
    if "enum" in schema:
        choices = schema["enum"]
        if not isinstance(choices, list):
            raise CommandFailure("bundled contract contains a non-array enum")
        if not any(_json_equal(value, choice) for choice in choices):
            errors.append(f"{path}: value is not one of {json.dumps(choices, ensure_ascii=False)}")

    all_of = schema.get("allOf")
    if all_of is not None:
        if not isinstance(all_of, list):
            raise CommandFailure("bundled contract contains a non-array allOf")
        for branch in all_of:
            errors.extend(_validate_schema(value, branch, root_schema, path))

    if "anyOf" in schema:
        any_of = schema["anyOf"]
        if not isinstance(any_of, list) or not any_of:
            raise CommandFailure("bundled contract contains an invalid anyOf keyword")
        if not any(not _validate_schema(value, branch, root_schema, path) for branch in any_of):
            errors.append(f"{path}: must match at least one anyOf branch")

    one_of = schema.get("oneOf")
    if one_of is not None:
        if not isinstance(one_of, list):
            raise CommandFailure("bundled contract contains a non-array oneOf")
        matching = sum(not _validate_schema(value, branch, root_schema, path) for branch in one_of)
        if matching != 1:
            errors.append(f"{path}: must match exactly one oneOf branch; matched {matching}")

    condition = schema.get("if")
    if condition is not None:
        condition_matches = not _validate_schema(value, condition, root_schema, path)
        selected = schema.get("then") if condition_matches else schema.get("else")
        if selected is not None:
            errors.extend(_validate_schema(value, selected, root_schema, path))

    if isinstance(value, dict):
        required = schema.get("required", [])
        if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
            raise CommandFailure("bundled contract contains an invalid required keyword")
        for key in required:
            if key not in value:
                errors.append(f"{_json_path(path, key)}: required property is missing")

        properties = schema.get("properties", {})
        if not isinstance(properties, dict):
            raise CommandFailure("bundled contract contains a non-object properties keyword")
        for key, child_schema in properties.items():
            if key in value:
                errors.extend(_validate_schema(value[key], child_schema, root_schema, _json_path(path, key)))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    errors.append(f"{_json_path(path, key)}: additional property is not allowed")

    if isinstance(value, list):
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        if minimum is not None and len(value) < minimum:
            errors.append(f"{path}: must contain at least {minimum} item(s)")
        if maximum is not None and len(value) > maximum:
            errors.append(f"{path}: must contain at most {maximum} item(s)")
        if schema.get("uniqueItems") is True:
            for index, item in enumerate(value):
                duplicate = next((prior for prior in range(index) if _json_equal(item, value[prior])), None)
                if duplicate is not None:
                    errors.append(f"{_json_path(path, index)}: duplicates item at {_json_path(path, duplicate)}")
        if "items" in schema:
            for index, item in enumerate(value):
                errors.extend(_validate_schema(item, schema["items"], root_schema, _json_path(path, index)))

    if isinstance(value, str):
        minimum = schema.get("minLength")
        if minimum is not None and len(value) < minimum:
            errors.append(f"{path}: length must be at least {minimum}")
        maximum = schema.get("maxLength")
        if maximum is not None and len(value) > maximum:
            errors.append(f"{path}: length must be at most {maximum}")
        pattern = schema.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str):
                raise CommandFailure("bundled contract contains a non-string pattern")
            try:
                matches = re.search(pattern, value) is not None
            except re.error as exc:
                raise CommandFailure(f"bundled contract contains an invalid pattern: {exc}") from exc
            if not matches:
                errors.append(f"{path}: does not match the required pattern")
    if _finite_json_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: must be at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: must be at most {schema['maximum']}")
    return errors


def validate_contract(path_arg: str, kind: str) -> dict[str, Any]:
    schema_name = CONTRACT_SCHEMA_NAMES.get(kind)
    if schema_name is None:
        raise CommandFailure(f"unsupported contract kind: {kind}")
    path = Path(path_arg).expanduser().resolve()
    value = read_json(path, f"{kind} contract")
    schema_path = SKILL_ROOT / "contracts" / schema_name
    schema = read_json(schema_path, f"{kind} schema")
    if not isinstance(schema, dict):
        raise CommandFailure(f"{kind} schema root must be an object")
    errors = _validate_schema(value, schema, schema)
    return envelope(
        "validate-contract",
        data={
            "kind": kind,
            "path": str(path),
            "schema": schema_path.relative_to(SKILL_ROOT).as_posix(),
            "schemaVersion": value.get("schema_version") if isinstance(value, dict) else None,
        },
        errors=errors,
    )


def audit_chapter(chapter_arg: str, project_arg: str) -> dict[str, Any]:
    project_root, project, paths = load_project(project_arg)
    chapter = Path(chapter_arg).expanduser()
    if not chapter.is_absolute():
        chapter = (Path.cwd() / chapter).resolve()
    else:
        chapter = chapter.resolve()
    if not is_within(chapter, paths["chapters"]):
        raise CommandFailure("chapter path must stay inside the configured chapters directory")
    if not chapter.is_file():
        raise CommandFailure(f"chapter file does not exist: {chapter}")

    system_config = load_system_config()
    engine_root, _ = engine_paths(system_config)
    audit_script = engine_root / "scripts" / "chapter_audit.py"
    process = safe_subprocess([sys.executable, str(audit_script), str(chapter), "--json"], cwd=engine_root)
    if process.returncode != 0:
        raise CommandFailure(f"engine chapter audit failed: {output_tail(process)}")
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise CommandFailure("engine chapter audit returned invalid JSON") from exc

    contract, chapter_length, hard_rules = parse_writing_contract(project)

    blocking: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []
    publishable_signals = chapter_signals(chapter)
    count = publishable_signals["charactersNonWhitespace"]
    minimum = chapter_length.get("minimumCharacters")
    minimum_hard = chapter_length.get("minimumIsHardGate", False)
    if isinstance(minimum, int) and isinstance(count, int) and count < minimum:
        finding = {"rule": "chapter.minimum-characters", "count": count, "minimum": minimum}
        (blocking if minimum_hard else advisories).append(finding)
    target = chapter_length.get("targetCharacters")
    if isinstance(target, int) and isinstance(count, int) and count != target:
        advisories.append({"rule": "chapter.target-characters", "count": count, "target": target})

    style_signals = report.get("style_signals") if isinstance(report, dict) else None
    violation_counts = style_signals.get("violation_counts", {}) if isinstance(style_signals, dict) else {}
    for rule_id, engine_key in HOUSE_RULES.items():
        violations = violation_counts.get(engine_key, 0) if isinstance(violation_counts, dict) else 0
        if isinstance(violations, int) and violations > 0:
            finding = {"rule": rule_id, "violations": violations, "source": "verified-engine-signal"}
            (blocking if rule_id in hard_rules else advisories).append(finding)

    warnings = [
        "Verified-engine style signals are advisory unless their rule IDs are explicitly listed in project writingContract.hardRules."
    ]
    return envelope(
        "audit",
        data={
            "projectRoot": str(project_root),
            "chapter": str(chapter),
            "contractStatus": contract.get("status"),
            "hardRules": hard_rules,
            "blocking": blocking,
            "advisories": advisories,
            "engineReport": report,
            "publishableCharactersNonWhitespace": count,
            "contractCountSource": "chapter-text-after-removing-internal-hook-and-resolve-tags",
        },
        warnings=warnings,
        errors=[f"blocking rule failed: {item['rule']}" for item in blocking],
    )


def add_json_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="emit one UTF-8 JSON envelope")


def _add_author_source_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--setting-master", help="設定主檔的專案相對路徑（只讀）")
    parser.add_argument("--tab", action="append", help="頁籤：CODE=HEADING（一級標題全文）或 CODE@LINE（一級標題的行號）；依主檔順序重複指定")
    parser.add_argument("--exclude", action="append", help="作者排除的來源：REL 或 REL#TAB（主檔的頁籤）")
    parser.add_argument("--exclude-reason", help="排除理由（套用到本次所有 --exclude）")
    parser.add_argument("--round-size", help="每輪候選數（1–1000，預設 10）")
    parser.add_argument("--status-note", action="append", help="擴充狀態備註清單（不得含狀態或決定用語）")


def _add_write_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--write", action="store_true", help="依預覽計畫寫入；需要 --consent-ref 與 --expected-plan-sha256")
    parser.add_argument("--consent-ref", help="使用者實際同意紀錄的定位（呼叫端記錄，不是獨立人工驗證）")
    parser.add_argument("--expected-plan-sha256", help="預覽輸出的 plan_sha256")


def _cli_tabs(values: list[str] | None) -> list[dict[str, Any]] | None:
    return None if values is None else [parse_tab_option(value) for value in values]


def _cli_excluded(values: list[str] | None) -> list[dict[str, Any]] | None:
    return None if values is None else [parse_exclude_option(value) for value in values]


@_command_errors
def adopt_cli(args: argparse.Namespace) -> dict[str, Any]:
    return adopt_project(
        args.project, title=args.title, language=args.language, project_id=args.project_id,
        setting_master=args.setting_master, tabs=_cli_tabs(args.tab), excluded=_cli_excluded(args.exclude),
        exclude_reason=args.exclude_reason, round_size=args.round_size, status_notes=args.status_note,
        existing_folders=args.existing_folder,
        resume_cleanup=args.resume_cleanup, write=args.write, consent_ref=args.consent_ref,
        expected_plan_sha256=args.expected_plan_sha256,
    )


@_command_errors
def author_sources_cli(args: argparse.Namespace) -> dict[str, Any]:
    return update_author_sources(
        args.project, setting_master=args.setting_master, tabs=_cli_tabs(args.tab), excluded=_cli_excluded(args.exclude),
        exclude_reason=args.exclude_reason, round_size=args.round_size, status_notes=args.status_note,
        write=args.write, consent_ref=args.consent_ref, expected_plan_sha256=args.expected_plan_sha256,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Operate the clean Novel Studio Agents system.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    system_parser = subparsers.add_parser("system-check", help="validate the single-entry system")
    add_json_option(system_parser)
    engine_parser = subparsers.add_parser("engine-check", help="verify hashes and run ten official engine tests")
    add_json_option(engine_parser)
    resource_check_parser = subparsers.add_parser("resource-check", help="verify source-derived resource provenance and hashes")
    add_json_option(resource_check_parser)
    resources_parser = subparsers.add_parser("resources", help="list project-adaptive support packs by topic")
    resources_parser.add_argument("--topic")
    add_json_option(resources_parser)

    init_parser = subparsers.add_parser("init", help="initialize an external novel project")
    init_parser.add_argument("project")
    init_parser.add_argument("--title", required=True)
    init_parser.add_argument("--language", default="zh-Hant-TW")
    add_json_option(init_parser)

    status_parser = subparsers.add_parser("status", help="validate an external novel project")
    status_parser.add_argument("project")
    add_json_option(status_parser)

    adopt_parser = subparsers.add_parser(
        "adopt",
        help="接入既有資料夾（預設只預覽；作者原檔唯讀）／adopt an existing folder in place (dry run by default)",
    )
    adopt_parser.add_argument("project")
    adopt_parser.add_argument("--title", help="作品名稱（--title=<t> 可用於以 - 開頭的名稱）")
    adopt_parser.add_argument("--language", help="語言與地區（預設 zh-Hant-TW）")
    adopt_parser.add_argument("--project-id", help="專案 ID（預設由作品名稱產生，同 init）")
    _add_author_source_options(adopt_parser)
    adopt_parser.add_argument("--existing-folder", action="append", metavar="NAME",
                              help="宣告沿用作者既有、已有內容的系統名稱資料夾（canon、outlines、chapters、reviews、exports；"
                                   "可重複）；內容維持唯讀，接入不會修改、移動或刪除其中任何檔案")
    adopt_parser.add_argument("--resume-cleanup", action="store_true",
                              help="清理上次未完成的接入（只刪除紀錄中、能確認是該次接入建立且未被改動的系統項目；其餘保留並列出）")
    _add_write_options(adopt_parser)
    add_json_option(adopt_parser)

    sources_parser = subparsers.add_parser(
        "author-sources",
        help="更新 authorSources（預設只預覽；寫入為 compare-and-swap）／update authorSources of a project",
    )
    sources_parser.add_argument("project")
    _add_author_source_options(sources_parser)
    _add_write_options(sources_parser)
    add_json_option(sources_parser)

    route_parser = subparsers.add_parser("route", help="resolve a task into an ordered role chain")
    route_parser.add_argument("--mode", choices=sorted(ROUTES), required=True)
    route_parser.add_argument("--task")
    add_json_option(route_parser)

    contract_parser = subparsers.add_parser("validate-contract", help="validate a role handoff or release gate")
    contract_parser.add_argument("contract")
    contract_parser.add_argument("--kind", choices=("handoff", "release-gate"), required=True)
    add_json_option(contract_parser)

    audit_parser = subparsers.add_parser("audit", help="audit a chapter under its project contract")
    audit_parser.add_argument("chapter")
    audit_parser.add_argument("--project", required=True)
    add_json_option(audit_parser)

    stats_parser = subparsers.add_parser("stats", help="report objective project text signals without predictive metrics")
    stats_parser.add_argument("project")
    add_json_option(stats_parser)

    lore_parser = subparsers.add_parser("validate-lore", help="validate registered hook and resolve tags")
    lore_parser.add_argument("project")
    add_json_option(lore_parser)

    export_parser = subparsers.add_parser(
        "export",
        help="export chapters inside the external project, ordered by Arabic or Chinese chapter numbers",
    )
    export_parser.add_argument("project")
    export_parser.add_argument("--format", choices=("md", "txt", "both"), default="both")
    export_parser.add_argument("--author")
    export_parser.add_argument("--output-name")
    export_parser.add_argument("--force", action="store_true")
    add_json_option(export_parser)
    return parser


def execute(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "system-check":
        return system_check()
    if args.command == "engine-check":
        return engine_check()
    if args.command == "resource-check":
        return resource_check()
    if args.command == "resources":
        return list_resources(args.topic)
    if args.command == "init":
        return initialize_project(args.project, args.title, args.language)
    if args.command == "status":
        return project_status(args.project)
    if args.command == "adopt":
        return adopt_cli(args)
    if args.command == "author-sources":
        return author_sources_cli(args)
    if args.command == "route":
        return route_task(args.mode, args.task)
    if args.command == "validate-contract":
        return validate_contract(args.contract, args.kind)
    if args.command == "audit":
        return audit_chapter(args.chapter, args.project)
    if args.command == "stats":
        return project_stats(args.project)
    if args.command == "validate-lore":
        return validate_lore(args.project)
    if args.command == "export":
        return export_project(args.project, args.format, args.author, args.output_name, args.force)
    raise CommandFailure(f"unsupported command: {args.command}")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = execute(args)
    except (CommandFailure, OSError, KeyError, TypeError, ValueError) as exc:
        result = envelope(args.command, errors=[str(exc)])
    emit(result, args.json)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

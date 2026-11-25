#!/usr/bin/env python3
"""Validate canonical and generated Novel Studio Agent Skill packages."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from portable_package import MANIFEST_NAME, PORTABLE_END, PORTABLE_START, sha256_file  # noqa: E402
from package_safety import PackageSafetyError, audit_tree  # noqa: E402

TRIGGERS = ROOT / "tests/portable/trigger_cases.json"
POSITIVE_SIGNALS = ("小說", "續寫", "世界觀", "角色", "大綱", "章節", "場景", "伏筆", "審稿", "novel", "fiction")
NEGATIVE_SIGNALS = ("email", "履歷", "行政", "程式碼")


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md must start with YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("SKILL.md frontmatter is not terminated")
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#") or line.startswith((" ", "\t")):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            raise ValueError(f"unsupported frontmatter line: {line}")
        fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields, text[end + 5 :]


def links(text: str) -> list[str]:
    return re.findall(r"\[[^\]]+\]\(([^)]+)\)", text)


def validate_triggers(description: str, errors: list[str]) -> dict[str, int]:
    payload = json.loads(TRIGGERS.read_text(encoding="utf-8"))
    positive = payload.get("positive", [])
    negative = payload.get("negative", [])
    if not isinstance(positive, list) or len(positive) < 10:
        errors.append("positive trigger fixtures must contain at least ten cases")
        positive = []
    if not isinstance(negative, list) or len(negative) < 8:
        errors.append("negative trigger fixtures must contain at least eight cases")
        negative = []
    lowered = description.casefold()
    for signal in POSITIVE_SIGNALS:
        if signal.casefold() not in lowered:
            errors.append(f"description is missing novel discovery signal: {signal}")
    for signal in NEGATIVE_SIGNALS:
        if signal.casefold() not in lowered:
            errors.append(f"description is missing negative scope signal: {signal}")
    return {"positive": len(positive), "negative": len(negative)}


def validate_manifest(skill: Path, errors: list[str]) -> dict[str, object] | None:
    path = skill / MANIFEST_NAME
    if not path.is_file():
        errors.append(f"{MANIFEST_NAME} is missing")
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    records = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        errors.append("install manifest files must be an array")
        return payload
    managed: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            errors.append("install manifest contains a non-object record")
            continue
        relative = record.get("path")
        digest = record.get("sha256")
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
            errors.append(f"install manifest has unsafe path: {relative!r}")
            continue
        managed.add(Path(relative).as_posix())
        file = skill / relative
        if not file.is_file():
            errors.append(f"managed file is missing: {relative}")
        elif sha256_file(file) != digest:
            errors.append(f"managed file digest mismatch: {relative}")
    actual = {
        path.relative_to(skill).as_posix()
        for path in skill.rglob("*")
        if path.is_file() and path.name != MANIFEST_NAME
    }
    if actual != managed:
        errors.append(f"manifest inventory mismatch: missing={sorted(managed-actual)} unexpected={sorted(actual-managed)}")
    if payload.get("private_manuscript_included") is not False or payload.get("raw_research_source_included") is not False:
        errors.append("portable package must explicitly exclude manuscripts and raw research sources")
    return payload


def validate(skill: Path, mode: str) -> dict[str, object]:
    skill = skill.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    skill_file = skill / "SKILL.md"
    if not skill_file.is_file():
        return {"ok": False, "skill": str(skill), "mode": mode, "errors": ["SKILL.md is missing"], "warnings": []}
    text = skill_file.read_text(encoding="utf-8")
    try:
        fields, body = frontmatter(text)
    except ValueError as exc:
        return {"ok": False, "skill": str(skill), "mode": mode, "errors": [str(exc)], "warnings": []}
    name = fields.get("name", "")
    description = fields.get("description", "")
    if name != "novel-studio" or skill.name != "novel-studio":
        errors.append("skill directory and frontmatter name must both be novel-studio")
    if not 1 <= len(description) <= 1024:
        errors.append("description must contain 1-1024 characters")
    trigger_counts = validate_triggers(description, errors)
    if len(body.splitlines()) > 500:
        warnings.append("SKILL.md body exceeds the recommended 500-line discovery budget")

    linked_documents = [skill_file] if mode == "source" else sorted(skill.rglob("*.md"))
    for document in linked_documents:
        for target in links(document.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            relative = target.split("#", 1)[0]
            if not relative:
                continue
            resolved = (document.parent / relative).resolve()
            if Path(relative).is_absolute() or not resolved.is_relative_to(skill):
                errors.append(f"non-portable relative link: {document.relative_to(skill)} -> {target}")
            elif not resolved.is_file():
                errors.append(f"missing linked resource: {document.relative_to(skill)} -> {relative}")

    marker_counts = {"start": text.count(PORTABLE_START), "end": text.count(PORTABLE_END)}
    manifest = None
    if mode == "source":
        if marker_counts != {"start": 1, "end": 1}:
            errors.append(f"canonical source must contain one portable core block: {marker_counts}")
    else:
        if marker_counts != {"start": 0, "end": 0}:
            errors.append("generated portable skill must not contain extraction markers")
        manifest = validate_manifest(skill, errors)
        try:
            audit_tree(skill)
        except PackageSafetyError as exc:
            errors.append(str(exc))
        forbidden = (
            skill / "scripts",
            skill / "references/research",
            skill / "references/engine-map.md",
        )
        for path in forbidden:
            if path.exists():
                errors.append(f"portable skill contains repository-only path: {path.relative_to(skill)}")
        for phrase in ("novel-agents.config.json", "engine/verified-core/", ".agents/research/"):
            if phrase in body:
                errors.append(f"portable SKILL.md depends on repository-only resource: {phrase}")
    return {
        "ok": not errors,
        "skill": str(skill),
        "mode": mode,
        "name": name,
        "description_length": len(description),
        "body_lines": len(body.splitlines()),
        "trigger_cases": trigger_counts,
        "artifact_type": manifest.get("artifact_type") if isinstance(manifest, dict) else None,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill", type=Path, default=ROOT / ".agents/skills/novel-studio")
    parser.add_argument("--mode", choices=("source", "portable"), required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = validate(args.skill, args.mode)
    except (OSError, json.JSONDecodeError) as exc:
        result = {"ok": False, "skill": str(args.skill.resolve()), "mode": args.mode, "errors": [str(exc)], "warnings": []}
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else f"[{'PASS' if result['ok'] else 'FAIL'}] {args.mode} skill")
    for error in result["errors"]:
        if not args.json:
            print(error, file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

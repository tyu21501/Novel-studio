#!/usr/bin/env python3
"""Maintain derivative chapter research for authorized fiction corpora.

This database is sparse and supports works longer than the fixed fifty-chapter
ranking sample. It must never store supplied chapter prose.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from chapter_research_db import ANALYSIS_FIELDS, analysis_is_complete
from user_corpus_reader import clean_lines, metrics as chapter_metrics
from user_corpus_storage import load_database, write_database


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "references" / "user-corpus-research.json"
FORBIDDEN_KEYS = {"raw_text", "chapter_text", "full_text", "正文", "原文"}
AGGREGATE_CRAFT_FIELDS = {
    "prose_style",
    "writing_methods",
    "diction",
    "internet_language",
    "dialogue_script",
    "paragraph_line_rhythm",
    "chapter_openings",
    "chapter_endings",
    "cross_chapter_transition",
    "strengths",
    "weaknesses",
    "transferable_mechanisms",
}
CHAPTER_REVISION_FIELDS = (
    "catalog_title",
    "source_url",
    "accessed_at",
    "access_basis",
    "storage_rights",
    "evidence_grade",
    "analysis",
    "excerpt_locator",
    "reader_response_evidence",
)


def normalize(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s\-—_:：,，。.!！?？()（）\[\]【】《》〈〉「」『』]+", "", value)


def load_json(path: Path) -> dict[str, Any]:
    return load_database(path)


def atomic_write(path: Path, value: dict[str, Any]) -> None:
    write_database(path, value, canonical_path=DB_PATH)


def json_fingerprint(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_work_id(platform: str, source_id: str | None, title: str, author: str) -> str:
    seed = f"{platform}:{source_id or normalize(title)}:{normalize(author)}"
    return "corpus-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


def sanitize_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    segments = []
    for segment in manifest.get("segments", []):
        segments.append(
            {
                key: segment.get(key)
                for key in (
                    "source_label",
                    "sha256",
                    "byte_count",
                    "line_count",
                    "encoding",
                    "numbering_mode",
                    "decoding_replacements",
                    "expected_start",
                    "expected_end",
                    "observed_heading_count",
                    "adjacent_duplicate_heading_count",
                    "selected_heading_count",
                    "missing_chapter_numbers",
                    "excluded_headings",
                    "overflow_heading_count",
                )
            }
        )
    index_by_number: dict[int, dict[str, Any]] = {}
    for chapter in manifest.get("chapters", []):
        number = int(chapter["chapter_number"])
        candidate = {
            "chapter_number": number,
            "title": chapter.get("title"),
            "source_label": chapter.get("source_label"),
            "line_start": chapter.get("line_start"),
            "line_end": chapter.get("line_end"),
            "boundary_confidence": chapter.get("boundary_confidence", "low"),
            "heading_repair": chapter.get("heading_repair"),
            "source_chapter_number": chapter.get("source_chapter_number"),
            "source_section_number": chapter.get("source_section_number"),
            "source_section_type": chapter.get("source_section_type"),
            "source_section_title": chapter.get("source_section_title"),
        }
        current = index_by_number.get(number)
        if current is None or (
            current.get("boundary_confidence") != "high"
            and candidate.get("boundary_confidence") == "high"
        ):
            index_by_number[number] = candidate
    return {
        "manifest_type": manifest.get("manifest_type"),
        "generated_at": manifest.get("generated_at"),
        "policy": {
            key: (manifest.get("policy") or {}).get(key)
            for key in (
                "contains_raw_chapter_text",
                "persistent_storage",
                "source_basis",
                "analysis_source_url",
                "storage_rights",
            )
        },
        "numbering_mode": manifest.get("numbering_mode", "declared"),
        "expected_chapter_count": manifest.get("expected_chapter_count"),
        "indexed_chapter_count": len(index_by_number),
        "high_confidence_boundary_count": sum(
            item.get("boundary_confidence") == "high" for item in index_by_number.values()
        ),
        "segments": segments,
        "chapters": [index_by_number[number] for number in sorted(index_by_number)],
    }


def refresh_work(work: dict[str, Any]) -> None:
    chapters = work.get("chapters", [])
    analyzed = [item for item in chapters if item.get("status") == "analyzed"]
    target = int(work.get("target_chapters") or 0)
    index = work.get("source_index", {})
    indexed = int(index.get("indexed_chapter_count") or 0)
    if target and len(analyzed) >= target and all(
        analysis_is_complete(item.get("analysis")) for item in analyzed
    ):
        grade = "A"
        reason = "全部目標章節均有完整衍生分析"
    elif analyzed:
        grade = "B"
        reason = "已有完整逐章分析，但尚未覆蓋全書目標"
    elif indexed:
        grade = "C"
        reason = "只有使用者文本定位索引，尚無正文技法分析"
    else:
        grade = "D"
        reason = "尚無可供學習的分析證據"
    work["work_evidence_grade"] = grade
    work["access_summary"] = {
        "requested": target,
        "analyzed": len(analyzed),
        "complete_text_read": len(analyzed),
        "partial_preview": 0,
        "catalog_titles": indexed,
        "pending": max(target - len(analyzed), 0),
        "unavailable": 0,
        "storage": "derivative_analysis_only",
    }
    work["evidence"] = {
        "declared_grade": None,
        "computed_grade": grade,
        "comparison": "not_declared",
        "reasons": [reason],
    }


def find_work(data: dict[str, Any], query: str) -> dict[str, Any] | None:
    key = normalize(query)
    for work in data.get("works", []):
        names = [work.get("work_id"), work.get("title"), *work.get("aliases", [])]
        if key in {normalize(value) for value in names if value}:
            return work
    return None


def cmd_register(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    manifest = load_json(args.manifest)
    identity = manifest.get("identity", {})
    title = args.title or identity.get("title")
    author = args.author or identity.get("author")
    source_id = args.source_id or identity.get("official_source_id")
    official_url = args.official_url or identity.get("official_url")
    policy = manifest.get("policy") or {}
    source_basis = (
        getattr(args, "source_basis", None)
        or policy.get("source_basis")
        or "user_supplied_text"
    )
    analysis_source_url = (
        getattr(args, "analysis_source_url", None)
        or policy.get("analysis_source_url")
    )
    storage_rights = (
        getattr(args, "storage_rights", None)
        or policy.get("storage_rights")
        or "derivative_analysis_only"
    )
    if not title or not author:
        raise SystemExit("title and author are required")
    work_id = make_work_id(args.platform, source_id, title, author)
    work = next((item for item in data.get("works", []) if item.get("work_id") == work_id), None)
    if work is None:
        work = {
            "work_id": work_id,
            "title": title,
            "aliases": args.alias or [],
            "platforms": [args.platform],
            "ranking_positions": [],
            "target_chapters": args.expected_chapters or manifest.get("expected_chapter_count"),
            "work_evidence_grade": "D",
            "access_summary": {},
            "aggregate_profile_ref": None,
            "aggregate_metrics": None,
            "aggregate_craft": None,
            "aggregate_provenance": [],
            "aggregate_revisions": [],
            "identity": {
                "platform": args.platform,
                "source_work_id": source_id,
                "canonical_group_id": None,
                "identity_status": "verified_source_id" if source_id and official_url else "verified_title_author",
                "title": title,
                "normalized_title": normalize(title),
                "author": author,
                "work_url": official_url,
                "aliases": args.alias or [],
                "provenance": [
                    {
                        "basis": f"{source_basis}_identity_cross_checked_with_official_catalog",
                        "official_url": official_url,
                        "analysis_source_url": analysis_source_url,
                    }
                ],
                "identity_conflicts": [],
            },
            "source_basis": source_basis,
            "analysis_source_url": analysis_source_url,
            "storage_rights": storage_rights,
            "source_index": {},
            "chapters": [],
            "active_in_current_cohort": False,
        }
        data.setdefault("works", []).append(work)
    else:
        work["target_chapters"] = args.expected_chapters or work.get("target_chapters")
        work["aliases"] = list(dict.fromkeys([*work.get("aliases", []), *(args.alias or [])]))
        work["identity"].update(
            {
                "source_work_id": source_id,
                "work_url": official_url,
                "identity_status": "verified_source_id" if source_id and official_url else work["identity"].get("identity_status"),
            }
        )
        work["source_basis"] = source_basis
        work["analysis_source_url"] = analysis_source_url
        work["storage_rights"] = storage_rights
    work["source_index"] = sanitize_manifest(manifest)
    refresh_work(work)
    data["updated_at"] = date.today().isoformat()
    atomic_write(args.database, data)
    print(f"registered {work_id}: indexed {work['source_index']['indexed_chapter_count']}/{work['target_chapters']}")
    return 0


def indexed_chapter(work: dict[str, Any], number: int) -> dict[str, Any] | None:
    return next(
        (
            item
            for item in work.get("source_index", {}).get("chapters", [])
            if int(item.get("chapter_number", -1)) == number
        ),
        None,
    )


def chapter_revision_payload(record: dict[str, Any]) -> dict[str, Any]:
    return {field: record.get(field) for field in CHAPTER_REVISION_FIELDS}


def append_chapter_revision(
    record: dict[str, Any],
    payload: dict[str, Any],
    created_at: str | None = None,
) -> tuple[dict[str, Any], bool]:
    fingerprint = json_fingerprint(payload)
    revisions = record.setdefault("analysis_revisions", [])
    existing = next(
        (revision for revision in revisions if revision.get("fingerprint") == fingerprint),
        None,
    )
    if existing is not None:
        return existing, False
    revision = {
        "revision_id": (
            f"chapter-{int(record.get('chapter_number') or 0):04d}-{fingerprint[:16]}"
        ),
        "fingerprint": fingerprint,
        "created_at": created_at or date.today().isoformat(),
        **payload,
    }
    revisions.append(revision)
    return revision, True


def activate_chapter_revision(record: dict[str, Any], revision: dict[str, Any]) -> None:
    for field in CHAPTER_REVISION_FIELDS:
        record[field] = revision.get(field)
    record["status"] = "analyzed"
    record["active_analysis_revision_id"] = revision["revision_id"]


def preserve_current_chapter_revision(record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    if record.get("status") != "analyzed" or not record.get("analysis"):
        raise ValueError("only analyzed chapter records can be versioned")
    revision, appended = append_chapter_revision(
        record,
        chapter_revision_payload(record),
        record.get("updated_at") or record.get("accessed_at") or date.today().isoformat(),
    )
    activate_chapter_revision(record, revision)
    return revision, appended


def cmd_upsert_chapter(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    work = find_work(data, args.work)
    if work is None:
        raise SystemExit(f"work not found: {args.work}")
    if args.chapter < 1 or args.chapter > int(work.get("target_chapters") or 0):
        raise SystemExit("chapter number outside registered target")
    analysis = load_json(args.analysis_file)
    if args.strict and not analysis_is_complete(analysis):
        missing = [field for field in ANALYSIS_FIELDS if not analysis.get(field)]
        raise SystemExit("incomplete analysis fields: " + ", ".join(missing))
    locator = indexed_chapter(work, args.chapter)
    title = args.catalog_title or (locator or {}).get("title")
    source_locator = args.source_locator
    if not source_locator and locator:
        source_locator = (
            f"{locator.get('source_label')} lines {locator.get('line_start')}-{locator.get('line_end')} "
            f"({locator.get('boundary_confidence')} boundary confidence)"
        )
    record = next(
        (item for item in work.get("chapters", []) if item.get("chapter_number") == args.chapter),
        None,
    )
    if record is None:
        record = {"chapter_number": args.chapter}
        work.setdefault("chapters", []).append(record)
    elif record.get("status") == "analyzed" and record.get("analysis"):
        preserve_current_chapter_revision(record)
    payload = {
        "catalog_title": title,
        "source_url": (
            getattr(args, "source_url", None)
            or work.get("analysis_source_url")
            or work.get("identity", {}).get("work_url")
        ),
        "accessed_at": args.accessed_at or date.today().isoformat(),
        "access_basis": (
            getattr(args, "access_basis", None)
            or work.get("source_basis")
            or "user_supplied_text"
        ),
        "storage_rights": (
            getattr(args, "storage_rights", None)
            or work.get("storage_rights")
            or "derivative_analysis_only"
        ),
        "evidence_grade": "A" if analysis_is_complete(analysis) and source_locator else "B",
        "analysis": analysis,
        "excerpt_locator": source_locator,
        "reader_response_evidence": record.get("reader_response_evidence") or [],
    }
    revision, appended = append_chapter_revision(
        record,
        payload,
        getattr(args, "revision_at", None) or date.today().isoformat(),
    )
    activate_chapter_revision(record, revision)
    record["updated_at"] = date.today().isoformat()
    work["chapters"].sort(key=lambda item: item["chapter_number"])
    refresh_work(work)
    data["updated_at"] = date.today().isoformat()
    if args.dry_run:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        atomic_write(args.database, data)
        action = "appended" if appended else "reused"
        print(
            f"{action} {revision['revision_id']} for {work['work_id']} chapter {args.chapter}"
        )
    return 0


def cmd_migrate_revisions(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    appended = 0
    reused = 0
    for work in data.get("works", []):
        for record in work.get("chapters", []):
            if record.get("status") != "analyzed" or not record.get("analysis"):
                continue
            _, was_appended = preserve_current_chapter_revision(record)
            if was_appended:
                appended += 1
            else:
                reused += 1
        refresh_work(work)
    data["updated_at"] = date.today().isoformat()
    if not args.dry_run:
        atomic_write(args.database, data)
    print(f"chapter revision migration: appended={appended}, reused={reused}")
    return 0


def rhythm_text(value: dict[str, Any]) -> str:
    return (
        f"{value['paragraphs']}段、{value['characters_nonspace']}個非空白字，"
        f"平均每段{value['average_characters_per_paragraph']:.1f}字；"
        f"短段約{value['short_paragraph_ratio_le_10'] * 100:.1f}%，"
        f"長段約{value['long_paragraph_ratio_ge_60'] * 100:.1f}%，"
        f"對話起段約{value['dialogue_lead_ratio'] * 100:.1f}%。"
        "節奏判讀以清除卷章標題、作者預告、更新說明、推薦與網站副文本後的正文為準。"
    )


def cmd_refresh_rhythm(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    work = find_work(data, args.work)
    if work is None:
        raise SystemExit(f"work not found: {args.work}")
    index = work.get("source_index") or {}
    locator_by_number = {
        int(item["chapter_number"]): item for item in index.get("chapters", [])
    }
    segment_by_label = {
        str(item["source_label"]): item for item in index.get("segments", [])
    }
    decoded_by_label: dict[str, list[str]] = {}
    requested = set(args.chapter or [])
    if requested:
        missing = sorted(
            requested
            - {
                int(item.get("chapter_number") or 0)
                for item in work.get("chapters", [])
                if item.get("status") == "analyzed"
            }
        )
        if missing:
            raise SystemExit(
                "requested chapters are not analyzed: "
                + ", ".join(str(number) for number in missing)
            )
    changed: list[int] = []
    for record in work.get("chapters", []):
        number = int(record.get("chapter_number") or 0)
        if record.get("status") != "analyzed" or (requested and number not in requested):
            continue
        locator = locator_by_number.get(number)
        if locator is None:
            raise SystemExit(f"chapter {number} has no source-index locator")
        label = str(locator.get("source_label") or "")
        segment = segment_by_label.get(label)
        if segment is None:
            raise SystemExit(f"chapter {number} cites missing source segment: {label}")
        if label not in decoded_by_label:
            source = args.source_dir / label
            payload = source.read_bytes()
            if hashlib.sha256(payload).hexdigest() != segment.get("sha256"):
                raise SystemExit(f"source hash mismatch: {label}")
            decoded_by_label[label] = payload.decode(
                str(segment.get("encoding") or "utf-8"),
                errors="replace",
            ).splitlines()
        lines = decoded_by_label[label]
        body = clean_lines(
            lines[int(locator["line_start"]) - 1 : int(locator["line_end"])]
        )
        analysis = dict(record.get("analysis") or {})
        refreshed = rhythm_text(chapter_metrics(body))
        if analysis.get("paragraph_line_rhythm") == refreshed:
            continue
        preserve_current_chapter_revision(record)
        analysis["paragraph_line_rhythm"] = refreshed
        payload = chapter_revision_payload(record)
        payload["analysis"] = analysis
        revision, _ = append_chapter_revision(
            record,
            payload,
            args.revision_at or date.today().isoformat(),
        )
        activate_chapter_revision(record, revision)
        record["updated_at"] = date.today().isoformat()
        changed.append(number)
    refresh_work(work)
    data["updated_at"] = date.today().isoformat()
    if not args.dry_run:
        atomic_write(args.database, data)
    print(
        f"rhythm refresh: checked={len(requested) if requested else len(work.get('chapters', []))}, "
        f"revised={len(changed)}, chapters={','.join(str(number) for number in changed) or '-'}"
    )
    return 0


def cmd_migrate_storage(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    atomic_write(args.database, data)
    print(f"migrated user-corpus storage: {args.database}")
    return 0


def profile_fingerprint(profile: dict[str, Any]) -> str:
    return json_fingerprint(profile)


def chapter_scope_numbers(scope: dict[str, Any]) -> list[int]:
    explicit = scope.get("chapters")
    if explicit is not None:
        return sorted({int(number) for number in explicit})
    start = scope.get("chapter_start")
    end = scope.get("chapter_end")
    if start is None or end is None:
        return []
    return list(range(int(start), int(end) + 1))


def cmd_upsert_aggregate(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    work = find_work(data, args.work)
    if work is None:
        raise SystemExit(f"work not found: {args.work}")
    profile = load_json(args.profile_file)
    unknown = set(profile) - {"scope", "metrics", "craft", "provenance", "notes"}
    if unknown:
        raise SystemExit("unknown aggregate profile fields: " + ", ".join(sorted(unknown)))
    craft = profile.get("craft")
    if not isinstance(craft, dict) or not craft:
        raise SystemExit("aggregate profile requires a non-empty craft object")
    unknown_craft = set(craft) - AGGREGATE_CRAFT_FIELDS
    if unknown_craft:
        raise SystemExit("unknown aggregate craft fields: " + ", ".join(sorted(unknown_craft)))
    missing_craft = AGGREGATE_CRAFT_FIELDS - set(craft)
    if missing_craft:
        raise SystemExit("missing aggregate craft fields: " + ", ".join(sorted(missing_craft)))
    if any(not craft.get(field) for field in AGGREGATE_CRAFT_FIELDS):
        raise SystemExit("aggregate craft fields must all be non-empty")
    scope = profile.get("scope") or {}
    scope_numbers = chapter_scope_numbers(scope)
    if not scope_numbers:
        raise SystemExit("aggregate profile scope requires chapters or chapter_start/chapter_end")
    if min(scope_numbers) < 1 or max(scope_numbers) > int(work.get("target_chapters") or 0):
        raise SystemExit("aggregate profile scope is outside the registered target")
    analyzed = {
        int(chapter["chapter_number"])
        for chapter in work.get("chapters", [])
        if chapter.get("status") == "analyzed" and analysis_is_complete(chapter.get("analysis"))
    }
    missing = [number for number in scope_numbers if number not in analyzed]
    if missing:
        preview = ", ".join(str(number) for number in missing[:20])
        raise SystemExit(f"aggregate scope includes unanalyzed chapters: {preview}")
    if forbidden_paths(profile):
        raise SystemExit("aggregate profile contains forbidden raw-text fields")
    canonical = {
        "scope": {
            **scope,
            "chapters": scope_numbers,
            "analyzed_chapter_count": len(scope_numbers),
        },
        "metrics": profile.get("metrics"),
        "craft": craft,
        "provenance": profile.get("provenance") or [],
        "notes": profile.get("notes") or [],
    }
    fingerprint = profile_fingerprint(canonical)
    revisions = work.setdefault("aggregate_revisions", [])
    existing = next(
        (revision for revision in revisions if revision.get("fingerprint") == fingerprint),
        None,
    )
    if existing is None:
        revision = {
            "revision_id": f"aggregate-{fingerprint[:16]}",
            "fingerprint": fingerprint,
            "created_at": args.created_at or date.today().isoformat(),
            **canonical,
        }
        revisions.append(revision)
    else:
        revision = existing
    work["aggregate_profile_ref"] = (
        f"user-corpus-research.json#work:{work['work_id']}:revision:{revision['revision_id']}"
    )
    work["aggregate_metrics"] = revision.get("metrics")
    work["aggregate_craft"] = revision.get("craft")
    work["aggregate_provenance"] = revision.get("provenance") or []
    refresh_work(work)
    data["updated_at"] = date.today().isoformat()
    if args.dry_run:
        print(json.dumps(revision, ensure_ascii=False, indent=2))
    else:
        atomic_write(args.database, data)
        action = "reused" if existing is not None else "appended"
        print(f"{action} {revision['revision_id']} for {work['work_id']}")
    return 0


def forbidden_paths(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if normalize(key) in {normalize(item) for item in FORBIDDEN_KEYS}:
                found.append(child_path)
            found.extend(forbidden_paths(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(forbidden_paths(child, f"{path}[{index}]"))
    return found


def validate(data: dict[str, Any], strict: bool) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    forbidden = forbidden_paths(data)
    if forbidden:
        errors.append("forbidden raw-text fields: " + ", ".join(forbidden[:10]))
    seen_work_ids: set[str] = set()
    for work in data.get("works", []):
        wid = work.get("work_id", "<missing>")
        if wid in seen_work_ids:
            errors.append(f"duplicate work id: {wid}")
        seen_work_ids.add(wid)
        if not work.get("title") or not work.get("identity", {}).get("author"):
            errors.append(f"{wid}: incomplete identity")
        numbers: set[int] = set()
        for chapter in work.get("chapters", []):
            number = int(chapter.get("chapter_number", 0))
            if number in numbers:
                errors.append(f"{wid}: duplicate chapter {number}")
            numbers.add(number)
            if chapter.get("status") == "analyzed":
                if strict and not analysis_is_complete(chapter.get("analysis")):
                    errors.append(f"{wid}: chapter {number} has incomplete analysis")
                if not chapter.get("excerpt_locator"):
                    errors.append(f"{wid}: chapter {number} lacks source locator")
                revisions = chapter.get("analysis_revisions", [])
                if strict and not revisions:
                    errors.append(f"{wid}: chapter {number} lacks preserved analysis revision")
                seen_chapter_revisions: set[str] = set()
                for revision in revisions:
                    revision_id = revision.get("revision_id")
                    if not revision_id or revision_id in seen_chapter_revisions:
                        errors.append(
                            f"{wid}: chapter {number} duplicate or missing revision id: {revision_id}"
                        )
                    seen_chapter_revisions.add(revision_id)
                    expected = json_fingerprint(
                        {field: revision.get(field) for field in CHAPTER_REVISION_FIELDS}
                    )
                    if revision.get("fingerprint") != expected:
                        errors.append(
                            f"{wid}: chapter {number} revision fingerprint mismatch: {revision_id}"
                        )
                    if strict and not analysis_is_complete(revision.get("analysis")):
                        errors.append(
                            f"{wid}: chapter {number} revision has incomplete analysis: {revision_id}"
                        )
                    if not revision.get("excerpt_locator"):
                        errors.append(
                            f"{wid}: chapter {number} revision lacks source locator: {revision_id}"
                        )
                active_revision_id = chapter.get("active_analysis_revision_id")
                active_revision = next(
                    (
                        revision
                        for revision in revisions
                        if revision.get("revision_id") == active_revision_id
                    ),
                    None,
                )
                if revisions and active_revision is None:
                    errors.append(
                        f"{wid}: chapter {number} active analysis revision does not resolve"
                    )
                if active_revision and chapter_revision_payload(chapter) != {
                    field: active_revision.get(field) for field in CHAPTER_REVISION_FIELDS
                }:
                    errors.append(
                        f"{wid}: chapter {number} active fields diverge from preserved revision"
                    )
        source_index = work.get("source_index", {})
        if int(source_index.get("indexed_chapter_count") or 0) < int(work.get("target_chapters") or 0):
            warnings.append(
                f"{wid}: source index covers {source_index.get('indexed_chapter_count', 0)}/"
                f"{work.get('target_chapters', 0)} chapters; repair boundaries before claiming full coverage"
            )
        replacements = sum(
            int(segment.get("decoding_replacements") or 0)
            for segment in source_index.get("segments", [])
        )
        if replacements:
            warnings.append(f"{wid}: source decoding produced {replacements} replacement characters")
        revisions = work.get("aggregate_revisions", [])
        seen_revisions: set[str] = set()
        for revision in revisions:
            revision_id = revision.get("revision_id")
            if not revision_id or revision_id in seen_revisions:
                errors.append(f"{wid}: duplicate or missing aggregate revision id: {revision_id}")
            seen_revisions.add(revision_id)
            expected = profile_fingerprint(
                {
                    key: revision.get(key)
                    for key in ("scope", "metrics", "craft", "provenance", "notes")
                }
            )
            if revision.get("fingerprint") != expected:
                errors.append(f"{wid}: aggregate revision fingerprint mismatch: {revision_id}")
            scope_numbers = chapter_scope_numbers(revision.get("scope") or {})
            if not scope_numbers:
                errors.append(f"{wid}: aggregate revision has empty scope: {revision_id}")
            unknown_craft = set((revision.get("craft") or {})) - AGGREGATE_CRAFT_FIELDS
            if unknown_craft:
                errors.append(
                    f"{wid}: aggregate revision has unknown craft fields: "
                    + ", ".join(sorted(unknown_craft))
                )
            missing_craft = AGGREGATE_CRAFT_FIELDS - set((revision.get("craft") or {}))
            if missing_craft:
                errors.append(
                    f"{wid}: aggregate revision lacks required craft fields: "
                    + ", ".join(sorted(missing_craft))
                )
            analyzed = {
                int(chapter.get("chapter_number", 0))
                for chapter in work.get("chapters", [])
                if chapter.get("status") == "analyzed"
                and analysis_is_complete(chapter.get("analysis"))
            }
            missing_scope = [number for number in scope_numbers if number not in analyzed]
            if missing_scope:
                errors.append(
                    f"{wid}: aggregate revision cites unanalyzed chapters: "
                    + ", ".join(str(number) for number in missing_scope[:20])
                )
        active_ref = work.get("aggregate_profile_ref")
        if active_ref and not any(
            revision.get("revision_id") and active_ref.endswith(revision["revision_id"])
            for revision in revisions
        ):
            errors.append(f"{wid}: aggregate profile ref does not resolve to a preserved revision")
        if active_ref:
            active = next(
                (
                    revision
                    for revision in revisions
                    if revision.get("revision_id") and active_ref.endswith(revision["revision_id"])
                ),
                None,
            )
            if active and (
                work.get("aggregate_metrics") != active.get("metrics")
                or work.get("aggregate_craft") != active.get("craft")
                or (work.get("aggregate_provenance") or []) != (active.get("provenance") or [])
            ):
                errors.append(f"{wid}: active aggregate fields diverge from preserved revision")
    return errors, warnings


def cmd_validate(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    errors, warnings = validate(data, args.strict)
    for warning in warnings:
        print(f"WARNING: {warning}")
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    print(f"VALID: {len(data.get('works', []))} user corpus works")
    return 0


def cmd_coverage(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    works = data.get("works", [])
    target = sum(int(work.get("target_chapters") or 0) for work in works)
    indexed = sum(int(work.get("source_index", {}).get("indexed_chapter_count") or 0) for work in works)
    analyzed = sum(
        chapter.get("status") == "analyzed"
        for work in works
        for chapter in work.get("chapters", [])
    )
    print(f"使用者語料作品／目標章／已索引／已分析：{len(works)}／{target}／{indexed}／{analyzed}")
    for work in works:
        summary = work.get("access_summary", {})
        print(
            f"{work['work_id']}\t{work['work_evidence_grade']}\t"
            f"indexed={work.get('source_index', {}).get('indexed_chapter_count', 0)}\t"
            f"analyzed={summary.get('analyzed', 0)}\t{work['title']}"
        )
    return 0


def cmd_work(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    work = find_work(data, args.work)
    if work is None:
        raise SystemExit(f"work not found: {args.work}")
    if args.chapter is not None:
        chapter = next(
            (item for item in work.get("chapters", []) if item.get("chapter_number") == args.chapter),
            None,
        )
        print(json.dumps(chapter, ensure_ascii=False, indent=2))
        return 0 if chapter else 2
    summary = {key: value for key, value in work.items() if key not in {"chapters", "source_index"}}
    summary["source_index_summary"] = {
        key: work.get("source_index", {}).get(key)
        for key in ("expected_chapter_count", "indexed_chapter_count", "high_confidence_boundary_count")
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    register = sub.add_parser("register", help="register or refresh a user-supplied corpus index")
    register.add_argument("--database", type=Path, default=DB_PATH)
    register.add_argument("--manifest", type=Path, required=True)
    register.add_argument("--title")
    register.add_argument("--author")
    register.add_argument("--alias", action="append")
    register.add_argument("--platform", default="qidian")
    register.add_argument("--source-id")
    register.add_argument("--official-url")
    register.add_argument("--expected-chapters", type=int)
    register.add_argument(
        "--source-basis",
        choices=["user_supplied_text", "publicly_accessible_fallback_text"],
    )
    register.add_argument("--analysis-source-url")
    register.add_argument("--storage-rights")

    upsert = sub.add_parser("upsert-chapter", help="store one derivative chapter analysis")
    upsert.add_argument("--database", type=Path, default=DB_PATH)
    upsert.add_argument("--work", required=True)
    upsert.add_argument("--chapter", type=int, required=True)
    upsert.add_argument("--catalog-title")
    upsert.add_argument("--source-locator")
    upsert.add_argument("--source-url")
    upsert.add_argument(
        "--access-basis",
        choices=["user_supplied_text", "publicly_accessible_fallback_text"],
    )
    upsert.add_argument("--storage-rights")
    upsert.add_argument("--accessed-at")
    upsert.add_argument("--revision-at")
    upsert.add_argument("--analysis-file", type=Path, required=True)
    upsert.add_argument("--strict", action="store_true")
    upsert.add_argument("--dry-run", action="store_true")

    migrate = sub.add_parser(
        "migrate-revisions",
        help="preserve current analyzed chapters as immutable baseline revisions",
    )
    migrate.add_argument("--database", type=Path, default=DB_PATH)
    migrate.add_argument("--dry-run", action="store_true")

    rhythm = sub.add_parser(
        "refresh-rhythm",
        help="recompute clean-text rhythm fields and preserve changes as immutable revisions",
    )
    rhythm.add_argument("--database", type=Path, default=DB_PATH)
    rhythm.add_argument("--work", required=True)
    rhythm.add_argument("--source-dir", type=Path, required=True)
    rhythm.add_argument("--chapter", type=int, action="append")
    rhythm.add_argument("--revision-at")
    rhythm.add_argument("--dry-run", action="store_true")

    storage = sub.add_parser(
        "migrate-storage",
        help="rewrite changed large works as bounded checksummed UTF-8 text carriers",
    )
    storage.add_argument("--database", type=Path, default=DB_PATH)

    aggregate = sub.add_parser(
        "upsert-aggregate",
        help="append a versioned derivative aggregate profile without erasing prior revisions",
    )
    aggregate.add_argument("--database", type=Path, default=DB_PATH)
    aggregate.add_argument("--work", required=True)
    aggregate.add_argument("--profile-file", type=Path, required=True)
    aggregate.add_argument("--created-at")
    aggregate.add_argument("--dry-run", action="store_true")

    validate_parser = sub.add_parser("validate", help="validate derivative research and raw-text exclusion")
    validate_parser.add_argument("--database", type=Path, default=DB_PATH)
    validate_parser.add_argument("--strict", action="store_true")

    coverage = sub.add_parser("coverage", help="show honest index and analysis coverage")
    coverage.add_argument("--database", type=Path, default=DB_PATH)

    work = sub.add_parser("work", help="show a corpus work or analyzed chapter")
    work.add_argument("--database", type=Path, default=DB_PATH)
    work.add_argument("work")
    work.add_argument("--chapter", type=int)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "register": cmd_register,
        "upsert-chapter": cmd_upsert_chapter,
        "migrate-revisions": cmd_migrate_revisions,
        "refresh-rhythm": cmd_refresh_rhythm,
        "migrate-storage": cmd_migrate_storage,
        "upsert-aggregate": cmd_upsert_aggregate,
        "validate": cmd_validate,
        "coverage": cmd_coverage,
        "work": cmd_work,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

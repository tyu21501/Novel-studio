#!/usr/bin/env python3
"""Audit every fiction-research layer without persisting supplied prose.

The existing database validators remain authoritative for their own schemas.
This command adds the missing cross-database checks: identity collisions,
analysis continuity, immutable revision coverage, aggregate-scope lag,
source-locator consistency, optional source hashes, and reproducible rhythm
metrics.  Source text is read only in memory and never included in the report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import chapter_research_db as ranking_db  # noqa: E402
import craft_system  # noqa: E402
import research_governance  # noqa: E402
import user_corpus_reader as corpus_reader  # noqa: E402
import user_corpus_research as corpus_db  # noqa: E402
from user_corpus_storage import load_database as load_corpus_database  # noqa: E402


RANKING_DB = ROOT / "references" / "chapter-research-database.json"
CORPUS_DB = ROOT / "references" / "user-corpus-research.json"
CRAFT_SYSTEM = ROOT / "references" / "internalized-craft-system.json"
GOVERNANCE = ROOT / "references" / "research-governance.json"
LOCATOR_RE = re.compile(r"\blines\s+(\d+)\s*[-–—]\s*(\d+)\b", re.IGNORECASE)
RANGE_RE = re.compile(r"(?:第\s*)?(\d+)\s*(?:至|到|[-–—])\s*(\d+)\s*章")
PROFILE_RANGE_RE = re.compile(r"(?:^|:)range:(\d+)-(\d+)(?:$|:)")
RHYTHM_RE = re.compile(
    r"(?P<paragraphs>\d+)段、(?P<characters>\d+)[個个]非空白字，"
    r"平均每段(?P<average>\d+(?:\.\d+)?)字；"
    r"短段約(?P<short>\d+(?:\.\d+)?)%，"
    r"長段約(?P<long>\d+(?:\.\d+)?)%，"
    r"[對对]話起段約(?P<dialogue>\d+(?:\.\d+)?)%"
)


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON document must be an object: {path}")
    return value


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def normalize(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def fingerprint(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def contiguous_ranges(numbers: list[int]) -> list[list[int]]:
    if not numbers:
        return []
    result: list[list[int]] = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number != previous + 1:
            result.append([start, previous])
            start = number
        previous = number
    result.append([start, previous])
    return result


def active_aggregate(work: dict[str, Any]) -> dict[str, Any] | None:
    reference = str(work.get("aggregate_profile_ref") or "")
    for revision in work.get("aggregate_revisions") or []:
        revision_id = revision.get("revision_id")
        if revision_id and reference.endswith(str(revision_id)):
            return revision
    return None


def aggregate_scope_numbers(work: dict[str, Any]) -> list[int]:
    revision = active_aggregate(work)
    if revision:
        return corpus_db.chapter_scope_numbers(revision.get("scope") or {})
    reference = str(work.get("aggregate_profile_ref") or "")
    match = PROFILE_RANGE_RE.search(reference)
    if match:
        start, end = map(int, match.groups())
        return list(range(start, end + 1))
    for item in work.get("aggregate_provenance") or []:
        if not isinstance(item, dict):
            continue
        match = RANGE_RE.search(str(item.get("range") or ""))
        if match:
            start, end = map(int, match.groups())
            return list(range(start, end + 1))
    return []


def analyzed_numbers(work: dict[str, Any]) -> list[int]:
    return sorted(
        int(chapter["chapter_number"])
        for chapter in work.get("chapters", [])
        if chapter.get("status") == "analyzed"
        and ranking_db.analysis_is_complete(chapter.get("analysis"))
    )


def audit_work(
    work: dict[str, Any],
    *,
    database: str,
    errors: list[str],
    warnings: list[str],
    analysis_fingerprints: dict[str, tuple[str, int]],
) -> dict[str, Any]:
    work_id = str(work.get("work_id") or "")
    title = str(work.get("title") or work_id)
    numbers = analyzed_numbers(work)
    ranges = contiguous_ranges(numbers)
    continuous_prefix = bool(numbers) and numbers == list(range(1, numbers[-1] + 1))
    revisions = 0
    for chapter in work.get("chapters", []):
        if chapter.get("status") != "analyzed":
            continue
        number = int(chapter.get("chapter_number") or 0)
        revisions += len(chapter.get("analysis_revisions") or [])
        analysis_hash = fingerprint(chapter.get("analysis"))
        previous = analysis_fingerprints.get(analysis_hash)
        if previous and previous != (work_id, number):
            errors.append(
                f"{database}:{work_id}: chapter {number} duplicates the complete analysis "
                f"of {previous[0]} chapter {previous[1]}"
            )
        analysis_fingerprints[analysis_hash] = (work_id, number)

    scope = aggregate_scope_numbers(work)
    aggregate_lag = sorted(set(numbers) - set(scope)) if scope else []
    if numbers and not continuous_prefix:
        missing = len(set(range(1, numbers[-1] + 1)) - set(numbers))
        warnings.append(
            f"{database}:{work_id}: {len(numbers)} analyzed chapters are sparse through "
            f"chapter {numbers[-1]} ({missing} internal gaps); do not describe them as a "
            "continuous chapter range"
        )
    if numbers and len(numbers) >= int(work.get("target_chapters") or 0):
        if not work.get("aggregate_craft"):
            errors.append(
                f"{database}:{work_id}: completed chapter target lacks an aggregate craft profile"
            )
    if work.get("aggregate_profile_ref") and "#work:" in str(work["aggregate_profile_ref"]):
        if f"#work:{work_id}:" not in str(work["aggregate_profile_ref"]):
            errors.append(
                f"{database}:{work_id}: aggregate profile reference points to another work"
            )
    if work.get("aggregate_craft") and not scope and numbers:
        warnings.append(
            f"{database}:{work_id}: aggregate craft exists but its chapter scope is not "
            "machine-readable"
        )
    if aggregate_lag:
        warnings.append(
            f"{database}:{work_id}: active aggregate covers {len(scope)} analyzed chapters "
            f"while {len(numbers)} chapter analyses exist; {len(aggregate_lag)} analyses "
            "remain outside the active aggregate"
        )

    return {
        "database": database,
        "work_id": work_id,
        "title": title,
        "identity_status": work.get("identity", {}).get("identity_status"),
        "evidence_grade": work.get("work_evidence_grade"),
        "analyzed_chapters": len(numbers),
        "analyzed_ranges": ranges,
        "continuous_from_chapter_1": continuous_prefix,
        "highest_analyzed_chapter": numbers[-1] if numbers else 0,
        "analysis_revision_count": revisions,
        "active_aggregate_chapters": len(scope),
        "aggregate_lag_chapters": len(aggregate_lag),
    }


def source_path(label: str, source_dirs: list[Path]) -> Path | None:
    for directory in source_dirs:
        candidate = directory / label
        if candidate.is_file():
            return candidate
    return None


def parse_rhythm(value: Any) -> dict[str, float] | None:
    match = RHYTHM_RE.search(str(value or ""))
    if not match:
        return None
    return {
        "paragraphs": float(match.group("paragraphs")),
        "characters_nonspace": float(match.group("characters")),
        "average_characters_per_paragraph": float(match.group("average")),
        "short_paragraph_percent": float(match.group("short")),
        "long_paragraph_percent": float(match.group("long")),
        "dialogue_lead_percent": float(match.group("dialogue")),
    }


def rhythm_matches(stored: dict[str, float], measured: dict[str, Any]) -> bool:
    expected = {
        "paragraphs": float(measured["paragraphs"]),
        "characters_nonspace": float(measured["characters_nonspace"]),
        "average_characters_per_paragraph": float(
            measured["average_characters_per_paragraph"]
        ),
        "short_paragraph_percent": round(
            float(measured["short_paragraph_ratio_le_10"]) * 100, 1
        ),
        "long_paragraph_percent": round(
            float(measured["long_paragraph_ratio_ge_60"]) * 100, 1
        ),
        "dialogue_lead_percent": round(
            float(measured["dialogue_lead_ratio"]) * 100, 1
        ),
    }
    return all(abs(stored[key] - expected[key]) <= 0.05 for key in expected)


def audit_source_index(
    work: dict[str, Any],
    *,
    source_dirs: list[Path],
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any]:
    work_id = str(work.get("work_id") or "")
    index = work.get("source_index") or {}
    locators = index.get("chapters") or []
    numbers = [int(item.get("chapter_number") or 0) for item in locators]
    if numbers != sorted(numbers) or len(numbers) != len(set(numbers)):
        errors.append(f"corpus:{work_id}: source-index chapter numbers are not unique and sorted")
    if int(index.get("indexed_chapter_count") or 0) != len(locators):
        errors.append(f"corpus:{work_id}: indexed chapter count does not match locators")
    high = sum(item.get("boundary_confidence") == "high" for item in locators)
    if int(index.get("high_confidence_boundary_count") or 0) != high:
        errors.append(f"corpus:{work_id}: high-confidence boundary count mismatch")

    segment_by_label = {
        str(segment.get("source_label") or ""): segment
        for segment in index.get("segments") or []
    }
    locator_by_number = {
        int(locator.get("chapter_number") or 0): locator for locator in locators
    }
    for locator in locators:
        number = int(locator.get("chapter_number") or 0)
        label = str(locator.get("source_label") or "")
        start = int(locator.get("line_start") or 0)
        end = int(locator.get("line_end") or 0)
        if label not in segment_by_label:
            errors.append(
                f"corpus:{work_id}: chapter {number} cites missing source segment {label!r}"
            )
        if start < 1 or end < start:
            errors.append(
                f"corpus:{work_id}: chapter {number} has invalid line range {start}-{end}"
            )
        section_type = locator.get("source_section_type")
        if section_type not in {None, "部", "卷", "集"}:
            errors.append(
                f"corpus:{work_id}: chapter {number} has invalid source section type "
                f"{section_type!r}"
            )

    analyzed = [
        chapter
        for chapter in work.get("chapters", [])
        if chapter.get("status") == "analyzed"
    ]
    for chapter in analyzed:
        number = int(chapter.get("chapter_number") or 0)
        locator = locator_by_number.get(number)
        if locator is None:
            errors.append(
                f"corpus:{work_id}: analyzed chapter {number} has no source-index locator"
            )
            continue
        if normalize(chapter.get("catalog_title")) != normalize(locator.get("title")):
            errors.append(
                f"corpus:{work_id}: chapter {number} analysis/index title mismatch"
            )
        match = LOCATOR_RE.search(str(chapter.get("excerpt_locator") or ""))
        expected = (int(locator.get("line_start") or 0), int(locator.get("line_end") or 0))
        if not match or tuple(map(int, match.groups())) != expected:
            errors.append(
                f"corpus:{work_id}: chapter {number} excerpt locator diverges from source index"
            )

    source_rows = []
    measured_chapters = 0
    parsed_rhythm_chapters = 0
    for label, segment in segment_by_label.items():
        path = source_path(label, source_dirs) if source_dirs else None
        row = {
            "source_label": label,
            "available": bool(path),
            "hash_verified": False,
            "line_count_verified": False,
            "rhythm_chapters_verified": 0,
        }
        if path is None:
            if source_dirs:
                warnings.append(
                    f"corpus:{work_id}: source file {label!r} was not found in supplied directories"
                )
            source_rows.append(row)
            continue
        payload = path.read_bytes()
        actual_hash = hashlib.sha256(payload).hexdigest()
        if actual_hash != segment.get("sha256"):
            errors.append(f"corpus:{work_id}: source hash mismatch for {label}")
            source_rows.append(row)
            continue
        row["hash_verified"] = True
        if int(segment.get("byte_count") or 0) != len(payload):
            errors.append(f"corpus:{work_id}: source byte count mismatch for {label}")
        encoding = str(segment.get("encoding") or "utf-8")
        decoded = payload.decode(encoding, errors="replace")
        lines = decoded.splitlines()
        if int(segment.get("line_count") or 0) != len(lines):
            errors.append(f"corpus:{work_id}: source line count mismatch for {label}")
        else:
            row["line_count_verified"] = True
        replacements = decoded.count("\ufffd")
        if replacements != int(segment.get("decoding_replacements") or 0):
            errors.append(
                f"corpus:{work_id}: decoding replacement count mismatch for {label}"
            )
        for chapter in analyzed:
            number = int(chapter.get("chapter_number") or 0)
            locator = locator_by_number.get(number)
            if not locator or locator.get("source_label") != label:
                continue
            start = int(locator["line_start"])
            end = int(locator["line_end"])
            body = corpus_reader.clean_lines(lines[start - 1 : end])
            measured = corpus_reader.metrics(body)
            measured_chapters += 1
            stored = parse_rhythm(
                (chapter.get("analysis") or {}).get("paragraph_line_rhythm")
            )
            if stored is None:
                warnings.append(
                    f"corpus:{work_id}: chapter {number} rhythm field is not machine-parseable"
                )
                continue
            parsed_rhythm_chapters += 1
            if not rhythm_matches(stored, measured):
                errors.append(
                    f"corpus:{work_id}: chapter {number} rhythm metrics do not reproduce "
                    "from the indexed source"
                )
                continue
            row["rhythm_chapters_verified"] += 1
        source_rows.append(row)
    return {
        "work_id": work_id,
        "indexed_chapters": len(locators),
        "high_confidence_boundaries": high,
        "analyzed_locator_checks": len(analyzed),
        "source_segments": source_rows,
        "measured_chapters": measured_chapters,
        "machine_parseable_rhythm_chapters": parsed_rhythm_chapters,
    }


def build_report(
    ranking_path: Path,
    corpus_path: Path,
    craft_path: Path,
    *,
    source_dirs: list[Path],
    strict: bool,
    governance_path: Path = GOVERNANCE,
) -> dict[str, Any]:
    ranking = read_json(ranking_path)
    corpus = load_corpus_database(corpus_path)
    merged = craft_system.learning.load_research_data(ranking_path, corpus_path)
    errors: list[str] = []
    warnings: list[str] = []

    ranking_errors, ranking_warnings = ranking_db.validate(ranking, strict=strict)
    corpus_errors, corpus_warnings = corpus_db.validate(corpus, strict=strict)
    errors.extend(f"ranking-validator: {item}" for item in ranking_errors)
    errors.extend(f"corpus-validator: {item}" for item in corpus_errors)
    warnings.extend(
        f"ranking-validator: {item}"
        for item in ranking_warnings
        if "provisional identity" not in item
    )
    warnings.extend(f"corpus-validator: {item}" for item in corpus_warnings)

    identities: dict[tuple[str, str], tuple[str, str, str]] = {}
    title_author: dict[tuple[str, str], tuple[str, str]] = {}
    work_rows = []
    analysis_fingerprints: dict[str, tuple[str, int]] = {}
    databases = (("ranking", ranking), ("corpus", corpus))
    for database, data in databases:
        for work in data.get("works", []):
            identity = work.get("identity") or {}
            platform = str(identity.get("platform") or "")
            source_id = str(identity.get("source_work_id") or "")
            work_id = str(work.get("work_id") or "")
            if platform and source_id:
                key = (platform, source_id)
                previous = identities.get(key)
                current = (database, work_id, normalize(work.get("title")))
                if previous and previous != current:
                    if previous[2] != current[2]:
                        errors.append(
                            f"cross-database identity collision for {platform}:{source_id}"
                        )
                    else:
                        warnings.append(
                            f"cross-database duplicate research identity for {platform}:{source_id}"
                        )
                identities[key] = current
            author = normalize(identity.get("author"))
            normalized_title = normalize(work.get("title"))
            if normalized_title and author:
                key = (normalized_title, author)
                previous = title_author.get(key)
                if previous and previous != (database, work_id):
                    warnings.append(
                        f"possible cross-database duplicate title/author: {work.get('title')}"
                    )
                title_author[key] = (database, work_id)
            work_rows.append(
                audit_work(
                    work,
                    database=database,
                    errors=errors,
                    warnings=warnings,
                    analysis_fingerprints=analysis_fingerprints,
                )
            )

    source_rows = [
        audit_source_index(
            work,
            source_dirs=source_dirs,
            errors=errors,
            warnings=warnings,
        )
        for work in corpus.get("works", [])
    ]

    governance_status: dict[str, Any] = {"available": governance_path.is_file()}
    governance: dict[str, Any] | None = None
    if governance_path.is_file():
        governance = read_json(governance_path)
        governance_errors = research_governance.validate_governance(
            governance,
            merged,
        )
        errors.extend(
            f"governance-validator: {item}" for item in governance_errors
        )
        governance_status.update(
            {
                "database_records": governance.get("summary", {}).get(
                    "database_records", 0
                ),
                "normalized_titles": governance.get("summary", {}).get(
                    "normalized_titles", 0
                ),
                "governance_complete": governance.get(
                    "governance_complete", False
                ),
                "valid": not governance_errors,
            }
        )
    else:
        errors.append("governance-validator: all-work governance registry is missing")
        governance_status["valid"] = False

    compiled_status: dict[str, Any] = {"available": craft_path.is_file()}
    if craft_path.is_file():
        compiled = craft_system.load_json(craft_path)
        compiled_errors = craft_system.validate_system(
            compiled,
            merged,
            governance=governance,
        )
        errors.extend(f"craft-validator: {item}" for item in compiled_errors)
        compiled_status.update(
            {
                "modules": len(compiled.get("modules") or []),
                "eligible_works": compiled.get("database_snapshot", {}).get(
                    "eligible_learning_works", 0
                ),
                "analyzed_chapters": compiled.get("database_snapshot", {}).get(
                    "analyzed_chapters", 0
                ),
                "valid": not compiled_errors,
            }
        )

    identity_counts = Counter(
        row.get("identity_status") or "missing" for row in work_rows
    )
    scope_counts = Counter()
    for row in work_rows:
        if row["analyzed_chapters"]:
            scope_counts["chapter_analysis"] += 1
        elif row["active_aggregate_chapters"]:
            scope_counts["aggregate_profile"] += 1
        else:
            scope_counts["catalog_or_ranking_only"] += 1
    analyzed_total = sum(row["analyzed_chapters"] for row in work_rows)
    revision_total = sum(row["analysis_revision_count"] for row in work_rows)
    source_metric_total = sum(row["measured_chapters"] for row in source_rows)
    return {
        "schema_version": "1.1",
        "report_type": "fiction_research_integrity_audit",
        "generated_at": date.today().isoformat(),
        "strict": strict,
        "status": "valid" if not errors else "invalid",
        "summary": {
            "ranking_works": len(ranking.get("works") or []),
            "user_corpus_works": len(corpus.get("works") or []),
            "analyzed_chapters": analyzed_total,
            "analysis_revisions": revision_total,
            "identity_status_counts": dict(sorted(identity_counts.items())),
            "research_scope_counts": dict(sorted(scope_counts.items())),
            "source_metric_chapters_reproduced": source_metric_total,
            "errors": len(errors),
            "warnings": len(dict.fromkeys(warnings)),
        },
        "research_governance": governance_status,
        "compiled_craft_system": compiled_status,
        "works": work_rows,
        "source_indexes": source_rows,
        "errors": sorted(dict.fromkeys(errors)),
        "warnings": sorted(dict.fromkeys(warnings)),
        "raw_text_stored": False,
    }


def render_text(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"{report['status'].upper()}: fiction research integrity",
        (
            "works={ranking_works}+{user_corpus_works} analyzed={analyzed_chapters} "
            "revisions={analysis_revisions} source_metrics={source_metric_chapters_reproduced}"
        ).format(**summary),
        (
            f"errors={summary['errors']} warnings={summary['warnings']} "
            f"scopes={json.dumps(summary['research_scope_counts'], ensure_ascii=False, sort_keys=True)}"
        ),
    ]
    for item in report["errors"]:
        lines.append(f"ERROR: {item}")
    for item in report["warnings"]:
        lines.append(f"WARNING: {item}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=RANKING_DB)
    parser.add_argument("--corpus-database", type=Path, default=CORPUS_DB)
    parser.add_argument("--craft-system", type=Path, default=CRAFT_SYSTEM)
    parser.add_argument("--research-governance", type=Path, default=GOVERNANCE)
    parser.add_argument("--source-dir", type=Path, action="append", default=[])
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true", dest="json_stdout")
    parser.add_argument("--output", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    report = build_report(
        args.database,
        args.corpus_database,
        args.craft_system,
        source_dirs=args.source_dir,
        strict=args.strict,
        governance_path=args.research_governance,
    )
    if args.output:
        atomic_write_json(args.output, report)
    if args.json_stdout:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_text(report))
    return 0 if report["status"] == "valid" else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Index authorized long-form fiction sources without storing chapter prose.

The output contains identity, source-file hashes, chapter headings, line ranges,
and parse anomalies only. It is safe to use as a locator manifest for derivative
research; it is not a replacement copy of the supplied work.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any


HEADING_RE = re.compile(
    r"^\s*(?:正文\s*)?第([0-9零〇一二兩两三四五六七八九十百千]+)章\s*(.*?)\s*$"
)
COMBINED_SECTION_HEADING_RE = re.compile(
    r"^\s*第([0-9零〇一二兩两三四五六七八九十百千]+)([部卷集])"
    r"(?:\s+(.*?))?\s+第([0-9零〇一二兩两三四五六七八九十百千]+)章"
    r"\s*(.*?)\s*$"
)
COMBINED_SECTION_MISSING_ZHANG_RE = re.compile(
    r"^\s*第([0-9零〇一二兩两三四五六七八九十百千]+)([部卷集])"
    r"(?:\s+(.*?))?\s+第([0-9零〇一二兩两三四五六七八九十百千]+)"
    r"\s+(.+?)\s*$"
)
SECTION_RE = re.compile(
    r"^\s*第([0-9零〇一二兩两三四五六七八九十百千]+)部\s*(.*?)\s*$"
)
VOLUME_RE = re.compile(
    r"^\s*第([0-9零〇一二兩两三四五六七八九十百千]+)卷\s*(.*?)\s*$"
)
COLLECTION_RE = re.compile(
    r"^\s*第([0-9零〇一二兩两三四五六七八九十百千]+)集\s*(.*?)\s*$"
)
REPAIRED_DI_HEADING_RE = re.compile(
    r"^\s*正文\s*地([0-9零〇一二兩两三四五六七八九十百千]+)章\s*(.*?)\s*$"
)
REPAIRED_MISSING_ZHANG_HEADING_RE = re.compile(
    r"^\s*正文\s*第([0-9零〇一二兩两三四五六七八九十百千]+)\s+(.+?)\s*$"
)
RANGE_RE = re.compile(r"(?<!\d)(\d{1,4})-(\d{1,4})(?!\d)")
DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "兩": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
UNITS = {"十": 10, "百": 100, "千": 1000}


def chinese_number(value: str) -> int:
    if value.isdigit():
        return int(value)
    total = 0
    current = 0
    for character in value:
        if character in DIGITS:
            current = DIGITS[character]
        elif character in UNITS:
            total += (current or 1) * UNITS[character]
            current = 0
        else:
            raise ValueError(f"unsupported numeral: {value}")
    return total + current


def infer_range(path: Path) -> tuple[int, int]:
    match = RANGE_RE.search(path.name)
    if not match:
        raise ValueError(
            f"cannot infer expected chapter range from {path.name}; "
            "use filenames containing START-END"
        )
    start, end = map(int, match.groups())
    if start <= 0 or end < start:
        raise ValueError(f"invalid range in {path.name}: {start}-{end}")
    return start, end


def parse_expected_range(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,4})-(\d{1,4})\s*", value)
    if not match:
        raise ValueError(f"invalid expected range: {value}; use START-END")
    start, end = map(int, match.groups())
    if start <= 0 or end < start:
        raise ValueError(f"invalid expected range: {value}")
    return start, end


def longest_increasing_headings(
    headings: list[dict[str, Any]], start: int, end: int
) -> list[dict[str, Any]]:
    candidates = [item for item in headings if start <= item["chapter_number"] <= end]
    if not candidates:
        return []
    tails: list[int] = []
    tail_indices: list[int] = []
    parents = [-1] * len(candidates)
    for index, item in enumerate(candidates):
        number = item["chapter_number"]
        position = bisect.bisect_left(tails, number)
        if position == len(tails):
            tails.append(number)
            tail_indices.append(index)
        else:
            tails[position] = number
            tail_indices[position] = index
        if position:
            parents[index] = tail_indices[position - 1]
    cursor = tail_indices[-1]
    selected: list[dict[str, Any]] = []
    while cursor >= 0:
        selected.append(candidates[cursor])
        cursor = parents[cursor]
    selected.reverse()
    return selected


def scan_source(
    path: Path,
    encoding: str,
    numbering_mode: str = "declared",
    expected_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    expected_start, expected_end = expected_range or infer_range(path)
    raw = path.read_bytes()
    decoded = raw.decode(encoding, errors="replace")
    lines = decoded.splitlines()
    observed: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    for line_number, line in enumerate(lines, 1):
        combined_match = COMBINED_SECTION_HEADING_RE.match(line)
        combined_heading_repair = None
        if not combined_match:
            combined_match = COMBINED_SECTION_MISSING_ZHANG_RE.match(line)
            if combined_match:
                combined_heading_repair = "補章字"
        if combined_match:
            try:
                section_number = chinese_number(combined_match.group(1))
                number = chinese_number(combined_match.group(4))
            except ValueError:
                continue
            current_section = {
                "number": section_number,
                "type": combined_match.group(2),
                "title": (combined_match.group(3) or "").strip() or None,
                "line": line_number,
            }
            heading = {
                "line": line_number,
                "chapter_number": number,
                "title": combined_match.group(5).strip() or None,
                "source_section_number": current_section["number"],
                "source_section_type": current_section["type"],
                "source_section_title": current_section["title"],
            }
            if combined_heading_repair:
                heading["heading_repair"] = combined_heading_repair
            observed.append(heading)
            continue
        section_match = SECTION_RE.match(line)
        section_type = "部"
        if not section_match:
            section_match = VOLUME_RE.match(line)
            section_type = "卷"
        if not section_match:
            section_match = COLLECTION_RE.match(line)
            section_type = "集"
        if section_match:
            try:
                section_number = chinese_number(section_match.group(1))
            except ValueError:
                section_number = None
            current_section = {
                "number": section_number,
                "type": section_type,
                "title": section_match.group(2).strip() or None,
                "line": line_number,
            }
            continue
        match = HEADING_RE.match(line)
        heading_repair = None
        if not match:
            match = REPAIRED_DI_HEADING_RE.match(line)
            if match:
                heading_repair = "正文地→正文第"
            else:
                match = REPAIRED_MISSING_ZHANG_HEADING_RE.match(line)
                if not match:
                    continue
                heading_repair = "補章字"
        try:
            number = chinese_number(match.group(1))
        except ValueError:
            continue
        heading = {
            "line": line_number,
            "chapter_number": number,
            "title": match.group(2).strip() or None,
        }
        if current_section:
            heading["source_section_number"] = current_section["number"]
            heading["source_section_type"] = current_section["type"]
            heading["source_section_title"] = current_section["title"]
        if heading_repair:
            heading["heading_repair"] = heading_repair
        observed.append(heading)

    deduplicated: list[dict[str, Any]] = []
    adjacent_duplicates: list[dict[str, Any]] = []
    for item in observed:
        if (
            deduplicated
            and item["chapter_number"] == deduplicated[-1]["chapter_number"]
            and item["line"] - deduplicated[-1]["line"] <= 2
        ):
            adjacent_duplicates.append(item)
            continue
        deduplicated.append(item)

    if numbering_mode == "occurrence":
        expected_count = expected_end - expected_start + 1
        selected = []
        for index, item in enumerate(deduplicated[:expected_count], expected_start):
            selected.append(
                {
                    **item,
                    "source_chapter_number": item["chapter_number"],
                    "chapter_number": index,
                }
            )
        overflow = deduplicated[expected_count:]
    elif numbering_mode == "declared":
        selected = longest_increasing_headings(deduplicated, expected_start, expected_end)
        overflow = []
    else:
        raise ValueError(f"unsupported numbering mode: {numbering_mode}")
    selected_lines = {item["line"] for item in selected}
    excluded = [item for item in deduplicated if item["line"] not in selected_lines]
    selected_numbers = {item["chapter_number"] for item in selected}
    missing = [
        number
        for number in range(expected_start, expected_end + 1)
        if number not in selected_numbers
    ]
    chapters: list[dict[str, Any]] = []
    for index, item in enumerate(selected):
        next_item = selected[index + 1] if index + 1 < len(selected) else None
        # The selected range may intentionally stop before the source file does.
        # Keep the first real heading after the range as a boundary sentinel so
        # the final selected chapter does not absorb the rest of the book.
        boundary_item = next_item or next(
            (
                candidate
                for candidate in deduplicated
                if candidate["line"] > item["line"]
            ),
            None,
        )
        if next_item is not None:
            confidence = (
                "high"
                if next_item["chapter_number"] == item["chapter_number"] + 1
                else "low"
            )
        elif boundary_item is not None and numbering_mode == "occurrence":
            confidence = "high"
        elif boundary_item is not None:
            confidence = (
                "high"
                if boundary_item["chapter_number"] == item["chapter_number"] + 1
                else "low"
            )
        else:
            confidence = (
                "high" if item["chapter_number"] == expected_end else "low"
            )
        chapter = {
            "chapter_number": item["chapter_number"],
            "title": item["title"],
            "source_label": path.name,
            "line_start": item["line"],
            "line_end": (
                boundary_item["line"] - 1 if boundary_item is not None else len(lines)
            ),
            "boundary_confidence": confidence,
        }
        if item.get("source_chapter_number") is not None:
            chapter["source_chapter_number"] = item["source_chapter_number"]
        if item.get("source_section_number") is not None:
            chapter["source_section_number"] = item["source_section_number"]
        if item.get("source_section_type"):
            chapter["source_section_type"] = item["source_section_type"]
        if item.get("source_section_title"):
            chapter["source_section_title"] = item["source_section_title"]
        if item.get("heading_repair"):
            chapter["heading_repair"] = item["heading_repair"]
        chapters.append(chapter)
    return {
        "source_label": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "byte_count": len(raw),
        "line_count": len(lines),
        "encoding": encoding,
        "numbering_mode": numbering_mode,
        "decoding_replacements": decoded.count("\ufffd"),
        "expected_start": expected_start,
        "expected_end": expected_end,
        "observed_heading_count": len(observed),
        "adjacent_duplicate_heading_count": len(adjacent_duplicates),
        "selected_heading_count": len(selected),
        "missing_chapter_numbers": missing,
        "excluded_headings": excluded,
        "overflow_heading_count": len(overflow),
        "chapters": chapters,
    }


def build_manifest(args: argparse.Namespace) -> dict[str, Any]:
    expected_range = None
    if args.expected_range:
        if len(args.source) != 1:
            raise ValueError("--expected-range currently requires exactly one --source")
        expected_range = parse_expected_range(args.expected_range)
    segments = [
        scan_source(
            path.resolve(),
            args.encoding,
            numbering_mode=args.numbering,
            expected_range=expected_range,
        )
        for path in args.source
    ]
    chapters = [chapter for segment in segments for chapter in segment["chapters"]]
    chapters.sort(key=lambda item: (item["chapter_number"], item["source_label"], item["line_start"]))
    expected_total = sum(segment["expected_end"] - segment["expected_start"] + 1 for segment in segments)
    return {
        "schema_version": "1.0",
        "manifest_type": "fiction_locator_index",
        "generated_at": date.today().isoformat(),
        "identity": {
            "title": args.title,
            "author": args.author,
            "official_url": args.official_url,
            "official_source_id": args.official_source_id,
        },
        "policy": {
            "contains_raw_chapter_text": False,
            "persistent_storage": "derivative_index_only",
            "source_basis": args.source_basis,
            "analysis_source_url": args.analysis_source_url,
            "storage_rights": args.storage_rights,
        },
        "numbering_mode": args.numbering,
        "expected_chapter_count": expected_total,
        "indexed_chapter_count": len({item["chapter_number"] for item in chapters}),
        "high_confidence_boundary_count": sum(
            item["boundary_confidence"] == "high" for item in chapters
        ),
        "segments": segments,
        "chapters": chapters,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--author", required=True)
    parser.add_argument("--official-url")
    parser.add_argument("--official-source-id")
    parser.add_argument(
        "--source-basis",
        choices=["user_supplied_text", "publicly_accessible_fallback_text"],
        default="user_supplied_text",
        help="how the analyzed chapter body was lawfully accessed",
    )
    parser.add_argument(
        "--analysis-source-url",
        help="public page used for chapter-body analysis, when distinct from the official URL",
    )
    parser.add_argument(
        "--storage-rights",
        default="derivative_analysis_only",
        help="persistent-storage boundary for downstream research",
    )
    parser.add_argument("--encoding", default="utf-8")
    parser.add_argument(
        "--numbering",
        choices=["declared", "occurrence"],
        default="declared",
        help="use declared chapter numbers or assign global numbers by heading occurrence",
    )
    parser.add_argument(
        "--expected-range",
        help="override filename range inference for a single source, using START-END",
    )
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    manifest = build_manifest(args)
    content = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(content, encoding="utf-8")
        print(f"indexed {manifest['indexed_chapter_count']}/{manifest['expected_chapter_count']} chapters")
        print(f"wrote {args.output}")
    else:
        print(content, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

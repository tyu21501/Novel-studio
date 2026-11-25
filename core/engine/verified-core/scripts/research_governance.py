#!/usr/bin/env python3
"""Build and validate all-work identity, evidence, and research-priority governance."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import novel_learning as learning


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_JSON = ROOT / "references" / "research-governance.json"
OUTPUT_MARKDOWN = ROOT / "references" / "research-governance.md"


def canonical_json_fingerprint(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def continuous_windows(numbers: list[int]) -> list[dict[str, int]]:
    if not numbers:
        return []
    result = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number != previous + 1:
            result.append({"start": start, "end": previous})
            start = number
        previous = number
    result.append({"start": start, "end": previous})
    return result


def missing_windows(numbers: list[int], start: int, end: int) -> list[dict[str, int]]:
    if start <= 0 or end < start:
        return []
    present = set(numbers)
    return continuous_windows(
        [number for number in range(start, end + 1) if number not in present]
    )


def active_aggregate_state(
    work: dict[str, Any],
    analyzed: list[int],
) -> dict[str, Any]:
    revisions = work.get("aggregate_revisions") or []
    active_ref = str(work.get("aggregate_profile_ref") or "")
    active_revision = next(
        (
            revision
            for revision in revisions
            if revision.get("revision_id")
            and active_ref.endswith(str(revision["revision_id"]))
        ),
        None,
    )
    scope_numbers: list[int] = []
    if active_revision:
        scope = active_revision.get("scope") or {}
        scope_numbers = sorted(
            {
                int(number)
                for number in scope.get("chapters") or []
                if int(number) > 0
            }
        )
        if not scope_numbers:
            start = int(scope.get("chapter_start") or 0)
            end = int(scope.get("chapter_end") or 0)
            if start > 0 and end >= start:
                scope_numbers = list(range(start, end + 1))
    if not scope_numbers and active_ref:
        match = re.search(r"range:(\d+)-(\d+)", active_ref)
        if match:
            start, end = (int(value) for value in match.groups())
            scope_numbers = list(range(start, end + 1))
    if not scope_numbers and work.get("aggregate_craft"):
        metrics = work.get("aggregate_metrics") or {}
        count = int(
            metrics.get("analyzed_chapters")
            or metrics.get("chapter_count")
            or 0
        )
        if count > 0:
            scope_numbers = analyzed[:count]

    analyzed_set = set(analyzed)
    scope_set = set(scope_numbers)
    has_aggregate = bool(work.get("aggregate_craft") or revisions or active_ref)
    if not has_aggregate:
        status = "absent"
    elif not scope_numbers:
        status = "scope_unknown"
    else:
        status = "lagging" if analyzed_set - scope_set else "current"
    lagging = (
        sorted(analyzed_set - scope_set)
        if status in {"lagging", "current"}
        else []
    )
    if status == "scope_unknown":
        scope_unknown_analyzed_chapter_count = len(analyzed)
    else:
        scope_unknown_analyzed_chapter_count = 0
    return {
        "status": status,
        "active_ref": active_ref or None,
        "revision_count": len(revisions),
        "active_scope_chapter_count": len(scope_numbers),
        "active_scope_windows": continuous_windows(scope_numbers),
        "lagging_analyzed_chapter_count": len(lagging),
        "lagging_analyzed_windows": continuous_windows(lagging),
        "scope_unknown_analyzed_chapter_count": (
            scope_unknown_analyzed_chapter_count
        ),
    }


def source_index_state(work: dict[str, Any]) -> dict[str, Any]:
    source_index = work.get("source_index") or {}
    chapters = source_index.get("chapters") or []
    segments = source_index.get("segments") or []
    indexed = int(source_index.get("indexed_chapter_count") or 0)
    expected = int(
        source_index.get("expected_chapter_count")
        or work.get("target_chapters")
        or 0
    )
    return {
        "available": bool(source_index),
        "expected_chapter_count": expected,
        "indexed_chapter_count": indexed,
        "unindexed_target_count": max(expected - indexed, 0),
        "high_confidence_boundary_count": int(
            source_index.get("high_confidence_boundary_count") or 0
        ),
        "heading_repair_count": sum(
            bool(chapter.get("heading_repair")) for chapter in chapters
        ),
        "decoding_replacement_count": sum(
            int(segment.get("decoding_replacements") or 0)
            for segment in segments
        ),
        "segment_count": len(segments),
    }


def coverage_shape(
    analyzed: list[int],
    target_chapters: int,
) -> str:
    windows = continuous_windows(analyzed)
    if not analyzed:
        return "none"
    if len(analyzed) == 1:
        return "single_chapter"
    if analyzed == list(range(1, target_chapters + 1)):
        return "complete_contiguous"
    if len(windows) == 1 and windows[0]["start"] == 1:
        return "contiguous_prefix"
    if len(windows) == 1:
        return "contiguous_window"
    return "sparse"


def evidence_state(work: dict[str, Any]) -> dict[str, Any]:
    scope = learning.learning_scope(work)
    analyzed = sorted(set(scope["analyzed_chapters"]))
    statuses = Counter(
        chapter.get("status", "pending")
        for chapter in work.get("chapters", [])
    )
    if analyzed:
        state = "chapter_analyzed"
    elif scope["scope"] == "aggregate_profile":
        state = "partial_or_aggregate_research"
    elif any(statuses[key] for key in ("full_text_read", "partial_preview", "catalog_only")):
        state = "catalog_or_access_only"
    else:
        state = "unanalyzed_ranking_only"
    if len(analyzed) == 1:
        coverage_label = "single_chapter_pilot"
    elif len(analyzed) > 1:
        coverage_label = "multi_chapter_sample"
    elif scope["scope"] == "aggregate_profile":
        coverage_label = "aggregate_only"
    else:
        coverage_label = "no_chapter_analysis"
    target_chapters = int(work.get("target_chapters") or 0)
    analyzed_records = [
        chapter
        for chapter in work.get("chapters", [])
        if chapter.get("status") == "analyzed" and chapter.get("analysis")
    ]
    exact_source_chapters = sum(
        bool(chapter.get("excerpt_locator"))
        or bool(chapter.get("source_url") and chapter.get("accessed_at"))
        for chapter in analyzed_records
    )
    chapter_revision_count = sum(
        len(chapter.get("analysis_revisions") or [])
        for chapter in analyzed_records
    )
    chapters_without_preserved_revision = sum(
        not bool(chapter.get("analysis_revisions"))
        for chapter in analyzed_records
    )
    reader_items = sum(
        len(chapter.get("reader_response_evidence") or [])
        for chapter in analyzed_records
    )
    span_start = analyzed[0] if analyzed else None
    span_end = analyzed[-1] if analyzed else None
    within_span_missing = (
        missing_windows(analyzed, span_start, span_end)
        if span_start is not None and span_end is not None
        else []
    )
    return {
        "state": state,
        "coverage_label": coverage_label,
        "learning_scope": scope["scope"],
        "learning_eligible": learning.is_eligible(work, "C"),
        "analyzed_chapter_count": len(analyzed),
        "analyzed_chapters": analyzed,
        "continuous_windows": continuous_windows(analyzed),
        "coverage_shape": coverage_shape(analyzed, target_chapters),
        "target_chapter_count": target_chapters,
        "target_remaining_count": max(target_chapters - len(analyzed), 0),
        "analyzed_span_start": span_start,
        "analyzed_span_end": span_end,
        "missing_within_analyzed_span_count": sum(
            window["end"] - window["start"] + 1
            for window in within_span_missing
        ),
        "missing_within_analyzed_span_windows": within_span_missing,
        "exact_source_chapter_count": exact_source_chapters,
        "chapter_revision_count": chapter_revision_count,
        "chapters_without_preserved_revision": chapters_without_preserved_revision,
        "reader_evidence_items": reader_items,
        "aggregate": active_aggregate_state(work, analyzed),
        "source_index": source_index_state(work),
        "chapter_record_status_counts": dict(sorted(statuses.items())),
        "full_text_read_pending_analysis": statuses["full_text_read"],
        "partial_preview": statuses["partial_preview"],
        "catalog_only": statuses["catalog_only"],
        "pending": statuses["pending"],
    }


def next_action_for_state(
    state: str,
    identity_status: str,
    duplicate_count: int,
) -> str:
    if duplicate_count > 1:
        return "先核對作者、平台作品 ID 與網址，再決定關聯；未核實前保留獨立紀錄。"
    if state == "chapter_analyzed":
        return "依連續性與聚合落後狀態續分析或更新下一個正式 checkpoint。"
    if state == "partial_or_aggregate_research":
        return "補足連續正文樣本與逐章證據，聚合剖面維持候選級。"
    if state == "catalog_or_access_only":
        return "在合法可存取來源取得連續正文後再做逐章分析；目錄只保留進度信號。"
    if identity_status != "verified_source_id":
        return "先補作者、平台作品 ID 與正式網址，再依優先分數取得連續正文樣本。"
    return "依優先分數取得連續正文樣本，未讀前不得產生文風或技法結論。"


def build_governance(data: dict[str, Any]) -> dict[str, Any]:
    works = data.get("works", [])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for work in works:
        groups[learning.normalize(work.get("title"))].append(work)

    chapter_platforms = {
        work.get("identity", {}).get("platform")
        for work in works
        if learning.learning_scope(work)["analyzed_chapters"]
    }
    platform_gap_bonus = {
        platform: 20 if platform not in chapter_platforms else 0
        for platform in ("qidian", "fanqie", "hjw", "czbooks")
    }
    title_rows = []
    state_counts: Counter[str] = Counter()
    identity_counts: Counter[str] = Counter()
    duplicate_groups = 0
    for normalized_title, records in groups.items():
        record_rows = []
        group_states = []
        ranking_exposures = 0
        group_platforms = set()
        identity_statuses = set()
        for work in sorted(records, key=lambda item: item["work_id"]):
            identity = work.get("identity", {})
            status = str(identity.get("identity_status") or "missing")
            state = evidence_state(work)
            group_states.append(state["state"])
            ranking_exposures += len(work.get("ranking_positions") or [])
            platform = identity.get("platform")
            if platform:
                group_platforms.add(platform)
            identity_statuses.add(status)
            identity_counts[status] += 1
            record_rows.append(
                {
                    "work_id": work["work_id"],
                    "title": work["title"],
                    "author": work.get("author") or identity.get("author"),
                    "platform": platform,
                    "platform_work_id": identity.get("platform_work_id"),
                    "canonical_url": identity.get("canonical_url"),
                    "identity_status": status,
                    "work_evidence_grade": work.get("work_evidence_grade", "D"),
                    "evidence": state,
                    "ranking_exposures": len(work.get("ranking_positions") or []),
                }
            )
        if "chapter_analyzed" in group_states:
            group_state = "chapter_analyzed"
        elif "partial_or_aggregate_research" in group_states:
            group_state = "partial_or_aggregate_research"
        elif "catalog_or_access_only" in group_states:
            group_state = "catalog_or_access_only"
        else:
            group_state = "unanalyzed_ranking_only"
        state_counts[group_state] += 1
        if len(records) > 1:
            duplicate_groups += 1
            canonical_status = "candidate_link_required"
        elif identity_statuses == {"verified_source_id"}:
            canonical_status = "unique_verified"
        else:
            canonical_status = "unique_provisional"
        platform_bonus = max(
            (platform_gap_bonus.get(platform, 0) for platform in group_platforms),
            default=0,
        )
        state_bonus = {
            "partial_or_aggregate_research": 40,
            "catalog_or_access_only": 30,
            "unanalyzed_ranking_only": 0,
            "chapter_analyzed": -100,
        }[group_state]
        verified_bonus = 3 if "verified_source_id" in identity_statuses else 0
        priority_score = max(
            0,
            state_bonus + ranking_exposures * 10 + platform_bonus + verified_bonus,
        )
        title_rows.append(
            {
                "normalized_title": normalized_title,
                "display_titles": sorted({record["title"] for record in records}),
                "canonical_status": canonical_status,
                "candidate_link_reason": (
                    "same_normalized_title_requires_author_and_source_confirmation"
                    if len(records) > 1
                    else None
                ),
                "record_count": len(records),
                "records": record_rows,
                "analysis_state": group_state,
                "ranking_exposures": ranking_exposures,
                "research_priority_score": priority_score,
                "next_action": next_action_for_state(
                    group_state,
                    next(iter(identity_statuses)) if len(identity_statuses) == 1 else "mixed",
                    len(records),
                ),
                "counted_as_learned": group_state == "chapter_analyzed"
                and any(record["evidence"]["learning_eligible"] for record in record_rows),
            }
        )

    state_order = {
        "partial_or_aggregate_research": 0,
        "catalog_or_access_only": 1,
        "unanalyzed_ranking_only": 2,
        "chapter_analyzed": 3,
    }
    title_rows.sort(
        key=lambda row: (
            state_order[row["analysis_state"]],
            -row["research_priority_score"],
            row["display_titles"][0],
        )
    )
    for index, row in enumerate(
        [
            item
            for item in title_rows
            if item["analysis_state"] != "chapter_analyzed"
        ],
        1,
    ):
        row["research_priority_rank"] = index
    for row in title_rows:
        row.setdefault("research_priority_rank", None)

    summary = {
        "database_records": len(works),
        "normalized_titles": len(title_rows),
        "duplicate_title_candidate_groups": duplicate_groups,
        "analysis_state_counts": dict(sorted(state_counts.items())),
        "identity_status_counts": dict(sorted(identity_counts.items())),
        "learning_eligible_records": sum(
            record["evidence"]["learning_eligible"]
            for row in title_rows
            for record in row["records"]
        ),
        "chapter_evidenced_platforms": sorted(
            platform for platform in chapter_platforms if platform
        ),
        "platforms_without_chapter_evidence": sorted(
            platform
            for platform, bonus in platform_gap_bonus.items()
            if bonus
        ),
    }
    evidence_rows = [
        record["evidence"]
        for row in title_rows
        for record in row["records"]
    ]
    summary.update(
        {
            "target_chapters": sum(
                evidence["target_chapter_count"] for evidence in evidence_rows
            ),
            "analyzed_chapters": sum(
                evidence["analyzed_chapter_count"] for evidence in evidence_rows
            ),
            "exact_source_chapters": sum(
                evidence["exact_source_chapter_count"] for evidence in evidence_rows
            ),
            "immutable_chapter_revisions": sum(
                evidence["chapter_revision_count"] for evidence in evidence_rows
            ),
            "chapters_without_preserved_revision": sum(
                evidence["chapters_without_preserved_revision"]
                for evidence in evidence_rows
            ),
            "aggregate_revisions": sum(
                evidence["aggregate"]["revision_count"]
                for evidence in evidence_rows
            ),
            "aggregate_lagging_analyzed_chapters": sum(
                evidence["aggregate"]["lagging_analyzed_chapter_count"]
                for evidence in evidence_rows
            ),
            "aggregate_scope_unknown_analyzed_chapters": sum(
                evidence["aggregate"]["scope_unknown_analyzed_chapter_count"]
                for evidence in evidence_rows
            ),
            "indexed_source_chapters": sum(
                evidence["source_index"]["indexed_chapter_count"]
                for evidence in evidence_rows
            ),
            "reader_evidence_items": sum(
                evidence["reader_evidence_items"] for evidence in evidence_rows
            ),
            "sparse_analysis_records": sum(
                evidence["coverage_shape"] == "sparse"
                for evidence in evidence_rows
            ),
        }
    )
    source_revision = canonical_json_fingerprint(data)
    return {
        "schema_version": "1.2",
        "governance_type": "all_work_identity_evidence_and_priority_registry",
        "version_selector": "active_source_fingerprint",
        "active_revision": source_revision,
        "source_fingerprint": source_revision,
        "date_fields_are_provenance_only": True,
        "governance_complete": all(
            row["canonical_status"]
            and row["analysis_state"]
            and row["next_action"]
            and (
                row["analysis_state"] == "chapter_analyzed"
                or row["research_priority_rank"] is not None
            )
            for row in title_rows
        ),
        "policy": [
            "Every database record belongs to exactly one normalized-title governance row.",
            "Same-title records remain separate until author and source identity confirm a link.",
            "Ranking-only, catalog-only, and unread works are governed and prioritized but never counted as learned craft.",
            "Research priority is an acquisition queue, not a quality or popularity claim.",
            "Expanded chapter status preserves exact analyzed windows, sparse gaps, source coverage, immutable revisions, aggregate lag, and reader evidence as separate axes.",
        ],
        "summary": summary,
        "titles": title_rows,
    }


def validate_governance(
    governance: dict[str, Any],
    data: dict[str, Any],
) -> list[str]:
    errors = []
    expected = build_governance(data)
    if governance != expected:
        errors.append("research governance is stale relative to the active databases")
        return errors
    summary = governance["summary"]
    if summary["database_records"] != sum(
        row["record_count"] for row in governance["titles"]
    ):
        errors.append("record count does not equal governed records")
    if summary["normalized_titles"] != len(governance["titles"]):
        errors.append("normalized-title count mismatch")
    record_ids = [
        record["work_id"]
        for row in governance["titles"]
        for record in row["records"]
    ]
    if len(record_ids) != len(set(record_ids)):
        errors.append("a work record appears in more than one governance row")
    for row in governance["titles"]:
        if row["analysis_state"] != "chapter_analyzed" and row["counted_as_learned"]:
            errors.append(
                f"{row['normalized_title']}: non-chapter evidence counted as learned"
            )
        if row["record_count"] > 1 and row["canonical_status"] != "candidate_link_required":
            errors.append(
                f"{row['normalized_title']}: duplicate title lacks candidate-link status"
            )
    if not governance.get("governance_complete"):
        errors.append("not every title has a governance status and next action")
    return errors


def render_markdown(governance: dict[str, Any]) -> str:
    summary = governance["summary"]
    lines = [
        "# 全作品研究治理",
        "",
        f"作用中資料修訂：`{governance['active_revision']}`",
        "",
        (
            f"資料庫紀錄／規範化標題／同名待核組："
            f"{summary['database_records']}／{summary['normalized_titles']}／"
            f"{summary['duplicate_title_candidate_groups']}"
        ),
        "",
        "本檔把已分析、局部分析、只有目錄與尚未分析作品全部納管。未讀作品有身分狀態和優先序，但不計入技法成熟度。",
        "",
        "## 狀態",
        "",
    ]
    for state, count in summary["analysis_state_counts"].items():
        lines.append(f"- `{state}`：{count} 個規範化標題")
    lines.extend(
        [
            "",
            "## 章節分析總覽",
            "",
            (
                "目標章／已分析／具精確來源／不可變章節修訂："
                f"{summary['target_chapters']}／{summary['analyzed_chapters']}／"
                f"{summary['exact_source_chapters']}／"
                f"{summary['immutable_chapter_revisions']}"
            ),
            (
                "來源索引章／聚合修訂／聚合落後章／聚合範圍未知章／讀者證據："
                f"{summary['indexed_source_chapters']}／"
                f"{summary['aggregate_revisions']}／"
                f"{summary['aggregate_lagging_analyzed_chapters']}／"
                f"{summary['aggregate_scope_unknown_analyzed_chapters']}／"
                f"{summary['reader_evidence_items']}"
            ),
            "",
            "已分析、已索引、已保存修訂與已進入作用中聚合是四種不同狀態；稀疏分析不會被改寫成連續章段。",
            "",
            "## 已分析作品",
            "",
            "| 作品 | 平台 | 證據 | 目標 | 已分析 | 實際章段 | 範圍內缺章 | 精確來源 | 章節修訂 | 作用中聚合 | 聚合修訂 | 讀者證據 | 身分 |",
            "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- | ---: | ---: | --- |",
        ]
    )
    analyzed_records = [
        record
        for row in governance["titles"]
        for record in row["records"]
        if record["evidence"]["analyzed_chapter_count"]
    ]
    analyzed_records.sort(
        key=lambda record: (
            -record["evidence"]["analyzed_chapter_count"],
            record["title"],
        )
    )
    for record in analyzed_records:
        evidence = record["evidence"]
        windows = evidence["continuous_windows"]
        window_labels = [
            str(window["start"])
            if window["start"] == window["end"]
            else f"{window['start']}–{window['end']}"
            for window in windows
        ]
        if len(window_labels) > 10:
            coverage = "、".join(window_labels[:10]) + f"，另 {len(window_labels) - 10} 段"
        else:
            coverage = "、".join(window_labels) or "—"
        aggregate = evidence["aggregate"]
        aggregate_label = (
            f"{aggregate['status']}：{aggregate['active_scope_chapter_count']} 章"
            if aggregate["status"] != "absent"
            else "absent"
        )
        lines.append(
            f"| {record['title']} | {record.get('platform') or 'unknown'} | "
            f"{record.get('work_evidence_grade') or 'D'}／{evidence['coverage_shape']} | "
            f"{evidence['target_chapter_count']} | {evidence['analyzed_chapter_count']} | "
            f"{coverage} | {evidence['missing_within_analyzed_span_count']} | "
            f"{evidence['exact_source_chapter_count']} | "
            f"{evidence['chapter_revision_count']} | {aggregate_label} | "
            f"{aggregate['revision_count']} | {evidence['reader_evidence_items']} | "
            f"`{record.get('identity_status') or 'missing'}` |"
        )
    sparse_records = [
        record
        for record in analyzed_records
        if record["evidence"]["coverage_shape"] == "sparse"
    ]
    if sparse_records:
        lines.extend(
            [
                "",
                "### 稀疏分析實際章段",
                "",
                "下列章段為完整列舉；分析筆數不得冒充從第一章起的連續覆蓋。",
                "",
            ]
        )
        for record in sparse_records:
            evidence = record["evidence"]
            coverage = "、".join(
                str(window["start"])
                if window["start"] == window["end"]
                else f"{window['start']}–{window['end']}"
                for window in evidence["continuous_windows"]
            )
            missing = "、".join(
                str(window["start"])
                if window["start"] == window["end"]
                else f"{window['start']}–{window['end']}"
                for window in evidence["missing_within_analyzed_span_windows"]
            )
            lines.append(
                f"- **{record['title']}**：已分析 {coverage}；"
                f"分析跨度內缺 {evidence['missing_within_analyzed_span_count']} 章"
                f"（{missing or '無'}）；目標尚餘 "
                f"{evidence['target_remaining_count']} 章。"
            )
    pilots = [
        record
        for row in governance["titles"]
        for record in row["records"]
        if record["evidence"].get("coverage_label") == "single_chapter_pilot"
    ]
    if pilots:
        lines.extend(
            [
                "",
                "## 單章試點",
                "",
                "以下作品只有一章衍生分析，只能提供章級候選，不代表平台或全作已內化。",
                "",
            ]
        )
        for record in pilots:
            lines.append(
                f"- {record['title']}（{record.get('platform') or 'unknown'}；"
                f"{record['evidence']['analyzed_chapter_count']} 章）"
            )
    lines.extend(
        [
            "",
            "## 待研究與待補作品",
            "",
            "| 優先 | 作品 | 平台 | 狀態 | 榜單出現 | 身分 | 下一步 |",
            "| ---: | --- | --- | --- | ---: | --- | --- |",
        ]
    )
    pending = [
        row
        for row in governance["titles"]
        if row["analysis_state"] != "chapter_analyzed"
    ]
    pending.sort(key=lambda row: row["research_priority_rank"])
    for row in pending:
        platforms = sorted(
            {
                str(record.get("platform") or "unknown")
                for record in row["records"]
            }
        )
        lines.append(
            f"| {row['research_priority_rank']} | "
            f"{'／'.join(row['display_titles'])} | "
            f"{'、'.join(platforms)} | "
            f"`{row['analysis_state']}` | "
            f"{row['ranking_exposures']} | "
            f"`{row['canonical_status']}` | "
            f"{row['next_action']} |"
        )
    return "\n".join(lines) + "\n"


def atomic_write(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def cmd_rebuild(args: argparse.Namespace) -> int:
    data = learning.load_research_data(args.database, args.corpus_database)
    governance = build_governance(data)
    errors = validate_governance(governance, data)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    atomic_write(
        args.output_json,
        json.dumps(governance, ensure_ascii=False, indent=2) + "\n",
    )
    atomic_write(args.output_markdown, render_markdown(governance))
    print(
        f"rebuilt {args.output_json}: "
        f"{governance['summary']['database_records']} records, "
        f"{governance['summary']['normalized_titles']} normalized titles"
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    data = learning.load_research_data(args.database, args.corpus_database)
    governance = learning.load_json(args.governance)
    errors = validate_governance(governance, data)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(
        f"VALID: {governance['summary']['database_records']} records, "
        f"{governance['summary']['normalized_titles']} normalized titles, "
        "all governed"
    )
    return 0


def build_status_payload(governance: dict[str, Any]) -> dict[str, Any]:
    """Return an expanded status report without duplicating every chapter number."""
    works = []
    for row in governance["titles"]:
        for record in row["records"]:
            evidence = record["evidence"]
            works.append(
                {
                    "work_id": record["work_id"],
                    "title": record["title"],
                    "author": record.get("author"),
                    "platform": record.get("platform"),
                    "work_evidence_grade": record["work_evidence_grade"],
                    "identity_status": record["identity_status"],
                    "normalized_title": row["normalized_title"],
                    "canonical_status": row["canonical_status"],
                    "analysis_state": row["analysis_state"],
                    "research_priority_rank": row["research_priority_rank"],
                    "next_action": row["next_action"],
                    "ranking_exposures": record["ranking_exposures"],
                    "chapter_analysis": {
                        "coverage_label": evidence["coverage_label"],
                        "coverage_shape": evidence["coverage_shape"],
                        "target_chapter_count": evidence[
                            "target_chapter_count"
                        ],
                        "target_remaining_count": evidence[
                            "target_remaining_count"
                        ],
                        "analyzed_chapter_count": evidence[
                            "analyzed_chapter_count"
                        ],
                        "continuous_windows": evidence["continuous_windows"],
                        "analyzed_span_start": evidence["analyzed_span_start"],
                        "analyzed_span_end": evidence["analyzed_span_end"],
                        "missing_within_analyzed_span_count": evidence[
                            "missing_within_analyzed_span_count"
                        ],
                        "missing_within_analyzed_span_windows": evidence[
                            "missing_within_analyzed_span_windows"
                        ],
                        "exact_source_chapter_count": evidence[
                            "exact_source_chapter_count"
                        ],
                        "chapter_revision_count": evidence[
                            "chapter_revision_count"
                        ],
                        "chapters_without_preserved_revision": evidence[
                            "chapters_without_preserved_revision"
                        ],
                        "chapter_record_status_counts": evidence[
                            "chapter_record_status_counts"
                        ],
                    },
                    "aggregate": evidence["aggregate"],
                    "source_index": evidence["source_index"],
                    "reader_evidence_items": evidence["reader_evidence_items"],
                }
            )
    return {
        "schema_version": "1.0",
        "report_type": "expanded_chapter_analysis_status",
        "version_selector": governance["version_selector"],
        "active_revision": governance["active_revision"],
        "source_fingerprint": governance["source_fingerprint"],
        "date_fields_are_provenance_only": True,
        "governance_complete": governance["governance_complete"],
        "policy": governance["policy"],
        "summary": governance["summary"],
        "works": works,
    }


def cmd_status(args: argparse.Namespace) -> int:
    governance = learning.load_json(args.governance)
    if args.json:
        print(json.dumps(build_status_payload(governance), ensure_ascii=False, indent=2))
        return 0
    if args.expanded:
        print(render_markdown(governance), end="")
        return 0
    print(json.dumps(governance["summary"], ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    rebuild = sub.add_parser("rebuild")
    rebuild.add_argument("--database", type=Path, default=learning.DB_PATH)
    rebuild.add_argument("--corpus-database", type=Path, default=learning.CORPUS_DB_PATH)
    rebuild.add_argument("--output-json", type=Path, default=OUTPUT_JSON)
    rebuild.add_argument("--output-markdown", type=Path, default=OUTPUT_MARKDOWN)
    validate = sub.add_parser("validate")
    validate.add_argument("--database", type=Path, default=learning.DB_PATH)
    validate.add_argument("--corpus-database", type=Path, default=learning.CORPUS_DB_PATH)
    validate.add_argument("--governance", type=Path, default=OUTPUT_JSON)
    status = sub.add_parser("status")
    status.add_argument("--governance", type=Path, default=OUTPUT_JSON)
    detail = status.add_mutually_exclusive_group()
    detail.add_argument("--expanded", action="store_true")
    detail.add_argument("--json", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "rebuild": cmd_rebuild,
        "validate": cmd_validate,
        "status": cmd_status,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Maintain the merge-safe chapter research database.

Ranking synchronization may add works and positions, but it must never erase
persisted chapter research, identity enrichment, or reader-response evidence.
Raw chapter text is forbidden in this database.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
RANKING_DB = ROOT / "references" / "ranking-database.json"
INVENTORY_DB = ROOT / "references" / "ranking-inventory.json"
RESEARCH_DB = ROOT / "references" / "chapter-research-database.json"
CHAPTERS_PER_WORK = 50

STATUSES = {
    "pending",
    "catalog_only",
    "partial_preview",
    "full_text_read",
    "analyzed",
    "unavailable",
}
LEGACY_STATUS_ALIASES = {"read_analysis_pending": "full_text_read"}
STATUS_PRIORITY = {
    "unavailable": -1,
    "pending": 0,
    "catalog_only": 1,
    "partial_preview": 2,
    "full_text_read": 3,
    "analyzed": 4,
}
CHART_STATUSES = {
    "snapshot_complete",
    "public_endpoint_pending",
    "ui_state_pending",
    "endpoint_unresolved",
    "inferred_candidate",
}
EVIDENCE_GRADES = {"A", "B", "C", "D"}
GRADE_PRIORITY = {"D": 1, "C": 2, "B": 3, "A": 4}

ANALYSIS_FIELDS = (
    "summary",
    "core_event",
    "scene_function",
    "scene_engine",
    "character_goal_or_orientation",
    "pressure_or_counterforce",
    "turn_or_reinterpretation",
    "outcome_or_state_change",
    "narrative_viewpoint_and_distance",
    "prose_style",
    "writing_methods",
    "diction",
    "internet_language",
    "dialogue_script",
    "paragraph_line_rhythm",
    "chapter_opening",
    "chapter_ending",
    "cross_chapter_transition",
    "hook_and_payoff",
    "strengths",
    "weaknesses",
    "transferable_mechanisms",
    "distinctive_fingerprints",
    "reader_response_evidence",
)
REQUIRED_ANALYSIS_FIELDS = set(ANALYSIS_FIELDS)
CORE_LEARNING_FIELDS = {
    "summary",
    "scene_function",
    "prose_style",
    "writing_methods",
    "diction",
    "internet_language",
    "dialogue_script",
    "paragraph_line_rhythm",
    "chapter_opening",
    "chapter_ending",
    "cross_chapter_transition",
}
PERSISTENT_CHAPTER_FIELDS = (
    "catalog_title",
    "source_url",
    "accessed_at",
    "access_basis",
    "storage_rights",
    "analysis",
    "excerpt_locator",
    "reader_response_evidence",
    "analysis_revisions",
    "active_analysis_revision_id",
    "updated_at",
)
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
FORBIDDEN_RAW_TEXT_KEYS = {
    "raw_text",
    "chapter_text",
    "full_text",
    "正文",
    "原文",
}


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def normalize(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s\-—_:：,，。.!！?？()（）\[\]【】《》〈〉「」『』]+", "", value)


def merged_aliases(
    *groups: Any,
    exclude: str | None = None,
) -> list[str]:
    """Merge display aliases without discarding an existing spelling."""
    result: list[str] = []
    seen = {normalize(exclude)} if exclude else set()
    for group in groups:
        if not group:
            continue
        values = [group] if isinstance(group, str) else group
        for value in values:
            if not isinstance(value, str) or not value.strip():
                continue
            key = normalize(value)
            if not key or key in seen:
                continue
            seen.add(key)
            result.append(value)
    return result


def canonical_title(title: str, ranking: dict[str, Any]) -> str:
    aliases = ranking.get("title_aliases", {})
    direct = aliases.get(title, title)
    normalized_aliases = {normalize(alias): target for alias, target in aliases.items()}
    return normalized_aliases.get(normalize(direct), direct)


def make_work_id(
    platform: str,
    title: str,
    author: str | None = None,
    source_work_id: str | None = None,
) -> str:
    identity_seed = (
        f"source:{platform}:{source_work_id}"
        if source_work_id
        else f"provisional:{platform}:{normalize(title)}:{normalize(author)}"
    )
    digest = hashlib.sha1(identity_seed.encode("utf-8")).hexdigest()[:16]
    return f"work-{digest}"


def empty_analysis() -> dict[str, Any]:
    return {field: None for field in ANALYSIS_FIELDS}


def default_chapter(chapter_number: int) -> dict[str, Any]:
    return {
        "chapter_number": chapter_number,
        "status": "pending",
        "catalog_title": None,
        "source_url": None,
        "accessed_at": None,
        "access_basis": None,
        "storage_rights": "not_established",
        "evidence_grade": "D",
        "analysis": None,
        "excerpt_locator": None,
        "reader_response_evidence": [],
        "analysis_revisions": [],
        "active_analysis_revision_id": None,
        "updated_at": None,
    }


def migrate_chapter(record: dict[str, Any], chapter_number: int) -> dict[str, Any]:
    migrated = default_chapter(chapter_number)
    for key in migrated:
        if key in record:
            migrated[key] = copy.deepcopy(record[key])
    migrated["chapter_number"] = chapter_number
    migrated["status"] = LEGACY_STATUS_ALIASES.get(
        migrated.get("status"), migrated.get("status", "pending")
    )
    if migrated["status"] not in STATUSES:
        migrated["status"] = "pending"
    if migrated.get("reader_response_evidence") is None:
        migrated["reader_response_evidence"] = []
    migrated["evidence_grade"] = chapter_evidence_grade(migrated)
    if migrated["status"] == "analyzed" and migrated.get("analysis"):
        preserve_current_chapter_revision(migrated)
    return migrated


def chapter_evidence_grade(chapter: dict[str, Any]) -> str:
    status = LEGACY_STATUS_ALIASES.get(chapter.get("status"), chapter.get("status"))
    if status == "analyzed":
        analysis = chapter.get("analysis")
        if (
            isinstance(analysis, dict)
            and analysis_is_complete(analysis)
            and chapter.get("source_url")
            and chapter.get("accessed_at")
        ):
            return "A"
        return "B"
    if status in {"full_text_read", "partial_preview"}:
        return "B"
    if status == "catalog_only" or chapter.get("reader_response_evidence"):
        return "C"
    return "D"


def analysis_is_complete(analysis: Any) -> bool:
    return (
        isinstance(analysis, dict)
        and REQUIRED_ANALYSIS_FIELDS.issubset(analysis)
        and all(analysis.get(field) not in (None, "", [], {}) for field in CORE_LEARNING_FIELDS)
    )


def json_fingerprint(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def chapter_revision_payload(chapter: dict[str, Any]) -> dict[str, Any]:
    return {field: copy.deepcopy(chapter.get(field)) for field in CHAPTER_REVISION_FIELDS}


def append_chapter_revision(
    chapter: dict[str, Any],
    payload: dict[str, Any],
    created_at: str | None = None,
) -> tuple[dict[str, Any], bool]:
    fingerprint = json_fingerprint(payload)
    revisions = chapter.setdefault("analysis_revisions", [])
    existing = next(
        (revision for revision in revisions if revision.get("fingerprint") == fingerprint),
        None,
    )
    if existing is not None:
        return existing, False
    revision = {
        "revision_id": (
            f"chapter-{int(chapter.get('chapter_number') or 0):04d}-{fingerprint[:16]}"
        ),
        "fingerprint": fingerprint,
        "created_at": created_at or date.today().isoformat(),
        **payload,
    }
    revisions.append(revision)
    return revision, True


def activate_chapter_revision(
    chapter: dict[str, Any],
    revision: dict[str, Any],
) -> None:
    for field in CHAPTER_REVISION_FIELDS:
        chapter[field] = copy.deepcopy(revision.get(field))
    chapter["status"] = "analyzed"
    chapter["active_analysis_revision_id"] = revision["revision_id"]


def preserve_current_chapter_revision(
    chapter: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    if chapter.get("status") != "analyzed" or not chapter.get("analysis"):
        raise ValueError("only analyzed chapter records can be versioned")
    revision, appended = append_chapter_revision(
        chapter,
        chapter_revision_payload(chapter),
        chapter.get("updated_at") or chapter.get("accessed_at") or date.today().isoformat(),
    )
    activate_chapter_revision(chapter, revision)
    return revision, appended


def upgrade_status(chapter: dict[str, Any], incoming: str) -> None:
    current = LEGACY_STATUS_ALIASES.get(chapter.get("status"), chapter.get("status", "pending"))
    if current == "unavailable" and incoming != "pending":
        chapter["status"] = incoming
    elif STATUS_PRIORITY.get(incoming, 0) > STATUS_PRIORITY.get(current, 0):
        chapter["status"] = incoming
    else:
        chapter["status"] = current
    chapter["evidence_grade"] = chapter_evidence_grade(chapter)


def apply_profile_access(chapters: list[dict[str, Any]], profile: dict[str, Any] | None) -> None:
    """Apply aggregate access as a non-destructive minimum signal."""
    if not profile:
        return
    access = profile.get("access", {})
    catalog = min(access.get("catalog_titles", 0) or 0, len(chapters))
    partial = min(access.get("partial_preview", 0) or 0, len(chapters))
    complete = min(access.get("complete_text_read", 0) or 0, len(chapters))
    for index in range(catalog):
        upgrade_status(chapters[index], "catalog_only")
    for index in range(partial):
        upgrade_status(chapters[index], "partial_preview")
    for index in range(complete):
        upgrade_status(chapters[index], "full_text_read")
    basis = access.get("authorization_basis")
    if basis:
        for index in range(max(catalog, partial, complete)):
            if not chapters[index].get("access_basis"):
                chapters[index]["access_basis"] = basis


def status_counts(chapters: Iterable[dict[str, Any]]) -> Counter[str]:
    return Counter(
        LEGACY_STATUS_ALIASES.get(chapter.get("status"), chapter.get("status", "pending"))
        for chapter in chapters
    )


def compute_work_grade(work: dict[str, Any]) -> tuple[str, list[str]]:
    chapters = work.get("chapters", [])
    target = work.get("target_chapters", CHAPTERS_PER_WORK)
    counts = status_counts(chapters)
    reasons: list[str] = []
    fully_analyzed = counts["analyzed"] >= target and target > 0
    analyzed_are_a = all(
        chapter_evidence_grade(chapter) == "A"
        for chapter in chapters[:target]
        if chapter.get("status") == "analyzed"
    )
    if fully_analyzed and analyzed_are_a:
        reasons.append("全部目標章節均有完整分析與章節來源證據")
        return "A", reasons
    if counts["analyzed"] or counts["full_text_read"] or counts["partial_preview"]:
        reasons.append("至少有完整正文、預覽或逐章分析，但未完成全部目標章節的A級研究")
        return "B", reasons
    if counts["catalog_only"] or any(
        chapter.get("reader_response_evidence") for chapter in chapters
    ):
        reasons.append("只有目錄、元資料或讀者反應證據")
        return "C", reasons
    reasons.append("只有排行榜或待研究資料")
    return "D", reasons


def refresh_work_derived_fields(work: dict[str, Any]) -> None:
    chapters = work["chapters"]
    for chapter in chapters:
        chapter["evidence_grade"] = chapter_evidence_grade(chapter)
    counts = status_counts(chapters)
    grade, reasons = compute_work_grade(work)
    declared = work.get("evidence", {}).get("declared_grade")
    comparison = "not_declared"
    if declared in EVIDENCE_GRADES:
        if GRADE_PRIORITY[declared] > GRADE_PRIORITY[grade]:
            comparison = "declared_exceeds_computed"
        elif GRADE_PRIORITY[declared] < GRADE_PRIORITY[grade]:
            comparison = "computed_exceeds_declared"
        else:
            comparison = "aligned"
    work["work_evidence_grade"] = grade
    work["evidence"] = {
        **work.get("evidence", {}),
        "computed_grade": grade,
        "comparison": comparison,
        "reasons": reasons,
    }
    work["access_summary"] = {
        "requested": work.get("target_chapters", CHAPTERS_PER_WORK),
        "analyzed": counts["analyzed"],
        "complete_text_read": counts["full_text_read"] + counts["analyzed"],
        "partial_preview": counts["partial_preview"],
        "catalog_titles": counts["catalog_only"],
        "pending": counts["pending"],
        "unavailable": counts["unavailable"],
        "storage": "analysis_only",
    }


def refresh_database_derived_fields(data: dict[str, Any]) -> None:
    works = data.get("works", [])
    active = [work for work in works if work.get("active_in_current_cohort")]
    populated = sum(
        chapter.get("status") not in {"pending", "unavailable"}
        or bool(chapter.get("analysis"))
        or bool(chapter.get("reader_response_evidence"))
        for work in works
        for chapter in work.get("chapters", [])
    )
    cohort = data.setdefault("cohort", {})
    cohort["active_unique_works"] = len(active)
    cohort["active_target_chapter_slots"] = sum(
        work.get("target_chapters", CHAPTERS_PER_WORK) for work in active
    )
    cohort["database_total_works"] = len(works)
    cohort["populated_chapter_slots"] = populated
    cohort["analyzed_chapter_records"] = sum(
        chapter.get("status") == "analyzed" and bool(chapter.get("analysis"))
        for work in works
        for chapter in work.get("chapters", [])
    )
    cohort["provenanced_chapter_records"] = sum(
        bool(chapter.get("source_url") and chapter.get("accessed_at"))
        for work in works
        for chapter in work.get("chapters", [])
    )
    cohort["reader_evidence_items"] = sum(
        len(chapter.get("reader_response_evidence") or [])
        for work in works
        for chapter in work.get("chapters", [])
    )


def chart_state(
    state_id: str,
    platform: str,
    section: str,
    chart_id: str,
    chart: str,
    category: str,
    url: str | None,
    status: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": state_id,
        "platform": platform,
        "section": section,
        "chart_id": chart_id,
        "chart": chart,
        "category": category,
        "url": url,
        "status": status,
        "linked_snapshot_ids": [],
        **extra,
    }


def expand_inventory(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    states: list[dict[str, Any]] = []
    platforms = inventory["platforms"]

    qidian_main = platforms["qidian"]["main"]
    expected = len(qidian_main["chart_families"]) * len(qidian_main["filters"])
    if expected != qidian_main["target_states"]:
        raise ValueError("Qidian main target count does not match chart/filter product")
    observed_main = set(qidian_main.get("directly_observed_chart_families", []))
    for chart in qidian_main["chart_families"]:
        initial_status = (
            "public_endpoint_pending" if chart["id"] in observed_main else "inferred_candidate"
        )
        for filter_item in qidian_main["filters"]:
            states.append(
                chart_state(
                    f"qidian-main-{chart['id']}-chn{filter_item['id']}",
                    "qidian",
                    "main",
                    chart["id"],
                    chart["label"],
                    filter_item["label"],
                    qidian_main["url_template"].format(
                        chart_slug=chart["id"], filter_id=filter_item["id"]
                    ),
                    initial_status,
                    filter_id=filter_item["id"],
                    endpoint_type="direct_url" if initial_status != "inferred_candidate" else "inferred_url",
                )
            )

    qidian_women = platforms["qidian"]["women"]
    expected = len(qidian_women["chart_families"]) * len(qidian_women["filters"])
    if expected != qidian_women["target_states"]:
        raise ValueError("Qidian women target count does not match chart/filter product")
    observed_women = set(qidian_women.get("directly_observed_chart_families", []))
    for chart in qidian_women["chart_families"]:
        initial_status = (
            "ui_state_pending" if chart["id"] in observed_women else "inferred_candidate"
        )
        for filter_item in qidian_women["filters"]:
            states.append(
                chart_state(
                    f"qidian-women-{chart['id']}-filter{filter_item['id']}",
                    "qidian",
                    "women",
                    chart["id"],
                    chart["label"],
                    filter_item["label"],
                    qidian_women["chart_url_template"].format(chart_slug=chart["id"]),
                    initial_status,
                    filter_id=filter_item["id"],
                    endpoint_type="ui_filter_state" if initial_status != "inferred_candidate" else "inferred_ui_state",
                )
            )

    fanqie = platforms["fanqie"]
    expected = sum(
        len(fanqie["category_sets"][group["category_set"]]) for group in fanqie["groups"]
    )
    if expected != fanqie["target_states"]:
        raise ValueError("Fanqie target count does not match group/category pages")
    for group in fanqie["groups"]:
        for category in fanqie["category_sets"][group["category_set"]]:
            states.append(
                chart_state(
                    f"fanqie-{group['id']}-{category['id']}",
                    "fanqie",
                    group["id"],
                    group["id"],
                    group["label"],
                    category["label"],
                    f"{group['path_prefix']}{category['id']}",
                    "public_endpoint_pending",
                    filter_id=category["id"],
                    endpoint_type="direct_url",
                )
            )

    hjw = platforms["hjw"]
    if len(hjw["chart_signals"]) != hjw["target_states"]:
        raise ValueError("HJW target count does not match chart signals")
    for signal in hjw["chart_signals"]:
        states.append(
            chart_state(
                f"hjw-{signal['id']}",
                "hjw",
                "main",
                signal["id"],
                signal["label"],
                "綜合",
                signal["url"],
                signal["initial_status"],
                endpoint_type="direct_url" if signal["url"] else "unresolved",
            )
        )

    czbooks = platforms["czbooks"]
    expected = len(czbooks["chart_families"]) * len(czbooks["periods"])
    if expected != czbooks["target_states"]:
        raise ValueError("CZBooks target count does not match chart/period product")
    for family in czbooks["chart_families"]:
        for period in czbooks["periods"]:
            url = "withheld:source-pointer"
            states.append(
                chart_state(
                    f"czbooks-{family['id']}-{period['id']}",
                    "czbooks",
                    "main",
                    family["id"],
                    family["label"],
                    period["label"],
                    url,
                    "public_endpoint_pending",
                    period_id=period["id"],
                    endpoint_type="direct_url",
                )
            )
    declared = inventory["inventory_summary"]["target_chart_states"]
    if len(states) != declared:
        raise ValueError(f"expanded inventory has {len(states)} states; declared {declared}")
    return states


def snapshot_state_id(snapshot: dict[str, Any], states: list[dict[str, Any]]) -> str | None:
    explicit = snapshot.get("inventory_state_id")
    state_ids = {state["id"] for state in states}
    if explicit:
        return explicit if explicit in state_ids else None

    platform = snapshot["platform"]
    section = snapshot.get("section")
    chart_aliases = {
        "推薦票榜": "推薦榜",
        "分類閱讀榜": "男頻閱讀榜",
        "精選熱門排行": "精選排行",
    }
    chart = chart_aliases.get(snapshot["chart"], snapshot["chart"])
    category = snapshot["category"]
    candidates = [
        state
        for state in states
        if state["platform"] == platform
        and normalize(state["chart"]) == normalize(chart)
        and normalize(state["category"]) == normalize(category)
        and (section is None or state["section"] == section)
    ]
    if len(candidates) == 1:
        return candidates[0]["id"]

    # Compatibility for older snapshots that used broad labels.
    if platform == "qidian" and category == "全站":
        candidates = [
            state
            for state in states
            if state["platform"] == platform
            and state["section"] == "main"
            and normalize(state["chart"]) == normalize(chart)
            and state.get("filter_id") == "-1"
        ]
    elif platform == "czbooks" and normalize(chart) == normalize("精選排行") and category == "綜合":
        candidates = [state for state in states if state["id"] == "czbooks-normal-day"]
    if len(candidates) == 1:
        return candidates[0]["id"]
    return None


def profile_index(ranking: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (profile["platform"], normalize(canonical_title(profile["title"], ranking))): profile
        for profile in ranking.get("profiles", [])
    }


def meaningful_persistent_value(field: str, value: Any) -> bool:
    if value in (None, [], {}, ""):
        return False
    if field == "storage_rights" and value == "not_established":
        return False
    return True


def research_payload_present(work: dict[str, Any]) -> bool:
    if work.get("aggregate_craft") or work.get("aggregate_metrics"):
        return True
    identity = work.get("identity", {})
    if any(identity.get(key) for key in ("source_work_id", "author", "work_url", "canonical_group_id")):
        return True
    for chapter in work.get("chapters", []):
        if any(
            meaningful_persistent_value(field, chapter.get(field))
            for field in PERSISTENT_CHAPTER_FIELDS
        ):
            return True
        status = LEGACY_STATUS_ALIASES.get(chapter.get("status"), chapter.get("status"))
        if status not in {None, "pending"}:
            return True
    return False


def migrate_existing_work(work: dict[str, Any]) -> dict[str, Any]:
    migrated = copy.deepcopy(work)
    title = migrated.get("title", "")
    identity = migrated.get("identity", {})
    platforms = migrated.get("platforms", [])
    platform = identity.get("platform") or (platforms[0] if len(platforms) == 1 else None)
    aliases = merged_aliases(
        migrated.get("aliases", []),
        identity.get("aliases", []),
        exclude=identity.get("title") or title,
    )
    migrated["aliases"] = copy.deepcopy(aliases)
    migrated["identity"] = {
        "platform": platform,
        "source_work_id": identity.get("source_work_id"),
        "canonical_group_id": identity.get("canonical_group_id"),
        "identity_status": identity.get("identity_status") or (
            "legacy_ambiguous" if not platform else "provisional_platform_title"
        ),
        "title": identity.get("title") or title,
        "normalized_title": normalize(identity.get("title") or title),
        "author": identity.get("author"),
        "work_url": identity.get("work_url"),
        "aliases": copy.deepcopy(aliases),
        "provenance": identity.get("provenance", []),
        "identity_conflicts": identity.get("identity_conflicts", []),
    }
    old_chapters = {item.get("chapter_number"): item for item in migrated.get("chapters", [])}
    target = migrated.get("target_chapters", CHAPTERS_PER_WORK)
    migrated["chapters"] = [
        migrate_chapter(old_chapters.get(number, {}), number)
        for number in range(1, target + 1)
    ]
    migrated.setdefault("evidence", {"declared_grade": None})
    migrated.setdefault("active_in_current_cohort", False)
    refresh_work_derived_fields(migrated)
    return migrated


def build_existing_indexes(
    existing: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, str], list[str]], dict[tuple[str, str], list[str]]]:
    works_by_id: dict[str, dict[str, Any]] = {}
    source_index: dict[tuple[str, str], list[str]] = defaultdict(list)
    title_index: dict[tuple[str, str], list[str]] = defaultdict(list)
    if not existing:
        return works_by_id, source_index, title_index
    for raw_work in existing.get("works", []):
        work = migrate_existing_work(raw_work)
        wid = work["work_id"]
        works_by_id[wid] = work
        identity = work["identity"]
        platform = identity.get("platform")
        if not platform:
            continue
        if identity.get("source_work_id"):
            source_index[(platform, str(identity["source_work_id"]))].append(wid)
        title_index[(platform, normalize(identity.get("title") or work.get("title")))].append(wid)
    return works_by_id, source_index, title_index


def choose_existing_work(
    works_by_id: dict[str, dict[str, Any]],
    source_index: dict[tuple[str, str], list[str]],
    title_index: dict[tuple[str, str], list[str]],
    platform: str,
    title: str,
    author: str | None,
    source_work_id: str | None,
) -> dict[str, Any] | None:
    candidates: list[str] = []
    if source_work_id:
        candidates = source_index.get((platform, str(source_work_id)), [])
    if not candidates:
        candidates = title_index.get((platform, normalize(title)), [])
    compatible = []
    for wid in candidates:
        work = works_by_id[wid]
        existing_author = normalize(work.get("identity", {}).get("author"))
        if author and existing_author and existing_author != normalize(author):
            continue
        compatible.append(work)
    return compatible[0] if len(compatible) == 1 else None


def new_work(
    platform: str,
    title: str,
    author: str | None,
    source_work_id: str | None,
    work_url: str | None,
    canonical_group_id: str | None,
    profile: dict[str, Any] | None,
) -> dict[str, Any]:
    wid = make_work_id(platform, title, author, source_work_id)
    aliases = merged_aliases(
        profile.get("title") if profile else None,
        profile.get("aliases", []) if profile else [],
        exclude=title,
    )
    work = {
        "work_id": wid,
        "title": title,
        "aliases": copy.deepcopy(aliases),
        "platforms": [platform],
        "identity": {
            "platform": platform,
            "source_work_id": source_work_id,
            "canonical_group_id": canonical_group_id,
            "identity_status": "verified_source_id" if source_work_id else "provisional_platform_title",
            "title": title,
            "normalized_title": normalize(title),
            "author": author,
            "work_url": work_url,
            "aliases": copy.deepcopy(aliases),
            "provenance": [],
            "identity_conflicts": [],
        },
        "active_in_current_cohort": True,
        "ranking_positions": [],
        "target_chapters": CHAPTERS_PER_WORK,
        "evidence": {
            "declared_grade": profile.get("evidence_grade") if profile else None,
            "profile_reviewed_at": profile.get("reviewed_at") if profile else None,
        },
        "aggregate_profile_ref": (
            f"ranking-database.json#profile:{profile['title']}" if profile else None
        ),
        "aggregate_metrics": copy.deepcopy(profile.get("metrics")) if profile else None,
        "aggregate_craft": copy.deepcopy(profile.get("craft")) if profile else None,
        "aggregate_provenance": copy.deepcopy(profile.get("provenance", [])) if profile else [],
        "chapters": [default_chapter(number) for number in range(1, CHAPTERS_PER_WORK + 1)],
    }
    apply_profile_access(work["chapters"], profile)
    refresh_work_derived_fields(work)
    return work


def update_work_from_entry(
    work: dict[str, Any],
    platform: str,
    title: str,
    entry: dict[str, Any],
    profile: dict[str, Any] | None,
) -> None:
    identity = work["identity"]
    conflicts = identity.setdefault("identity_conflicts", [])
    for field, incoming in (
        ("source_work_id", entry.get("source_work_id")),
        ("author", entry.get("author")),
        ("work_url", entry.get("work_url")),
        ("canonical_group_id", entry.get("canonical_group_id")),
    ):
        if incoming and identity.get(field) and str(identity[field]) != str(incoming):
            conflict = {"field": field, "existing": identity[field], "incoming": incoming}
            if conflict not in conflicts:
                conflicts.append(conflict)
        elif incoming and not identity.get(field):
            identity[field] = incoming
    identity["platform"] = platform
    identity["title"] = identity.get("title") or title
    identity["normalized_title"] = normalize(identity["title"])
    identity["identity_status"] = (
        "conflicted" if conflicts else (
            "verified_source_id" if identity.get("source_work_id") else "provisional_platform_title"
        )
    )
    aliases = merged_aliases(
        work.get("aliases", []),
        identity.get("aliases", []),
        title,
        profile.get("title") if profile else None,
        profile.get("aliases", []) if profile else [],
        exclude=work.get("title") or identity.get("title"),
    )
    work["aliases"] = copy.deepcopy(aliases)
    identity["aliases"] = copy.deepcopy(aliases)
    work["platforms"] = [platform]
    work["active_in_current_cohort"] = True
    if profile:
        work.setdefault("evidence", {})["declared_grade"] = profile.get("evidence_grade")
        work["evidence"]["profile_reviewed_at"] = profile.get("reviewed_at")
        if not work.get("aggregate_profile_ref"):
            work["aggregate_profile_ref"] = f"ranking-database.json#profile:{profile['title']}"
        if not work.get("aggregate_metrics") and profile.get("metrics"):
            work["aggregate_metrics"] = copy.deepcopy(profile["metrics"])
        if not work.get("aggregate_craft") and profile.get("craft"):
            work["aggregate_craft"] = copy.deepcopy(profile["craft"])
        if not work.get("aggregate_provenance") and profile.get("provenance"):
            work["aggregate_provenance"] = copy.deepcopy(profile["provenance"])
        apply_profile_access(work["chapters"], profile)


def build_database(
    ranking: dict[str, Any],
    inventory: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    states = expand_inventory(inventory)
    states_by_id = {state["id"]: state for state in states}
    if len(states_by_id) != len(states):
        raise ValueError("ranking inventory generated duplicate chart-state ids")

    snapshot_to_state: dict[str, str] = {}
    for snapshot in ranking["snapshots"]:
        state_id = snapshot_state_id(snapshot, states)
        if state_id is None:
            raise ValueError(
                f"unmapped snapshot {snapshot['id']}; add a valid inventory_state_id or disambiguating section"
            )
        states_by_id[state_id]["linked_snapshot_ids"].append(snapshot["id"])
        states_by_id[state_id]["status"] = "snapshot_complete"
        snapshot_to_state[snapshot["id"]] = state_id

    profiles = profile_index(ranking)
    existing_by_id, source_index, title_index = build_existing_indexes(existing)
    works_by_id: dict[str, dict[str, Any]] = {}
    positions: list[dict[str, Any]] = []

    for snapshot in ranking["snapshots"]:
        sid = snapshot["id"]
        state_id = snapshot_to_state[sid]
        for entry in snapshot["entries"]:
            platform = snapshot["platform"]
            title = canonical_title(entry["title"], ranking)
            profile = profiles.get((platform, normalize(title)))
            author = entry.get("author") or (profile.get("author") if profile else None)
            source_work_id = entry.get("source_work_id") or (
                profile.get("source_work_id") if profile else None
            )
            work_url = entry.get("work_url") or (profile.get("work_url") if profile else None)
            canonical_group_id = entry.get("canonical_group_id") or (
                profile.get("canonical_group_id") if profile else None
            )
            work = choose_existing_work(
                existing_by_id,
                source_index,
                title_index,
                platform,
                title,
                author,
                str(source_work_id) if source_work_id is not None else None,
            )
            if work is None:
                candidate = new_work(
                    platform,
                    title,
                    author,
                    str(source_work_id) if source_work_id is not None else None,
                    work_url,
                    canonical_group_id,
                    profile,
                )
                while candidate["work_id"] in works_by_id and works_by_id[candidate["work_id"]]["title"] != title:
                    candidate["work_id"] = f"{candidate['work_id']}-2"
                work = candidate
            else:
                work = copy.deepcopy(work)
                enriched_entry = {
                    **entry,
                    "author": author,
                    "source_work_id": source_work_id,
                    "work_url": work_url,
                    "canonical_group_id": canonical_group_id,
                }
                update_work_from_entry(work, platform, title, enriched_entry, profile)

            wid = work["work_id"]
            if wid not in works_by_id:
                work["ranking_positions"] = []
                works_by_id[wid] = work
            else:
                work = works_by_id[wid]
                enriched_entry = {
                    **entry,
                    "author": author,
                    "source_work_id": source_work_id,
                    "work_url": work_url,
                    "canonical_group_id": canonical_group_id,
                }
                update_work_from_entry(work, platform, title, enriched_entry, profile)

            position = {
                "platform": platform,
                "inventory_state_id": state_id,
                "snapshot_id": sid,
                "snapshot_date": snapshot["snapshot_date"],
                "chart": snapshot["chart"],
                "category": snapshot["category"],
                "rank": entry["rank"],
                "display_title": entry["title"],
                "canonical_title": title,
                "author": author,
                "source_work_id": source_work_id,
                "work_id": wid,
            }
            positions.append(position)
            work["ranking_positions"].append(
                {
                    "inventory_state_id": state_id,
                    "snapshot_id": sid,
                    "platform": platform,
                    "rank": entry["rank"],
                }
            )

    # Preserve researched works that no longer appear in current ranking snapshots.
    for wid, existing_work in existing_by_id.items():
        if wid in works_by_id:
            continue
        if research_payload_present(existing_work):
            retained = copy.deepcopy(existing_work)
            retained["active_in_current_cohort"] = False
            works_by_id[wid] = retained

    for work in works_by_id.values():
        refresh_work_derived_fields(work)

    status_counter = Counter(state["status"] for state in states)
    active_ids = {position["work_id"] for position in positions}
    active_works = [works_by_id[wid] for wid in active_ids]
    populated_chapter_slots = sum(
        chapter.get("status") not in {"pending", "unavailable"}
        or bool(chapter.get("analysis"))
        or bool(chapter.get("reader_response_evidence"))
        for work in works_by_id.values()
        for chapter in work["chapters"]
    )
    return {
        "schema_version": "3.1",
        "database_name": "四平台排行榜與持久逐章研究庫",
        "generated_at": date.today().isoformat(),
        "declared_purpose": "非營利的小說教育、閱讀研究、編輯比較與寫作訓練",
        "raw_chapter_text_stored": False,
        "source_databases": ["ranking-inventory.json", "ranking-database.json"],
        "sync_policy": {
            "merge_safe": True,
            "research_fields_are_persistent": True,
            "ranking_sync_may_delete_research": False,
            "cross_platform_title_only_auto_merge": False,
        },
        "inventory": {
            "observed_at": inventory["observed_at"],
            "scope_note": inventory["scope_note"],
            "target_chart_states": len(states),
            "snapshot_complete_chart_states": status_counter["snapshot_complete"],
            "pending_chart_states": len(states) - status_counter["snapshot_complete"],
            "status_counts": dict(sorted(status_counter.items())),
            "chart_states": states,
        },
        "cohort": {
            "id": f"all-available-ranking-snapshots-{max(snapshot['snapshot_date'] for snapshot in ranking['snapshots'])}",
            "selection_policy": "納入ranking-database.json內全部可映射快照，不限類型；作品按平台身分分開，跨平台只接受明示連結。",
            "selected_snapshot_ids": [snapshot["id"] for snapshot in ranking["snapshots"]],
            "ranking_snapshot_count": len(ranking["snapshots"]),
            "ranking_positions": len(positions),
            "ranking_chapter_slots": len(positions) * CHAPTERS_PER_WORK,
            "active_unique_works": len(active_works),
            "active_target_chapter_slots": sum(work["target_chapters"] for work in active_works),
            "database_total_works": len(works_by_id),
            "populated_chapter_slots": populated_chapter_slots,
            "analyzed_chapter_records": sum(
                chapter.get("status") == "analyzed" and bool(chapter.get("analysis"))
                for work in works_by_id.values()
                for chapter in work["chapters"]
            ),
            "provenanced_chapter_records": sum(
                bool(chapter.get("source_url") and chapter.get("accessed_at"))
                for work in works_by_id.values()
                for chapter in work["chapters"]
            ),
            "reader_evidence_items": sum(
                len(chapter.get("reader_response_evidence") or [])
                for work in works_by_id.values()
                for chapter in work["chapters"]
            ),
            "target_chapters_per_work": CHAPTERS_PER_WORK,
            "identity_note": "同平台同作品優先使用平台作品ID；缺少ID時以平台、書名與作者建立暫定身分。跨平台同名不自動合併。",
        },
        "chapter_statuses": sorted(STATUSES),
        "analysis_fields": list(ANALYSIS_FIELDS),
        "ranking_positions": positions,
        "works": sorted(works_by_id.values(), key=lambda item: (item["title"], item["work_id"])),
    }


def research_preservation_errors(
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> list[str]:
    if not before:
        return []
    errors: list[str] = []
    after_by_id = {work["work_id"]: work for work in after.get("works", [])}
    for raw_work in before.get("works", []):
        old = migrate_existing_work(raw_work)
        if not research_payload_present(old):
            continue
        wid = old["work_id"]
        new = after_by_id.get(wid)
        if not new:
            errors.append(f"researched work would be removed: {wid} {old.get('title')}")
            continue
        old_identity = old.get("identity", {})
        new_identity = new.get("identity", {})
        if old.get("title") and new.get("title") != old.get("title"):
            errors.append(f"{wid}: canonical display title would change")
        old_aliases = {normalize(item) for item in old.get("aliases", [])}
        new_aliases = {normalize(item) for item in new.get("aliases", [])}
        if not old_aliases.issubset(new_aliases):
            errors.append(f"{wid}: work aliases would be removed")
        for field in ("title", "source_work_id", "author", "work_url", "canonical_group_id"):
            if old_identity.get(field) and new_identity.get(field) != old_identity.get(field):
                errors.append(f"{wid}: identity field would change: {field}")
        old_identity_aliases = {normalize(item) for item in old_identity.get("aliases", [])}
        new_identity_aliases = {normalize(item) for item in new_identity.get("aliases", [])}
        if not old_identity_aliases.issubset(new_identity_aliases):
            errors.append(f"{wid}: identity aliases would be removed")
        old_identity_provenance = old_identity.get("provenance", [])
        if any(item not in new_identity.get("provenance", []) for item in old_identity_provenance):
            errors.append(f"{wid}: identity provenance would be removed")
        for field in ("aggregate_metrics", "aggregate_craft", "aggregate_provenance"):
            old_value = old.get(field)
            if old_value not in (None, [], {}) and new.get(field) != old_value:
                errors.append(f"{wid}: aggregate research would change: {field}")
        new_chapters = {item["chapter_number"]: item for item in new.get("chapters", [])}
        for old_chapter in old.get("chapters", []):
            number = old_chapter["chapter_number"]
            new_chapter = new_chapters.get(number)
            if not new_chapter:
                errors.append(f"{wid} chapter {number}: researched chapter would be removed")
                continue
            for field in PERSISTENT_CHAPTER_FIELDS:
                old_value = old_chapter.get(field)
                if meaningful_persistent_value(field, old_value) and new_chapter.get(field) != old_value:
                    errors.append(f"{wid} chapter {number}: persistent field would change: {field}")
    return errors


def write_database(data: dict[str, Any], path: Path = RESEARCH_DB) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def find_forbidden_keys(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if normalize(key) in {normalize(item) for item in FORBIDDEN_RAW_TEXT_KEYS}:
                found.append(child_path)
            found.extend(find_forbidden_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(find_forbidden_keys(child, f"{path}[{index}]"))
    return found


def validate(data: dict[str, Any], strict: bool = False) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cohort = data.get("cohort", {})
    inventory = data.get("inventory", {})
    positions = data.get("ranking_positions", [])
    works = data.get("works", [])
    states = inventory.get("chart_states", [])
    selected_snapshots = cohort.get("selected_snapshot_ids", [])

    if data.get("schema_version") != "3.1":
        errors.append("chapter research schema_version must be 3.1")
    if data.get("raw_chapter_text_stored") is not False:
        errors.append("raw_chapter_text_stored must be false")
    forbidden = find_forbidden_keys(data)
    if forbidden:
        errors.append("forbidden raw-text fields: " + ", ".join(forbidden[:10]))
    policy = data.get("sync_policy", {})
    if not policy.get("merge_safe") or policy.get("ranking_sync_may_delete_research") is not False:
        errors.append("sync policy must guarantee research preservation")
    if cohort.get("ranking_positions") != len(positions):
        errors.append("ranking position count mismatch")
    if cohort.get("ranking_snapshot_count") != len(selected_snapshots):
        errors.append("ranking snapshot count mismatch")
    if len(set(selected_snapshots)) != len(selected_snapshots):
        errors.append("duplicate selected snapshot id")
    if cohort.get("ranking_chapter_slots") != len(positions) * CHAPTERS_PER_WORK:
        errors.append("ranking chapter slot count mismatch")
    if cohort.get("database_total_works") != len(works):
        errors.append("database work count mismatch")
    if inventory.get("target_chart_states") != len(states):
        errors.append("inventory target state count mismatch")

    state_ids = [state.get("id") for state in states]
    if len(set(state_ids)) != len(state_ids):
        errors.append("duplicate inventory chart-state id")
    linked_snapshots: list[str] = []
    for state in states:
        status = state.get("status")
        linked = state.get("linked_snapshot_ids", [])
        if status not in CHART_STATUSES:
            errors.append(f"{state.get('id')}: invalid chart status")
        if linked:
            linked_snapshots.extend(linked)
            if status != "snapshot_complete":
                errors.append(f"{state.get('id')}: linked snapshot without complete status")
        elif status == "snapshot_complete":
            errors.append(f"{state.get('id')}: complete status without snapshot")
    if sorted(linked_snapshots) != sorted(selected_snapshots):
        errors.append("inventory snapshot links do not match cohort")
    if len(set(linked_snapshots)) != len(linked_snapshots):
        errors.append("snapshot linked to multiple chart states")
    calculated_statuses = dict(sorted(Counter(state.get("status") for state in states).items()))
    if inventory.get("status_counts") != calculated_statuses:
        errors.append("chart status counts mismatch")

    valid_state_ids = set(state_ids)
    work_ids: set[str] = set()
    source_id_index: set[tuple[str, str]] = set()
    populated_records = 0
    analyzed_records = 0
    provenanced_records = 0
    reader_evidence_items = 0
    for work in works:
        wid = work.get("work_id")
        if wid in work_ids:
            errors.append(f"duplicate work id: {wid}")
        work_ids.add(wid)
        identity = work.get("identity", {})
        platform = identity.get("platform")
        source_work_id = identity.get("source_work_id")
        if source_work_id and platform:
            key = (platform, str(source_work_id))
            if key in source_id_index:
                errors.append(f"duplicate platform source work id: {key}")
            source_id_index.add(key)
        if not platform:
            warnings.append(f"{wid}: unresolved platform identity")
        if platform and work.get("platforms") != [platform]:
            errors.append(f"{wid}: work platform list must match identity platform")
        work_aliases = work.get("aliases", [])
        identity_aliases = identity.get("aliases", [])
        if {normalize(item) for item in work_aliases} != {
            normalize(item) for item in identity_aliases
        }:
            errors.append(f"{wid}: work and identity aliases disagree")
        normalized_aliases = [normalize(item) for item in work_aliases]
        if "" in normalized_aliases or len(normalized_aliases) != len(set(normalized_aliases)):
            errors.append(f"{wid}: aliases must be nonempty and unique after normalization")
        if normalize(work.get("title")) in set(normalized_aliases):
            errors.append(f"{wid}: canonical title must not be repeated as an alias")
        if identity.get("identity_status") in {"provisional_platform_title", "legacy_ambiguous"}:
            warnings.append(f"{wid}: provisional identity; add author or platform work id")
        if identity.get("identity_conflicts"):
            errors.append(f"{wid}: unresolved identity conflict")

        chapters = work.get("chapters", [])
        target = work.get("target_chapters", CHAPTERS_PER_WORK)
        aggregate_provenance = any(
            item.get("url") and item.get("range")
            for item in work.get("aggregate_provenance", [])
            if isinstance(item, dict)
        ) and bool(work.get("evidence", {}).get("profile_reviewed_at"))
        if len(chapters) != target:
            errors.append(f"{wid}: expected {target} chapter slots")
            continue
        if [item.get("chapter_number") for item in chapters] != list(range(1, target + 1)):
            errors.append(f"{wid}: chapter numbers must be sequential")
        for chapter in chapters:
            status = chapter.get("status")
            if status not in STATUSES:
                errors.append(f"{wid} chapter {chapter.get('chapter_number')}: invalid status")
            analysis = chapter.get("analysis")
            if analysis is not None:
                if not isinstance(analysis, dict):
                    errors.append(f"{wid} chapter {chapter.get('chapter_number')}: analysis must be object")
                else:
                    unknown = set(analysis) - set(ANALYSIS_FIELDS)
                    if unknown:
                        errors.append(f"{wid} chapter {chapter.get('chapter_number')}: unknown analysis fields {sorted(unknown)}")
            if status == "analyzed":
                if not analysis_is_complete(analysis):
                    errors.append(
                        f"{wid} chapter {chapter.get('chapter_number')}: analyzed status requires "
                        "the complete schema and nonempty core learning fields"
                    )
                if strict and (not chapter.get("source_url") or not chapter.get("accessed_at")):
                    errors.append(f"{wid} chapter {chapter.get('chapter_number')}: analyzed chapter lacks exact provenance")
                revisions = chapter.get("analysis_revisions") or []
                if strict and not revisions:
                    errors.append(
                        f"{wid} chapter {chapter.get('chapter_number')}: "
                        "analyzed chapter lacks preserved revision"
                    )
                revision_ids: set[str] = set()
                revision_fingerprints: set[str] = set()
                for revision in revisions:
                    revision_id = revision.get("revision_id")
                    fingerprint = revision.get("fingerprint")
                    if not revision_id or revision_id in revision_ids:
                        errors.append(
                            f"{wid} chapter {chapter.get('chapter_number')}: "
                            f"duplicate or missing revision id: {revision_id}"
                        )
                    revision_ids.add(revision_id)
                    if not fingerprint or fingerprint in revision_fingerprints:
                        errors.append(
                            f"{wid} chapter {chapter.get('chapter_number')}: "
                            f"duplicate or missing revision fingerprint: {fingerprint}"
                        )
                    revision_fingerprints.add(fingerprint)
                    expected_revision_fingerprint = json_fingerprint(
                        {
                            field: revision.get(field)
                            for field in CHAPTER_REVISION_FIELDS
                        }
                    )
                    if fingerprint != expected_revision_fingerprint:
                        errors.append(
                            f"{wid} chapter {chapter.get('chapter_number')}: "
                            f"revision fingerprint mismatch: {revision_id}"
                        )
                    if strict and not analysis_is_complete(revision.get("analysis")):
                        errors.append(
                            f"{wid} chapter {chapter.get('chapter_number')}: "
                            f"incomplete revision analysis: {revision_id}"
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
                        f"{wid} chapter {chapter.get('chapter_number')}: "
                        "active analysis revision does not resolve"
                    )
                if active_revision and chapter_revision_payload(chapter) != {
                    field: active_revision.get(field)
                    for field in CHAPTER_REVISION_FIELDS
                }:
                    errors.append(
                        f"{wid} chapter {chapter.get('chapter_number')}: "
                        "active fields diverge from preserved revision"
                    )
            if strict and status in {"catalog_only", "partial_preview", "full_text_read"}:
                exact_provenance = bool(chapter.get("source_url") and chapter.get("accessed_at"))
                if not chapter.get("access_basis"):
                    errors.append(
                        f"{wid} chapter {chapter.get('chapter_number')}: {status} lacks access basis"
                    )
                if not exact_provenance and not aggregate_provenance:
                    errors.append(
                        f"{wid} chapter {chapter.get('chapter_number')}: {status} lacks exact or aggregate provenance"
                    )
            computed_chapter_grade = chapter_evidence_grade(chapter)
            if chapter.get("evidence_grade") != computed_chapter_grade:
                errors.append(f"{wid} chapter {chapter.get('chapter_number')}: evidence grade mismatch")
            if status not in {"pending", "unavailable"} or analysis or chapter.get("reader_response_evidence"):
                populated_records += 1
            if status == "analyzed" and analysis:
                analyzed_records += 1
            if chapter.get("source_url") and chapter.get("accessed_at"):
                provenanced_records += 1
            reader_evidence_items += len(chapter.get("reader_response_evidence") or [])

        computed_grade, _ = compute_work_grade(work)
        if work.get("work_evidence_grade") != computed_grade:
            errors.append(f"{wid}: computed work grade mismatch")
        declared = work.get("evidence", {}).get("declared_grade")
        if declared in EVIDENCE_GRADES and GRADE_PRIORITY[declared] > GRADE_PRIORITY[computed_grade]:
            message = f"{wid}: declared grade {declared} exceeds computed grade {computed_grade}"
            (errors if strict else warnings).append(message)

    if cohort.get("populated_chapter_slots") != populated_records:
        errors.append("populated chapter slot count mismatch")
    if cohort.get("analyzed_chapter_records") != analyzed_records:
        errors.append("analyzed chapter record count mismatch")
    if cohort.get("provenanced_chapter_records") != provenanced_records:
        errors.append("provenanced chapter record count mismatch")
    if cohort.get("reader_evidence_items") != reader_evidence_items:
        errors.append("reader evidence item count mismatch")

    for position in positions:
        if position.get("inventory_state_id") not in valid_state_ids:
            errors.append(f"position references missing chart state: {position.get('snapshot_id')}")
        if position.get("snapshot_id") not in selected_snapshots:
            errors.append(f"position references unselected snapshot: {position.get('snapshot_id')}")
        if position.get("work_id") not in work_ids:
            errors.append(f"position references missing work: {position.get('work_id')}")
    return errors, warnings


def find_works(
    data: dict[str, Any], query: str, platform: str | None = None
) -> list[dict[str, Any]]:
    if query in {work.get("work_id") for work in data.get("works", [])}:
        return [work for work in data["works"] if work["work_id"] == query]
    key = normalize(query)
    exact: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    for work in data["works"]:
        if platform and work.get("identity", {}).get("platform") != platform:
            continue
        names = [work.get("title", ""), *work.get("aliases", []), *work.get("identity", {}).get("aliases", [])]
        normalized = [normalize(name) for name in names]
        if key in normalized:
            exact.append(work)
        elif any(key in name or name in key for name in normalized):
            partial.append(work)
    return exact or partial


def cmd_sync(args: argparse.Namespace) -> int:
    ranking = load_json(args.ranking_db)
    inventory = load_json(args.inventory_db)
    existing_path = args.database
    existing = load_json(existing_path) if existing_path.exists() else None
    if existing:
        forbidden = find_forbidden_keys(existing)
        if forbidden:
            print("refusing to synchronize a database containing raw-text fields", file=sys.stderr)
            return 1
    data = build_database(ranking, inventory, existing)
    preservation_errors = research_preservation_errors(existing, data)
    errors, warnings = validate(data, strict=False)
    if preservation_errors or errors:
        for error in [*preservation_errors, *errors]:
            print(f"- {error}", file=sys.stderr)
        return 1
    for warning in warnings[:20]:
        print(f"warning: {warning}", file=sys.stderr)
    if args.dry_run:
        print("DRY RUN: synchronization is valid and no research would be lost")
    else:
        write_database(data, args.output)
        print(f"synchronized {args.output} without overwriting persistent research")
    cohort = data["cohort"]
    print(
        f"{cohort['ranking_snapshot_count']} snapshots, {cohort['ranking_positions']} positions, "
        f"{cohort['active_unique_works']} active works, "
        f"{cohort['populated_chapter_slots']} chapter slots with access or research signals"
    )
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    print("note: init is a merge-safe compatibility alias for sync", file=sys.stderr)
    return cmd_sync(args)


def cmd_validate(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    errors, warnings = validate(data, strict=args.strict)
    if errors:
        print("INVALID")
        for error in errors:
            print(f"- {error}")
        for warning in warnings:
            print(f"warning: {warning}")
        return 1
    cohort = data["cohort"]
    inventory = data["inventory"]
    print(
        f"VALID: {inventory['target_chart_states']} chart targets, "
        f"{inventory['snapshot_complete_chart_states']} snapshots complete, "
        f"{cohort['active_unique_works']} active works, "
        f"{cohort['populated_chapter_slots']} populated chapter slots, "
        f"{cohort['analyzed_chapter_records']} analyzed"
    )
    if warnings:
        print(f"WARNINGS: {len(warnings)}")
        for warning in warnings[: args.warning_limit]:
            print(f"- {warning}")
    return 0


def cmd_coverage(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    statuses: Counter[str] = Counter()
    grades: Counter[str] = Counter()
    analyzed_works = 0
    identities: Counter[str] = Counter()
    for work in data["works"]:
        grades[work["work_evidence_grade"]] += 1
        identities[work.get("identity", {}).get("identity_status", "missing")] += 1
        counts = status_counts(work["chapters"])
        statuses.update(counts)
        if counts["analyzed"]:
            analyzed_works += 1
    cohort = data["cohort"]
    inventory = data["inventory"]
    print(
        f"榜單目標／已完成快照／待採集：{inventory['target_chart_states']}／"
        f"{inventory['snapshot_complete_chart_states']}／{inventory['pending_chart_states']}"
    )
    print(
        f"快照／榜位／榜位章節槽：{cohort['ranking_snapshot_count']}／"
        f"{cohort['ranking_positions']}／{cohort['ranking_chapter_slots']}"
    )
    print(
        f"有效作品／目標章節槽／已有存取或研究訊號：{cohort['active_unique_works']}／"
        f"{cohort['active_target_chapter_slots']}／{cohort['populated_chapter_slots']}"
    )
    print(
        f"完成逐章分析／具精確章節來源／讀者證據項目：{cohort['analyzed_chapter_records']}／"
        f"{cohort['provenanced_chapter_records']}／{cohort['reader_evidence_items']}"
    )
    print("章節狀態：" + ", ".join(f"{key}={statuses.get(key, 0)}" for key in sorted(STATUSES)))
    print("作品證據等級：" + ", ".join(f"{key}={grades.get(key, 0)}" for key in "ABCD"))
    print("作品身分狀態：" + ", ".join(f"{key}={value}" for key, value in sorted(identities.items())))
    print(f"已有逐章分析的作品：{analyzed_works}")
    return 0


def iter_inventory_rows(data: dict[str, Any], platform: str | None, status: str | None):
    for row in data["inventory"]["chart_states"]:
        if platform and row["platform"] != platform:
            continue
        if status and row["status"] != status:
            continue
        yield row


def print_inventory_rows(rows: list[dict[str, Any]], limit: int) -> None:
    if limit > 0:
        rows = rows[:limit]
    for row in rows:
        snapshots = ",".join(row["linked_snapshot_ids"]) or "-"
        print(
            f"{row['id']}\t{row['platform']}\t{row['chart']}\t{row['category']}\t"
            f"{row['status']}\t{snapshots}\t{row['url'] or '-'}"
        )


def cmd_inventory(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    print_inventory_rows(
        list(iter_inventory_rows(data, args.platform, args.status)), args.limit
    )
    return 0


def cmd_pending_charts(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    rows = [
        row
        for row in iter_inventory_rows(data, args.platform, None)
        if row["status"] != "snapshot_complete"
    ]
    print_inventory_rows(rows, args.limit)
    return 0


def cmd_cohort(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    for row in data["ranking_positions"]:
        print(
            f"{row['platform']}\t{row['chart']}\t{row['category']}\t"
            f"{row['rank']:>2}\t{row['display_title']}\t{row['work_id']}"
        )
    return 0


def cmd_work(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    works = find_works(data, args.query, args.platform)
    if not works:
        print(f"work not found: {args.query}", file=sys.stderr)
        return 1
    if len(works) > 1 and not args.all:
        print("ambiguous work; use --platform, a work id, or --all", file=sys.stderr)
        for work in works:
            print(
                f"{work['work_id']}\t{work['identity'].get('platform')}\t{work['title']}",
                file=sys.stderr,
            )
        return 1
    for work in works:
        if args.chapter:
            record = work["chapters"][args.chapter - 1]
            print(json.dumps({"work_id": work["work_id"], "title": work["title"], **record}, ensure_ascii=False, indent=2))
        else:
            summary = {key: value for key, value in work.items() if key != "chapters"}
            summary["chapter_status_counts"] = dict(status_counts(work["chapters"]))
            print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_queue(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    emitted = 0
    for work in data["works"]:
        if args.platform and work.get("identity", {}).get("platform") != args.platform:
            continue
        for chapter in work["chapters"]:
            if args.status and chapter["status"] != args.status:
                continue
            print(f"{work['work_id']}\t{work['title']}\t{chapter['chapter_number']}\t{chapter['status']}")
            emitted += 1
            if args.limit > 0 and emitted >= args.limit:
                return 0
    return 0


def cmd_chapter_template(_: argparse.Namespace) -> int:
    print(json.dumps(empty_analysis(), ensure_ascii=False, indent=2))
    return 0


def resolve_single_work(data: dict[str, Any], query: str, platform: str | None) -> dict[str, Any]:
    works = find_works(data, query, platform)
    if not works:
        raise ValueError(f"work not found: {query}")
    if len(works) != 1:
        choices = ", ".join(f"{work['work_id']} ({work['identity'].get('platform')})" for work in works)
        raise ValueError(f"ambiguous work; use work id or platform: {choices}")
    return works[0]


def cmd_upsert_chapter(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    try:
        work = resolve_single_work(data, args.work, args.platform)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    chapter = work["chapters"][args.chapter - 1]
    if chapter.get("status") == "analyzed" and chapter.get("analysis"):
        preserve_current_chapter_revision(chapter)
    if args.status:
        chapter["status"] = args.status
    for field, value in (
        ("catalog_title", args.catalog_title),
        ("source_url", args.source_url),
        ("accessed_at", args.accessed_at),
        ("access_basis", args.access_basis),
        ("storage_rights", args.storage_rights),
        ("excerpt_locator", args.excerpt_locator),
    ):
        if value is not None:
            chapter[field] = value
    if args.analysis_file:
        analysis = load_json(args.analysis_file)
        unknown = set(analysis) - set(ANALYSIS_FIELDS)
        if unknown:
            print(f"unknown analysis fields: {sorted(unknown)}", file=sys.stderr)
            return 1
        chapter["analysis"] = {**empty_analysis(), **analysis}
    if args.reader_evidence_file:
        evidence = load_json(args.reader_evidence_file)
        if not isinstance(evidence, list):
            print("reader evidence file must contain a JSON list", file=sys.stderr)
            return 1
        chapter["reader_response_evidence"] = evidence
    chapter["updated_at"] = date.today().isoformat()
    chapter["evidence_grade"] = chapter_evidence_grade(chapter)
    if chapter.get("status") == "analyzed" and chapter.get("analysis"):
        revision, _ = append_chapter_revision(
            chapter,
            chapter_revision_payload(chapter),
            chapter["updated_at"],
        )
        activate_chapter_revision(chapter, revision)
    refresh_work_derived_fields(work)
    refresh_database_derived_fields(data)
    errors, warnings = validate(data, strict=args.strict)
    if errors:
        print("update rejected", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("DRY RUN: chapter update is valid")
    else:
        write_database(data, args.database)
        print(f"updated {work['work_id']} chapter {args.chapter}")
    for warning in warnings[:10]:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


def cmd_migrate_revisions(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    appended = 0
    reused = 0
    for work in data.get("works", []):
        for chapter in work.get("chapters", []):
            if chapter.get("status") != "analyzed" or not chapter.get("analysis"):
                continue
            _, was_appended = preserve_current_chapter_revision(chapter)
            if was_appended:
                appended += 1
            else:
                reused += 1
        refresh_work_derived_fields(work)
    data["schema_version"] = "3.1"
    refresh_database_derived_fields(data)
    errors, warnings = validate(data, strict=True)
    if errors:
        print("revision migration rejected", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    if not args.dry_run:
        write_database(data, args.database)
    print(f"chapter revision migration: appended={appended}, reused={reused}")
    for warning in warnings[:10]:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


def cmd_update_identity(args: argparse.Namespace) -> int:
    data = load_json(args.database)
    try:
        work = resolve_single_work(data, args.work, args.platform)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    identity = work["identity"]
    for field, value in (
        ("author", args.author),
        ("source_work_id", args.source_work_id),
        ("work_url", args.work_url),
        ("canonical_group_id", args.canonical_group_id),
    ):
        if value is not None:
            identity[field] = value
    if args.provenance_file:
        provenance = load_json(args.provenance_file)
        if isinstance(provenance, dict):
            provenance = [provenance]
        if not isinstance(provenance, list) or not all(
            isinstance(item, dict) for item in provenance
        ):
            print("identity provenance file must contain an object or object list", file=sys.stderr)
            return 1
        existing = identity.setdefault("provenance", [])
        for item in provenance:
            if item not in existing:
                existing.append(item)
    identity["identity_status"] = (
        "verified_source_id" if identity.get("source_work_id") else "provisional_platform_title"
    )
    refresh_database_derived_fields(data)
    errors, warnings = validate(data, strict=False)
    if errors:
        print("identity update rejected", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("DRY RUN: identity update is valid")
    else:
        write_database(data, args.database)
        print(f"updated identity for {work['work_id']}")
    for warning in warnings[:10]:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


def add_database_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path, default=RESEARCH_DB)


def add_sync_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ranking-db", type=Path, default=RANKING_DB)
    parser.add_argument("--inventory-db", type=Path, default=INVENTORY_DB)
    parser.add_argument("--database", type=Path, default=RESEARCH_DB, help="existing database to merge")
    parser.add_argument("--output", type=Path, default=RESEARCH_DB)
    parser.add_argument("--dry-run", action="store_true")


def add_inventory_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    parser.add_argument("--limit", type=int, default=0, help="0 means no limit")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="merge ranking changes without losing research")
    add_sync_arguments(sync)
    init = sub.add_parser("init", help="compatibility alias for merge-safe sync")
    add_sync_arguments(init)

    validate_parser = sub.add_parser("validate", help="validate structure, evidence, and identity")
    add_database_argument(validate_parser)
    validate_parser.add_argument("--strict", action="store_true")
    validate_parser.add_argument("--warning-limit", type=int, default=20)

    coverage = sub.add_parser("coverage", help="show honest ranking and research coverage")
    add_database_argument(coverage)

    inventory_parser = sub.add_parser("inventory", help="list discovered and inferred chart targets")
    add_database_argument(inventory_parser)
    add_inventory_filters(inventory_parser)
    inventory_parser.add_argument("--status", choices=sorted(CHART_STATUSES))

    pending = sub.add_parser("pending-charts", help="list chart targets without a snapshot")
    add_database_argument(pending)
    add_inventory_filters(pending)

    cohort = sub.add_parser("cohort", help="list ranking positions in available snapshots")
    add_database_argument(cohort)

    work = sub.add_parser("work", help="show a work or one chapter")
    add_database_argument(work)
    work.add_argument("query")
    work.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    work.add_argument("--chapter", type=int, choices=range(1, CHAPTERS_PER_WORK + 1))
    work.add_argument("--all", action="store_true")

    queue = sub.add_parser("queue", help="show chapter research queue")
    add_database_argument(queue)
    queue.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    queue.add_argument("--status", choices=sorted(STATUSES), default="pending")
    queue.add_argument("--limit", type=int, default=20)

    sub.add_parser("chapter-template", help="print the complete chapter-analysis JSON template")

    migrate_revisions = sub.add_parser(
        "migrate-revisions",
        help="preserve every analyzed chapter as an immutable revision",
    )
    add_database_argument(migrate_revisions)
    migrate_revisions.add_argument("--dry-run", action="store_true")

    upsert = sub.add_parser("upsert-chapter", help="safely add or update one chapter research record")
    add_database_argument(upsert)
    upsert.add_argument("--work", required=True, help="work id or title")
    upsert.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    upsert.add_argument("--chapter", type=int, required=True, choices=range(1, CHAPTERS_PER_WORK + 1))
    upsert.add_argument("--status", choices=sorted(STATUSES))
    upsert.add_argument("--catalog-title")
    upsert.add_argument("--source-url")
    upsert.add_argument("--accessed-at")
    upsert.add_argument("--access-basis")
    upsert.add_argument("--storage-rights")
    upsert.add_argument("--excerpt-locator")
    upsert.add_argument("--analysis-file", type=Path)
    upsert.add_argument("--reader-evidence-file", type=Path)
    upsert.add_argument("--strict", action="store_true")
    upsert.add_argument("--dry-run", action="store_true")

    identity = sub.add_parser("update-identity", help="add author, source id, URL, or explicit cross-platform group")
    add_database_argument(identity)
    identity.add_argument("--work", required=True, help="work id or title")
    identity.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    identity.add_argument("--author")
    identity.add_argument("--source-work-id")
    identity.add_argument("--work-url")
    identity.add_argument("--canonical-group-id")
    identity.add_argument("--provenance-file", type=Path)
    identity.add_argument("--dry-run", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    handlers = {
        "sync": cmd_sync,
        "init": cmd_init,
        "validate": cmd_validate,
        "coverage": cmd_coverage,
        "inventory": cmd_inventory,
        "pending-charts": cmd_pending_charts,
        "cohort": cmd_cohort,
        "work": cmd_work,
        "queue": cmd_queue,
        "chapter-template": cmd_chapter_template,
        "migrate-revisions": cmd_migrate_revisions,
        "upsert-chapter": cmd_upsert_chapter,
        "update-identity": cmd_update_identity,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Query and validate the bundled web-fiction ranking and craft database."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any


DB_PATH = Path(__file__).resolve().parents[1] / "references" / "ranking-database.json"
GRADES = {"A", "B", "C", "D"}
CHART_ALIASES = {
    "monthly": "月票",
    "sales": "暢銷",
    "reading": "閱讀",
    "recommendation": "推薦",
    "collection": "收藏",
    "featured": "精選熱門",
    "category": "分類閱讀",
}


def load_database(path: Path = DB_PATH) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s\-—_:：,，。.!！?？()（）\[\]【】《》〈〉「」『』]+", "", value)


def canonical_title(title: str, data: dict[str, Any]) -> str:
    aliases = data.get("title_aliases", {})
    direct = aliases.get(title, title)
    normalized_aliases = {normalize(alias): target for alias, target in aliases.items()}
    return normalized_aliases.get(normalize(direct), direct)


def ranking_identity_key(snapshot: dict[str, Any], entry: dict[str, Any], data: dict[str, Any]) -> tuple[str, str, str]:
    platform = snapshot["platform"]
    source_work_id = entry.get("source_work_id")
    if source_work_id is not None:
        return platform, "source", str(source_work_id)
    title = canonical_title(entry["title"], data)
    author = entry.get("author") or ""
    return platform, normalize(title), normalize(author)


def matches(value: str, query: str | None, *, chart: bool = False) -> bool:
    if not query:
        return True
    mapped = CHART_ALIASES.get(query.casefold(), query) if chart else query
    return normalize(mapped) in normalize(value)


def selected_snapshots(data: dict[str, Any], args: argparse.Namespace) -> list[dict[str, Any]]:
    rows = []
    for snapshot in data["snapshots"]:
        if getattr(args, "platform", None) and snapshot["platform"] != args.platform:
            continue
        if not matches(snapshot["chart"], getattr(args, "chart", None), chart=True):
            continue
        if not matches(snapshot["category"], getattr(args, "category", None)):
            continue
        if getattr(args, "date", None) and snapshot["snapshot_date"] != args.date:
            continue
        rows.append(snapshot)
    return sorted(rows, key=lambda item: (item["snapshot_date"], item["platform"], item["chart"], item["category"]))


def cmd_validate(data: dict[str, Any], _: argparse.Namespace) -> int:
    errors: list[str] = []
    platform_ids = {item.get("id") for item in data.get("platforms", [])}
    for platform in data.get("platforms", []):
        pid = platform.get("id", "<missing-id>")
        if not isinstance(platform.get("user_trust"), bool):
            errors.append(f"{pid}: user_trust must be boolean")
        if not platform.get("full_text_storage_rights"):
            errors.append(f"{pid}: missing full_text_storage_rights")
    trusted_ids = set(data.get("coverage_policy", {}).get("user_trusted_sources", []))
    if not trusted_ids.issubset(platform_ids):
        errors.append("coverage_policy.user_trusted_sources contains an unknown platform")
    policy = data.get("coverage_policy", {})
    if not policy.get("declared_purpose"):
        errors.append("coverage_policy.declared_purpose is required")
    if policy.get("public_distribution_of_chapter_text") is not False:
        errors.append("coverage_policy.public_distribution_of_chapter_text must be false")
    required_assessment = {
        "purpose_and_commerciality",
        "nature_of_work",
        "amount_and_proportion",
        "market_or_substitution_effect",
    }
    if not required_assessment.issubset(set(policy.get("use_assessment_fields", []))):
        errors.append("coverage_policy.use_assessment_fields is incomplete")
    snapshot_ids: set[str] = set()
    for snapshot in data.get("snapshots", []):
        sid = snapshot.get("id", "<missing-id>")
        if sid in snapshot_ids:
            errors.append(f"duplicate snapshot id: {sid}")
        snapshot_ids.add(sid)
        for field in ("platform", "chart", "category", "snapshot_date", "source_type", "official_status", "source_url"):
            if not snapshot.get(field):
                errors.append(f"{sid}: missing {field}")
        if snapshot.get("platform") not in platform_ids:
            errors.append(f"{sid}: unknown platform {snapshot.get('platform')}")
        entries = snapshot.get("entries", [])
        if len(entries) != 10:
            errors.append(f"{sid}: expected 10 entries, got {len(entries)}")
        ranks = [entry.get("rank") for entry in entries]
        if ranks != list(range(1, 11)):
            errors.append(f"{sid}: ranks must be 1..10 in order")
        if any(not entry.get("title") for entry in entries):
            errors.append(f"{sid}: blank title")
        for entry in entries:
            for field in ("author", "source_work_id", "work_url", "canonical_group_id"):
                if field in entry and entry[field] is not None and not isinstance(entry[field], (str, int)):
                    errors.append(f"{sid} rank {entry.get('rank')}: {field} must be string or integer")

    profile_names: set[str] = set()
    for profile in data.get("profiles", []):
        title = profile.get("title", "<missing-title>")
        key = normalize(title)
        if key in profile_names:
            errors.append(f"duplicate profile: {title}")
        profile_names.add(key)
        if profile.get("evidence_grade") not in GRADES:
            errors.append(f"{title}: invalid evidence grade")
        access = profile.get("access", {})
        requested = access.get("requested", 0)
        complete = access.get("complete_text_read", 0)
        partial = access.get("partial_preview", 0)
        catalog = access.get("catalog_titles", 0)
        if any(not isinstance(value, int) or value < 0 for value in (requested, complete, partial, catalog)):
            errors.append(f"{title}: chapter coverage must be non-negative integers")
        if complete > requested or partial > requested or catalog > requested:
            errors.append(f"{title}: coverage exceeds requested range")
        if profile.get("platform") not in platform_ids:
            errors.append(f"{title}: unknown platform {profile.get('platform')}")

    if errors:
        print("INVALID")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"VALID: {len(platform_ids)} platforms, "
        f"{len(data.get('snapshots', []))} top-ten snapshots, "
        f"{len(data.get('profiles', []))} explicit craft profiles"
    )
    return 0


def cmd_platforms(data: dict[str, Any], _: argparse.Namespace) -> int:
    counts = Counter(snapshot["platform"] for snapshot in data["snapshots"])
    latest: dict[str, str] = {}
    for snapshot in data["snapshots"]:
        latest[snapshot["platform"]] = max(latest.get(snapshot["platform"], ""), snapshot["snapshot_date"])
    for platform in data["platforms"]:
        pid = platform["id"]
        trust = "使用者信任" if platform.get("user_trust") else "未指定信任"
        print(
            f"{pid}\t{platform['display_name']}\t{platform['status']}\t{trust}\t"
            f"快照 {counts[pid]}\t最新 {latest.get(pid, '-')}\t{platform['base_url']}"
        )
    return 0


def cmd_charts(data: dict[str, Any], args: argparse.Namespace) -> int:
    rows = selected_snapshots(data, args)
    if not rows:
        print("No matching snapshots.", file=sys.stderr)
        return 1
    for row in rows:
        print(f"{row['id']}\t{row['snapshot_date']}\t{row['platform']}\t{row['chart']}\t{row['category']}\t{row['official_status']}")
    return 0


def cmd_top(data: dict[str, Any], args: argparse.Namespace) -> int:
    rows = selected_snapshots(data, args)
    if not rows:
        print("No matching snapshots.", file=sys.stderr)
        return 1
    for index, row in enumerate(rows):
        if index:
            print()
        print(f"[{row['snapshot_date']}] {row['platform']}｜{row['chart']}｜{row['category']}｜{row['official_status']}")
        for entry in row["entries"]:
            print(f"{entry['rank']:>2}. {entry['title']}")
        print(f"來源：{row['source_url']}")
    return 0


def profile_candidates(profile: dict[str, Any]) -> list[str]:
    return [profile["title"], *profile.get("aliases", [])]


def pending_profile(title: str, platforms: list[str]) -> dict[str, Any]:
    craft_fields = (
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
    )
    return {
        "title": title,
        "aliases": [],
        "platforms_seen": platforms,
        "evidence_grade": "D",
        "access": {
            "requested": 50,
            "complete_text_read": 0,
            "partial_preview": 0,
            "catalog_titles": 0,
            "storage": "metadata_only",
            "authorization_basis": None,
        },
        "craft": {field: None for field in craft_fields},
        "evidence_note": "目前只有排行榜資料；所有五十章技法欄位均為待研究，不能據此推論正文文風。",
        "reviewed_at": None,
    }


def cmd_profile(data: dict[str, Any], args: argparse.Namespace) -> int:
    query = normalize(canonical_title(args.title, data))
    exact = []
    partial = []
    for profile in data["profiles"]:
        candidates = [normalize(canonical_title(value, data)) for value in profile_candidates(profile)]
        if query in candidates:
            exact.append(profile)
        elif any(query in candidate or candidate in query for candidate in candidates):
            partial.append(profile)
    results = exact or partial
    if not results:
        ranked: dict[str, dict[str, Any]] = {}
        for snapshot in data["snapshots"]:
            for entry in snapshot["entries"]:
                title = canonical_title(entry["title"], data)
                key = normalize(title)
                ranked.setdefault(key, {"title": title, "platforms": set()})["platforms"].add(snapshot["platform"])
        ranked_exact = ranked.get(query)
        ranked_partial = [value for key, value in ranked.items() if query in key or key in query]
        virtual = [ranked_exact] if ranked_exact else ranked_partial
        if not virtual:
            print(f"Title not found in profiles or ranking snapshots: {args.title}", file=sys.stderr)
            return 1
        for item in virtual:
            print(json.dumps(pending_profile(item["title"], sorted(item["platforms"])), ensure_ascii=False, indent=2))
        return 0
    for profile in results:
        print(json.dumps(profile, ensure_ascii=False, indent=2))
    return 0


def cmd_duplicates(data: dict[str, Any], args: argparse.Namespace) -> int:
    rows = selected_snapshots(data, args)
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for row in rows:
        for entry in row["entries"]:
            canonical = canonical_title(entry["title"], data)
            key = normalize(canonical)
            counts[key] += 1
            display.setdefault(key, canonical)
    found = [(count, display[key]) for key, count in counts.items() if count >= args.min_count]
    for count, title in sorted(found, key=lambda item: (-item[0], item[1])):
        print(f"{count}\t{title}")
    if not found:
        print("No duplicates in the selected snapshots.")
    return 0


def cmd_coverage(data: dict[str, Any], _: argparse.Namespace) -> int:
    ranked: dict[tuple[str, str, str], str] = {}
    for snapshot in data["snapshots"]:
        for entry in snapshot["entries"]:
            title = canonical_title(entry["title"], data)
            ranked.setdefault(ranking_identity_key(snapshot, entry, data), title)
    profiles = {
        (profile["platform"], normalize(canonical_title(profile["title"], data))): profile
        for profile in data["profiles"]
    }
    default_grade = data["coverage_policy"].get("default_unprofiled_grade", "D")
    grades: Counter[str] = Counter()
    profiled_identity_keys: set[tuple[str, str, str]] = set()
    for key, title in ranked.items():
        profile = profiles.get((key[0], normalize(title)))
        if profile:
            grades[profile["evidence_grade"]] += 1
            profiled_identity_keys.add(key)
        else:
            grades[default_grade] += 1
    complete_50 = sum(
        profile.get("access", {}).get("complete_text_read", 0) >= 50
        for (platform, normalized_title), profile in profiles.items()
        if any(key[0] == platform and normalize(title) == normalized_title for key, title in ranked.items())
    )
    print(f"排行榜平台身分作品：{len(ranked)}")
    print(f"已有明示技法檔案：{len(profiled_identity_keys)}")
    print(f"已完整讀取前五十章：{complete_50}")
    print("證據等級：" + ", ".join(f"{grade}={grades.get(grade, 0)}" for grade in "ABCD"))
    print("提醒：跨平台同名不自動合併；D 代表只有排名資料，不代表作品品質較低。")
    return 0


def add_filters(parser: argparse.ArgumentParser, require_platform: bool = False) -> None:
    parser.add_argument("--platform", required=require_platform)
    parser.add_argument("--chart")
    parser.add_argument("--category")
    parser.add_argument("--date")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="validate schema and top-ten invariants")
    sub.add_parser("platforms", help="list platforms and snapshot coverage")
    charts = sub.add_parser("charts", help="list matching chart snapshots")
    add_filters(charts)
    top = sub.add_parser("top", help="print matching top-ten lists")
    add_filters(top, require_platform=True)
    profile = sub.add_parser("profile", help="print a structured craft profile")
    profile.add_argument("title")
    duplicate = sub.add_parser("duplicates", help="count repeated titles across selected snapshots")
    add_filters(duplicate)
    duplicate.add_argument("--min-count", type=int, default=2)
    sub.add_parser("coverage", help="summarize ranking and first-fifty coverage")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    data = load_database()
    handlers = {
        "validate": cmd_validate,
        "platforms": cmd_platforms,
        "charts": cmd_charts,
        "top": cmd_top,
        "profile": cmd_profile,
        "duplicates": cmd_duplicates,
        "coverage": cmd_coverage,
    }
    return handlers[args.command](data, args)


if __name__ == "__main__":
    raise SystemExit(main())

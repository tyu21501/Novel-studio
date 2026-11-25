#!/usr/bin/env python3
"""Build evidence-scoped fiction craft learning briefs from research records.

The script never treats ranking-only or empty chapter slots as prose evidence.
It extracts populated observations; the novelist/editor adapts them to the
active project's adaptation profile rather than imitating source wording.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from user_corpus_storage import load_database as load_corpus_database


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "references" / "chapter-research-database.json"
CORPUS_DB_PATH = ROOT / "references" / "user-corpus-research.json"
GRADE_PRIORITY = {"D": 1, "C": 2, "B": 3, "A": 4}

DIMENSIONS = {
    "scene_function": "場景功能",
    "scene_engine": "場景引擎",
    "character_goal_or_orientation": "人物目標或取向",
    "pressure_or_counterforce": "壓力或反作用力",
    "turn_or_reinterpretation": "轉折或重新理解",
    "outcome_or_state_change": "結果或狀態變化",
    "narrative_viewpoint_and_distance": "視角與敘事距離",
    "prose_style": "文風",
    "writing_methods": "寫作風格與方式",
    "diction": "寫作用語",
    "internet_language": "網路用語",
    "dialogue_script": "對白、台詞與表演",
    "paragraph_line_rhythm": "每段每行與句段節奏",
    "chapter_opening": "章首",
    "chapter_ending": "章尾",
    "cross_chapter_transition": "承先啟後與下一章開啟方式",
    "hook_and_payoff": "鉤子、承諾與回報",
    "strengths": "有效優勢",
    "weaknesses": "風險與弱點",
    "transferable_mechanisms": "可轉移機制",
    "distinctive_fingerprints": "作品特有指紋",
    "reader_response_evidence": "讀者反應證據",
}
PROJECT_PROFILE_FIELDS = (
    "form",
    "publication_context",
    "audience",
    "platform",
    "genre_and_promises",
    "viewpoint_and_narrative_distance",
    "language_and_register",
    "realism_level",
    "tone_and_emotional_range",
    "humor_policy",
    "pacing_and_chapter_scale",
    "paragraph_and_format_convention",
    "hard_constraints",
    "target_weaknesses",
    "accepted_voice_evidence",
)
AGGREGATE_FIELD_ALIASES = {
    "chapter_opening": "chapter_openings",
    "chapter_ending": "chapter_endings",
}
CATALOG_ALLOWED_DIMENSIONS = {
    "writing_methods",
    "chapter_opening",
    "chapter_ending",
    "cross_chapter_transition",
}


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_research_data(
    ranking_database: Path = DB_PATH,
    corpus_database: Path | None = CORPUS_DB_PATH,
) -> dict[str, Any]:
    """Merge derivative user-corpus research into the learning view.

    Ranking records remain untouched. Corpus works already use the same sparse
    chapter-analysis shape, so only summary counts need to be combined.
    """
    data = copy.deepcopy(load_json(ranking_database))
    if corpus_database is None or not corpus_database.exists():
        return data
    corpus = load_corpus_database(corpus_database)
    existing_ids = {work.get("work_id") for work in data.get("works", [])}
    corpus_works = [
        copy.deepcopy(work)
        for work in corpus.get("works", [])
        if work.get("work_id") not in existing_ids
    ]
    data.setdefault("works", []).extend(corpus_works)
    analyzed = sum(
        chapter.get("status") == "analyzed"
        for work in corpus_works
        for chapter in work.get("chapters", [])
    )
    provenanced = sum(
        chapter.get("status") == "analyzed" and bool(chapter.get("excerpt_locator"))
        for work in corpus_works
        for chapter in work.get("chapters", [])
    )
    reader_items = sum(
        len(chapter.get("reader_response_evidence") or [])
        for work in corpus_works
        for chapter in work.get("chapters", [])
    )
    cohort = data.setdefault("cohort", {})
    cohort["database_total_works"] = int(cohort.get("database_total_works") or 0) + len(corpus_works)
    cohort["analyzed_chapter_records"] = int(cohort.get("analyzed_chapter_records") or 0) + analyzed
    cohort["provenanced_chapter_records"] = int(cohort.get("provenanced_chapter_records") or 0) + provenanced
    cohort["reader_evidence_items"] = int(cohort.get("reader_evidence_items") or 0) + reader_items
    data["user_corpus_summary"] = {
        "database": corpus_database.name,
        "work_count": len(corpus_works),
        "target_chapters": sum(int(work.get("target_chapters") or 0) for work in corpus_works),
        "analyzed_chapters": analyzed,
    }
    return data


def normalize(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s\-—_:：,，。.!！?？()（）\[\]【】《》〈〉「」『』]+", "", value)


def flatten_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (int, float, bool)):
        return [str(value)]
    if isinstance(value, list):
        flattened: list[str] = []
        for item in value:
            flattened.extend(flatten_values(item))
        return flattened
    if isinstance(value, dict):
        return [
            f"{key}：{item}"
            for key, child in value.items()
            for item in flatten_values(child)
        ]
    return [str(value)]


def chapter_counts(work: dict[str, Any]) -> Counter[str]:
    return Counter(chapter.get("status", "pending") for chapter in work.get("chapters", []))


def populated_dimension_count(work: dict[str, Any]) -> int:
    dimensions: set[str] = set()
    craft = work.get("aggregate_craft") or {}
    for dimension in DIMENSIONS:
        aggregate_key = AGGREGATE_FIELD_ALIASES.get(dimension, dimension)
        if flatten_values(craft.get(aggregate_key)):
            dimensions.add(dimension)
    for chapter in work.get("chapters", []):
        analysis = chapter.get("analysis") or {}
        for dimension in DIMENSIONS:
            if flatten_values(analysis.get(dimension)):
                dimensions.add(dimension)
    return len(dimensions)


def learning_scope(work: dict[str, Any]) -> dict[str, Any]:
    counts = chapter_counts(work)
    analyzed_numbers = [
        chapter["chapter_number"]
        for chapter in work.get("chapters", [])
        if chapter.get("status") == "analyzed" and chapter.get("analysis")
    ]
    aggregate = bool(work.get("aggregate_craft"))
    dimensions = populated_dimension_count(work)
    if analyzed_numbers:
        scope = "chapter_analysis"
    elif aggregate and work.get("work_evidence_grade") in {"A", "B"}:
        scope = "aggregate_profile"
    elif counts["catalog_only"]:
        scope = "catalog_progression_only"
    else:
        scope = "ranking_only"
    return {
        "scope": scope,
        "computed_grade": work.get("work_evidence_grade", "D"),
        "analyzed_chapters": analyzed_numbers,
        "full_text_read_pending_analysis": counts["full_text_read"],
        "partial_preview": counts["partial_preview"],
        "catalog_only": counts["catalog_only"],
        "aggregate_profile_available": aggregate,
        "populated_learning_dimensions": dimensions,
    }


def is_eligible(work: dict[str, Any], min_grade: str) -> bool:
    grade = work.get("work_evidence_grade", "D")
    scope = learning_scope(work)
    if GRADE_PRIORITY.get(grade, 0) < GRADE_PRIORITY[min_grade]:
        return False
    if scope["populated_learning_dimensions"] <= 0:
        return False
    if scope["scope"] in {"chapter_analysis", "aggregate_profile"}:
        return True
    return scope["scope"] == "catalog_progression_only" and GRADE_PRIORITY[min_grade] <= GRADE_PRIORITY["C"]


def work_categories(work: dict[str, Any], positions: dict[str, dict[str, Any]]) -> set[str]:
    categories = set()
    for position in work.get("ranking_positions", []):
        snapshot = positions.get(position.get("snapshot_id"), {})
        if snapshot.get("category"):
            categories.add(snapshot["category"])
    return categories


def select_works(data: dict[str, Any], args: argparse.Namespace) -> list[dict[str, Any]]:
    requested_ids = set(args.work_id or [])
    requested_titles = [normalize(value) for value in (args.title or [])]
    positions = {
        position["snapshot_id"]: position for position in data.get("ranking_positions", [])
    }
    candidates: list[dict[str, Any]] = []
    for work in data.get("works", []):
        identity = work.get("identity", {})
        if args.platform and identity.get("platform") != args.platform:
            continue
        if args.category and normalize(args.category) not in {
            normalize(category) for category in work_categories(work, positions)
        }:
            continue
        if requested_ids and work.get("work_id") not in requested_ids:
            continue
        if requested_titles:
            names = [
                work.get("title", ""),
                *work.get("aliases", []),
                *identity.get("aliases", []),
            ]
            if not any(query in {normalize(name) for name in names} for query in requested_titles):
                continue
        if not is_eligible(work, args.min_grade):
            continue
        candidates.append(work)

    candidates.sort(
        key=lambda work: (
            -GRADE_PRIORITY.get(work.get("work_evidence_grade", "D"), 0),
            -len(learning_scope(work)["analyzed_chapters"]),
            -learning_scope(work)["populated_learning_dimensions"],
            work.get("title", ""),
        )
    )
    if requested_ids or requested_titles:
        return candidates
    return candidates[: args.max_works]


def values_by_dimension(work: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {key: [] for key in DIMENSIONS}
    craft = work.get("aggregate_craft") or {}
    provenance = work.get("aggregate_provenance") or []
    catalog_only_scope = learning_scope(work)["scope"] == "catalog_progression_only"
    for dimension in DIMENSIONS:
        if catalog_only_scope and dimension not in CATALOG_ALLOWED_DIMENSIONS:
            continue
        aggregate_key = AGGREGATE_FIELD_ALIASES.get(dimension, dimension)
        for value in flatten_values(craft.get(aggregate_key)):
            result[dimension].append(
                {
                    "value": value,
                    "evidence_scope": "aggregate_profile",
                    "chapter": None,
                    "provenance": provenance,
                }
            )
    for chapter in work.get("chapters", []):
        analysis = chapter.get("analysis") or {}
        if chapter.get("status") != "analyzed":
            continue
        for dimension in DIMENSIONS:
            for value in flatten_values(analysis.get(dimension)):
                result[dimension].append(
                    {
                        "value": value,
                        "evidence_scope": "chapter_analysis",
                        "chapter": chapter["chapter_number"],
                        "provenance": {
                            "source_url": chapter.get("source_url"),
                            "accessed_at": chapter.get("accessed_at"),
                            "excerpt_locator": chapter.get("excerpt_locator"),
                        },
                    }
                )
    return result


def build_brief(data: dict[str, Any], works: list[dict[str, Any]]) -> dict[str, Any]:
    work_rows = []
    dimension_by_work: dict[str, dict[str, list[dict[str, Any]]]] = {}
    warnings: list[str] = []
    for work in works:
        wid = work["work_id"]
        scope = learning_scope(work)
        work_rows.append(
            {
                "work_id": wid,
                "title": work["title"],
                "platform": work.get("identity", {}).get("platform"),
                "identity_status": work.get("identity", {}).get("identity_status"),
                "evidence": scope,
            }
        )
        dimension_by_work[wid] = values_by_dimension(work)
        if scope["scope"] == "aggregate_profile":
            warnings.append(f"《{work['title']}》目前只有聚合技法檔案，不能冒充逐章分析。")
        elif scope["scope"] == "catalog_progression_only":
            warnings.append(
                f"《{work['title']}》只有目錄／章名層證據，只能用於進度承諾、章名與跨章節點，不能推論正文文風、用語、對白或段落節奏。"
            )
        if work.get("identity", {}).get("identity_status") != "verified_source_id":
            warnings.append(f"《{work['title']}》作品身分仍為暫定，跨站比較前應補平台作品ID與作者。")

    matrix: dict[str, Any] = {}
    for dimension, label in DIMENSIONS.items():
        by_work: dict[str, list[dict[str, Any]]] = {}
        work_presence: Counter[str] = Counter()
        display_value: dict[str, str] = {}
        for work in works:
            wid = work["work_id"]
            observations = dimension_by_work[wid][dimension]
            if observations:
                by_work[wid] = observations
            seen_in_work: set[str] = set()
            for observation in observations:
                key = normalize(observation["value"])
                display_value.setdefault(key, observation["value"])
                seen_in_work.add(key)
            for key in seen_in_work:
                work_presence[key] += 1
        shared = [
            {
                "pattern": display_value[key],
                "work_count": count,
                "confidence": "cross_work_exact_match",
            }
            for key, count in work_presence.most_common()
            if count >= 2
        ]
        distinctive = [
            {
                "pattern": display_value[key],
                "work_count": count,
                "transfer_caution": "單一作品指紋；只在符合主動專案需求時抽象化使用",
            }
            for key, count in work_presence.most_common()
            if count == 1
        ]
        matrix[dimension] = {
            "label": label,
            "works_with_evidence": len(by_work),
            "shared_exact_patterns": shared,
            "work_specific_observations": by_work,
            "distinctive_candidates": distinctive,
        }

    if len(works) < 2:
        warnings.append("合格參考作品少於兩本，本摘要只能視為單一樣本，不代表熱門作品共通規律。")
    if not works:
        warnings.append("沒有符合證據門檻且具已填分析欄位的作品，不能建立學習摘要。")
    return {
        "schema_version": "1.0",
        "brief_type": "evidence_scoped_fiction_craft_learning",
        "reference_work_count": len(works),
        "reference_works": work_rows,
        "active_project_profile": None,
        "dimensions": matrix,
        "adaptation_requirements": [
            "先建立主動專案的形式、受眾、平台、題材、視角、語調與硬限制剖面",
            "只採用能改善明確問題且不違反既有作品聲音的技法",
            "共同模式與單一作品特徵分開處理",
            "從功能與機制創作，不從來源句子改寫",
            "完成後檢查人物聲音、敘事距離、段落功能與跨章推力是否真正改善",
        ],
        "warnings": list(dict.fromkeys(warnings)),
    }


def markdown_brief(brief: dict[str, Any]) -> str:
    lines = ["# 資料庫寫作技法學習摘要", ""]
    lines.append(f"合格參考作品：{brief['reference_work_count']} 本")
    lines.append("")
    for work in brief["reference_works"]:
        evidence = work["evidence"]
        lines.append(
            f"- {work['title']}｜{work['platform']}｜{evidence['computed_grade']}級｜"
            f"{evidence['scope']}｜已填維度 {evidence['populated_learning_dimensions']}"
        )
    if brief["reference_works"]:
        lines.append("")
    if brief.get("active_project_profile"):
        lines.extend(["## 主動專案自適化剖面", ""])
        for key, value in brief["active_project_profile"].items():
            lines.append(f"- {key}：{value}")
        lines.append("")
    for dimension, details in brief["dimensions"].items():
        if not details["work_specific_observations"]:
            continue
        lines.extend([f"## {details['label']}", ""])
        if details["shared_exact_patterns"]:
            lines.append("跨作品重複觀察：")
            lines.append("")
            for item in details["shared_exact_patterns"]:
                lines.append(f"- {item['pattern']}（{item['work_count']} 本）")
            lines.append("")
        lines.append("各作品證據：")
        lines.append("")
        title_by_id = {row["work_id"]: row["title"] for row in brief["reference_works"]}
        for wid, observations in details["work_specific_observations"].items():
            values = list(dict.fromkeys(item["value"] for item in observations))
            lines.append(f"- {title_by_id.get(wid, wid)}：" + "；".join(values))
        lines.append("")
    lines.extend(["## 自適化要求", ""])
    for item in brief["adaptation_requirements"]:
        lines.append(f"- {item}")
    if brief["warnings"]:
        lines.extend(["", "## 警告", ""])
        for warning in brief["warnings"]:
            lines.append(f"- {warning}")
    return "\n".join(lines) + "\n"


def cmd_eligible(args: argparse.Namespace) -> int:
    data = load_research_data(args.database, args.corpus_database)
    works = select_works(data, args)
    for work in works:
        scope = learning_scope(work)
        print(
            f"{work['work_id']}\t{work.get('identity', {}).get('platform')}\t"
            f"{work['work_evidence_grade']}\t{scope['scope']}\t"
            f"dimensions={scope['populated_learning_dimensions']}\t{work['title']}"
        )
    if not works:
        print("No learning-eligible works for the selected evidence scope.")
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    data = load_research_data(args.database, args.corpus_database)
    works = select_works(data, args)
    brief = build_brief(data, works)
    if args.project_profile:
        profile = load_json(args.project_profile)
        unknown = set(profile) - set(PROJECT_PROFILE_FIELDS)
        if unknown:
            print(f"unknown project profile fields: {sorted(unknown)}")
            return 1
        brief["active_project_profile"] = {
            field: profile.get(field) for field in PROJECT_PROFILE_FIELDS
        }
    else:
        brief["warnings"].append(
            "未提供主動專案剖面；本輸出只是一份證據矩陣，尚不能直接決定應採用哪些技法。"
        )

    selected_ids = {work["work_id"] for work in works}
    selected_titles = {
        normalize(name)
        for work in works
        for name in [
            work["title"],
            *work.get("aliases", []),
            *work.get("identity", {}).get("aliases", []),
        ]
    }
    for requested in args.work_id or []:
        if requested not in selected_ids:
            brief["warnings"].append(f"指定作品ID未納入：{requested}；可能不存在或未達證據門檻。")
    for requested in args.title or []:
        if normalize(requested) not in selected_titles:
            brief["warnings"].append(f"指定作品未納入：《{requested}》；可能不存在、身分歧義或未達證據門檻。")
    output = (
        json.dumps(brief, ensure_ascii=False, indent=2) + "\n"
        if args.format == "json"
        else markdown_brief(brief)
    )
    print(output, end="")
    return 0 if works else 2


def cmd_project_template(_: argparse.Namespace) -> int:
    print(
        json.dumps(
            {field: None for field in PROJECT_PROFILE_FIELDS},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def add_selection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path, default=DB_PATH)
    parser.add_argument("--corpus-database", type=Path, default=CORPUS_DB_PATH)
    parser.add_argument("--work-id", action="append")
    parser.add_argument("--title", action="append")
    parser.add_argument("--platform", choices=["qidian", "fanqie", "hjw", "czbooks"])
    parser.add_argument("--category")
    parser.add_argument("--min-grade", choices=["A", "B", "C", "D"], default="B")
    parser.add_argument("--max-works", type=int, default=5)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    eligible = sub.add_parser("eligible", help="list works with populated learning evidence")
    add_selection_arguments(eligible)
    brief = sub.add_parser("brief", help="build a multi-work evidence-scoped learning brief")
    add_selection_arguments(brief)
    brief.add_argument("--format", choices=["markdown", "json"], default="markdown")
    brief.add_argument("--project-profile", type=Path)
    sub.add_parser("project-template", help="print the active-project adaptation profile template")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "eligible": cmd_eligible,
        "brief": cmd_brief,
        "project-template": cmd_project_template,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

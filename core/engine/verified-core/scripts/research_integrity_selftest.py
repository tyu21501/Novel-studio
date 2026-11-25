#!/usr/bin/env python3
"""Regression tests for the cross-database fiction-research integrity gate."""

from __future__ import annotations

from pathlib import Path

import research_integrity as integrity
from user_corpus_storage import load_database


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    checkpoints = integrity.read_json(
        ROOT / "references" / "research-checkpoints.json"
    )
    require(
        integrity.contiguous_ranges([1, 2, 4, 5, 8]) == [[1, 2], [4, 5], [8, 8]],
        "contiguous range grouping regressed",
    )
    parsed = integrity.parse_rhythm(
        "25段、1805個非空白字，平均每段72.2字；短段約4.0%，"
        "長段約64.0%，對話起段約8.0%。"
    )
    require(parsed is not None, "rhythm parser rejected the canonical format")
    require(
        integrity.rhythm_matches(
            parsed,
            {
                "paragraphs": 25,
                "characters_nonspace": 1805,
                "average_characters_per_paragraph": 72.2,
                "short_paragraph_ratio_le_10": 0.04,
                "long_paragraph_ratio_ge_60": 0.64,
                "dialogue_lead_ratio": 0.08,
            },
        ),
        "canonical rhythm metrics do not round-trip",
    )

    report = integrity.build_report(
        ROOT / "references" / "chapter-research-database.json",
        ROOT / "references" / "user-corpus-research.json",
        ROOT / "references" / "internalized-craft-system.json",
        source_dirs=[],
        strict=True,
    )
    require(report["status"] == "valid", "current research fails the integrity gate")
    floors = checkpoints["global"]
    require(
        report["summary"]["analyzed_chapters"]
        >= floors["minimum_analyzed_chapters"],
        "evidence total regressed below the verified floor",
    )
    require(
        report["summary"]["analysis_revisions"]
        >= floors["minimum_immutable_chapter_revisions"],
        "immutable revision total regressed below the verified floor",
    )
    require(report["summary"]["errors"] == 0, "unexpected integrity error")
    require(
        report["compiled_craft_system"].get("valid") is True,
        "compiled craft system is stale",
    )
    require(
        report["research_governance"].get("valid") is True
        and report["research_governance"].get("governance_complete") is True,
        "all-work governance is missing or stale",
    )
    require(report["raw_text_stored"] is False, "raw-text exclusion flag regressed")

    corpus = load_database(ROOT / "references" / "user-corpus-research.json")
    ranking = integrity.read_json(
        ROOT / "references" / "chapter-research-database.json"
    )
    works_by_id = {
        work["work_id"]: work
        for work in [*ranking["works"], *corpus["works"]]
    }
    for checkpoint in checkpoints["works"]:
        work = works_by_id.get(checkpoint["work_id"])
        require(work is not None, f"missing checkpoint work {checkpoint['title']}")
        numbers = integrity.analyzed_numbers(work)
        require(
            len(numbers) >= checkpoint["minimum_analyzed_chapters"],
            f"{checkpoint['title']} analyzed evidence regressed",
        )
        minimum_prefix = int(checkpoint.get("minimum_continuous_prefix") or 0)
        if minimum_prefix:
            require(
                set(range(1, minimum_prefix + 1)).issubset(numbers),
                f"{checkpoint['title']} continuous prefix regressed",
            )
        needs_aggregate = bool(
            checkpoint.get("minimum_active_aggregate_chapter_end")
            or checkpoint.get("minimum_active_aggregate_analyzed_chapters")
        )
        active = integrity.active_aggregate(work)
        if needs_aggregate:
            require(active is not None, f"{checkpoint['title']} active aggregate missing")
        scope = (active or {}).get("scope") or {}
        if checkpoint.get("minimum_active_aggregate_chapter_end"):
            require(
                int(scope.get("chapter_end") or 0)
                >= checkpoint["minimum_active_aggregate_chapter_end"],
                f"{checkpoint['title']} aggregate endpoint regressed",
            )
        if checkpoint.get("minimum_active_aggregate_analyzed_chapters"):
            require(
                int(scope.get("analyzed_chapter_count") or len(scope.get("chapters") or []))
                >= checkpoint["minimum_active_aggregate_analyzed_chapters"],
                f"{checkpoint['title']} aggregate coverage regressed",
            )
    shenmu = next(work for work in corpus["works"] if work["title"] == "神墓")
    require(
        set(range(1, 501)).issubset(integrity.analyzed_numbers(shenmu)),
        "Shenmu verified chapter 1-500 floor regressed",
    )
    require(
        (shenmu.get("aggregate_revisions") or [])[-1]["scope"]["chapter_end"] >= 500,
        "Shenmu active aggregate milestone regressed",
    )
    chapter_161 = next(
        item
        for item in shenmu["source_index"]["chapters"]
        if item["chapter_number"] == 161
    )
    require(
        chapter_161.get("source_section_type") == "集",
        "Shenmu volume/collection boundary type regressed",
    )
    doupo = next(work for work in corpus["works"] if work["title"] == "斗破苍穹")
    doupo_numbers = integrity.analyzed_numbers(doupo)
    require(
        doupo_numbers != list(range(1, max(doupo_numbers) + 1)),
        "Doupo sparse coverage was silently reclassified as continuous",
    )
    require(
        any(
            "do not describe them as a continuous chapter range" in warning
            for warning in report["warnings"]
        ),
        "sparse-range disclosure warning disappeared",
    )

    one_sword = next(work for work in ranking["works"] if work["title"] == "一剑霸天")
    require(
        bool(one_sword.get("aggregate_craft"))
        and f"#work:{one_sword['work_id']}:" in one_sword["aggregate_profile_ref"],
        "completed one-sword research lacks its own aggregate profile",
    )
    print("research integrity self-test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Regression tests for compact, problem-routed craft briefs."""

from __future__ import annotations

import json

import craft_system as craft


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def encoded_size(value: object) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def main() -> int:
    system = craft.load_json(craft.SYSTEM_JSON)
    summary = craft.build_application_brief(
        system, "finalization", None, [], [], 6, "summary"
    )
    deep = craft.build_application_brief(
        system, "finalization", None, [], [], 6, "deep"
    )
    full = craft.build_application_brief(
        system, "finalization", None, [], [], 6, "full"
    )
    require(summary["detail"] == "summary", "summary is not the default detail")
    require(summary["observation_limit"] == 0, "summary expanded observations")
    require(not summary["reader_evidence_expanded"], "summary expanded reader evidence")
    require(deep["observation_limit"] == 3, "deep observation default changed")
    require(full["reader_evidence_expanded"], "full reader evidence is folded")
    require(
        encoded_size(summary) < encoded_size(deep) < encoded_size(full),
        "detail levels do not increase monotonically",
    )
    require(
        encoded_size(summary) * 5 < encoded_size(full),
        "summary did not reduce the full brief by at least eighty percent",
    )
    require(
        all(
            list(card).index("cross_work_candidates")
            < list(card).index("learned_options")
            for card in summary["selected_modules"]
        ),
        "cross-work candidates are not prioritized",
    )
    require(
        all(not card["learned_options"] for card in summary["selected_modules"]),
        "summary leaked single-work observations",
    )
    require(
        all(
            not card["reader_evidence"]["expanded"]
            for card in summary["selected_modules"]
        ),
        "summary reader evidence did not remain folded",
    )

    routed = craft.build_application_brief(
        system,
        "drafting",
        None,
        ["對白與章尾需要改善"],
        [],
        6,
        "summary",
    )
    require(
        [card["id"] for card in routed["selected_modules"]]
        == ["dialogue_performance", "ending_payoff"],
        "problem routing loaded unrelated dimensions",
    )
    expanded = craft.build_application_brief(
        system,
        "drafting",
        None,
        ["對白與章尾需要改善"],
        [],
        6,
        "deep",
        1,
    )
    require(
        all(len(card["learned_options"]) <= 1 for card in expanded["selected_modules"]),
        "explicit observation cap was ignored",
    )
    require("讀者證據" in craft.render_application_markdown(routed), "markdown lost reader evidence status")
    print(
        "PASS: summary, deep, and full briefs scale correctly; problem routing, "
        "observation caps, cross-work priority, and folded reader evidence pass"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

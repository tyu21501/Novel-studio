#!/usr/bin/env python3
"""Regression tests for the versioned fiction project state ledger."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import project_state as state


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def expect_rejected(action, expected: str) -> None:
    try:
        action()
    except ValueError as error:
        require(expected in str(error), f"unexpected rejection: {error}")
    else:
        raise AssertionError(f"expected rejection containing {expected!r}")


def main() -> int:
    ledger = state.initial_ledger("fixture-project", "測試作品")
    chapter_one = {
        "reason": "record chapter one",
        "changes": [
            {
                "domain": "canon",
                "key": "home-city",
                "operation": "set",
                "value": {"value": "北城", "status": "established"},
                "evidence": {"chapter": 1, "locator": "opening scene"},
            },
            {
                "domain": "objects",
                "key": "sealed-letter",
                "operation": "set",
                "value": {"holder": "lead", "condition": "sealed"},
                "evidence": {"chapter": 1, "locator": "handoff"},
            },
            {
                "domain": "deadlines",
                "key": "reply-window",
                "operation": "set",
                "value": {"due_chapter": 1, "status": "open"},
            },
        ],
    }
    ledger = state.append_snapshot(ledger, 1, 0, chapter_one, None)
    require(ledger["version"] == 1, "chapter one version mismatch")
    require(ledger["latest_chapter"] == 1, "chapter one number mismatch")

    expect_rejected(
        lambda: state.append_snapshot(ledger, 2, 0, chapter_one, None),
        "version conflict",
    )
    expect_rejected(
        lambda: state.append_snapshot(ledger, 1, 1, chapter_one, None),
        "must be greater",
    )
    unexplained_canon = [
        {
            "domain": "canon",
            "key": "home-city",
            "operation": "set",
            "value": {"value": "南城", "status": "established"},
        }
    ]
    expect_rejected(
        lambda: state.append_snapshot(ledger, 2, 1, unexplained_canon, None),
        "without a reason",
    )
    prose_payload = [
        {
            "domain": "knowledge",
            "key": "lead-clue",
            "operation": "set",
            "value": {"raw_text": "forbidden"},
        }
    ]
    expect_rejected(
        lambda: state.append_snapshot(ledger, 2, 1, prose_payload, None),
        "forbidden prose field",
    )

    chapter_two = [
        {
            "domain": "canon",
            "key": "home-city",
            "operation": "set",
            "value": {"value": "南城", "status": "corrected"},
            "reason": "chapter two reveals the earlier report was false",
        },
        {
            "domain": "objects",
            "key": "sealed-letter",
            "operation": "set",
            "value": {"holder": "lead", "condition": "opened"},
        },
        {
            "domain": "promises",
            "key": "return-favor",
            "operation": "set",
            "value": {"due_chapter": 2, "status": "pending"},
        },
    ]
    ledger = state.append_snapshot(ledger, 2, 1, chapter_two, "record chapter two")
    require(not state.validate_ledger(ledger), "two-chapter ledger failed validation")
    diff = state.state_diff(
        state.snapshot_at(ledger, 1)["state"],
        state.snapshot_at(ledger, 2)["state"],
    )
    require("home-city" in diff["canon"]["changed"], "canon diff missing")
    require("sealed-letter" in diff["objects"]["changed"], "object diff missing")
    overdue = state.overdue_items(state.snapshot_at(ledger, 2)["state"], 3)
    overdue_keys = {(item["domain"], item["key"]) for item in overdue}
    require(("deadlines", "reply-window") in overdue_keys, "deadline not overdue")
    require(("promises", "return-favor") in overdue_keys, "promise not overdue")

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "ledger.json"
        state.atomic_write(path, ledger)
        require(state.load_json(path) == ledger, "ledger round trip changed data")
    print(
        "PASS: project state snapshots reject stale versions, duplicate chapters, "
        "unexplained canon changes, and prose fields; diff and overdue checks pass"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

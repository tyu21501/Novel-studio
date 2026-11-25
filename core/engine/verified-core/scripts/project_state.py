#!/usr/bin/env python3
"""Maintain a versioned, prose-free fiction project state ledger."""

from __future__ import annotations

import argparse
import copy
import json
from datetime import date
from pathlib import Path
from typing import Any


DOMAINS = (
    "canon",
    "knowledge",
    "objects",
    "resources",
    "prices",
    "injuries",
    "deadlines",
    "foreshadowing",
    "promises",
    "payments",
)
FORBIDDEN_FIELDS = {
    "raw_text",
    "chapter_text",
    "full_text",
    "manuscript_text",
    "正文",
    "原文",
}
OPEN_STATUSES = {"open", "pending", "active", "unresolved", "unpaid"}
CLOSED_STATUSES = {"closed", "resolved", "completed", "cancelled", "paid"}


def empty_state() -> dict[str, dict[str, Any]]:
    return {domain: {} for domain in DOMAINS}


def assert_no_prose_fields(value: Any, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).casefold()
            if normalized in FORBIDDEN_FIELDS:
                raise ValueError(f"forbidden prose field at {path}.{key}")
            assert_no_prose_fields(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            assert_no_prose_fields(child, f"{path}[{index}]")


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def initial_ledger(project_id: str, title: str | None) -> dict[str, Any]:
    ledger = {
        "schema_version": "1.0",
        "ledger_type": "fiction_project_state",
        "project": {"id": project_id, "title": title},
        "version": 0,
        "latest_chapter": 0,
        "domains": list(DOMAINS),
        "snapshots": [
            {
                "version": 0,
                "parent_version": None,
                "chapter_number": 0,
                "recorded_at": date.today().isoformat(),
                "reason": "initial project state",
                "changes": [],
                "state": empty_state(),
            }
        ],
    }
    assert_no_prose_fields(ledger)
    return ledger


def normalize_changes(
    changes: Any,
    previous_state: dict[str, dict[str, Any]],
    fallback_reason: str | None,
) -> list[dict[str, Any]]:
    if isinstance(changes, dict) and "changes" in changes:
        fallback_reason = str(changes.get("reason") or fallback_reason or "").strip() or None
        changes = changes["changes"]
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a nonempty JSON list")
    normalized_changes = []
    for index, raw_change in enumerate(changes):
        if not isinstance(raw_change, dict):
            raise ValueError(f"change {index} must be an object")
        unknown = set(raw_change) - {
            "domain",
            "key",
            "operation",
            "value",
            "evidence",
            "reason",
        }
        if unknown:
            raise ValueError(f"change {index} has unknown fields: {sorted(unknown)}")
        domain = str(raw_change.get("domain") or "")
        key = str(raw_change.get("key") or "").strip()
        operation = str(raw_change.get("operation") or "set")
        if domain not in DOMAINS:
            raise ValueError(f"change {index} has unknown domain: {domain}")
        if not key:
            raise ValueError(f"change {index} has an empty key")
        if operation not in {"set", "delete"}:
            raise ValueError(f"change {index} has unknown operation: {operation}")
        if operation == "set" and "value" not in raw_change:
            raise ValueError(f"change {index} set operation has no value")
        if operation == "delete" and key not in previous_state[domain]:
            raise ValueError(f"change {index} cannot delete a missing key")
        reason = str(raw_change.get("reason") or fallback_reason or "").strip() or None
        changes_existing_canon = (
            domain == "canon"
            and key in previous_state[domain]
            and (
                operation == "delete"
                or previous_state[domain][key] != raw_change.get("value")
            )
        )
        if changes_existing_canon and not reason:
            raise ValueError(
                f"change {index} modifies established canon without a reason"
            )
        normalized = {
            "domain": domain,
            "key": key,
            "operation": operation,
            "evidence": raw_change.get("evidence"),
            "reason": reason,
        }
        if operation == "set":
            normalized["value"] = raw_change["value"]
        assert_no_prose_fields(normalized, f"$.changes[{index}]")
        normalized_changes.append(normalized)
    return normalized_changes


def apply_changes(
    previous_state: dict[str, dict[str, Any]],
    changes: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    state = copy.deepcopy(previous_state)
    for change in changes:
        bucket = state[change["domain"]]
        if change["operation"] == "set":
            bucket[change["key"]] = copy.deepcopy(change["value"])
        else:
            bucket.pop(change["key"])
    return state


def validate_ledger(ledger: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(ledger, dict):
        return ["ledger must be a JSON object"]
    try:
        assert_no_prose_fields(ledger)
    except ValueError as error:
        errors.append(str(error))
    if ledger.get("ledger_type") != "fiction_project_state":
        errors.append("unexpected ledger type")
    if ledger.get("domains") != list(DOMAINS):
        errors.append("ledger domain list is incomplete or reordered")
    snapshots = ledger.get("snapshots")
    if not isinstance(snapshots, list) or not snapshots:
        return errors + ["ledger must contain snapshots"]
    expected_state = empty_state()
    previous_version: int | None = None
    previous_chapter = -1
    for index, snapshot in enumerate(snapshots):
        if not isinstance(snapshot, dict):
            errors.append(f"snapshot {index} must be an object")
            continue
        version = snapshot.get("version")
        chapter = snapshot.get("chapter_number")
        if version != index:
            errors.append(f"snapshot {index} has nonsequential version")
        if index == 0:
            if snapshot.get("parent_version") is not None or chapter != 0:
                errors.append("initial snapshot must be version zero at chapter zero")
            changes = snapshot.get("changes")
            if changes != [] or snapshot.get("state") != empty_state():
                errors.append("initial snapshot must contain an empty state")
        else:
            if snapshot.get("parent_version") != previous_version:
                errors.append(f"snapshot {index} parent version mismatch")
            if not isinstance(chapter, int) or chapter <= previous_chapter:
                errors.append(f"snapshot {index} chapter must increase")
            try:
                normalized = normalize_changes(
                    snapshot.get("changes"),
                    expected_state,
                    snapshot.get("reason"),
                )
                expected_state = apply_changes(expected_state, normalized)
                if snapshot.get("state") != expected_state:
                    errors.append(f"snapshot {index} state does not match its changes")
            except ValueError as error:
                errors.append(f"snapshot {index}: {error}")
        previous_version = version if isinstance(version, int) else None
        previous_chapter = chapter if isinstance(chapter, int) else previous_chapter
    final = snapshots[-1]
    if ledger.get("version") != final.get("version"):
        errors.append("ledger version does not match the latest snapshot")
    if ledger.get("latest_chapter") != final.get("chapter_number"):
        errors.append("latest chapter does not match the latest snapshot")
    return errors


def append_snapshot(
    ledger: dict[str, Any],
    chapter: int,
    expected_version: int,
    raw_changes: Any,
    reason: str | None,
) -> dict[str, Any]:
    errors = validate_ledger(ledger)
    if errors:
        raise ValueError("invalid existing ledger: " + "; ".join(errors))
    if expected_version != ledger["version"]:
        raise ValueError(
            f"version conflict: expected {expected_version}, current {ledger['version']}"
        )
    if chapter <= ledger["latest_chapter"]:
        raise ValueError(
            f"chapter {chapter} must be greater than {ledger['latest_chapter']}"
        )
    previous_state = ledger["snapshots"][-1]["state"]
    changes = normalize_changes(raw_changes, previous_state, reason)
    state = apply_changes(previous_state, changes)
    updated = copy.deepcopy(ledger)
    version = ledger["version"] + 1
    updated["version"] = version
    updated["latest_chapter"] = chapter
    updated["snapshots"].append(
        {
            "version": version,
            "parent_version": ledger["version"],
            "chapter_number": chapter,
            "recorded_at": date.today().isoformat(),
            "reason": reason,
            "changes": changes,
            "state": state,
        }
    )
    errors = validate_ledger(updated)
    if errors:
        raise ValueError("new snapshot failed validation: " + "; ".join(errors))
    return updated


def snapshot_at(ledger: dict[str, Any], chapter: int) -> dict[str, Any]:
    matches = [
        snapshot
        for snapshot in ledger["snapshots"]
        if snapshot["chapter_number"] <= chapter
    ]
    if not matches:
        raise ValueError(f"no snapshot exists at or before chapter {chapter}")
    return matches[-1]


def state_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for domain in DOMAINS:
        old_bucket = before[domain]
        new_bucket = after[domain]
        added = {
            key: new_bucket[key]
            for key in sorted(set(new_bucket) - set(old_bucket))
        }
        removed = {
            key: old_bucket[key]
            for key in sorted(set(old_bucket) - set(new_bucket))
        }
        changed = {
            key: {"before": old_bucket[key], "after": new_bucket[key]}
            for key in sorted(set(old_bucket) & set(new_bucket))
            if old_bucket[key] != new_bucket[key]
        }
        if added or removed or changed:
            result[domain] = {
                "added": added,
                "removed": removed,
                "changed": changed,
            }
    return result


def overdue_items(state: dict[str, Any], at_chapter: int) -> list[dict[str, Any]]:
    overdue = []
    for domain in ("deadlines", "foreshadowing", "promises", "payments"):
        for key, value in state[domain].items():
            if not isinstance(value, dict):
                continue
            status = str(value.get("status") or "open").casefold()
            if status in CLOSED_STATUSES or status not in OPEN_STATUSES:
                continue
            due_chapter = value.get("due_chapter")
            due_date = value.get("due_date")
            chapter_late = isinstance(due_chapter, int) and at_chapter > due_chapter
            date_late = False
            if isinstance(due_date, str):
                try:
                    date_late = date.fromisoformat(due_date) < date.today()
                except ValueError:
                    date_late = False
            if chapter_late or date_late:
                overdue.append(
                    {
                        "domain": domain,
                        "key": key,
                        "status": status,
                        "due_chapter": due_chapter,
                        "due_date": due_date,
                    }
                )
    return overdue


def print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def cmd_init(args: argparse.Namespace) -> int:
    if args.output.exists() and not args.force:
        print(f"refusing to overwrite existing ledger: {args.output}")
        return 1
    ledger = initial_ledger(args.project_id, args.title)
    atomic_write(args.output, ledger)
    print(f"initialized {args.output}")
    return 0


def cmd_template(_: argparse.Namespace) -> int:
    print_json(
        {
            "reason": "chapter state update",
            "changes": [
                {
                    "domain": "canon",
                    "key": "fact-id",
                    "operation": "set",
                    "value": {"value": "concise fact", "status": "established"},
                    "evidence": {"chapter": 1, "locator": "scene or note locator"},
                    "reason": None,
                }
            ],
        }
    )
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    try:
        ledger = load_json(args.ledger)
        changes = load_json(args.changes)
        updated = append_snapshot(
            ledger,
            args.chapter,
            args.expected_version,
            changes,
            args.reason,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"update rejected: {error}")
        return 1
    if args.dry_run:
        print_json(updated["snapshots"][-1])
    else:
        atomic_write(args.ledger, updated)
        print(
            f"updated {args.ledger}: version {updated['version']}, "
            f"chapter {updated['latest_chapter']}"
        )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        ledger = load_json(args.ledger)
        errors = validate_ledger(ledger)
    except (OSError, json.JSONDecodeError) as error:
        print(f"invalid ledger: {error}")
        return 1
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(
        f"VALID: version {ledger['version']}, chapter {ledger['latest_chapter']}, "
        f"{len(ledger['snapshots'])} snapshots"
    )
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    ledger = load_json(args.ledger)
    errors = validate_ledger(ledger)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    before = snapshot_at(ledger, args.from_chapter)
    after = snapshot_at(ledger, args.to_chapter)
    print_json(
        {
            "from": {"chapter": before["chapter_number"], "version": before["version"]},
            "to": {"chapter": after["chapter_number"], "version": after["version"]},
            "changes": state_diff(before["state"], after["state"]),
        }
    )
    return 0


def cmd_overdue(args: argparse.Namespace) -> int:
    ledger = load_json(args.ledger)
    errors = validate_ledger(ledger)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    chapter = args.at_chapter if args.at_chapter is not None else ledger["latest_chapter"]
    snapshot = snapshot_at(ledger, chapter)
    print_json(
        {
            "at_chapter": chapter,
            "snapshot_chapter": snapshot["chapter_number"],
            "items": overdue_items(snapshot["state"], chapter),
        }
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ledger = load_json(args.ledger)
    errors = validate_ledger(ledger)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    state = ledger["snapshots"][-1]["state"]
    print_json(
        {
            "project": ledger["project"],
            "version": ledger["version"],
            "latest_chapter": ledger["latest_chapter"],
            "snapshot_count": len(ledger["snapshots"]),
            "domain_item_counts": {
                domain: len(state[domain]) for domain in DOMAINS
            },
            "overdue_count": len(overdue_items(state, ledger["latest_chapter"])),
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    initialize = sub.add_parser("init", help="create an empty project state ledger")
    initialize.add_argument("--project-id", required=True)
    initialize.add_argument("--title")
    initialize.add_argument("--output", type=Path, required=True)
    initialize.add_argument("--force", action="store_true")

    sub.add_parser("template", help="print a changes-file template")

    apply = sub.add_parser("apply", help="append one chapter snapshot")
    apply.add_argument("--ledger", type=Path, required=True)
    apply.add_argument("--chapter", type=int, required=True)
    apply.add_argument("--expected-version", type=int, required=True)
    apply.add_argument("--changes", type=Path, required=True)
    apply.add_argument("--reason")
    apply.add_argument("--dry-run", action="store_true")

    validate = sub.add_parser("validate", help="validate the whole snapshot chain")
    validate.add_argument("--ledger", type=Path, required=True)

    diff = sub.add_parser("diff", help="compare state at two chapter boundaries")
    diff.add_argument("--ledger", type=Path, required=True)
    diff.add_argument("--from-chapter", type=int, required=True)
    diff.add_argument("--to-chapter", type=int, required=True)

    overdue = sub.add_parser("overdue", help="show open items past a due chapter or date")
    overdue.add_argument("--ledger", type=Path, required=True)
    overdue.add_argument("--at-chapter", type=int)

    status = sub.add_parser("status", help="show ledger counts and current version")
    status.add_argument("--ledger", type=Path, required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    handlers = {
        "init": cmd_init,
        "template": cmd_template,
        "apply": cmd_apply,
        "validate": cmd_validate,
        "diff": cmd_diff,
        "overdue": cmd_overdue,
        "status": cmd_status,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

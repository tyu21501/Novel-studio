#!/usr/bin/env python3
"""Prepare, activate, and preflight account-safe fiction research updates.

The command never sends an update by itself.  It creates small UTF-8 carrier
files, activates them only after a separate save/readback step, and rejects
staged payload shapes that previously failed skill persistence.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from user_corpus_storage import (
    CARRIER_ENCODING,
    MAX_CARRIER_FILE_BYTES,
    _semantic_sha256,
    compact_works_to_carriers,
    load_database,
    recover_text_carrier_work,
    write_database,
    write_work_carriers,
)


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
DB_PATH = ROOT / "references" / "user-corpus-research.json"
SKILL_PREFIX = ROOT.name + "/"
FORBIDDEN_KEYS = {"raw_text", "chapter_text", "full_text", "正文", "原文"}
MAX_NEW_TEXT_FILE_BYTES = 150_000
MAX_NEW_TEXT_TOTAL_BYTES = 150_000
MAX_COMPRESSED_PATCH_BYTES = 2_500_000
FORBIDDEN_NEW_SUFFIXES = {".bin", ".gz", ".pack", ".zip"}


def run(command: list[str], *, input_bytes: bytes | None = None) -> bytes:
    completed = subprocess.run(
        command,
        cwd=REPO_ROOT,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        message = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{' '.join(command)} failed: {message}")
    return completed.stdout


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON document must be an object: {path}")
    return value


def forbidden_paths(value: Any, prefix: str = "$") -> list[str]:
    matches: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{prefix}.{key}"
            if str(key).casefold() in FORBIDDEN_KEYS:
                matches.append(child)
            matches.extend(forbidden_paths(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            matches.extend(forbidden_paths(item, f"{prefix}[{index}]"))
    return matches


def validate_work_payload(work: dict[str, Any]) -> None:
    if not work.get("work_id") or not work.get("title"):
        raise ValueError("work payload requires work_id and title")
    blocked = forbidden_paths(work)
    if blocked:
        raise ValueError("work payload contains forbidden raw-text fields: " + ", ".join(blocked[:5]))
    chapters = work.get("chapters")
    if not isinstance(chapters, list):
        raise ValueError("work payload requires a chapters array")
    numbers = [int(chapter.get("chapter_number") or 0) for chapter in chapters]
    if len(numbers) != len(set(numbers)):
        raise ValueError("work payload contains duplicate chapter numbers")


def cmd_prepare(args: argparse.Namespace) -> int:
    work = load_object(args.work_file)
    validate_work_payload(work)
    entry = write_work_carriers(args.database, work)
    if args.entry_output:
        args.entry_output.write_text(
            json.dumps(entry, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(
        f"PREPARED: {work['work_id']} carriers={len(entry['parts'])} "
        f"encoded={entry['encoded_character_count']} semantic={entry['semantic_sha256']}"
    )
    for part in entry["parts"]:
        print(
            f"{part['part_number']:04d}\t{part['byte_count']}\t"
            f"{part['sha256']}\t{part['path']}"
        )
    return 0


def recover_from_directory(
    carrier_directory: Path,
    database: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    work, entry = recover_text_carrier_work(
        carrier_directory,
        root=database.parent,
    )
    validate_work_payload(work)
    return work, entry


def cmd_recover(args: argparse.Namespace) -> int:
    work, entry = recover_from_directory(args.carrier_dir, args.database)
    if args.work_output:
        args.work_output.parent.mkdir(parents=True, exist_ok=True)
        args.work_output.write_text(
            json.dumps(work, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    if args.entry_output:
        args.entry_output.parent.mkdir(parents=True, exist_ok=True)
        args.entry_output.write_text(
            json.dumps(entry, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(
        f"RECOVERED: {work['work_id']} chapters={len(work.get('chapters', []))} "
        f"carriers={len(entry['parts'])} semantic={entry['semantic_sha256']}"
    )
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    reports = compact_works_to_carriers(
        args.database,
        set(args.work),
        delete_obsolete=args.delete_obsolete,
    )
    print(json.dumps({"status": "COMPACTED", "works": reports}, ensure_ascii=False, indent=2))
    return 0


def cmd_activate(args: argparse.Namespace) -> int:
    if args.work_file:
        work = load_object(args.work_file)
    else:
        work, _ = recover_from_directory(args.carrier_dir, args.database)
    validate_work_payload(work)
    data = load_database(args.database)
    work_id = str(work["work_id"])
    matches = [
        index
        for index, candidate in enumerate(data.get("works", []))
        if candidate.get("work_id") == work_id
    ]
    if len(matches) > 1:
        raise ValueError(f"database contains duplicate work id: {work_id}")
    if matches:
        data["works"][matches[0]] = work
    else:
        data.setdefault("works", []).append(work)
    data["updated_at"] = args.updated_at or date.today().isoformat()
    write_database(args.database, data, canonical_path=DB_PATH)
    reloaded = load_database(args.database)
    activated = next(
        candidate
        for candidate in reloaded.get("works", [])
        if candidate.get("work_id") == work_id
    )
    if _semantic_sha256(activated) != _semantic_sha256(work):
        raise RuntimeError(f"activated work does not round-trip: {work_id}")
    print(
        f"ACTIVATED: {work_id} chapters={len(activated.get('chapters', []))} "
        f"semantic={_semantic_sha256(activated)}"
    )
    return 0


def staged_paths(diff_filter: str) -> list[str]:
    raw = run(
        [
            "git",
            "diff",
            "--cached",
            "--name-only",
            "-z",
            f"--diff-filter={diff_filter}",
        ]
    )
    return [item.decode("utf-8") for item in raw.split(b"\0") if item]


def existed_in_head(path: str) -> bool:
    completed = subprocess.run(
        ["git", "cat-file", "-e", f"HEAD:{path}"],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return completed.returncode == 0


def cmd_preflight(args: argparse.Namespace) -> int:
    changed = staged_paths("ACMRT")
    deleted = staged_paths("D")
    if not changed and not deleted:
        raise ValueError("no staged skill changes to preflight")
    outside = [path for path in [*changed, *deleted] if not path.startswith(SKILL_PREFIX)]
    if outside:
        raise ValueError("staged paths outside the active skill: " + ", ".join(outside[:5]))
    if deleted and not (args.allow_deletes or args.allow_atomic_compaction):
        raise ValueError(
            "deletions require a separate post-readback cleanup save: "
            + ", ".join(deleted[:5])
        )

    new_files: list[dict[str, Any]] = []
    for relative in changed:
        if existed_in_head(relative):
            continue
        path = REPO_ROOT / relative
        payload = path.read_bytes()
        if path.suffix.casefold() in FORBIDDEN_NEW_SUFFIXES:
            raise ValueError(f"new binary/archive carrier is forbidden: {relative}")
        if len(payload) > MAX_NEW_TEXT_FILE_BYTES:
            raise ValueError(
                f"new text file exceeds safe persistence size ({len(payload)} bytes): {relative}"
            )
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"new carrier is not UTF-8 text: {relative}") from error
        if text.startswith("version https://git-lfs.github.com/spec/"):
            raise ValueError(f"Git LFS pointers are unsupported for skill persistence: {relative}")
        new_files.append(
            {
                "path": relative,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    new_total = sum(item["bytes"] for item in new_files)
    if new_total > MAX_NEW_TEXT_TOTAL_BYTES and not args.allow_atomic_compaction:
        raise ValueError(
            f"new text payload exceeds safe batch size: {new_total} > {MAX_NEW_TEXT_TOTAL_BYTES}"
        )

    compaction: dict[str, Any] | None = None
    if args.allow_atomic_compaction:
        if not deleted:
            raise ValueError("atomic compaction requires at least one obsolete shard deletion")
        carrier_prefix = SKILL_PREFIX + "references/user-corpus-research-works/"
        invalid_new = [
            item["path"]
            for item in new_files
            if not item["path"].startswith(carrier_prefix)
        ]
        if invalid_new:
            raise ValueError(
                "atomic compaction may add only bounded research carriers: "
                + ", ".join(invalid_new[:5])
            )
        raw_index = load_object(DB_PATH)
        referenced_parts = {
            SKILL_PREFIX + "references/" + str(part.get("path"))
            for entry in raw_index.get("work_shards", [])
            if isinstance(entry, dict)
            for part in entry.get("parts", [])
            if isinstance(part, dict) and part.get("path")
        }
        unreferenced_new = [
            item["path"] for item in new_files if item["path"] not in referenced_parts
        ]
        if unreferenced_new:
            raise ValueError(
                "atomic compaction carrier is not active in the staged index: "
                + ", ".join(unreferenced_new[:5])
            )
        referenced_legacy = {
            SKILL_PREFIX + "references/" + str(entry.get("path"))
            for entry in raw_index.get("work_shards", [])
            if isinstance(entry, dict) and entry.get("path")
        }
        still_referenced = [path for path in deleted if path in referenced_legacy]
        if still_referenced:
            raise ValueError(
                "atomic compaction deletes a still-referenced shard: "
                + ", ".join(still_referenced[:5])
            )
        load_database(DB_PATH)

        head_listing = run(
            ["git", "ls-tree", "-r", "-l", "HEAD", ROOT.name]
        ).decode("utf-8")
        head_bytes = sum(
            int(fields[3])
            for fields in (line.split() for line in head_listing.splitlines())
            if len(fields) >= 5 and fields[3].isdigit()
        )
        final_bytes = head_bytes
        for relative in changed:
            old = subprocess.run(
                ["git", "cat-file", "-s", f"HEAD:{relative}"],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=False,
                text=True,
            )
            old_bytes = int(old.stdout.strip()) if old.returncode == 0 else 0
            final_bytes += (REPO_ROOT / relative).stat().st_size - old_bytes
        for relative in deleted:
            old_bytes = int(
                run(["git", "cat-file", "-s", f"HEAD:{relative}"]).decode("ascii")
            )
            final_bytes -= old_bytes
        if final_bytes >= head_bytes:
            raise ValueError(
                f"atomic compaction does not reduce tracked skill bytes: "
                f"{final_bytes} >= {head_bytes}"
            )
        compaction = {
            "head_tracked_bytes": head_bytes,
            "final_tracked_bytes": final_bytes,
            "bytes_reduced": head_bytes - final_bytes,
        }

    run(["git", "diff", "--cached", "--check"])
    patch = run(["git", "diff", "--cached", "--binary", "--full-index", "--", ROOT.name])
    compressed_patch_size = len(gzip.compress(patch, compresslevel=9, mtime=0))
    patch_limit = 5_000_000 if args.allow_atomic_compaction else MAX_COMPRESSED_PATCH_BYTES
    if compressed_patch_size > patch_limit:
        raise ValueError(
            "staged change exceeds the proven bounded update envelope: "
            f"{compressed_patch_size} > {patch_limit}"
        )
    print(
        json.dumps(
            {
                "status": "PASS",
                "changed_paths": len(changed),
                "deleted_paths": len(deleted),
                "new_text_files": new_files,
                "new_text_total_bytes": new_total,
                "compressed_patch_bytes": compressed_patch_size,
                "atomic_compaction": compaction,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    index = load_object(args.database)
    data = load_database(args.database)
    work = next(
        (
            candidate
            for candidate in data.get("works", [])
            if candidate.get("work_id") == args.work or candidate.get("title") == args.work
        ),
        None,
    )
    if work is None:
        raise ValueError(f"work not found after carrier reconstruction: {args.work}")
    if args.expected_chapters is not None and len(work.get("chapters", [])) != args.expected_chapters:
        raise ValueError(
            f"chapter count mismatch: expected {args.expected_chapters}, "
            f"got {len(work.get('chapters', []))}"
        )
    entry = next(
        item
        for item in index.get("work_shards", [])
        if item.get("work_id") == work.get("work_id")
    )
    if entry.get("encoding") == CARRIER_ENCODING:
        for part in entry.get("parts", []):
            if int(part.get("byte_count") or 0) > MAX_CARRIER_FILE_BYTES:
                raise ValueError(f"carrier exceeds safe file size: {part.get('path')}")
    print(
        f"VERIFIED: {work['work_id']} chapters={len(work.get('chapters', []))} "
        f"encoding={entry.get('encoding') or 'legacy'} semantic={_semantic_sha256(work)}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare-work", help="write inactive text carriers for one work")
    prepare.add_argument("--work-file", type=Path, required=True)
    prepare.add_argument("--database", type=Path, default=DB_PATH)
    prepare.add_argument("--entry-output", type=Path)

    recover = sub.add_parser(
        "recover-work",
        help="reconstruct an inactive work from its saved text carriers",
    )
    recover.add_argument("--carrier-dir", type=Path, required=True)
    recover.add_argument("--database", type=Path, default=DB_PATH)
    recover.add_argument("--work-output", type=Path)
    recover.add_argument("--entry-output", type=Path)

    compact = sub.add_parser(
        "compact-work",
        help="atomically replace legacy shards with verified text carriers",
    )
    compact.add_argument("--work", action="append", required=True)
    compact.add_argument("--database", type=Path, default=DB_PATH)
    compact.add_argument("--delete-obsolete", action="store_true")

    activate = sub.add_parser("activate-work", help="activate previously saved work carriers")
    activate_source = activate.add_mutually_exclusive_group(required=True)
    activate_source.add_argument("--work-file", type=Path)
    activate_source.add_argument("--carrier-dir", type=Path)
    activate.add_argument("--database", type=Path, default=DB_PATH)
    activate.add_argument("--updated-at")

    preflight = sub.add_parser("preflight", help="reject unsafe staged persistence payloads")
    preflight.add_argument("--allow-deletes", action="store_true")
    preflight.add_argument("--allow-atomic-compaction", action="store_true")

    verify = sub.add_parser("verify", help="reconstruct and verify one stored work")
    verify.add_argument("--database", type=Path, default=DB_PATH)
    verify.add_argument("--work", required=True)
    verify.add_argument("--expected-chapters", type=int)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "prepare-work": cmd_prepare,
        "recover-work": cmd_recover,
        "compact-work": cmd_compact,
        "activate-work": cmd_activate,
        "preflight": cmd_preflight,
        "verify": cmd_verify,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

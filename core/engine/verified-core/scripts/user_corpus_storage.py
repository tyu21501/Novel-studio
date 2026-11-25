#!/usr/bin/env python3
"""Read and write the sharded user-corpus research database.

The logical database remains ``references/user-corpus-research.json``.  Older
works may stay in their already-materialized JSON shards.  New or changed
large works use deterministic gzip data wrapped in small UTF-8 JSON carriers.
The text carriers avoid adding a large or binary blob to the skill while
preserving exact checksums and lossless reconstruction.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import re
from pathlib import Path
from typing import Any


STORAGE_FORMAT = "work_shards_text_carriers_v3"
GZIP_STORAGE_FORMAT = "work_shards_gzip_v2"
LEGACY_STORAGE_FORMAT = "work_shards_v1"
CARRIER_ENCODING = "gzip_base64_json_parts_v1"
WORK_ID_RE = re.compile(r"[A-Za-z0-9._-]+")
COMPACT_WORK_SHARD_THRESHOLD_BYTES = 4_800_000
NEW_PLAIN_WORK_LIMIT_BYTES = 300_000
CARRIER_PAYLOAD_CHARACTERS = 100_000
MAX_CARRIER_FILE_BYTES = 120_000


def _json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _work_shard_bytes(value: dict[str, Any]) -> bytes:
    pretty = _json_bytes(value)
    if len(pretty) <= COMPACT_WORK_SHARD_THRESHOLD_BYTES:
        return pretty
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _canonical_work_bytes(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def _semantic_sha256(value: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_work_bytes(value)).hexdigest()


def _read_plain(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON document must be an object: {path}")
    return value


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _safe_path(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as error:
        raise ValueError(f"work shard escapes database directory: {relative}") from error
    return candidate


def _checked_bytes(path: Path, descriptor: dict[str, Any]) -> bytes:
    payload = path.read_bytes()
    expected_size = descriptor.get("byte_count")
    if expected_size not in (None, len(payload)):
        raise ValueError(f"work shard size mismatch: {path}")
    expected_sha = descriptor.get("sha256")
    if expected_sha and hashlib.sha256(payload).hexdigest() != expected_sha:
        raise ValueError(f"work shard checksum mismatch: {path}")
    return payload


def is_sharded_index(value: dict[str, Any]) -> bool:
    return value.get("storage_format") in {
        STORAGE_FORMAT,
        GZIP_STORAGE_FORMAT,
        LEGACY_STORAGE_FORMAT,
    }


def _load_text_carrier_work(
    entry: dict[str, Any],
    *,
    root: Path,
) -> dict[str, Any]:
    work_id = str(entry.get("work_id") or "")
    parts = entry.get("parts")
    if not WORK_ID_RE.fullmatch(work_id) or not isinstance(parts, list) or not parts:
        raise ValueError(f"invalid text-carrier entry for work: {work_id!r}")

    encoded_parts: list[str] = []
    expected_part_count = len(parts)
    for expected_number, part in enumerate(parts, start=1):
        if not isinstance(part, dict) or not part.get("path"):
            raise ValueError(f"invalid text-carrier part for work: {work_id}")
        path = _safe_path(root, str(part["path"]))
        wrapper_payload = _checked_bytes(path, part)
        try:
            wrapper = json.loads(wrapper_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"invalid UTF-8 JSON carrier: {path}") from error
        if not isinstance(wrapper, dict):
            raise ValueError(f"text carrier must be a JSON object: {path}")
        if (
            wrapper.get("carrier_type") != CARRIER_ENCODING
            or wrapper.get("work_id") != work_id
            or wrapper.get("part_number") != expected_number
            or wrapper.get("part_count") != expected_part_count
        ):
            raise ValueError(f"text-carrier identity mismatch: {path}")
        encoded = wrapper.get("payload")
        if not isinstance(encoded, str):
            raise ValueError(f"text carrier payload is missing: {path}")
        if part.get("payload_character_count") not in (None, len(encoded)):
            raise ValueError(f"text carrier payload size mismatch: {path}")
        expected_payload_sha = part.get("payload_sha256")
        if expected_payload_sha and hashlib.sha256(encoded.encode("ascii")).hexdigest() != expected_payload_sha:
            raise ValueError(f"text carrier payload checksum mismatch: {path}")
        encoded_parts.append(encoded)

    encoded_text = "".join(encoded_parts)
    encoded_bytes = encoded_text.encode("ascii")
    if entry.get("encoded_character_count") not in (None, len(encoded_text)):
        raise ValueError(f"encoded carrier size mismatch: {work_id}")
    if entry.get("encoded_sha256") and hashlib.sha256(encoded_bytes).hexdigest() != entry["encoded_sha256"]:
        raise ValueError(f"encoded carrier checksum mismatch: {work_id}")
    try:
        compressed = base64.b64decode(encoded_bytes, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"invalid base64 carrier: {work_id}") from error
    if entry.get("gzip_byte_count") not in (None, len(compressed)):
        raise ValueError(f"gzip carrier size mismatch: {work_id}")
    if entry.get("gzip_sha256") and hashlib.sha256(compressed).hexdigest() != entry["gzip_sha256"]:
        raise ValueError(f"gzip carrier checksum mismatch: {work_id}")
    try:
        json_payload = gzip.decompress(compressed)
    except (OSError, EOFError) as error:
        raise ValueError(f"invalid gzip carrier: {work_id}") from error
    if entry.get("json_byte_count") not in (None, len(json_payload)):
        raise ValueError(f"carrier JSON size mismatch: {work_id}")
    if entry.get("json_sha256") and hashlib.sha256(json_payload).hexdigest() != entry["json_sha256"]:
        raise ValueError(f"carrier JSON checksum mismatch: {work_id}")
    work = json.loads(json_payload.decode("utf-8"))
    if not isinstance(work, dict) or work.get("work_id") != work_id:
        raise ValueError(f"text-carrier work identity mismatch: {work_id}")
    expected_semantic_sha = entry.get("semantic_sha256")
    if expected_semantic_sha and _semantic_sha256(work) != expected_semantic_sha:
        raise ValueError(f"text-carrier semantic checksum mismatch: {work_id}")
    return work


def recover_text_carrier_work(
    carrier_directory: Path,
    *,
    root: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Recover one inactive work and its index entry from saved carriers.

    The two-phase persistence workflow deliberately saves carrier files before
    adding them to the database index.  Recovery therefore cannot depend on an
    already-active index entry or on the original temporary work JSON.
    """

    directory = carrier_directory.resolve()
    root = root.resolve()
    try:
        directory.relative_to(root)
    except ValueError as error:
        raise ValueError(
            f"carrier directory escapes database root: {carrier_directory}"
        ) from error
    if not directory.is_dir():
        raise ValueError(f"carrier directory does not exist: {carrier_directory}")

    part_paths = sorted(directory.glob("part-*.json"))
    if not part_paths:
        raise ValueError(f"carrier directory has no parts: {carrier_directory}")

    work_id: str | None = None
    part_count: int | None = None
    encoded_parts: list[str] = []
    part_entries: list[dict[str, Any]] = []
    for expected_number, part_path in enumerate(part_paths, start=1):
        wrapper_payload = part_path.read_bytes()
        if len(wrapper_payload) > MAX_CARRIER_FILE_BYTES:
            raise ValueError(f"text carrier exceeds safe file size: {part_path}")
        try:
            wrapper = json.loads(wrapper_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"invalid UTF-8 JSON carrier: {part_path}") from error
        if not isinstance(wrapper, dict):
            raise ValueError(f"text carrier must be a JSON object: {part_path}")
        wrapper_work_id = wrapper.get("work_id")
        wrapper_part_count = wrapper.get("part_count")
        payload = wrapper.get("payload")
        if (
            wrapper.get("carrier_type") != CARRIER_ENCODING
            or not isinstance(wrapper_work_id, str)
            or not WORK_ID_RE.fullmatch(wrapper_work_id)
            or not isinstance(wrapper_part_count, int)
            or wrapper.get("part_number") != expected_number
            or not isinstance(payload, str)
        ):
            raise ValueError(f"text-carrier identity mismatch: {part_path}")
        if work_id is None:
            work_id = wrapper_work_id
            part_count = wrapper_part_count
        if wrapper_work_id != work_id or wrapper_part_count != part_count:
            raise ValueError(f"mixed text-carrier set: {carrier_directory}")
        try:
            payload_bytes = payload.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError(f"text-carrier payload is not ASCII: {part_path}") from error
        encoded_parts.append(payload)
        part_entries.append(
            {
                "part_number": expected_number,
                "path": part_path.relative_to(root).as_posix(),
                "byte_count": len(wrapper_payload),
                "sha256": hashlib.sha256(wrapper_payload).hexdigest(),
                "payload_character_count": len(payload),
                "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
            }
        )

    if part_count != len(part_paths):
        raise ValueError(
            f"text-carrier part count mismatch: expected {part_count}, got {len(part_paths)}"
        )

    encoded_text = "".join(encoded_parts)
    encoded_bytes = encoded_text.encode("ascii")
    try:
        compressed = base64.b64decode(encoded_bytes, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"invalid base64 carrier: {work_id}") from error
    try:
        json_payload = gzip.decompress(compressed)
    except (OSError, EOFError) as error:
        raise ValueError(f"invalid gzip carrier: {work_id}") from error
    try:
        work = json.loads(json_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid carrier JSON: {work_id}") from error
    if not isinstance(work, dict) or work.get("work_id") != work_id:
        raise ValueError(f"text-carrier work identity mismatch: {work_id}")

    entry = {
        "work_id": work_id,
        "title": work.get("title"),
        "encoding": CARRIER_ENCODING,
        "parts": part_entries,
        "encoded_character_count": len(encoded_text),
        "encoded_sha256": hashlib.sha256(encoded_bytes).hexdigest(),
        "gzip_byte_count": len(compressed),
        "gzip_sha256": hashlib.sha256(compressed).hexdigest(),
        "json_byte_count": len(json_payload),
        "json_sha256": hashlib.sha256(json_payload).hexdigest(),
        "semantic_sha256": _semantic_sha256(work),
    }
    if _load_text_carrier_work(entry, root=root) != work:
        raise RuntimeError(f"recovered text carrier does not round-trip: {work_id}")
    return work, entry


def _load_path_work(
    entry: dict[str, Any],
    *,
    root: Path,
    index_storage_format: str,
) -> dict[str, Any]:
    relative = entry.get("path")
    work_id = entry.get("work_id")
    if not relative or not work_id:
        raise ValueError("invalid path-based work-shard entry")
    shard_path = _safe_path(root, str(relative))
    payload = _checked_bytes(shard_path, entry)
    compressed = entry.get("compression") == "gzip" or (
        index_storage_format == GZIP_STORAGE_FORMAT
    )
    if compressed:
        try:
            json_payload = gzip.decompress(payload)
        except (OSError, EOFError) as error:
            raise ValueError(f"invalid gzip work shard: {relative}") from error
        if entry.get("json_byte_count") not in (None, len(json_payload)):
            raise ValueError(f"work shard JSON size mismatch: {relative}")
        expected_json_sha = entry.get("json_sha256")
        if expected_json_sha and hashlib.sha256(json_payload).hexdigest() != expected_json_sha:
            raise ValueError(f"work shard JSON checksum mismatch: {relative}")
    else:
        json_payload = payload
    work = json.loads(json_payload.decode("utf-8"))
    if not isinstance(work, dict) or work.get("work_id") != work_id:
        raise ValueError(f"work shard identity mismatch: {relative}")
    expected_semantic_sha = entry.get("semantic_sha256")
    if expected_semantic_sha and _semantic_sha256(work) != expected_semantic_sha:
        raise ValueError(f"work shard semantic checksum mismatch: {relative}")
    return work


def _load_work_entry(
    entry: dict[str, Any],
    *,
    root: Path,
    index_storage_format: str,
) -> dict[str, Any]:
    if entry.get("encoding") == CARRIER_ENCODING:
        return _load_text_carrier_work(entry, root=root)
    return _load_path_work(
        entry,
        root=root,
        index_storage_format=index_storage_format,
    )


def load_database(path: Path) -> dict[str, Any]:
    """Load a monolithic database or expand its checksummed work index."""

    index = _read_plain(path)
    if not is_sharded_index(index):
        return index

    storage_format = str(index.get("storage_format") or "")
    root = path.parent.resolve()
    works: list[dict[str, Any]] = []
    seen_work_ids: set[str] = set()
    for entry in index.get("work_shards", []):
        if not isinstance(entry, dict):
            raise ValueError(f"invalid work-shard entry in {path}")
        work = _load_work_entry(
            entry,
            root=root,
            index_storage_format=storage_format,
        )
        work_id = str(work.get("work_id") or "")
        if work_id in seen_work_ids:
            raise ValueError(f"duplicate work shard: {work_id}")
        seen_work_ids.add(work_id)
        works.append(work)

    expanded = {
        key: value
        for key, value in index.items()
        if key not in {"storage_format", "work_shards"}
    }
    expanded["works"] = works
    return expanded


def should_use_shards(path: Path, canonical_path: Path) -> bool:
    if path.resolve() == canonical_path.resolve():
        return True
    if not path.exists():
        return False
    try:
        return is_sharded_index(_read_plain(path))
    except (OSError, ValueError, json.JSONDecodeError):
        return False


def write_work_carriers(path: Path, work: dict[str, Any]) -> dict[str, Any]:
    """Write small UTF-8 JSON carriers for one work and return its index entry.

    This function intentionally does not update the database index.  It enables
    a two-phase save: persist and read back carriers first, then activate the
    already-present parts with a small index-only update.
    """

    work_id = str(work.get("work_id") or "")
    if not WORK_ID_RE.fullmatch(work_id):
        raise ValueError(f"unsafe or missing work id: {work_id!r}")
    json_payload = _canonical_work_bytes(work)
    compressed = gzip.compress(json_payload, compresslevel=9, mtime=0)
    encoded = base64.b64encode(compressed).decode("ascii")
    payload_parts = [
        encoded[offset : offset + CARRIER_PAYLOAD_CHARACTERS]
        for offset in range(0, len(encoded), CARRIER_PAYLOAD_CHARACTERS)
    ]
    if not payload_parts:
        payload_parts = [""]

    carrier_directory = path.parent / f"{path.stem}-works" / work_id
    part_entries: list[dict[str, Any]] = []
    for number, payload_text in enumerate(payload_parts, start=1):
        wrapper = {
            "carrier_type": CARRIER_ENCODING,
            "work_id": work_id,
            "part_number": number,
            "part_count": len(payload_parts),
            "payload": payload_text,
        }
        wrapper_payload = _json_bytes(wrapper)
        if len(wrapper_payload) > MAX_CARRIER_FILE_BYTES:
            raise ValueError(
                f"text carrier exceeds safe file size: {work_id} part {number}"
            )
        part_path = carrier_directory / f"part-{number:04d}.json"
        _atomic_write_bytes(part_path, wrapper_payload)
        part_entries.append(
            {
                "part_number": number,
                "path": part_path.relative_to(path.parent).as_posix(),
                "byte_count": len(wrapper_payload),
                "sha256": hashlib.sha256(wrapper_payload).hexdigest(),
                "payload_character_count": len(payload_text),
                "payload_sha256": hashlib.sha256(
                    payload_text.encode("ascii")
                ).hexdigest(),
            }
        )

    encoded_bytes = encoded.encode("ascii")
    return {
        "work_id": work_id,
        "title": work.get("title"),
        "encoding": CARRIER_ENCODING,
        "parts": part_entries,
        "encoded_character_count": len(encoded),
        "encoded_sha256": hashlib.sha256(encoded_bytes).hexdigest(),
        "gzip_byte_count": len(compressed),
        "gzip_sha256": hashlib.sha256(compressed).hexdigest(),
        "json_byte_count": len(json_payload),
        "json_sha256": hashlib.sha256(json_payload).hexdigest(),
        "semantic_sha256": _semantic_sha256(work),
    }


def _write_plain_work(path: Path, work: dict[str, Any]) -> dict[str, Any]:
    work_id = str(work.get("work_id") or "")
    shard_directory = path.parent / f"{path.stem}-works"
    shard_path = shard_directory / f"{work_id}.json"
    payload = _work_shard_bytes(work)
    _atomic_write_bytes(shard_path, payload)
    return {
        "work_id": work_id,
        "title": work.get("title"),
        "path": shard_path.relative_to(path.parent).as_posix(),
        "byte_count": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "semantic_sha256": _semantic_sha256(work),
    }


def _unchanged_entry(
    entry: dict[str, Any] | None,
    work: dict[str, Any],
    *,
    root: Path,
    index_storage_format: str,
) -> bool:
    if not entry:
        return False
    try:
        existing_work = _load_work_entry(
            entry,
            root=root,
            index_storage_format=index_storage_format,
        )
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return _semantic_sha256(existing_work) == _semantic_sha256(work)


def write_database(
    path: Path,
    value: dict[str, Any],
    *,
    canonical_path: Path,
) -> None:
    """Write the canonical database without rewriting unchanged large works."""

    if not should_use_shards(path, canonical_path):
        _atomic_write_bytes(path, _json_bytes(value))
        return

    existing_index: dict[str, Any] = {}
    if path.exists():
        try:
            candidate = _read_plain(path)
            if is_sharded_index(candidate):
                existing_index = candidate
        except (OSError, ValueError, json.JSONDecodeError):
            existing_index = {}
    existing_format = str(existing_index.get("storage_format") or "")
    existing_entries = {
        str(entry.get("work_id")): entry
        for entry in existing_index.get("work_shards", [])
        if isinstance(entry, dict) and entry.get("work_id")
    }

    entries: list[dict[str, Any]] = []
    root = path.parent.resolve()
    for work in value.get("works", []):
        work_id = str(work.get("work_id") or "")
        if not WORK_ID_RE.fullmatch(work_id):
            raise ValueError(f"unsafe or missing work id: {work_id!r}")
        existing_entry = existing_entries.get(work_id)
        if _unchanged_entry(
            existing_entry,
            work,
            root=root,
            index_storage_format=existing_format,
        ):
            entries.append(existing_entry)
            continue
        plain_payload = _work_shard_bytes(work)
        if len(plain_payload) <= NEW_PLAIN_WORK_LIMIT_BYTES:
            entries.append(_write_plain_work(path, work))
        else:
            entries.append(write_work_carriers(path, work))

    index = {
        key: item
        for key, item in value.items()
        if key not in {"works", "storage_format", "work_shards"}
    }
    if any(entry.get("encoding") == CARRIER_ENCODING for entry in entries):
        storage_format = STORAGE_FORMAT
    elif entries and all(entry.get("compression") == "gzip" for entry in entries):
        storage_format = GZIP_STORAGE_FORMAT
    else:
        storage_format = LEGACY_STORAGE_FORMAT
    index["storage_format"] = storage_format
    index["work_shards"] = entries
    _atomic_write_bytes(path, _json_bytes(index))


def compact_works_to_carriers(
    path: Path,
    work_ids: set[str],
    *,
    delete_obsolete: bool = False,
) -> list[dict[str, Any]]:
    """Atomically replace selected legacy shards with lossless carriers."""

    if not work_ids:
        raise ValueError("at least one work id is required for compaction")
    index = _read_plain(path)
    if not is_sharded_index(index):
        raise ValueError(f"compaction requires a sharded database index: {path}")
    expanded_before = load_database(path)
    works = {
        str(work.get("work_id") or ""): work
        for work in expanded_before.get("works", [])
        if isinstance(work, dict)
    }
    missing = sorted(work_ids - set(works))
    if missing:
        raise ValueError("unknown work ids for compaction: " + ", ".join(missing))

    entries: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    obsolete_paths: list[Path] = []
    root = path.parent.resolve()
    selected_seen: set[str] = set()
    for existing_entry in index.get("work_shards", []):
        if not isinstance(existing_entry, dict):
            raise ValueError(f"invalid work-shard entry in {path}")
        work_id = str(existing_entry.get("work_id") or "")
        if work_id not in work_ids:
            entries.append(existing_entry)
            continue
        selected_seen.add(work_id)
        if existing_entry.get("encoding") == CARRIER_ENCODING:
            raise ValueError(f"work already uses text carriers: {work_id}")
        relative = existing_entry.get("path")
        if not relative:
            raise ValueError(f"legacy work has no removable path: {work_id}")
        obsolete = _safe_path(root, str(relative))
        if not obsolete.is_file():
            raise ValueError(f"legacy work shard is missing: {obsolete}")
        new_entry = write_work_carriers(path, works[work_id])
        recovered, recovered_entry = recover_text_carrier_work(
            (root / new_entry["parts"][0]["path"]).parent,
            root=root,
        )
        if recovered != works[work_id] or recovered_entry != new_entry:
            raise RuntimeError(f"compacted work does not round-trip: {work_id}")
        entries.append(new_entry)
        obsolete_paths.append(obsolete)
        reports.append(
            {
                "work_id": work_id,
                "title": works[work_id].get("title"),
                "legacy_path": obsolete.relative_to(root).as_posix(),
                "legacy_bytes": obsolete.stat().st_size,
                "carrier_parts": len(new_entry["parts"]),
                "carrier_bytes": sum(part["byte_count"] for part in new_entry["parts"]),
                "semantic_sha256": new_entry["semantic_sha256"],
            }
        )
    if selected_seen != work_ids:
        raise ValueError(
            "work ids missing from shard index: " + ", ".join(sorted(work_ids - selected_seen))
        )

    compacted_index = {
        key: value
        for key, value in index.items()
        if key not in {"storage_format", "work_shards"}
    }
    compacted_index["storage_format"] = STORAGE_FORMAT
    compacted_index["work_shards"] = entries
    _atomic_write_bytes(path, _json_bytes(compacted_index))
    if load_database(path) != expanded_before:
        raise RuntimeError("expanded database changed during carrier compaction")

    if delete_obsolete:
        referenced_paths = {
            str(entry.get("path"))
            for entry in entries
            if isinstance(entry, dict) and entry.get("path")
        }
        for obsolete in obsolete_paths:
            relative = obsolete.relative_to(root).as_posix()
            if relative in referenced_paths:
                raise RuntimeError(f"refusing to remove a still-referenced shard: {relative}")
            obsolete.unlink()
        if load_database(path) != expanded_before:
            raise RuntimeError("database failed after obsolete shard removal")
    return reports

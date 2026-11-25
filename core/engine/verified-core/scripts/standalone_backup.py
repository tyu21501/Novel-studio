#!/usr/bin/env python3
"""Create and verify a self-contained, base-free GitHub recovery package."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
DEFAULT_TESTS = [
    ["python3", "scripts/chapter_research_db.py", "validate", "--strict"],
    ["python3", "scripts/user_corpus_research.py", "validate", "--strict"],
    ["python3", "scripts/research_governance.py", "validate"],
    ["python3", "scripts/craft_system.py", "validate"],
    ["python3", "scripts/research_integrity.py", "--strict"],
    ["python3", "scripts/research_selftest.py"],
    ["python3", "scripts/research_integrity_selftest.py"],
    ["python3", "scripts/chapter_audit_selftest.py"],
    ["python3", "scripts/craft_brief_selftest.py"],
    ["python3", "scripts/project_state_selftest.py"],
]
FORBIDDEN_PATH_PARTS = {
    ".env",
    "credentials",
    "credential",
    "private-key",
    "private_key",
    "id_rsa",
}
FORBIDDEN_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}


def run(
    command: list[str],
    cwd: Path,
    *,
    input_bytes: bytes | None = None,
) -> bytes:
    completed = subprocess.run(
        command,
        cwd=cwd,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        stderr = completed.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"{' '.join(command)} failed: {stderr.strip()}")
    return completed.stdout


def git_text(*arguments: str, cwd: Path = REPO_ROOT) -> str:
    return run(["git", *arguments], cwd).decode("utf-8").strip()


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def atomic_write(path: Path, content: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def tracked_files(source_ref: str) -> list[dict[str, Any]]:
    raw = run(
        [
            "git",
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            source_ref,
        ],
        REPO_ROOT,
    )
    rows = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        metadata, path_bytes = entry.split(b"\t", 1)
        mode, object_type, object_sha = metadata.decode("ascii").split()
        path = path_bytes.decode("utf-8")
        normalized_parts = {part.casefold() for part in Path(path).parts}
        if normalized_parts & FORBIDDEN_PATH_PARTS:
            raise RuntimeError(f"refusing to back up sensitive path: {path}")
        if Path(path).suffix.casefold() in FORBIDDEN_SUFFIXES:
            raise RuntimeError(f"refusing to back up sensitive file type: {path}")
        content = run(["git", "show", f"{source_ref}:{path}"], REPO_ROOT)
        rows.append(
            {
                "path": path,
                "mode": mode,
                "git_object_type": object_type,
                "git_object_sha": object_sha,
                "bytes": len(content),
                "sha256": sha256_bytes(content),
            }
        )
    return rows


def restore_script() -> str:
    return r'''#!/usr/bin/env python3
"""Restore and verify a standalone Verified Engine snapshot."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import tarfile
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_manifest() -> dict:
    return json.loads((PACKAGE_DIR / "manifest.json").read_text(encoding="utf-8"))


def reconstruct_archive(manifest: dict) -> bytes:
    encoded_parts = []
    for part in manifest["archive"]["parts"]:
        path = PACKAGE_DIR / part["path"]
        content = path.read_bytes()
        if len(content) != part["bytes"]:
            raise RuntimeError(f"part byte count mismatch: {path.name}")
        if sha256_bytes(content) != part["sha256"]:
            raise RuntimeError(f"part checksum mismatch: {path.name}")
        encoded_parts.append(content)
    encoded = b"".join(encoded_parts)
    archive = base64.b64decode(encoded, validate=True)
    if len(archive) != manifest["archive"]["decoded_bytes"]:
        raise RuntimeError("archive byte count mismatch")
    if sha256_bytes(archive) != manifest["archive"]["decoded_sha256"]:
        raise RuntimeError("archive checksum mismatch")
    return archive


def safe_extract(archive_path: Path, target: Path) -> None:
    target_resolved = target.resolve()
    with tarfile.open(archive_path, "r:gz") as handle:
        for member in handle.getmembers():
            destination = (target / member.name).resolve()
            try:
                destination.relative_to(target_resolved)
            except ValueError as error:
                raise RuntimeError(f"archive member escapes target: {member.name}") from error
            if member.issym() or member.islnk():
                raise RuntimeError(f"links are not allowed in recovery archive: {member.name}")
        handle.extractall(target, filter="fully_trusted")


def verify_files(manifest: dict, target: Path) -> None:
    expected_paths = {row["path"] for row in manifest["tracked_files"]}
    actual_paths = {
        path.relative_to(target).as_posix()
        for path in target.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(target).parts
    }
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        extra = sorted(actual_paths - expected_paths)
        raise RuntimeError(f"restored path set mismatch; missing={missing[:5]} extra={extra[:5]}")
    for row in manifest["tracked_files"]:
        content = (target / row["path"]).read_bytes()
        if len(content) != row["bytes"] or sha256_bytes(content) != row["sha256"]:
            raise RuntimeError(f"restored file checksum mismatch: {row['path']}")


def verify_git_tree(manifest: dict, target: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=target, check=True)
    subprocess.run(["git", "config", "core.filemode", "true"], cwd=target, check=True)
    subprocess.run(["git", "add", "--all"], cwd=target, check=True)
    actual = subprocess.run(
        ["git", "write-tree"],
        cwd=target,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()
    if actual != manifest["expected_git_tree"]:
        raise RuntimeError(
            f"restored Git tree mismatch: expected {manifest['expected_git_tree']} got {actual}"
        )
    return actual


def run_tests(manifest: dict, target: Path) -> None:
    skill_dir = target / manifest["skill_path"]
    for command in manifest["verification_commands"]:
        completed = subprocess.run(command, cwd=skill_dir, check=False)
        if completed.returncode:
            raise RuntimeError(f"verification command failed: {' '.join(command)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    manifest = load_manifest()
    archive = reconstruct_archive(manifest)
    if args.verify_only:
        print(
            f"VALID PACKAGE: {len(manifest['archive']['parts'])} parts, "
            f"archive sha256={manifest['archive']['decoded_sha256']}"
        )
        return 0
    if args.target is None:
        parser.error("--target is required unless --verify-only is used")
    target = args.target.resolve()
    if target.exists() and any(target.iterdir()):
        raise RuntimeError("restore target must be empty")
    target.mkdir(parents=True, exist_ok=True)
    archive_path = target.parent / f".{manifest['backup_id']}.tar.gz"
    archive_path.write_bytes(archive)
    try:
        safe_extract(archive_path, target)
    finally:
        archive_path.unlink(missing_ok=True)
    verify_files(manifest, target)
    actual_tree = verify_git_tree(manifest, target)
    if args.run_tests:
        run_tests(manifest, target)
    print(
        f"RESTORED: files={len(manifest['tracked_files'])} "
        f"tree={actual_tree} tests={'passed' if args.run_tests else 'not-run'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def readme_text(manifest: dict[str, Any]) -> str:
    return f"""# Verified Engine standalone recovery

This checkpoint contains a complete snapshot of the installed skill at tree
`{manifest['expected_git_tree']}`. It does not require a predecessor commit,
the personal skill source remote, or any novel full text.

Treat `{manifest['expected_skill_commit']}` as the package revision. Select the
active package through a verified latest pointer and revision ancestry, never
through a date, timestamp, directory name, or upload order.

Verify the downloaded parts:

```bash
python3 restore.py --verify-only
```

Restore into a new empty directory and run the bundled read-only checks:

```bash
mkdir restored-skill
python3 restore.py --target restored-skill --run-tests
```

The restore succeeds only when every part, the decoded archive, every tracked
file, and the reconstructed Git tree match `manifest.json`.
"""


def create_package(args: argparse.Namespace) -> int:
    repo_root = Path(git_text("rev-parse", "--show-toplevel"))
    if repo_root != REPO_ROOT:
        raise RuntimeError(f"unexpected skill repository root: {repo_root}")
    source_commit = git_text("rev-parse", args.source_ref)
    source_tree = git_text("rev-parse", f"{args.source_ref}^{{tree}}")
    backup_id = args.backup_id or f"verified-engine-full-{source_commit[:12]}"
    skill_path = ROOT.relative_to(REPO_ROOT).as_posix()
    integrity = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "research_integrity.py"),
            "--strict",
        ],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if integrity.returncode:
        raise RuntimeError(
            "research integrity must pass before backup:\n" + integrity.stdout
        )

    output = args.output_dir.resolve()
    if output.exists() and any(output.iterdir()):
        raise RuntimeError("output directory must be empty")
    output.mkdir(parents=True, exist_ok=True)
    files = tracked_files(args.source_ref)
    tar_bytes = run(
        ["git", "archive", "--format=tar", args.source_ref],
        REPO_ROOT,
    )
    archive = gzip.compress(tar_bytes, compresslevel=9, mtime=0)
    encoded = base64.b64encode(archive)
    parts = []
    for index, start in enumerate(range(0, len(encoded), args.chunk_chars), 1):
        content = encoded[start : start + args.chunk_chars]
        filename = f"snapshot.part-{index:04d}.b64"
        atomic_write(output / filename, content)
        parts.append(
            {
                "path": filename,
                "bytes": len(content),
                "sha256": sha256_bytes(content),
            }
        )
    manifest = {
        "schema_version": 1,
        "backup_id": backup_id,
        "backup_type": "standalone_full_skill_snapshot_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "version_selector": "verified_commit_ancestry",
        "active_revision": source_commit,
        "date_fields_are_provenance_only": True,
        "status": "created_pending_restore_drill",
        "predecessor_required_for_restore": False,
        "required_base_head": None,
        "skill_path": skill_path,
        "expected_skill_commit": source_commit,
        "expected_git_tree": source_tree,
        "full_text_in_backup": False,
        "restore_dependencies": [
            "Python 3 standard library",
            "Git command line for exact tree verification",
        ],
        "archive": {
            "encoding": "base64",
            "compression": "gzip",
            "format": "git_archive_tar",
            "decoded_bytes": len(archive),
            "decoded_sha256": sha256_bytes(archive),
            "parts": parts,
        },
        "tracked_file_count": len(files),
        "tracked_files": files,
        "verification_commands": DEFAULT_TESTS,
        "integrity_gate_output_sha256": sha256_bytes(
            integrity.stdout.encode("utf-8")
        ),
    }
    atomic_write(output / "manifest.json", json_bytes(manifest))
    restore = restore_script().encode("utf-8")
    atomic_write(output / "restore.py", restore)
    os.chmod(output / "restore.py", 0o755)
    readme = readme_text(manifest).encode("utf-8")
    atomic_write(output / "README.md", readme)
    helper_files = {
        "restore.py": {
            "bytes": len(restore),
            "sha256": sha256_bytes(restore),
        },
        "README.md": {
            "bytes": len(readme),
            "sha256": sha256_bytes(readme),
        },
    }
    manifest["helper_files"] = helper_files
    atomic_write(output / "manifest.json", json_bytes(manifest))
    print(
        f"CREATED: {output} files={len(files)} parts={len(parts)} "
        f"archive_sha256={manifest['archive']['decoded_sha256']}"
    )
    return 0


def verify_package(args: argparse.Namespace) -> int:
    package = args.package_dir.resolve()
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    restore_path = package / "restore.py"
    with tempfile.TemporaryDirectory(prefix="novel-studio-standalone-") as directory:
        target = Path(directory) / "empty-restore"
        completed = subprocess.run(
            [
                sys.executable,
                str(restore_path),
                "--target",
                str(target),
                "--run-tests",
            ],
            cwd=package,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if completed.returncode:
            print(completed.stdout, end="")
            return completed.returncode
        actual_tree = git_text(
            "-C",
            str(target),
            "write-tree",
            cwd=REPO_ROOT,
        )
    manifest["status"] = "locally_verified_standalone_restore"
    manifest["local_restore_drill"] = {
        "status": "passed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "started_from_empty_directory": True,
        "predecessor_used": False,
        "actual_git_tree": actual_tree,
        "tree_match": actual_tree == manifest["expected_git_tree"],
        "verification_commands_passed": len(manifest["verification_commands"]),
    }
    atomic_write(manifest_path, json_bytes(manifest))
    verification = {
        "schema_version": 1,
        "backup_id": manifest["backup_id"],
        "status": "local_standalone_restore_passed",
        "expected_git_tree": manifest["expected_git_tree"],
        "actual_git_tree": actual_tree,
        "tree_match": actual_tree == manifest["expected_git_tree"],
        "predecessor_used": False,
        "source_remote_used": False,
        "archive_parts_verified": len(manifest["archive"]["parts"]),
        "tracked_files_verified": manifest["tracked_file_count"],
        "verification_commands_passed": len(manifest["verification_commands"]),
        "restore_output_sha256": sha256_bytes(completed.stdout.encode("utf-8")),
    }
    atomic_write(package / "verification.json", json_bytes(verification))
    print(completed.stdout, end="")
    print(f"VERIFIED STANDALONE: tree={actual_tree}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--source-ref", default="HEAD")
    create.add_argument("--backup-id")
    create.add_argument("--output-dir", type=Path, required=True)
    create.add_argument("--chunk-chars", type=int, default=400000)
    verify = sub.add_parser("verify")
    verify.add_argument("--package-dir", type=Path, required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return {
        "create": create_package,
        "verify": verify_package,
    }[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

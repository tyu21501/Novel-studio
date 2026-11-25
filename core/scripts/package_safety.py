"""Bounded source inventory and privacy checks for locally generated packages."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any


class PackageSafetyError(RuntimeError):
    """Packaging cannot prove the requested inventory is safe to distribute."""


SECRET_PATTERNS = (
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(rb"\bgh(?:p|o|u|s|r)_[A-Za-z0-9]{30,}\b"),
    re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{50,}\b"),
    re.compile(rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b"),
    re.compile(rb"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(rb"\bxox(?:b|p|a|r|s)-[0-9A-Za-z-]{20,}\b"),
    re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
)
RAW_KEYS = {"rawtext", "rawbytes", "rawcontent", "sourcetext", "sourcebytes", "chaptertext", "manuscript", "fulltext"}


def safe_relative(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise PackageSafetyError("封裝清單含不安全路徑。")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise PackageSafetyError("封裝清單含不安全路徑。")
    return path.as_posix()


def has_raw_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(re.sub(r"[^a-z0-9]", "", key.casefold()) in RAW_KEYS or has_raw_key(item) for key, item in value.items())
    return isinstance(value, list) and any(has_raw_key(item) for item in value)


def check_payload(relative: str, payload: bytes) -> None:
    path = PurePosixPath(safe_relative(relative))
    names = [part.casefold() for part in path.parts]
    forbidden_names = {".env", "credentials.json", "auth.json", "token.json", "tokens.json", ".studio-work", ".git", "node_modules"}
    if any(name in forbidden_names or name.startswith(".env.") for name in names):
        raise PackageSafetyError(f"封裝含私人設定或工作目錄：{relative}")
    if path.suffix.casefold() in {".epub", ".pdf", ".docx", ".pem", ".key", ".p12", ".pfx", ".sqlite", ".db", ".zip"}:
        raise PackageSafetyError(f"封裝含未允許的原始資料或二進位格式：{relative}")
    if path.name == "novel.project.json" and "project-template" not in path.parts:
        raise PackageSafetyError(f"封裝含正式小說專案：{relative}")
    if any(pattern.search(payload) for pattern in SECRET_PATTERNS):
        # Never include the matching secret value in an exception or build log.
        raise PackageSafetyError(f"封裝秘密掃描未通過：{relative}")
    if path.suffix.casefold() == ".json" and not path.name.endswith(".schema.json"):
        try:
            value = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageSafetyError(f"封裝 JSON 無效：{relative}") from exc
        if has_raw_key(value):
            raise PackageSafetyError(f"封裝資料含原始正文欄位：{relative}")


def approved_source_paths(root: Path) -> set[Path]:
    """Use the Git index, or a verified core bundle; never recursively trust a folder."""
    root = root.resolve()
    if (root / ".git").exists():
        result = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "-z"], capture_output=True, check=False)
        if result.returncode:
            raise PackageSafetyError("無法取得 Git 受控檔案清單。")
        names = [safe_relative(name) for name in result.stdout.decode("utf-8").split("\0") if name]
    else:
        manifest_path = root / "INSTALL-MANIFEST.json"
        if not manifest_path.is_file():
            raise PackageSafetyError("需要 Git checkout 或已驗證的核心包；無清單的資料夾不得直接封裝。")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            records = manifest["files"]
            if not isinstance(records, list) or not records:
                raise ValueError("empty inventory")
            names = []
            for record in records:
                name = safe_relative(record["path"])
                file = root / name
                if file.is_symlink() or not file.resolve().is_relative_to(root):
                    raise PackageSafetyError("核心包清單含不安全連結。")
                if hashlib.sha256(file.read_bytes()).hexdigest() != record["sha256"]:
                    raise PackageSafetyError(f"核心包來源已漂移：{name}")
                names.append(name)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise PackageSafetyError("核心包來源清單無效。") from exc
    return {root / name for name in names}


def audit_tree(root: Path) -> dict[str, Any]:
    root = root.resolve()
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise PackageSafetyError("封裝含符號連結或目錄接合點。")
        if path.is_file():
            check_payload(path.relative_to(root).as_posix(), path.read_bytes())
            count += 1
    return {"policy_version": "1.0.0", "checked_files": count, "checks": ["approved-source-inventory", "path-policy", "known-secret-patterns", "raw-json-fields"],
            "semantic_manuscript_detection": "NOT_CLAIMED"}

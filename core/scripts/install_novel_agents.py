#!/usr/bin/env python3
"""Install, update, diagnose, uninstall, or bundle Novel Studio for local AI hosts."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from portable_package import (  # noqa: E402
    MANIFEST_NAME,
    PackageSafetyError,
    PortablePackageError,
    build_portable_skill,
    package_version,
    sha256_file,
    write_install_manifest,
)
from package_safety import safe_relative


PLATFORMS = ("codex", "claude", "antigravity", "chatgpt", "generic")
MCP_SETUP_NAME = "MCP-SETUP.json"
MCP_ARTIFACT_TYPE = "PORTABLE_AGENT_SKILL_WITH_LOCAL_MCP_SETUP"
# 決定安裝內容位元組的來源；doctor 只對這些路徑的未提交修改提出警告。
PACKAGE_SOURCE_PATHS = (
    ".agents/skills/novel-studio",
    "LICENSE",
    "LICENSES.md",
    "NOTICE",
    "package.json",
    "engine/verified-core/references/internalized-craft-system.json",
    # 模組索引靠引擎清單記的雜湊認定（見 portable_package._engine_manifest_records），所以清單也是安裝要用的來源。
    "engine/verified-core.manifest.json",
    "scripts/install_novel_agents.py",
    "scripts/package_safety.py",
    "scripts/portable_package.py",
)
LISTED_PATH_LIMIT = 20


class InstallerError(RuntimeError):
    """Raised when an install would overwrite or delete unverified user files."""


@dataclass(frozen=True)
class Destination:
    base: Path
    skill: Path
    platforms: tuple[str, ...]


def _first_link(absolute: Path) -> Path | None:
    """由根往下找第一個符號連結或重新解析點；不能先解析而消除連結。"""
    for item in reversed((absolute, *absolute.parents)):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise InstallerError(f"無法安全檢查安裝路徑：{item}") from exc
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            return item
    return None


def _checked_path(path: Path) -> Path:
    """解析前檢查原始路徑及祖先，錯誤訊息指出第一個違規的路徑。"""
    absolute = path.absolute()
    offending = _first_link(absolute)
    if offending is not None:
        raise InstallerError(f"安裝路徑不得經過符號連結或重新解析點（包含目錄接合點）：{offending}")
    return absolute


def _home_folder() -> Path:
    """Path.home()；POSIX 上 HOME 是空字串時 Python 會回傳檔案系統根目錄，這裡視同未設定，改用帳號資料庫的家目錄。

    無法判定時與 Path.home() 一樣以 RuntimeError 回報。
    """
    if os.name == "posix" and os.environ.get("HOME") == "":
        try:
            import pwd

            return Path(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError) as exc:
            raise RuntimeError("Could not determine home directory.") from exc
    return Path.home()


def _user_default_base(relative: str) -> Path:
    """只有使用者範圍的預設位置才由家目錄推得，因此只在這裡檢查家目錄。"""
    try:
        home = _home_folder().absolute()
    except RuntimeError as exc:
        raise InstallerError("無法判定家目錄；請以 --target 指定技能目錄。") from exc
    offending = _first_link(home)
    if offending is not None:
        suggestion = home.resolve() / relative
        raise InstallerError(
            f"使用者範圍的預設位置在家目錄下，但家目錄路徑經過符號連結或重新解析點：{offending}。"
            f"安裝器不會自動穿過連結；請以 --target 指定不經連結的實際技能目錄，例如 --target {suggestion}"
        )
    return home.resolve() / relative


def _resolved_home() -> Path | None:
    """只供「目的地過寬」比對使用；家目錄經過連結不影響專案範圍或 --target。

    家目錄是相對路徑時以目前目錄為準（與 _user_default_base 相同），防護不因此略過；經過連結的家目錄以實際位置比對。
    完全無法判定家目錄時回傳 None（只剩目的地本身與磁碟根的比對）；判定得出卻無法解析（例如相對的家目錄而目前目錄
    已不存在）時拒絕執行，不在少了這項比對的情況下繼續。
    """
    try:
        home = _home_folder()
    except RuntimeError:
        return None
    try:
        return home.absolute().resolve()
    except OSError as exc:
        raise InstallerError(f"無法解析家目錄，不能確認目的地是否過寬：{exc}") from exc


def _project_root(target: Path | None) -> Path:
    return _checked_path(target if target is not None else Path.cwd()).resolve()


def platform_base(platform: str, scope: str, target: Path | None) -> Path:
    if platform not in PLATFORMS:
        raise InstallerError(f"unsupported platform: {platform}")
    if platform == "chatgpt":
        if target is None:
            raise InstallerError("ChatGPT requires --target because upload is completed in the ChatGPT UI")
        return _checked_path(target).resolve()
    if scope == "project":
        root = _project_root(target)
        if platform in {"codex", "antigravity", "generic"}:
            return root / ".agents" / "skills"
        return root / ".claude" / "skills"
    if target is not None:
        return _checked_path(target).resolve()
    if platform == "claude":
        return _user_default_base(".claude/skills")
    if platform == "antigravity":
        return _user_default_base(".gemini/config/skills")
    return _user_default_base(".agents/skills")


def destinations(platform: str, scope: str, target: Path | None) -> list[Destination]:
    requested = PLATFORMS if platform == "all" else (platform,)
    by_base: dict[Path, list[str]] = {}
    for name in requested:
        if name == "chatgpt" and platform == "all" and target is None:
            continue
        base = _checked_path(platform_base(name, scope, target)).resolve()
        by_base.setdefault(base, []).append(name)
    return [
        Destination(base=base, skill=base / "novel-studio", platforms=tuple(sorted(names)))
        for base, names in sorted(by_base.items(), key=lambda item: str(item[0]).casefold())
    ]


def _safe_skill_destination(path: Path) -> Path:
    resolved = _checked_path(path).resolve()
    if resolved.name != "novel-studio":
        raise InstallerError(f"managed destination must end in novel-studio: {resolved}")
    if resolved.parent in {resolved, _resolved_home(), Path(resolved.anchor)}:
        raise InstallerError(f"managed destination is too broad: {resolved}")
    if resolved == ROOT.resolve() or resolved in ROOT.resolve().parents or ROOT.resolve() in resolved.parents:
        raise InstallerError(f"refusing unsafe repository destination: {resolved}")
    return resolved


def read_manifest(skill: Path) -> dict[str, object]:
    manifest_path = skill / MANIFEST_NAME
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InstallerError(f"managed install manifest is missing or invalid: {manifest_path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("name") != "novel-studio":
        raise InstallerError(f"unrecognized install manifest: {manifest_path}")
    return payload


def inspect_install(skill: Path) -> dict[str, object]:
    skill = _safe_skill_destination(skill)
    if not skill.is_dir():
        return {"ok": False, "path": str(skill), "installed": False, "errors": ["skill directory is missing"]}
    try:
        manifest = read_manifest(skill)
    except InstallerError as exc:
        return {"ok": False, "path": str(skill), "installed": True, "errors": [str(exc)]}
    records = manifest.get("files")
    if not isinstance(records, list):
        return {"ok": False, "path": str(skill), "installed": True, "errors": ["manifest files array is invalid"]}
    errors: list[str] = []
    managed: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            errors.append("manifest contains a non-object file record")
            continue
        relative = record.get("path")
        digest = record.get("sha256")
        try:
            relative = safe_relative(relative)
        except PackageSafetyError:
            errors.append(f"unsafe managed path: {relative!r}")
            continue
        if relative in managed:
            errors.append(f"duplicate managed path: {relative}")
            continue
        managed.add(Path(relative).as_posix())
        path = skill / relative
        if path.is_symlink() or not path.resolve().is_relative_to(skill):
            errors.append(f"unsafe managed link: {relative}")
        elif not path.is_file():
            errors.append(f"managed file is missing: {relative}")
        elif not isinstance(digest, str) or sha256_file(path) != digest:
            errors.append(f"managed file was modified: {relative}")
    actual = {
        path.relative_to(skill).as_posix()
        for path in skill.rglob("*")
        if path.is_file() and path.name != MANIFEST_NAME
    }
    unexpected = sorted(actual - managed)
    if any(path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) for path in skill.rglob("*")):
        errors.append("managed install contains a symlink or directory junction")
    if unexpected:
        errors.append(f"unmanaged files exist inside install: {unexpected}")
    return {
        "ok": not errors,
        "path": str(skill),
        "installed": True,
        "version": manifest.get("version"),
        "platforms": manifest.get("platforms", []),
        "managed_file_count": len(managed),
        "errors": errors,
    }


def _listed(paths: list[str]) -> str:
    shown = "、".join(paths[:LISTED_PATH_LIMIT])
    return shown + (f" 等 {len(paths)} 個" if len(paths) > LISTED_PATH_LIMIT else "")


def uncommitted_source_changes(root: Path = ROOT) -> list[str] | None:
    """列出安裝來源中尚未提交的追蹤檔修改；核心包沒有 Git 狀態時回傳 None。

    建包只收 Git 索引內的檔案，但讀的是工作樹位元組，所以已暫存或未暫存的修改
    都會進入安裝內容；未追蹤檔不會被收入，不列出。
    """
    if not (root / ".git").exists():
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "--no-optional-locks", "status", "--porcelain=v1", "-z",
             "--untracked-files=no", "--", *PACKAGE_SOURCE_PATHS],
            capture_output=True, check=False, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallerError(f"無法執行 git 檢查來源是否有未提交的修改：{exc}") from exc
    if completed.returncode:
        raise InstallerError("git 無法列出來源的提交狀態。")
    fields = completed.stdout.split(b"\0")
    changes: set[str] = set()
    index = 0
    while index < len(fields):
        field = fields[index]
        index += 1
        if len(field) < 4:
            continue
        changes.add(field[3:].decode("utf-8", "replace"))
        if b"R" in field[:2] or b"C" in field[:2]:
            index += 1  # 改名或複製另附原路徑。
    return sorted(changes)


def _source_warnings() -> list[str]:
    try:
        changes = uncommitted_source_changes()
    except InstallerError as exc:
        return [f"無法確認來源是否有未提交的修改：{exc}"]
    if not changes:
        return []
    return [f"來源有未提交的修改，比對與 update 都會使用工作樹中的內容：{_listed(changes)}"]


def _manifest_platforms(manifest: dict[str, object], fallback: tuple[str, ...]) -> tuple[str, ...]:
    platforms = manifest.get("platforms")
    if isinstance(platforms, list) and platforms and all(item in PLATFORMS for item in platforms):
        return tuple(platforms)
    return fallback


def compare_with_source(skill: Path, *, scope: str, platforms: tuple[str, ...] = ()) -> dict[str, object]:
    """在暫存區以目前來源重建同選配的候選，與已驗證的安裝逐檔比對。

    只有 MCP 設定片段例外：它記錄執行 doctor 的 Python 與來源位置，內容不同不代表
    技能過期；片段指向的檔案不存在時才算過期。
    """
    manifest = read_manifest(skill)
    installed = {str(record["path"]): str(record["sha256"]) for record in manifest["files"]}
    has_setup = MCP_SETUP_NAME in installed
    reasons: list[str] = []
    warnings: list[str] = []
    if (manifest.get("artifact_type") == MCP_ARTIFACT_TYPE) != has_setup:
        reasons.append("安裝清單記錄的 MCP 選配與實際檔案不一致。")
    build_platforms = _manifest_platforms(manifest, platforms)
    with tempfile.TemporaryDirectory(prefix="novel-studio-doctor-") as temporary:
        stage = Path(temporary)
        candidate = _prepare_candidate(stage, Destination(stage, stage / "novel-studio", build_platforms), scope, has_setup)
        current = read_manifest(candidate)
        current_setup = json.loads((candidate / MCP_SETUP_NAME).read_text(encoding="utf-8")) if has_setup else None
    produced = {str(record["path"]): str(record["sha256"]) for record in current["files"]}
    compared = (set(installed) | set(produced)) - {MCP_SETUP_NAME}
    added = sorted(path for path in compared if path not in installed)
    removed = sorted(path for path in compared if path not in produced)
    changed = sorted(path for path in compared if path in installed and path in produced and installed[path] != produced[path])
    version = {"installed": manifest.get("version"), "source": current.get("version")}
    installed_source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    entry_points = {
        "canonical_skill_sha256": {
            "installed": installed_source.get("canonical_skill_sha256"),
            "source": current["source"]["canonical_skill_sha256"],
        },
        "SKILL.md": {"installed": installed.get("SKILL.md"), "source": produced.get("SKILL.md")},
    }
    if version["installed"] != version["source"]:
        reasons.append(f"版本不同：安裝版 {version['installed']}，來源 {version['source']}。")
    for name, pair in entry_points.items():
        if pair["installed"] != pair["source"]:
            reasons.append(f"入口 {name} 的雜湊與來源不同。")
    for label, paths in (("來源新增", added), ("來源已移除", removed), ("內容不同", changed)):
        if paths:
            reasons.append(f"{label}的檔案：{_listed(paths)}。")
    if has_setup:
        try:
            setup = json.loads((skill / MCP_SETUP_NAME).read_text(encoding="utf-8"))
            server = setup["json_config"]["mcpServers"]["novel-studio"]
            targets = [server["command"], server["args"][-1]]
            if not all(isinstance(item, str) and item for item in targets):
                raise TypeError("invalid MCP target")
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            reasons.append("MCP 設定片段的格式無法辨識。")
        else:
            missing = [item for item in targets if not Path(item).is_file()]
            if missing:
                reasons.append(f"MCP 設定片段指向不存在的檔案：{_listed(missing)}；update 會依目前位置重新產生，宿主設定也要更新。")
            elif setup != current_setup:
                warnings.append("MCP 設定片段與目前來源會產生的不同（Python 或來源位置不同）；update 會重新產生，宿主設定需自行核對。")
    return {
        "status": "outdated" if reasons else "current",
        "source": str(ROOT),
        "source_kind": "git-checkout" if (ROOT / ".git").exists() else "core-bundle",
        "version": version,
        "entry_points": entry_points,
        "files": {"added": added, "removed": removed, "changed": changed},
        "reasons": reasons,
        "warnings": warnings,
    }


def _display_command(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def update_argv(platform: str, scope: str, target: Path | None) -> list[str]:
    """以目前的 Python 與本來源的安裝器重新安裝同一位置；MCP 選配由 update 保留。"""
    argv = [sys.executable, "-B", str(Path(__file__).resolve()), "update", "--platform", platform, "--scope", scope]
    if target is not None:
        argv += ["--target", str(target.absolute())]
    return argv


def doctor_one(destination: Destination, *, scope: str, update: list[str]) -> dict[str, object]:
    """檢查安裝完整性，再與目前來源比對；落後來源時回報 outdated 與 update 指令。"""
    result = inspect_install(destination.skill)
    if not result.get("installed") or not result.get("ok"):
        return result
    try:
        comparison = compare_with_source(Path(str(result["path"])), scope=scope, platforms=destination.platforms)
    except (InstallerError, PackageSafetyError, OSError, ValueError, KeyError, TypeError) as exc:
        comparison = {
            "status": "unavailable",
            "source": str(ROOT),
            "reasons": [],
            "warnings": [f"無法與來源比對，不能確認安裝版是否為最新：{exc}"],
        }
    result["source_status"] = comparison["status"]
    result["source_comparison"] = comparison
    result["warnings"] = [*comparison["warnings"], *_source_warnings()]
    if comparison["status"] == "outdated":
        result["ok"] = False
        result["update_argv"] = update
        result["update_command"] = _display_command(update)
    return result


def _mcp_setup(platforms: Iterable[str]) -> dict[str, object]:
    server = ROOT / "runtime" / "mcp" / "server.py"
    if not server.is_file():
        raise InstallerError(f"local MCP server is unavailable: {server}")
    command = str(Path(sys.executable).resolve())
    args = ["-B", str(server.resolve())]
    return {
        "schema_version": "1.0.0",
        "server_name": "novel-studio",
        "transport": "stdio",
        "requires_api_key": False,
        "platforms": sorted(set(platforms)),
        "json_config": {"mcpServers": {"novel-studio": {"command": command, "args": args}}},
        "codex_toml": {
            "section": "mcp_servers.novel-studio",
            "command": command,
            "args": args,
        },
        "note": "Merge the matching snippet into the host's local MCP settings; the installer does not overwrite host configuration.",
    }


def _prepare_candidate(temp: Path, destination: Destination, scope: str, with_mcp: bool) -> Path:
    candidate = temp / "novel-studio"
    build_portable_skill(candidate, platforms=destination.platforms, scope=scope)
    if with_mcp:
        setup = _mcp_setup(destination.platforms)
        (candidate / "MCP-SETUP.json").write_text(
            json.dumps(setup, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        write_install_manifest(
            candidate,
            artifact_type="PORTABLE_AGENT_SKILL_WITH_LOCAL_MCP_SETUP",
            version=package_version(),
            source_skill_sha256=sha256_file(ROOT / ".agents/skills/novel-studio/SKILL.md"),
            platforms=destination.platforms,
            scope=scope,
        )
    return candidate


@contextmanager
def _install_lock(skill: Path):
    lock = skill.parent / ".novel-studio.install.lock"
    try:
        stream = lock.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise InstallerError(f"安裝交易正在執行或尚未復原；請先檢查：{lock}") from exc
    try:
        with stream:
            stream.write("novel-studio installation transaction\n")
            stream.flush()
            yield
    finally:
        lock.unlink()


def _existing_mcp_option(skill: Path, current: dict[str, object]) -> bool:
    """只由已驗證的受管清單辨識選配；不讀取或重用舊 MCP 設定。"""
    if current["ok"]:
        manifest = read_manifest(skill)
        has_setup = any(record["path"] == "MCP-SETUP.json" for record in manifest["files"])
        kind = manifest.get("artifact_type")
        if kind == "PORTABLE_AGENT_SKILL_WITH_LOCAL_MCP_SETUP" and has_setup:
            return True
        if kind == "PORTABLE_AGENT_SKILL" and not has_setup:
            return False
    raise InstallerError("無法確認既有 MCP 選配；請明確指定 --with-mcp 或 --without-mcp，不會自行猜測。")


def _install_locked(skill: Path, destination: Destination, *, scope: str, update: bool, force: bool, with_mcp: bool | None) -> dict[str, object]:
    if with_mcp is not None and type(with_mcp) is not bool:
        raise InstallerError("MCP 選配必須為布林值或省略。")
    backup = skill.parent / ".novel-studio.previous"
    if backup.exists() or backup.is_symlink():
        raise InstallerError(f"存在尚未復原的舊版安裝；禁止覆寫：{backup}")
    if skill.exists():
        if update:
            current = inspect_install(skill)
            if not current["ok"] and not force:
                raise InstallerError(f"refusing update because managed install drifted: {current['errors']}")
            if with_mcp is None:
                with_mcp = _existing_mcp_option(skill, current)
        elif not force:
            raise InstallerError(f"destination already exists; use update or explicit --force: {skill}")
    # 全新安裝未指定時不加入 MCP；更新只保留可信選配，設定片段重新產生。
    if with_mcp is None:
        with_mcp = False
    # Stage on the destination filesystem; the old install is never copied away
    # or deleted before a verified candidate is ready to switch into place.
    with tempfile.TemporaryDirectory(prefix=".novel-studio-stage-", dir=skill.parent) as temporary:
        candidate = _prepare_candidate(Path(temporary), destination, scope, with_mcp)
        staged = inspect_install(candidate)
        if not staged["ok"]:
            raise InstallerError(f"安裝候選驗證失敗：{staged['errors']}")
        moved_old = False
        installed_new = False
        try:
            if skill.exists():
                skill.rename(backup)
                moved_old = True
            candidate.rename(skill)
            installed_new = True
            checked = inspect_install(skill)
            if not checked["ok"]:
                raise InstallerError(f"post-install verification failed: {checked['errors']}")
        except BaseException:
            try:
                if installed_new:
                    skill.rename(Path(temporary) / "failed-install")
                if moved_old:
                    backup.rename(skill)
            except OSError as rollback_error:
                raise InstallerError(f"自動復原未完成；舊版保留於 {backup}，請勿刪除。") from rollback_error
            raise
        # Only a verified replacement authorizes removal of our exact old backup.
        if moved_old:
            shutil.rmtree(backup)
    return {"ok": True, "action": "update" if update else "install", **checked}


def install_one(destination: Destination, *, scope: str, update: bool, force: bool, with_mcp: bool | None) -> dict[str, object]:
    skill = _safe_skill_destination(destination.skill)
    skill.parent.mkdir(parents=True, exist_ok=True)
    with _install_lock(skill):
        return _install_locked(skill, destination, scope=scope, update=update, force=force, with_mcp=with_mcp)


def uninstall_one(destination: Destination, *, force: bool) -> dict[str, object]:
    skill = _safe_skill_destination(destination.skill)
    if not skill.parent.exists():
        return {"ok": True, "action": "uninstall", "path": str(skill), "removed": False, "warning": "not installed"}
    with _install_lock(skill):
        if (skill.parent / ".novel-studio.previous").exists():
            raise InstallerError("舊版安裝交易尚未復原，禁止解除安裝。")
        return _uninstall_locked(skill, force=force)


def _uninstall_locked(skill: Path, *, force: bool) -> dict[str, object]:
    current = inspect_install(skill)
    if not current.get("installed"):
        return {"ok": True, "action": "uninstall", "path": str(skill), "removed": False, "warning": "not installed"}
    if not current["ok"] and not force:
        raise InstallerError(f"refusing uninstall because managed files changed: {current['errors']}")
    shutil.rmtree(skill)
    return {"ok": True, "action": "uninstall", "path": str(skill), "removed": True, "forced": force}


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    for name in ("install", "update", "doctor", "uninstall"):
        command = sub.add_parser(name)
        command.add_argument("--platform", choices=(*PLATFORMS, "all"), required=True)
        command.add_argument("--scope", choices=("user", "project"), default="project")
        command.add_argument("--target", type=Path)
        command.add_argument("--json", action="store_true")
        if name in {"install", "update", "uninstall"}:
            command.add_argument("--force", action="store_true")
        if name in {"install", "update"}:
            mcp = command.add_mutually_exclusive_group()
            mcp.add_argument("--with-mcp", dest="with_mcp", action="store_true", help="加入或保留本機 MCP 設定片段")
            mcp.add_argument("--without-mcp", dest="with_mcp", action="store_false", help="明確不安裝或移除本機 MCP 設定片段")
            command.set_defaults(with_mcp=None)
    bundle = sub.add_parser("bundle")
    bundle.add_argument("--output", type=Path, default=ROOT / "dist")
    bundle.add_argument("--include-research", action="store_true")
    bundle.add_argument("--json", action="store_true")
    return root


def main() -> int:
    args = parser().parse_args()
    if args.command == "bundle":
        from build_portable_release import main as bundle_main

        forwarded = [str(Path(__file__).with_name("build_portable_release.py")), "--output", str(args.output)]
        if args.include_research:
            forwarded.append("--include-research")
        if args.json:
            forwarded.append("--json")
        previous = sys.argv
        try:
            sys.argv = forwarded
            return bundle_main()
        finally:
            sys.argv = previous

    try:
        resolved = destinations(args.platform, args.scope, args.target)
        if args.command == "doctor":
            # 專案範圍省略 --target 時用的是目前目錄；更新指令寫明它，換目錄執行也指向同一處。
            target = args.target if args.target is not None or args.scope == "user" else Path.cwd()
            results = [
                doctor_one(
                    item,
                    scope=args.scope,
                    update=update_argv(item.platforms[0] if args.platform == "all" else args.platform, args.scope, target),
                )
                for item in resolved
            ]
        elif args.command == "uninstall":
            results = [uninstall_one(item, force=args.force) for item in resolved]
        else:
            results = [
                install_one(
                    item,
                    scope=args.scope,
                    update=args.command == "update",
                    force=args.force,
                    with_mcp=args.with_mcp,
                )
                for item in resolved
            ]
        payload = {"ok": all(bool(item.get("ok")) for item in results), "command": args.command, "results": results}
    except (InstallerError, PackageSafetyError, OSError, json.JSONDecodeError) as exc:
        payload = {"ok": False, "command": args.command, "error": str(exc)}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[{'PASS' if payload['ok'] else 'FAIL'}] novel-studio {args.command}")
        for item in payload.get("results", []):
            outdated = item.get("source_status") == "outdated"
            # 無法與來源比對時安裝內容本身完整，但不能確認是否為最新：不顯示 ok（結束碼不變，原因見警告行）。
            passed = "unverified" if item.get("source_status") == "unavailable" else "ok"
            print(f"{item.get('path')}: {passed if item.get('ok') else 'outdated' if outdated else 'failed'}")
            if outdated:
                for reason in item["source_comparison"]["reasons"]:
                    print(f"  安裝版落後來源：{reason}")
                print(f"  更新指令：{item['update_command']}")
            for warning in item.get("warnings", []):
                print(f"  警告：{warning}")
        if payload.get("error"):
            print(payload["error"], file=sys.stderr)
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

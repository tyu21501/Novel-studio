#!/usr/bin/env python3
"""繁體中文人類介面：委派給既有 Novel Studio machine CLI。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MACHINE_CLI = ROOT / ".agents" / "skills" / "novel-studio" / "scripts" / "novel_agents.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.studio.zh_tw import COMMAND_LABELS, render_payload  # noqa: E402


def configure_utf8_stdio() -> None:
    """Make the human-facing wrapper deterministic across Windows code pages."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def print_help() -> None:
    print("Novel Studio 繁體中文介面（zh-Hant-TW）")
    print()
    print("用法：")
    print("  python -B scripts/novel_studio_zh_tw.py <機器指令> [參數]")
    print()
    print("常用指令：")
    for command in (
        "system-check", "engine-check", "resource-check", "resources",
        "init", "adopt", "author-sources", "status", "route", "validate-contract", "audit",
        "stats", "validate-lore", "export",
    ):
        print(f"  {command:<20} {COMMAND_LABELS[command]}")
    print()
    print("加上 --json 時，完全透傳原始 machine JSON，不做翻譯。")
    print("機器識別碼、JSON key、enum、transaction ID 與 CLI 指令名永遠不中文化。")


def run(args: list[str]) -> int:
    if not args or args in (["-h"], ["--help"]):
        print_help()
        return 0

    machine_json = "--json" in args
    delegated = list(args)
    if not machine_json:
        delegated.append("--json")

    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"
    process = subprocess.run(
        [sys.executable, "-B", str(MACHINE_CLI), *delegated],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env,
        check=False,
    )

    if machine_json:
        if process.stdout:
            sys.stdout.write(process.stdout)
        if process.stderr:
            sys.stderr.write(process.stderr)
        return process.returncode

    try:
        payload = json.loads(process.stdout)
    except json.JSONDecodeError:
        if process.stdout:
            sys.stdout.write(process.stdout)
        if process.stderr:
            sys.stderr.write(process.stderr)
        return process.returncode or 2

    print(render_payload(payload, command=args[0] if args else None))
    if process.stderr:
        sys.stderr.write(process.stderr)
    return process.returncode


def main() -> int:
    configure_utf8_stdio()
    return run(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())

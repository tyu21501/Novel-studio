#!/usr/bin/env python3
"""Build deterministic local-first release artifacts without publishing them."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from portable_package import (  # noqa: E402
    COMPACT_PROMPT_MAX_CHARACTERS,
    build_core_tree,
    build_portable_skill,
    build_research_tree,
    deterministic_zip,
    package_version,
    portable_prompt_compact_text,
    portable_prompt_text,
    sha256_file,
)


def write_prompt(path: Path, text: str, **extra: object) -> dict[str, object]:
    """寫出單檔提示包，並回報字元數與位元組數，供使用者判斷宿主容量。"""
    path.write_text(text, encoding="utf-8", newline="\n")
    return {"name": path.name, "sha256": sha256_file(path), "file_count": 1,
            "characters": len(text), "bytes": path.stat().st_size, **extra}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--include-research", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    version = package_version()
    label = f"v{version}"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    artifacts: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="novel-ai-agents-build-") as temporary:
        temp = Path(temporary)
        skill = temp / "novel-studio"
        build_portable_skill(skill, platforms=("antigravity", "chatgpt", "claude", "codex", "generic"))
        skill_zip = output / f"novel-studio-skill-{label}.zip"
        built = deterministic_zip(skill, skill_zip, prefix="novel-studio")
        artifacts.append({"name": skill_zip.name, "sha256": built.sha256, "file_count": built.file_count})

        canonical = (ROOT / ".agents/skills/novel-studio/SKILL.md").read_text(encoding="utf-8")
        artifacts.append(write_prompt(output / f"novel-studio-prompt-{label}.md", portable_prompt_text(canonical),
                                      edition="full"))
        artifacts.append(write_prompt(output / f"novel-studio-prompt-compact-{label}.md",
                                      portable_prompt_compact_text(canonical), edition="compact",
                                      character_limit=COMPACT_PROMPT_MAX_CHARACTERS))

        core = temp / "novel-ai-agents-core"
        build_core_tree(core)
        core_zip = output / f"novel-ai-agents-core-{label}.zip"
        built = deterministic_zip(core, core_zip, prefix="novel-ai-agents")
        artifacts.append({"name": core_zip.name, "sha256": built.sha256, "file_count": built.file_count})

        if args.include_research:
            research = temp / "novel-ai-agents-research-pack"
            build_research_tree(research)
            research_zip = output / f"novel-ai-agents-research-pack-{label}.zip"
            built = deterministic_zip(research, research_zip, prefix="novel-ai-agents-research-pack")
            artifacts.append({"name": research_zip.name, "sha256": built.sha256, "file_count": built.file_count})

    sums = "".join(f"{item['sha256']}  {item['name']}\n" for item in sorted(artifacts, key=lambda value: str(value["name"])))
    sums_path = output / "SHA256SUMS"
    sums_path.write_text(sums, encoding="utf-8", newline="\n")
    result = {
        "ok": True,
        "version": version,
        "release_status": "V3_FULL_IN_PROGRESS" if version != "3.0.0" else "VERSION_REQUIRES_RELEASE_GATE",
        "output": str(output),
        "artifacts": artifacts,
        "sha256sums": {"name": sums_path.name, "sha256": sha256_file(sums_path)},
    }
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else f"[PASS] built {len(artifacts)} artifacts in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

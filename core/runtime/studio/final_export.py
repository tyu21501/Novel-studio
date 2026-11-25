"""只匯出已受信定稿的精確正文；以同磁碟目錄切換提交，不覆寫既有交付。"""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import zipfile

from runtime.studio.reader_trust import canonical, digest, strict_json
from runtime.studio.studio_core import StudioCoreError, verify_workspace_manifest
from runtime.studio.task_lock import regular_project_path, publish_new_directory
from scripts.package_safety import SECRET_PATTERNS

MAX_PROSE_BYTES = 16 * 1024 * 1024
EXPORT_POLICY = "lossless-utf8-copy-v1"


def verified_finalization(ledger):
    if ledger.mode != "finalization":
        raise StudioCoreError("僅定稿任務可使用此入口。", code="FINALIZATION_MODE_REQUIRED")
    regular_project_path(ledger.project_root, ledger.state_path.relative_to(ledger.project_root).as_posix())
    state = ledger.load(create=False)
    result = ledger._validate_finalization_gate(state, ledger._validated_task_brief(state))
    return state, result


def _zip(payloads: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, payload in sorted(payloads.items()):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100600 << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, payload)
    return output.getvalue()


def export_final(ledger, export_id: str) -> dict:
    if not isinstance(export_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", export_id):
        raise StudioCoreError("匯出識別須為 1–64 位英數、底線或連字號。", code="INVALID_EXPORT_ID")
    state, verified = verified_finalization(ledger)
    if state["status"] != "COMPLETED":
        raise StudioCoreError("任務尚未通過正式完成交易。", code="FINAL_EXPORT_NOT_COMPLETED")
    completion = state.get("completion") or {}
    if completion.get("release_gate") != verified["release_gate"] or completion.get("editorial_report") != verified["editorial_report"] or completion.get("recovery_required") is not True:
        raise StudioCoreError("完成收據與目前驗收不符。", code="FINAL_COMPLETION_DRIFT")
    recovery_path = regular_project_path(ledger.project_root, f".studio-work/{ledger.task_id}/recovery-manifest.json")
    recovery = strict_json(recovery_path)
    if recovery.get("task_id") != ledger.task_id or not verify_workspace_manifest(ledger.project_root, recovery).get("exact"):
        raise StudioCoreError("定稿恢復快照不完整或已漂移。", code="RECOVERY_MANIFEST_MISMATCH")
    gate_path = regular_project_path(ledger.project_root, verified["release_gate"]["path"])
    gate = strict_json(gate_path)
    candidate = gate["candidate"]
    source = regular_project_path(ledger.project_root, candidate["path"])
    try:
        with source.open("rb") as stream:
            prose = stream.read(MAX_PROSE_BYTES + 1)
        if not prose or len(prose) > MAX_PROSE_BYTES:
            raise ValueError("正文大小超限")
        decoded = prose.decode("utf-8-sig")
        if not decoded.strip() or "\x00" in decoded:
            raise ValueError("非有效文字")
    except (OSError, UnicodeError, ValueError) as exc:
        raise StudioCoreError("定稿須為非空 UTF-8 文字，且不超過 16 MiB。", code="INVALID_EXPORT_PROSE") from exc
    if hashlib.sha256(prose).hexdigest() != candidate["sha256"]:
        raise StudioCoreError("驗章後正文已變更。", code="ARTIFACT_LEDGER_DRIFT")
    if any(pattern.search(prose) for pattern in SECRET_PATTERNS):
        raise StudioCoreError("匯出內容命中已知秘密格式；未建立交付。", code="EXPORT_SECRET_DETECTED")

    # TXT 不擅自刪除標點、Markdown 標記或重排換行；不同格式不等於重新改稿。
    receipt = {
        "schema_version": "1.0.0", "export_id": export_id, "status": "FINALIZED_EXPORT",
        "text_policy": EXPORT_POLICY, "task_revision": ledger.task_revision,
        "project_sha256": hashlib.sha256((ledger.project_root / "novel.project.json").read_bytes()).hexdigest(),
        "task_binding_sha256": digest({"task_id": ledger.task_id, "revision": ledger.task_revision}),
        "candidate_revision": candidate["revision"], "candidate_sha256": candidate["sha256"],
        "release_gate_sha256": verified["release_gate"]["sha256"],
        "reader_receipt_sha256": digest(gate["host_attestation"]),
        "files": [{"path": name, "sha256": candidate["sha256"], "size_bytes": len(prose)}
                  for name in ("manuscript.md", "manuscript.txt")],
    }
    # 不複製 task-state、完整契約、工作區、研究原文、簽章或 trace。
    payloads = {"manuscript.md": prose, "manuscript.txt": prose, "export-receipt.json": canonical(receipt) + b"\n"}
    if any(pattern.search(payload) for payload in payloads.values() for pattern in SECRET_PATTERNS):
        raise StudioCoreError("匯出中繼資料命中已知秘密格式。", code="EXPORT_SECRET_DETECTED")
    payloads["final.zip"] = _zip(payloads)
    task_key = hashlib.sha256(ledger.task_id.encode("utf-8")).hexdigest()
    relative = f".studio/exports/{task_key}/{export_id}"
    destination = regular_project_path(ledger.project_root, relative)
    expected_files = {name: hashlib.sha256(payload).hexdigest() for name, payload in payloads.items()}

    def check_existing():
        if not destination.is_dir() or {item.name for item in destination.iterdir()} != set(payloads):
            raise StudioCoreError("匯出目的地已有不同內容；禁止覆寫。", code="EXPORT_CONFLICT")
        for name, payload in payloads.items():
            path = regular_project_path(ledger.project_root, relative + "/" + name)
            if not path.is_file() or path.stat().st_size != len(payload) or hashlib.sha256(path.read_bytes()).hexdigest() != expected_files[name]:
                raise StudioCoreError("既有匯出不符目前交付；禁止覆寫。", code="EXPORT_CONFLICT")

    replay = destination.exists()
    if replay:
        check_existing()
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".export-stage-", dir=destination.parent) as temporary:
            stage = Path(temporary)
            for name, payload in payloads.items():
                with (stage / name).open("xb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
            # 在原子公開工件前重驗來源及宿主；不以先前的成功布林值放行。
            latest, latest_verified = verified_finalization(ledger)
            if latest != state or latest_verified != verified or not verify_workspace_manifest(ledger.project_root, recovery).get("exact"):
                raise StudioCoreError("匯出期間任務已變更。", code="FINAL_EXPORT_DRIFT")
            if destination.exists():
                raise StudioCoreError("匯出目的地已被建立。", code="EXPORT_CONFLICT")
            publish_new_directory(stage, destination)
        check_existing()
    return {"status": "FINALIZED_EXPORT", "idempotent": replay, "directory": relative,
            "text_policy": EXPORT_POLICY, "receipt": receipt,
            "files": [{"path": relative + "/" + name, "sha256": expected_files[name], "size_bytes": len(payload)}
                      for name, payload in sorted(payloads.items())]}

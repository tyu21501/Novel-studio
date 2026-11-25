"""以預先信任的宿主公鑰驗證 Reader QA；不簽發收據或建立模型脈絡。"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import Any

from runtime.studio.studio_core import StudioCoreError

ROOT = Path(__file__).resolve().parents[2]
NAMESPACE = "novel-studio-reader-qa-v1"
ISOLATION_POLICY = "fresh-context-candidate-only-v1"
MAX_JSON_BYTES = 1024 * 1024


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def strict_json(path: Path, limit: int = MAX_JSON_BYTES) -> dict[str, Any]:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("重複欄位")
            result[key] = value
        return result
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("超過大小上限")
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("非有限數值")))
        if not isinstance(value, dict):
            raise ValueError("根節點非物件")
        return value
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise StudioCoreError("受限 JSON 無效或不可讀取。", code="INVALID_READER_JSON") from exc


def regular_path(path: Path) -> Path:
    if not path.is_absolute():
        raise StudioCoreError("宿主信任設定須使用絕對路徑。", code="INVALID_READER_TRUST")
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise StudioCoreError("宿主信任路徑不可經過連結。", code="INVALID_READER_TRUST")
    return path.resolve(strict=True)


def attestation_message(receipt: dict[str, Any], expected: dict[str, Any]) -> bytes:
    """宿主簽署的確切位元組；只有雜湊及溯源，不包含正文或絕對專案路徑。"""
    return canonical({"protocol": NAMESPACE,
                      "attestation": {key: value for key, value in receipt.items() if key != "signature"},
                      "scope": {key: value for key, value in expected.items() if key != "_project_root"}})


def canon_state_dependency(ledger, state, *, validate_current=False):
    """新版 canon slice 綁定實際 state bytes；legacy 空切片不假裝已綁定。"""
    from runtime.studio.task_lock import regular_project_path
    from runtime.studio.generation_preflight import read_state_snapshot, state_support
    path, _ = ledger._current_artifact_by_kind(state, 'canon-snapshot')
    snapshot = strict_json(regular_project_path(ledger.project_root, path), limit=2_000_000)
    if not ({'state_sha256', 'state_version'} & set(snapshot)):
        return None
    config = strict_json(ledger.project_root / 'novel.project.json')
    relative = config['paths']['stateLedger']
    current, current_hash = read_state_snapshot(regular_project_path(ledger.project_root, relative))
    if state_support()['validate_ledger'](current):
        raise StudioCoreError('實際跨章狀態帳本無效。', code='STALE_CANON_SNAPSHOT')
    if validate_current and (snapshot.get('state_sha256') != current_hash or snapshot.get('state_version') != current['version']):
        raise StudioCoreError('正式狀態已變更，舊 canon/Reader QA 驗收失效。', code='STALE_CANON_SNAPSHOT')
    return {'kind': 'project-state-dependency', 'path': relative, 'sha256': current_hash,
            'state_version': current['version'], 'snapshot_state_sha256': snapshot.get('state_sha256'),
            'snapshot_state_version': snapshot.get('state_version')}


def verification_scope(ledger, state: dict, gate: dict, producer_ids: set[str]) -> dict:
    """簽章綁定完整判定、專案與所有目前輸入，避免跨任務或改判重播。"""
    candidate = gate["candidate"]
    inputs = [{"path": path, **{key: container["current"].get(key) for key in
               ("kind", "revision", "sha256", "context_id")}}
              for path, container in sorted(state["artifacts"].items())
              if container["current"]["kind"] != "release-gate"]
    dependency = canon_state_dependency(ledger, state)
    if dependency is not None:
        inputs.append(dependency)
    return {
        "_project_root": str(ledger.project_root),
        "project_sha256": hashlib.sha256((ledger.project_root / "novel.project.json").read_bytes()).hexdigest(),
        "task_id": ledger.task_id, "task_revision": ledger.task_revision,
        "candidate_path": candidate["path"], "candidate_revision": candidate["revision"],
        "candidate_sha256": candidate["sha256"],
        "evaluator_context_id": gate["evaluation_context"]["context_id"],
        "producer_context_ids": sorted(producer_ids),
        "observed_artifacts": [Path(candidate["path"]).name],
        "gate_sha256": digest({key: value for key, value in gate.items() if key != "host_attestation"}),
        "inputs_sha256": digest(inputs),
    }


class OpenSSHReaderVerifier:
    """唯讀信任設定由宿主啟動時提供，不能來自工具參數或專案檔案。

    簽章證明受信宿主簽發內容；真正隔離與模型執行仍由該宿主負責。
    本模組不把同使用者 OS 權限當成抵抗惡意本機程式的安全沙箱。
    """
    def __init__(self, policy_path: Path):
        self.policy_path = policy_path

    def __call__(self, receipt: dict, expected: dict) -> dict:
        try:
            path = regular_path(self.policy_path)
            project = Path(expected["_project_root"]).resolve()
            if path.is_relative_to(ROOT) or path.is_relative_to(project) or any((parent / "novel.project.json").exists() for parent in path.parents):
                raise ValueError("專案不可擁有信任設定")
            policy = strict_json(path, 65536)
            fields = {"schema_version", "issuer", "principal", "public_key", "ssh_keygen", "max_age_seconds", "revoked_receipt_ids"}
            if set(policy) != fields or type(policy["schema_version"]) is not int or policy["schema_version"] != 1:
                raise ValueError("信任設定契約不符")
            for key in ("issuer", "principal"):
                if not isinstance(policy[key], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", policy[key]):
                    raise ValueError("宿主識別格式錯誤")
            ttl = policy["max_age_seconds"]
            revoked = policy["revoked_receipt_ids"]
            if type(ttl) is not int or not 60 <= ttl <= 31536000 or not isinstance(revoked, list) or not all(isinstance(item, str) for item in revoked):
                raise ValueError("期限或撤銷設定錯誤")
            if receipt.get("signature_algorithm") != "SSHSIG-ED25519" or receipt.get("issuer") != policy["issuer"] or receipt.get("receipt_id") in revoked:
                raise ValueError("收據未受信任")
            if receipt.get("isolation_policy") != ISOLATION_POLICY:
                raise ValueError("隔離政策不符")
            issued = datetime.fromisoformat(receipt["issued_at"].replace("Z", "+00:00"))
            if issued.tzinfo is None or not -60 <= (datetime.now(timezone.utc) - issued).total_seconds() <= ttl:
                raise ValueError("收據已過期或時間錯誤")
            key_type, encoded = policy["public_key"].split(" ")
            public = base64.b64decode(encoded, validate=True)
            if key_type != "ssh-ed25519" or len(public) != 51 or public[:19] != b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20":
                raise ValueError("公鑰格式錯誤")
            binary = regular_path(Path(policy["ssh_keygen"]))
            if not binary.is_file() or binary.name.lower() not in {"ssh-keygen", "ssh-keygen.exe"} or binary.is_relative_to(project) or binary.is_relative_to(ROOT):
                raise ValueError("驗章程式不得由專案提供")
            signature = receipt["signature"].encode("ascii")
            if len(signature) > 16384 or not signature.startswith(b"-----BEGIN SSH SIGNATURE-----\n"):
                raise ValueError("簽章格式錯誤")
            with tempfile.TemporaryDirectory(prefix="novel-reader-verify-") as temporary:
                directory = Path(temporary)
                (directory / "signers").write_text(policy["principal"] + " " + policy["public_key"] + "\n", encoding="ascii")
                (directory / "signature").write_bytes(signature)
                result = subprocess.run([str(binary), "-Y", "verify", "-f", str(directory / "signers"),
                    "-I", policy["principal"], "-n", NAMESPACE, "-s", str(directory / "signature")],
                    input=attestation_message(receipt, expected), capture_output=True, timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return {"verified": result.returncode == 0, "method": "SSHSIG-ED25519", "receipt_id": receipt["receipt_id"]}
        except (StudioCoreError, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            return {"verified": False, "errors": ["READER_TRUST_VERIFICATION_FAILED"]}


def verifier_from_environment():
    """僅在宿主程序組裝時讀取；不從 MCP 請求選擇或更換受信根。"""
    path = os.environ.get("NOVEL_STUDIO_READER_TRUST")
    return OpenSSHReaderVerifier(Path(path)) if path else None

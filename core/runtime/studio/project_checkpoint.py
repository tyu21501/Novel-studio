"""本機正文與狀態位元組備份；只恢復至新目錄，絕不覆寫使用者資料。

隱私檢查限已知憑證路徑、JSON 欄位及秘密格式，不保證全面語義辨識。
"""
from __future__ import annotations

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from runtime.studio.studio_core import (
    StudioCoreError, overlaps_protected_root, protected_root, validate_external_project_root, safe_relative_path,
)
from runtime.studio.task_lock import regular_project_path, project_write_lock, publish_new_directory
from scripts.package_safety import SECRET_PATTERNS, safe_relative, PackageSafetyError

MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024
ARCHIVE_OVERHEAD = 16 * 1024 * 1024
MAX_FILES = 50000
MAX_ENTRIES = 100000
EXCLUDED = {'.studio/checkpoints', '.studio/operation-locks'}
_publish_new_directory = publish_new_directory
PROJECT_DIRECTORY_KEYS = ('canon', 'outlines', 'chapters', 'reviews', 'exports')
CREDENTIAL_NAMES = {'.env', 'auth.json', 'credentials.json', 'token.json', 'tokens.json', 'google_token.json',
                    '.codex', '.hermes', '.aws', '.ssh'}
# Match decoded keys, including common snake/camel-case spellings, without
# treating ordinary state fields such as "authorization" or "token" as secrets.
CREDENTIAL_KEYS = {'refreshtoken', 'accesstoken', 'clientsecret', 'privatekey', 'apikey', 'idtoken',
                   'awsaccesskeyid', 'awssecretaccesskey', 'awssessiontoken', 'secretaccesskey'}


def fail(message):
    raise StudioCoreError(message, code='CHECKPOINT_REFUSED')


def _check_credential_path(relative):
    if any(part.casefold() in CREDENTIAL_NAMES or part.casefold().startswith('.env.')
           for part in Path(relative).parts):
        fail('備份範圍含已知憑證路徑；未略過或修改來源')


def _credential_checked_object(pairs):
    # object_pairs_hook also checks duplicate keys before json.loads collapses
    # them, so an earlier credential key cannot be hidden by a later spelling.
    if any(re.sub(r'[^a-z0-9]', '', key.casefold()) in CREDENTIAL_KEYS for key, _ in pairs):
        fail('備份內容命中已知憑證欄位')
    # Inspect values before duplicate keys collapse too. Nested objects have
    # already passed this hook; lists and strings still need inspection.
    _check_decoded_values(value for _, value in pairs)
    return dict(pairs)


def _check_decoded_values(values):
    pending = list(values)
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            raw = value.encode('utf-8', errors='surrogatepass')
            if any(pattern.search(raw) for pattern in SECRET_PATTERNS):
                fail('備份 JSON 解碼內容命中已知秘密格式')
        elif isinstance(value, list):
            pending.extend(value)


def _check_payload(raw):
    if len(raw) > MAX_FILE or any(pattern.search(raw) for pattern in SECRET_PATTERNS):
        fail('備份內容過大或命中已知秘密格式')
    # Parse JSON regardless of suffix: renaming credential JSON to .txt must
    # not bypass decoded (including Unicode-escaped) credential key checks.
    try:
        # Values are irrelevant here; avoid Python's integer digit limit
        # aborting key inspection before a later credential field is decoded.
        decoded = json.loads(raw, object_pairs_hook=_credential_checked_object, parse_int=str)
        # Cover top-level strings/lists as well. This inspection copy never
        # replaces the original bytes used for archive hashes and restoration.
        _check_decoded_values([decoded])
    except (json.JSONDecodeError, UnicodeError):
        pass  # Ordinary private prose is not required to be JSON.
    except RecursionError:
        fail('備份 JSON 巢狀深度超過可檢查範圍')


def _validate_project_pin(expected_project_id):
    if expected_project_id is not None and (not isinstance(expected_project_id, str) or not expected_project_id.strip()):
        fail('預期專案識別必須為非空字串')


def _project_id(raw, expected_project_id=None):
    try:
        config = json.loads(raw)
        project_id = config['projectId']
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError('invalid project identity')
    except (ValueError, UnicodeError, KeyError, TypeError, RecursionError) as exc:
        raise StudioCoreError('備份專案識別無效', code='CHECKPOINT_REFUSED') from exc
    if expected_project_id is not None and project_id != expected_project_id:
        fail('備份專案識別與預期 projectId 不符')
    return project_id


def _payload_path(relative):
    try:
        value = safe_relative(relative)
    except PackageSafetyError:
        fail('備份路徑必須為跨平台 canonical 相對路徑')
    lower = value.casefold()
    if any(part.casefold() in ('.git', '__pycache__') for part in Path(value).parts) or any(lower == x or lower.startswith(x + '/') for x in EXCLUDED):
        return False
    return True


def _archive_hash(path):
    limit = MAX_TOTAL + ARCHIVE_OVERHEAD
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        fail('既有備份不是有界的一般檔案')
    count, result = 0, sha256()
    with path.open('rb') as stream:
        while True:
            raw = stream.read(1024 * 1024)
            if not raw:
                break
            count += len(raw)
            if count > limit:
                fail('備份在讀取期間超過容量')
            result.update(raw)
    return result.hexdigest()


def _validate_archive_stream(stream):
    metadata = os.fstat(stream.fileno())
    if (not stat.S_ISREG(metadata.st_mode)
            or getattr(metadata, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
            or metadata.st_size > MAX_TOTAL + ARCHIVE_OVERHEAD):
        fail('備份不是有界的一般檔案')


def _archive_stream_hash(stream, *, copy_to=None):
    """Bounded hash, optionally writing exactly those bytes to a private snapshot."""
    _validate_archive_stream(stream)
    position = stream.tell()
    try:
        stream.seek(0)
        count, result = 0, sha256()
        while True:
            raw = stream.read(1024 * 1024)
            if not raw:
                break
            count += len(raw)
            if count > MAX_TOTAL + ARCHIVE_OVERHEAD:
                fail('備份在讀取期間超過容量')
            if copy_to is not None and copy_to.write(raw) != len(raw):
                fail('備份私有快照未完整寫入')
            result.update(raw)
        _validate_archive_stream(stream)
        return result.hexdigest()
    finally:
        stream.seek(position)


def inventory(root):
    # Child paths are canonicalized by regular_project_path; normalize the base too.
    root = Path(root).resolve()
    config = json.loads((root / 'novel.project.json').read_text(encoding='utf-8'))
    starts = {'novel.project.json', '.studio', '.studio-work', *config['paths'].values()}
    found = {}
    visited, total = set(), 0
    for start in sorted(starts):
        path = regular_project_path(root, start)
        if not path.exists():
            continue
        pending = [path]
        while pending:
            item = pending.pop()
            relative = item.relative_to(root).as_posix()
            if relative in visited:
                continue
            visited.add(relative)
            if len(visited) > MAX_ENTRIES:
                fail('備份超過檔案與目錄項目上限')
            if not _payload_path(relative):
                continue
            _check_credential_path(relative)
            regular_project_path(root, relative)
            if item.is_dir():
                with os.scandir(item) as entries:
                    for entry in entries:
                        if len(visited) + len(pending) >= MAX_ENTRIES:
                            fail('備份超過檔案與目錄項目上限')
                        pending.append(Path(entry.path))
            elif not item.is_file() or not stat.S_ISREG(item.stat().st_mode):
                fail('備份拒絕非一般檔案')
            else:
                size = item.stat().st_size
                if size > MAX_FILE:
                    fail('單檔超過 32 MiB；請拆分章節或明示設計更大容量')
                total += size
                if len(found) >= MAX_FILES or total > MAX_TOTAL:
                    fail('備份超過檔案數／總位元組上限')
                found[relative] = item
    if len(found) > MAX_FILES or sum(p.stat().st_size for p in found.values()) > MAX_TOTAL:
        fail('備份超過檔案數／總位元組上限')
    return dict(sorted(found.items()))


def _bytes(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_FILE + 1)
    _check_payload(raw)
    return raw


def _write_entry(archive, name, raw):
    entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    entry.create_system = 3
    entry.external_attr = 0o100600 << 16
    entry.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(entry, raw)


def _validate_configured_directories(stage, files):
    """Validate the same portable layout before checkpoint and restore publication."""
    config = json.loads((stage / 'novel.project.json').read_text(encoding='utf-8'))
    # Legacy projects may omit exports; load_project defaults it on demand.
    # Reconstruct only explicit roles, leaving its lazy export creation intact.
    directories = [config['paths'][key] for key in PROJECT_DIRECTORY_KEYS
                   if key != 'exports' or key in config['paths']]
    spellings = {}
    for relative in [*files, *directories]:
        if not _payload_path(relative):
            fail('專案目錄不得指向禁止恢復的操作路徑')
        _check_credential_path(relative)
        # Fail closed on case aliases too, so Linux cannot approve a layout
        # that would merge distinct paths on a case-insensitive filesystem.
        parts = relative.split('/')
        for index in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:index])
            if spellings.setdefault(prefix.casefold(), prefix) != prefix:
                fail('專案目錄與檔案存在大小寫路徑碰撞')
    for relative in directories:
        if any(relative == file or relative.startswith(file + '/') for file in files):
            fail('專案目錄與備份檔案路徑碰撞')
        path = regular_project_path(stage, relative)
        if path.exists() and not path.is_dir():
            fail('專案目錄位置不是一般目錄')
    return directories


def _restore_configured_directories(stage, files):
    """Reconstruct configured directory roles inside the private restore stage."""
    for relative in _validate_configured_directories(stage, files):
        regular_project_path(stage, relative).mkdir(parents=True, exist_ok=True)


def create(project: Path, checkpoint_id: str, *, expected_project_id=None):
    _validate_project_pin(expected_project_id)
    if not isinstance(checkpoint_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', checkpoint_id):
        fail('備份識別錯誤')
    # A single project-wide cooperative lock; source hashes are rechecked before publication.
    with project_write_lock(project, checkpoint=True) as root:
        initial_project_id = _project_id(_bytes(root / 'novel.project.json'), expected_project_id)
        destination = regular_project_path(root, '.studio/checkpoints/' + checkpoint_id + '.zip')
        before = inventory(root)
        # A successful checkpoint must be accepted by our own portable restore
        # layout rules, including aliases valid only on case-sensitive hosts.
        _validate_configured_directories(root, before)
        destination.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        with tempfile.TemporaryDirectory(prefix='.checkpoint-stage-', dir=destination.parent) as temporary:
            staged = Path(temporary) / 'checkpoint.zip'
            with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for relative, path in before.items():
                    raw = _bytes(path)
                    if relative == 'novel.project.json':
                        project_id = _project_id(raw, expected_project_id)
                        if project_id != initial_project_id:
                            fail('備份期間來源專案識別變更；未公開備份')
                    rows.append({'path': relative, 'sha256': sha256(raw).hexdigest(), 'size_bytes': len(raw)})
                    _write_entry(archive, 'payload/' + relative, raw)
                manifest = {'schema_version': 1, 'kind': 'novel-project-byte-checkpoint', 'checkpoint_id': checkpoint_id,
                            'policy': 'private-local-backup-not-finalized-export', 'files': rows}
                manifest_raw = (json.dumps(manifest, ensure_ascii=False, sort_keys=True) + '\n').encode()
                if len(manifest_raw) > MAX_FILE:
                    fail('備份 manifest 超過單檔容量；未公開備份')
                if sum(row['size_bytes'] for row in rows) + len(manifest_raw) > MAX_TOTAL + ARCHIVE_OVERHEAD:
                    fail('備份 payload 與 manifest 總量超過容量；未公開備份')
                _write_entry(archive, 'checkpoint.json', manifest_raw)
            # ZIP headers/central directory add physical bytes beyond member
            # sizes. Refuse an oversized closed archive before publication.
            staged_sha256 = _archive_hash(staged)
            after = inventory(root)
            if set(before) != set(after) or any(sha256(_bytes(after[r['path']])).hexdigest() != r['sha256'] for r in rows):
                fail('備份期間來源變更；未公開備份')
            replay = destination.exists()
            if replay:
                if _archive_hash(destination) != staged_sha256:
                    fail('同識別已有不同備份，禁止覆寫')
            else:
                # Same-filesystem hard link publishes the complete archive exclusively.
                # Failure never leaves a half-written public checkpoint.
                with staged.open('r+b') as stream:
                    os.fsync(stream.fileno())
                os.link(staged, destination)
        return {'status': 'PASS', 'path': str(destination), 'sha256': staged_sha256,
                'files': len(rows), 'source_bytes': sum(r['size_bytes'] for r in rows), 'idempotent': replay,
                'project_id': project_id, 'expected_project_id_verified': expected_project_id is not None,
                'quality_evidence': False, 'finalization_granted': False}


def restore(archive_path: Path, destination: Path, *, expected_sha256=None, expected_project_id=None):
    _validate_project_pin(expected_project_id)
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not re.fullmatch(r'[0-9A-Fa-f]{64}', expected_sha256):
            fail('預期備份 SHA256 必須為完整 64 位十六進位字串')
        expected_sha256 = expected_sha256.lower()
    lexical = destination.expanduser().absolute()
    try:
        regular_project_path(Path(lexical.anchor), lexical.relative_to(Path(lexical.anchor)).as_posix())
        source = archive_path.expanduser().absolute()
        regular_project_path(Path(source.anchor), source.relative_to(Path(source.anchor)).as_posix())
    except StudioCoreError as exc:
        raise StudioCoreError('恢復路徑不得經連結或 reparse point', code='CHECKPOINT_REFUSED') from exc
    target = lexical.resolve()
    # Same rule as validate_external_project_root: inside a host package the whole package folder is protected.
    repo = protected_root()
    if overlaps_protected_root(target, repo) or target.exists() or not target.parent.is_dir():
        fail('恢復只接受倉庫外、父目錄已存在的新目的地')
    if not archive_path.is_file() or archive_path.is_symlink() or archive_path.stat().st_size > MAX_TOTAL + ARCHIVE_OVERHEAD:
        fail('備份檔不存在、為連結或過大')
    try:
        # No-follow preserves the link policy if the final path is replaced;
        # nonblocking avoids hanging on a FIFO before fstat can refuse it.
        flags = getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with open(source, 'rb', buffering=0, opener=lambda path, mode: os.open(path, mode | flags)) as stream, ExitStack() as snapshots:
            _validate_archive_stream(stream)
            archive_stream = stream
            if expected_sha256 is not None:
                # The source descriptor can be rewritten in place between two
                # hashes. Extract only the private bytes hashed while copying.
                archive_stream = snapshots.enter_context(tempfile.TemporaryFile(mode='w+b', buffering=0, dir=target.parent))
                if _archive_stream_hash(stream, copy_to=archive_stream) != expected_sha256:
                    fail('備份位元組與預期 SHA256 不符')
            with zipfile.ZipFile(archive_stream) as archive:
                members = archive.infolist()
                names = [m.filename for m in members]
                if len(names) != len(set(names)) or len(names) > MAX_FILES + 1 or sum(m.file_size for m in members) > MAX_TOTAL + ARCHIVE_OVERHEAD:
                    fail('備份有重複項目或超過容量')
                for member in members:
                    try:
                        safe_relative(member.filename)
                    except PackageSafetyError:
                        fail('備份成員路徑不是 canonical 相對路徑')
                    if not safe_relative_path(member.filename) or member.is_dir() or stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1 or member.file_size > MAX_FILE or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                        fail('備份成員路徑／型別／大小錯誤')
                manifest = json.loads(archive.read('checkpoint.json'))
                if not isinstance(manifest, dict) or set(manifest) != {'schema_version', 'kind', 'checkpoint_id', 'policy', 'files'} or manifest['schema_version'] != 1 or manifest['kind'] != 'novel-project-byte-checkpoint':
                    fail('備份 manifest 格式錯誤')
                rows = manifest['files']
                if not isinstance(rows, list) or not rows:
                    fail('備份不得為空')
                paths = []
                for row in rows:
                    if not isinstance(row, dict) or set(row) != {'path', 'sha256', 'size_bytes'} or not safe_relative_path(row['path']):
                        fail('備份檔案紀錄錯誤')
                    relative = row['path']
                    if not _payload_path(relative):
                        fail('備份含禁止恢復的操作路徑')
                    _check_credential_path(relative)
                    paths.append(relative)
                if len(paths) != len(set(paths)) or set(names) != {'checkpoint.json', *('payload/' + p for p in paths)}:
                    fail('備份與 manifest 檔案集合不符')
                with tempfile.TemporaryDirectory(prefix='.novel-restore-', dir=target.parent) as temporary:
                    stage = Path(temporary) / 'project'
                    stage.mkdir()
                    for row in rows:
                        raw = archive.read('payload/' + row['path'])
                        if len(raw) != row['size_bytes'] or sha256(raw).hexdigest() != row['sha256']:
                            fail('備份位元組驗證失敗')
                        _check_payload(raw)
                        if row['path'] == 'novel.project.json':
                            project_id = _project_id(raw, expected_project_id)
                        path = regular_project_path(stage, row['path'])
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(raw)
                    validate_external_project_root(stage)
                    # The exact inventory also rejects unconfigured payload paths.
                    if set(inventory(stage)) != set(paths):
                        fail('恢復內容不屬於專案配置範圍')
                    _restore_configured_directories(stage, paths)
                    if target.exists():
                        fail('目的地在恢復中已被建立')
                    if expected_sha256 is not None:
                        if _archive_stream_hash(archive_stream) != expected_sha256 or _archive_stream_hash(stream) != expected_sha256:
                            fail('備份位元組在恢復期間變更；未公開目的地')
                    _publish_new_directory(stage, target)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, zipfile.BadZipFile) as exc:
        raise StudioCoreError('備份損壞或無法恢復；既有專案未修改', code='CHECKPOINT_REFUSED') from exc
    result = {'status': 'PASS', 'directory': str(target), 'files': len(rows), 'byte_roundtrip_verified': True,
              'project_id': project_id, 'expected_project_id_verified': expected_project_id is not None,
              'quality_evidence': False, 'trust_revalidation_required': True, 'finalization_granted': False}
    if expected_sha256 is not None:
        # This is only a pin of archive bytes, not provider or host/QA evidence.
        result['expected_archive_sha256_verified'] = True
    return result

"""共用應用層的合作式任務寫入鎖；不自動接管殘留鎖。"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import os
import stat
import threading

from runtime.studio.studio_core import StudioCoreError, confined, validate_external_project_root

_PROJECT_OWNERS = {}
_PROJECT_GUARD = threading.Lock()


def publish_new_directory(source: Path, target: Path, *, source_fd=None, target_fd=None):
    """原子且不覆寫的目錄公開；能力不足即拒絕，不能降級成 check/rename。"""
    import errno
    import sys
    try:
        if sys.platform == 'win32':
            if source_fd is not None or target_fd is not None:
                raise StudioCoreError('平台缺少已驗證的 dir_fd 公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
            os.rename(source, target)  # Windows rename rejects an existing destination.
        elif sys.platform == 'darwin':
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            # Darwin sys/stdio.h: RENAME_EXCL=0x4 (macOS 10.12+).
            # Absolute/path callers need no dir_fd; anchored callers retain theirs.
            anchored = source_fd is not None or target_fd is not None
            rename = getattr(libc, 'renameatx_np' if anchored else 'renamex_np', None)
            if rename is None:
                raise StudioCoreError('平台缺少原子 no-replace 目錄公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
            rename.restype = ctypes.c_int
            if anchored:
                rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
                # Darwin AT_FDCWD=-2, unlike Linux's -100; descriptor 0 is valid.
                result = rename(-2 if source_fd is None else source_fd, os.fsencode(source),
                                -2 if target_fd is None else target_fd, os.fsencode(target), 0x4)
            else:
                rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
                result = rename(os.fsencode(source), os.fsencode(target), 0x4)
            if result != 0:
                error = ctypes.get_errno()
                if error in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
                    raise StudioCoreError('檔案系統缺少原子 no-replace 目錄公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
                raise OSError(error, os.strerror(error))
        elif sys.platform.startswith('linux'):
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            rename = getattr(libc, 'renameat2', None)
            if rename is None:
                raise StudioCoreError('平台缺少原子 no-replace 目錄公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100 if source_fd is None else source_fd, os.fsencode(source), -100 if target_fd is None else target_fd, os.fsencode(target), 1) != 0:
                error = ctypes.get_errno()
                if error in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
                    raise StudioCoreError('檔案系統缺少原子 no-replace 目錄公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
                raise OSError(error, os.strerror(error))
        else:
            raise StudioCoreError('平台尚無已驗證的原子 no-replace 目錄公開能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
    except FileExistsError as exc:
        raise StudioCoreError('目的地已存在，禁止覆寫。', code='PUBLICATION_CONFLICT') from exc


@contextmanager
def project_write_lock(project: Path, *, checkpoint=False):
    """跨任務合作式 barrier；同 thread 的一般任務可巢狀，checkpoint 不可重入。"""
    root = validate_external_project_root(project)
    key = os.path.normcase(str(root))
    owner = (os.getpid(), threading.get_ident())
    with _PROJECT_GUARD:
        existing = _PROJECT_OWNERS.get(key)
        if existing is not None:
            if existing['owner'] != owner or checkpoint:
                raise StudioCoreError('專案有執行中的寫入，不能建立混版備份。', code='PROJECT_WRITE_LOCKED')
            existing['depth'] += 1
        else:
            path = regular_project_path(root, '.studio/operation-locks/project.lock')
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                handle = path.open('xb')
            except FileExistsError as exc:
                raise StudioCoreError(
                    '專案寫入鎖已存在，禁止自行接管。這把鎖是專案資料夾裡的檔案 .studio/operation-locks/project.lock：'
                    '它表示有一個寫入正在進行，或先前的寫入在完成前被中止而留了下來。本工具不會自行移除它：請稍等一下再試一次；'
                    '如果仍被拒絕，而且確定沒有任何指令正在執行，請作者刪除這個檔案後再重試（助理只有在作者明確說可以時才代為刪除）。',
                    code='PROJECT_WRITE_LOCKED') from exc
            _PROJECT_OWNERS[key] = {'owner': owner, 'depth': 1, 'handle': handle, 'path': path}
    try:
        yield root
    finally:
        with _PROJECT_GUARD:
            current = _PROJECT_OWNERS[key]
            current['depth'] -= 1
            if current['depth'] == 0:
                del _PROJECT_OWNERS[key]
                handle, path = current['handle'], current['path']
                identity = os.fstat(handle.fileno())
                handle.close()
                try:
                    actual = path.lstat()
                    if (identity.st_dev, identity.st_ino) != (actual.st_dev, actual.st_ino):
                        raise OSError('project lock replaced')
                    path.unlink()
                except OSError as exc:
                    raise StudioCoreError('專案鎖清理失敗，須核對後人工處理。', code='PROJECT_LOCK_CLEANUP_FAILED') from exc


def regular_project_path(root: Path, relative: str) -> Path:
    """拒絕所有符號連結／Windows reparse point，包含仍指向專案內的連結。"""
    resolved = confined(root, relative)
    lexical = root / relative
    for part in (lexical, *lexical.parents):
        if part == root:
            break
        if part.is_symlink() or (part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise StudioCoreError("交換與鎖路徑不得經過連結或接合點。", code="EXCHANGE_LINK_PATH")
    return resolved


@contextmanager
def _task_write_lock(project: Path, task: str):
    root = validate_external_project_root(project)
    if not isinstance(task, str) or not task.strip():
        raise StudioCoreError("任務識別不可為空。", code="INVALID_TASK_ID")
    state_path = regular_project_path(root, f".studio-work/{task}/task-state.json")
    key = sha256(os.path.normcase(str(state_path)).encode("utf-8")).hexdigest()
    path = regular_project_path(root, f".studio/operation-locks/{key}.lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("xb")
    except FileExistsError as exc:
        raise StudioCoreError("同任務已有寫入鎖；確認沒有執行中操作後才能人工處理殘留鎖。", code="TASK_WRITE_LOCKED") from exc
    except OSError as exc:
        raise StudioCoreError("無法取得任務寫入鎖。", code="TASK_LOCK_FAILED") from exc
    try:
        yield root
    finally:
        owned = handle.fileno()
        identity = os.fstat(owned)
        handle.close()
        try:
            current = path.lstat()
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                raise OSError("鎖已遭置換")
            path.unlink()
        except OSError as exc:
            raise StudioCoreError("無法移除本次持有的鎖；請核對帳本後人工處理。", code="TASK_LOCK_CLEANUP_FAILED") from exc


@contextmanager
def task_write_lock(project: Path, task: str):
    with project_write_lock(project) as root:
        with _task_write_lock(root, task):
            yield root

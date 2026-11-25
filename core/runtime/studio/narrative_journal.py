"""可選候選帳本的 lossless delta codec；不改 verified-core 或正式 canon。

不可變、內容定址 delta + 原子 HEAD。記憶體索引僅從已驗證鏈重建，
不信任磁碟快取；所有欄位／認知／因果規則使用 narrative_state 同一驗證器。
"""
from __future__ import annotations
from copy import deepcopy
from contextlib import contextmanager
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from itertools import chain
from uuid import uuid4

from runtime.studio.generation_preflight import state_support, read_object_snapshot
from runtime.studio.narrative_state import FIELDS, PREFIX, evidence, fail, natural, records, validate_entries, validate_history
from runtime.studio.research_rules import digest, text
from runtime.studio.studio_core import StudioCoreError, validate_external_project_root
from runtime.studio.task_lock import project_write_lock, publish_new_directory, regular_project_path
from scripts.package_safety import safe_relative, PackageSafetyError
from runtime.studio.narrative_watch import ChangeWatch

MAX_BYTES = 16 * 1024 * 1024
MAX_DELTA = 1024 * 1024
ZERO = '0' * 64


@contextmanager
def anchored_directory(path, *, create=False):
    """逐層 no-follow 開啟目錄；所有新 codec 寫入／清理使用此 fd。"""
    if not hasattr(os, 'O_DIRECTORY') or not hasattr(os, 'O_NOFOLLOW') or os.open not in os.supports_dir_fd:
        raise StudioCoreError('此平台尚無已驗證的 no-follow dir_fd 候選寫入能力。', code='ATOMIC_PUBLISH_UNAVAILABLE')
    path = Path(path)
    descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if create:
                try: os.mkdir(part, mode=0o700, dir_fd=descriptor)
                except FileExistsError: pass
            newer = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor); descriptor = newer
        yield descriptor
    finally:
        os.close(descriptor)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def read_blob(path, limit):
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or reparse(before) or before.st_size > limit:
        fail('候選 journal 輸入不是有界一般檔案')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or fingerprint(before) != fingerprint(path.lstat()):
        fail('候選 journal 超過容量')
    return raw


def read(path, limit):
    raw = read_blob(path, limit)
    try:
        value = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        fail('候選 journal JSON 無效')
    if encoded(value) != raw:
        fail('候選 journal 須為 canonical bytes')
    return value, raw


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns, getattr(info, 'st_file_attributes', 0))


def reparse(info):
    return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def validate_source_prefix(source, base):
    if state_support()['validate_ledger'](source) or source['version'] > base['version'] or source['project'] != base['project'] or source['snapshots'] != base['snapshots'][:len(source['snapshots'])]:
        fail('候選 base 不包含目前正式來源的完整歷史前綴')


def candidate_relative(relative):
    if not isinstance(relative, str) or any(ord(c) < 32 for c in relative):
        fail('候選 journal 路徑含控制字元')
    try:
        clean = safe_relative(relative)
    except (ValueError, TypeError, PackageSafetyError):
        fail('候選 journal 路徑不安全')
    if clean != relative or not clean.startswith('.studio-work/'):
        fail('候選 journal 只可位於外部專案 .studio-work，不授權寫入正式 canon')
    return clean


class EvidenceCache(dict):
    """每次操作重驗所有已讀來源的 kernel metadata；變動一律重新 hash。

    ctime/identity 不是作者或語義證明；不承諾抵抗具特權的同 OS 行程。
    新讀取用相同 bytes 驗 SHA 與行數，前後 stat 防止讀取期間漂移。
    """
    def __init__(self, root, watch):
        super().__init__()
        self.root, self.watch, self.files, self.parents, self.by_path = root, watch, {}, {}, {}

    def verify(self, dirty=None):
        for path, stamp in self.parents.items():
            actual = os.stat(path, follow_symlinks=False)
            if stat.S_ISLNK(actual.st_mode) or getattr(actual, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
                fail('候選證據祖先被換成連結')
            # Directory contents may grow; identity/type, not directory mtime.
            if (actual.st_dev, actual.st_ino, actual.st_mode) != stamp:
                fail('候選證據祖先身份已漂移')
        identities = self.files if dirty is None else {key for path in dirty for key in self.by_path.get(path, ())}
        for identity in identities:
            path, stamp = self.files[identity]
            actual = os.stat(path, follow_symlinks=False)
            if fingerprint(actual) != stamp:
                self._load(identity)

    def _load(self, identity):
        relative, expected = identity
        path = regular_project_path(self.root, relative)
        for parent in (path.parent, *path.parent.parents):
            self.watch.add(parent)
            if parent == self.root: break
        before = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or reparse(before):
            fail('候選證據須為一般檔案')
        with path.open('rb') as stream:
            raw = stream.read(16 * 1024 * 1024 + 1)
        after = os.stat(path, follow_symlinks=False)
        if fingerprint(before) != fingerprint(after) or len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
            fail('候選證據讀取期間或原始 bytes 已漂移')
        try:
            count = len(raw.decode('utf-8-sig').splitlines())
        except UnicodeError:
            fail('候選證據不是 UTF-8')
        for parent in (path.parent, *path.parent.parents):
            info = parent.lstat()
            self.parents[str(parent)] = (info.st_dev, info.st_ino, info.st_mode)
            if parent == self.root:
                break
        self.files[identity] = (str(path), fingerprint(after))
        self.by_path.setdefault(str(path), set()).add(identity)
        dict.__setitem__(self, identity, count)
        return count

    def __contains__(self, identity):
        if not dict.__contains__(self, identity):
            self._load(identity)
        return True


def _refs(row):
    kind = row['kind']
    refs = []
    if kind in ('knowledge', 'reader_info'): refs.append(('world_fact', row['fact_id']))
    if kind == 'scene': refs = [('desire', row['desire_id'])] + [('scene', x) for x in row['cause_ids']]
    if kind == 'timeline': refs.append(('scene', row['scene_id']))
    if kind == 'foreshadowing': refs.extend([('scene', row['plant_scene_id']), ('promise', row['promise_id'])])
    if row.get('payoff_scene_id'): refs.append(('scene', row['payoff_scene_id']))
    return refs


class NarrativeJournal:
    """私有可選候選儲存；讀者只取得 copies，不可修改已驗證索引。"""
    def __init__(self, project, relative):
        self.root = validate_external_project_root(project)
        self.relative = candidate_relative(relative)
        self.directory = regular_project_path(self.root, self.relative)
        self._events, self._entries, self._first, self._reverse = [], {}, {}, {}
        self._facts, self._beliefs = {}, {}
        self._watch = ChangeWatch()
        self._evidence = EvidenceCache(self.root, self._watch)
        self._bytes, self._valid, self._objects, self._store_parents = 0, True, {}, {}
        self._disk_files, self._disk_bytes = {}, 0
        self._header, raw = read(regular_project_path(self.root, self.relative + '/header.json'), MAX_DELTA)
        if not isinstance(self._header, dict) or set(self._header) != {'codec', 'project', 'base_sha256', 'project_config_sha256', 'source_state_path', 'source_state_sha256'} or self._header['codec'] != 'fiction-state-delta-v1' or not isinstance(self._header['project'], dict):
            fail('候選 journal header 無效')
        config, config_hash = read_object_snapshot(regular_project_path(self.root, 'novel.project.json'))
        if self._header['project'].get('id') != config['projectId'] or self._header['project_config_sha256'] != config_hash:
            fail('候選 journal 與實際專案身份／配置 bytes 不符')
        if self._header['source_state_path'] != config['paths']['stateLedger']:
            fail('候選 journal 來源不是目前配置的正式狀態路徑')
        self._source_path = regular_project_path(self.root, self._header['source_state_path'])
        source, source_hash = read_object_snapshot(self._source_path, max_bytes=MAX_BYTES * 2)
        if source_hash != self._header['source_state_sha256']:
            fail('候選 journal 原始正式狀態 bytes 已漂移')
        self._seed = hashlib.sha256(raw).hexdigest()
        self._remember(self.directory / 'header.json', self._seed)
        self._bytes += len(raw)
        self._base, base_raw = read(regular_project_path(self.root, self.relative + '/base.json'), MAX_BYTES)
        if not isinstance(self._base, dict) or hashlib.sha256(base_raw).hexdigest() != self._header['base_sha256'] or self._base.get('project') != self._header['project']:
            fail('候選 journal 原始來源 hash／project 不符')
        originals = validate_history(self.root, self._base)
        validate_source_prefix(source, self._base)
        self._first = {(v['kind'], v['id']): v for v in originals.values()}
        self._entries = records(self._base['snapshots'][-1]['state'])
        validate_entries(self.root, self._entries, identities=(self._facts, self._beliefs), evidence_cache=self._evidence)
        for snapshot in self._base['snapshots']:
            for change in snapshot['changes']:
                if change['key'].startswith(PREFIX) and change['operation'] == 'set':
                    row = change['value']
                    evidence(self.root, row['evidence'], row['at_chapter'], cache=self._evidence)
                    for ref in _refs(row): self._reverse.setdefault(ref, set()).add((row['kind'], row['id']))
        self._bytes += len(base_raw)
        self._remember(self.directory / 'base.json', self._header['base_sha256'])
        self._remember(self._source_path, self._header['source_state_sha256'])
        head, self._head_raw = read(regular_project_path(self.root, self.relative + '/HEAD.json'), MAX_DELTA)
        if not isinstance(head, dict) or set(head) != {'version', 'head_sha256', 'latest_chapter', 'header_sha256'} or head['header_sha256'] != self._seed or not natural(head['version']) or not natural(head['latest_chapter']):
            fail('候選 journal HEAD 無效')
        chain, expected = [], head['head_sha256']
        while expected != self._seed:
            if not isinstance(expected, str) or len(expected) != 64 or any(x not in '0123456789abcdef' for x in expected) or len(chain) >= head['version'] - self._base['version']:
                fail('候選 journal 鏈結無效')
            value, raw = read(regular_project_path(self.root, self.relative + '/objects/' + expected + '.json'), MAX_DELTA)
            if not isinstance(value, dict): fail('候選 delta 必須是物件')
            if hashlib.sha256(raw).hexdigest() != expected:
                fail('候選 journal delta hash 不符')
            self._bytes += len(raw)
            if self._bytes > MAX_BYTES: fail('候選 journal 超過總容量')
            chain.append((value, expected))
            self._remember(self.directory / 'objects' / (expected + '.json'), expected)
            expected = value.get('parent_sha256')
        self._head = {'version': self._base['version'], 'latest_chapter': self._base['latest_chapter'], 'head_sha256': self._seed, 'header_sha256': self._seed}
        for event, checksum in reversed(chain):
            prepared = self._prepare(event)
            self._install(event, checksum, prepared)
        if self._head != head:
            fail('候選 journal HEAD 與重播版本不符')
        self._evidence.verify()
        self._refresh_disk()
        if self.storage_bytes > MAX_BYTES: fail('候選 journal 超過總容量')
        self._fresh()

    @classmethod
    def create(cls, project, relative, ledger):
        root = validate_external_project_root(project)
        validate_history(root, ledger)
        candidate_relative(relative)
        destination = regular_project_path(root, relative)
        if destination.exists(): fail('候選 journal 已存在，禁止覆寫')
        base_raw = encoded(ledger)
        if len(base_raw) > MAX_BYTES: fail('候選 journal 原始來源超過容量')
        config, config_hash = read_object_snapshot(regular_project_path(root, 'novel.project.json'))
        if ledger['project']['id'] != config['projectId']: fail('候選來源與實際專案身份不符')
        source, source_hash = read_object_snapshot(regular_project_path(root, config['paths']['stateLedger']), max_bytes=MAX_BYTES * 2)
        validate_source_prefix(source, ledger)
        header = {'codec': 'fiction-state-delta-v1', 'project': deepcopy(ledger['project']), 'base_sha256': hashlib.sha256(base_raw).hexdigest(), 'project_config_sha256': config_hash,
                  'source_state_path': config['paths']['stateLedger'], 'source_state_sha256': source_hash}
        raw = encoded(header); seed = hashlib.sha256(raw).hexdigest()
        with project_write_lock(root):
            with anchored_directory(destination.parent, create=True) as parent_fd:
                stage_name = '.journal-stage-' + uuid4().hex
                os.mkdir(stage_name, mode=0o700, dir_fd=parent_fd)
                stage = destination.parent / stage_name
                stage_fd = os.open(stage_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                published = False
                try:
                    os.mkdir('objects', mode=0o700, dir_fd=stage_fd)
                    initial = {'version': ledger['version'], 'latest_chapter': ledger['latest_chapter'], 'head_sha256': seed, 'header_sha256': seed}
                    for name, payload in [('header.json', raw), ('base.json', base_raw), ('HEAD.json', encoded(initial))]:
                        descriptor = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=stage_fd)
                        with os.fdopen(descriptor, 'wb') as stream:
                            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
                    checked = cls(root, stage.relative_to(root).as_posix())
                    checked._fresh(); checked._watch.close()
                    # Anchor publication to the already opened original parent.
                    publish_new_directory(stage_name, destination.name, source_fd=parent_fd, target_fd=parent_fd)
                    published = True
                except BaseException as exc:
                    try:
                        actual = os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
                        original = os.fstat(stage_fd)
                        published = (actual.st_dev, actual.st_ino) == (original.st_dev, original.st_ino)
                    except FileNotFoundError:
                        pass
                    if published:
                        raise StudioCoreError('候選目錄可能已完整公開，須重開核對；未清除已公開資料。', code='JOURNAL_INIT_UNCERTAIN') from exc
                    raise
                finally:
                    if not published:
                        try:
                            source = os.stat(stage_name, dir_fd=parent_fd, follow_symlinks=False)
                            original = os.fstat(stage_fd)
                            owned = (source.st_dev, source.st_ino) == (original.st_dev, original.st_ino)
                        except FileNotFoundError:
                            owned = False
                        if owned:
                            for name in ('header.json', 'base.json', 'HEAD.json'):
                                try: os.unlink(name, dir_fd=stage_fd)
                                except FileNotFoundError: pass
                            try: os.rmdir('objects', dir_fd=stage_fd)
                            except FileNotFoundError: pass
                            try: os.rmdir(stage_name, dir_fd=parent_fd)
                            except FileNotFoundError: pass
                    os.close(stage_fd)
        return cls(root, relative)

    @property
    def version(self): return self._head['version']
    @property
    def head_sha256(self): return self._head['head_sha256']
    @property
    def latest_chapter(self): return self._head['latest_chapter']
    @property
    def storage_bytes(self): return self._bytes + len(self._head_raw)

    @property
    def physical_storage_bytes(self): return self._disk_bytes

    def _refresh_disk(self, dirty=None):
        if dirty is None:
            self._disk_files, self._disk_bytes = {}, 0
            paths = chain(self.directory.iterdir(), (self.directory / 'objects').iterdir())
        else:
            paths = [Path(p) for p in dirty if Path(p).parent in (self.directory, self.directory / 'objects')]
        for path in paths:
            key = str(path)
            previous = self._disk_files.get(key, 0)
            try: info = path.lstat()
            except FileNotFoundError:
                self._disk_bytes -= self._disk_files.pop(key, 0)
                continue
            if path == self.directory / 'objects' and stat.S_ISDIR(info.st_mode) and not reparse(info): continue
            if not stat.S_ISREG(info.st_mode) or reparse(info): fail('候選 journal 含未允許的連結／子目錄')
            self._disk_files[key] = info.st_size
            self._disk_bytes += info.st_size - previous
            if self._disk_bytes > MAX_BYTES or len(self._disk_files) > 8192:
                fail('候選 journal 實際磁碟含未提交 object 已超過容量')

    def _fresh(self):
        if not self._valid: fail('候選 session 經歷不確定寫入，須重新開啟驗證')
        for path, expected in self._store_parents.items():
            actual = os.stat(path, follow_symlinks=False)
            if reparse(actual) or (actual.st_dev, actual.st_ino, actual.st_mode) != expected:
                fail('候選 journal 祖先目錄身份已漂移')
        # Paths were confined at admission. Recheck their recorded ancestor
        # identities before I/O; writes additionally use no-follow dir_fd anchors.
        if read(self.directory / 'HEAD.json', MAX_DELTA)[1] != self._head_raw: fail('候選 journal 使用過期基線')
        if hashlib.sha256(read_blob(self.root / 'novel.project.json', 2_000_000)).hexdigest() != self._header['project_config_sha256']:
            fail('候選 journal 專案配置已漂移')
        try:
            dirty = self._watch.poll()
        except RuntimeError:
            self._valid = False
            fail('來源變更通知遺失或路徑搬移，禁止沿用 cache，須重新開啟完整驗證')
        self._refresh_disk(dirty)
        paths = self._objects if dirty is None else dirty.intersection(self._objects)
        for path in paths:
            expected, stamp = self._objects[path]
            actual = os.stat(path, follow_symlinks=False)
            if fingerprint(actual) != stamp:
                self._remember(Path(path), expected)
        self._evidence.verify(dirty)
        self._watch.acknowledge()

    def _remember(self, path, checksum):
        regular_project_path(self.root, path.relative_to(self.root).as_posix())
        for parent in (path.parent, *path.parent.parents):
            self._watch.add(parent)
            info = parent.lstat()
            self._store_parents.setdefault(str(parent), (info.st_dev, info.st_ino, info.st_mode))
            if parent == self.root: break
        before = os.stat(path, follow_symlinks=False)
        limit = MAX_BYTES * 2 if path == self._source_path else MAX_BYTES if path.name == 'base.json' else MAX_DELTA
        if not stat.S_ISREG(before.st_mode) or reparse(before): fail('候選 journal object 不是一般檔案')
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        after = os.stat(path, follow_symlinks=False)
        if fingerprint(before) != fingerprint(after) or len(raw) > limit or hashlib.sha256(raw).hexdigest() != checksum:
            fail('候選 journal object 讀取期間漂移')
        self._objects[str(path)] = (checksum, fingerprint(after))

    def _prepare(self, event):
        if not isinstance(event, dict) or set(event) != {'version', 'chapter', 'parent_sha256', 'reason', 'changes', 'restore_version'} or type(event['version']) is not int or event['version'] != self.version + 1 or event['parent_sha256'] != self.head_sha256 or not natural(event['chapter']) or event['chapter'] <= self.latest_chapter or not text(event['reason']):
            fail('候選 delta 版本／章序／parent／欄位錯誤')
        rows, restore = event['changes'], event['restore_version']
        if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
            fail('候選 delta 需有 1–1000 筆變更')
        target = self._state_at(restore) if restore is not None else None
        if restore is not None and (type(restore) is not int or not 0 <= restore < self.version):
            fail('候選回退版本無效')
        entries, first = self._entries.copy(), self._first.copy()
        selected, seen = {}, set()
        for change in rows:
            if not isinstance(change, dict) or set(change) != {'kind', 'id', 'value'} or change.get('kind') not in FIELDS or not isinstance(change.get('id'), str):
                fail('候選 delta change 無效')
            key = (change['kind'], change['id']); row = change['value']
            if key in seen: fail('候選 delta 重複識別')
            seen.add(key)
            if target is not None and target.get(key) != row: fail('候選回退不符指定歷史版本')
            if row is None:
                if target is None or key not in entries: fail('候選刪除只允許精確回退')
                entries.pop(key)
                continue
            if not isinstance(row, dict) or row.get('kind') != key[0] or row.get('id') != key[1]: fail('候選 delta row 身份不符')
            original, old = first.get(key), entries.get(key)
            if target is None:
                if row.get('at_chapter') != event['chapter']: fail('候選事件章序不符')
                if original is not None and old is None: fail('候選歷史 ID 不得復用')
                if old is not None and (key[0] not in ('promise', 'foreshadowing') or not natural(row.get('story_time')) or row['story_time'] < old['story_time']): fail('候選事件不得改歷史或倒退時間')
            if original is not None:
                immutable = ('commitment',) if key[0] == 'promise' else ('plant_scene_id', 'promise_id') if key[0] == 'foreshadowing' else tuple(original)
                if any(row.get(k) != original.get(k) for k in immutable): fail('候選不可改寫身份／歷史內容')
            entries[key] = row; first.setdefault(key, row); selected[key] = row
        # Restore may delete referenced events; all surviving direct dependants must validate.
        for key in seen:
            for dependent in self._reverse.get(key, ()):
                if dependent in entries: selected[dependent] = entries[dependent]
        if target is not None:
            expected = {k for k in set(self._entries) | set(target) if self._entries.get(k) != target.get(k)}
            if expected != seen: fail('回退須完整還原指定 typed 狀態')
        facts, beliefs = self._facts.copy(), self._beliefs.copy()
        if target is not None:
            facts, beliefs = {}, {}
            selected = entries
        validate_entries(self.root, entries, selected=selected, identities=(facts, beliefs), evidence_cache=self._evidence)
        for key, row in selected.items():
            if row['kind'] == 'promise' and row['status'] == 'resolved' and entries[('scene', row['payoff_scene_id'])]['story_time'] < first[key]['story_time']:
                fail('回收場景早於承諾建立')
        return entries, first, facts, beliefs

    def _install(self, event, checksum, prepared):
        self._entries, self._first, self._facts, self._beliefs = prepared
        self._events.append(event)
        for change in event['changes']:
            if change['value'] is not None:
                key = (change['kind'], change['id'])
                for ref in _refs(change['value']): self._reverse.setdefault(ref, set()).add(key)
        self._head = {'version': event['version'], 'latest_chapter': event['chapter'], 'head_sha256': checksum, 'header_sha256': self._seed}

    def append(self, *, chapter, expected_version, base_sha256, rows, reason, restore_version=None):
        with project_write_lock(self.root):
            try:
                return self._append(chapter=chapter, expected_version=expected_version, base_sha256=base_sha256, rows=rows, reason=reason, restore_version=restore_version)
            except BaseException:
                # Rejected candidates must not contaminate committed evidence/indexes.
                # Uncertain HEAD writes require an explicit reopen by the caller.
                if self._valid:
                    self._watch.close()
                    try:
                        reopened = type(self)(self.root, self.relative)
                        self.__dict__.update(reopened.__dict__)
                    except BaseException:
                        self._valid = False
                raise

    def _append(self, *, chapter, expected_version, base_sha256, rows, reason, restore_version=None):
        self._fresh()
        if not natural(expected_version) or not isinstance(rows, list) or any(not isinstance(r, dict) or r.get('kind') not in FIELDS or not isinstance(r.get('id'), str) for r in rows):
            fail('候選交易版本／rows 無效')
        changes = [{'kind': r['kind'], 'id': r['id'], 'value': deepcopy(r)} for r in rows]
        if restore_version is not None:
            if rows: fail('回退請求不可夾帶額外 rows')
            target = self._state_at(restore_version)
            parent = self._state_at(expected_version) if expected_version == self.version - 1 else self._entries
            changes = [{'kind': k[0], 'id': k[1], 'value': deepcopy(target.get(k))} for k in sorted(set(target) | set(parent)) if target.get(k) != parent.get(k)]
        event = {'version': expected_version + 1, 'chapter': chapter, 'parent_sha256': base_sha256, 'reason': reason, 'changes': changes, 'restore_version': restore_version}
        raw = encoded(event); checksum = hashlib.sha256(raw).hexdigest()
        if self._events and event == self._events[-1]:
            return {'status': 'CANDIDATE_ONLY', 'idempotent': True, 'version': self.version, 'head_sha256': self.head_sha256}
        prepared = self._prepare(event)
        head_raw = encoded({'version': event['version'], 'latest_chapter': chapter, 'head_sha256': checksum, 'header_sha256': self._seed})
        object_path = str(self.directory / 'objects' / (checksum + '.json'))
        physical = self._disk_bytes + (0 if object_path in self._disk_files else len(raw)) + len(head_raw) - len(self._head_raw)
        if len(raw) > MAX_DELTA or self._bytes + len(raw) + len(head_raw) > MAX_BYTES or physical > MAX_BYTES: fail('候選 journal 超過容量')
        path = regular_project_path(self.root, self.relative + '/objects/' + checksum + '.json')
        with anchored_directory(path.parent) as objects_fd:
            if path.exists():
                if read(path, MAX_DELTA)[1] != raw: fail('候選 object 同 hash 不同 bytes')
            else:
                temporary = '.object-' + uuid4().hex
                created = False
                try:
                    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=objects_fd)
                    created = True
                    with os.fdopen(descriptor, 'wb') as stream:
                        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
                    os.link(temporary, path.name, src_dir_fd=objects_fd, dst_dir_fd=objects_fd, follow_symlinks=False)
                finally:
                    try:
                        if created: os.unlink(temporary, dir_fd=objects_fd)
                    except FileNotFoundError: pass
        self._remember(path, checksum)
        with anchored_directory(self.directory) as journal_fd:
            pending = '.HEAD-' + uuid4().hex
            created = False
            try:
                descriptor = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=journal_fd)
                created = True
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(head_raw); stream.flush(); os.fsync(stream.fileno())
                self._fresh()
                os.replace(pending, 'HEAD.json', src_dir_fd=journal_fd, dst_dir_fd=journal_fd)
            except BaseException:
                self._valid = False
                raise
            finally:
                try:
                    if created: os.unlink(pending, dir_fd=journal_fd)
                except FileNotFoundError: pass
        self._install(event, checksum, prepared); self._head_raw = head_raw; self._bytes += len(raw)
        self._refresh_disk({str(path), str(self.directory / 'HEAD.json')})
        self._fresh()
        return {'status': 'CANDIDATE_ONLY', 'authority': 'requires-existing-canon-steward-approval', 'idempotent': False, 'version': self.version, 'head_sha256': checksum}

    def state_at(self, version):
        self._fresh()
        return deepcopy(self._state_at(version))

    def _state_at(self, version):
        if type(version) is not int or not 0 <= version <= self.version: fail('候選歷史版本無效')
        base_version = self._base['version']
        if version <= base_version:
            return records(self._base['snapshots'][version]['state'])
        state = records(self._base['snapshots'][-1]['state'])
        for event in self._events[:version-base_version]:
            for change in event['changes']:
                key = (change['kind'], change['id'])
                if change['value'] is None: state.pop(key, None)
                else: state[key] = change['value']
        return state

    def _ledger_view(self):
        """只建立 delta 讀取視圖，不製造每章完整狀態；值以 copies 隔離。"""
        self._fresh()
        snapshots = self._base['snapshots'] + [{'chapter_number': e['chapter'], 'changes': [{'domain': FIELDS[c['kind']][0], 'key': PREFIX+c['kind']+'/'+c['id'], 'operation': 'delete' if c['value'] is None else 'set', 'value': c['value']} for c in e['changes']]} for e in self._events]
        return {'snapshots': snapshots}

    def query(self, *, chapter, story_time, actor=None):
        from runtime.studio.narrative_state import _query_validated
        result = _query_validated(self._ledger_view(), chapter=chapter, story_time=story_time, actor=actor)
        self._fresh()
        return result

    def impact(self, changed_ids):
        from runtime.studio.narrative_state import _impact_validated
        result = _impact_validated(self._ledger_view(), changed_ids)
        self._fresh()
        return result

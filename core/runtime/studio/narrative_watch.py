"""Linux kernel directory notifications for validated-file cache invalidation.

No notifications capability => full metadata scans; queue loss => refuse rather
than accept a cache hit. No background thread, package, network or permission.
"""
import os
import struct
import sys


class ChangeWatch:
    MASK = 0x00000002 | 0x00000004 | 0x00000008 | 0x00000040 | 0x00000080 | 0x00000100 | 0x00000200 | 0x00000400 | 0x00000800

    def __init__(self):
        self.fd, self.paths, self.dirty = None, {}, set()
        if not sys.platform.startswith('linux'): return
        try:
            import ctypes
            self.lib = ctypes.CDLL(None, use_errno=True)
            self.lib.inotify_init1.argtypes = [ctypes.c_int]
            self.lib.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            fd = self.lib.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd >= 0: self.fd = fd
        except (AttributeError, OSError): pass

    def add(self, directory):
        if self.fd is None: return
        path = os.fspath(directory)
        if path in self.paths.values(): return
        before = os.stat(path, follow_symlinks=False)
        wd = self.lib.inotify_add_watch(self.fd, os.fsencode(path), self.MASK)
        after = os.stat(path, follow_symlinks=False)
        if wd < 0 or (before.st_dev,before.st_ino,before.st_mode,before.st_ctime_ns) != (after.st_dev,after.st_ino,after.st_mode,after.st_ctime_ns):
            # No partial coverage: return to the full-scan implementation.
            self.close(); return
        self.paths[wd] = path

    def poll(self):
        if self.fd is None: return None
        while True:
            try: raw = os.read(self.fd, 65536)
            except BlockingIOError: break
            if not raw: raise RuntimeError('kernel change watch ended')
            cursor = 0
            while cursor < len(raw):
                wd, mask, cookie, length = struct.unpack_from('iIII',raw,cursor)
                cursor += 16
                name = os.fsdecode(raw[cursor:cursor+length].split(b'\0',1)[0]);cursor += length
                if mask & (0x00004000 | 0x00008000 | 0x00002000 | 0x00000400 | 0x00000800):
                    raise RuntimeError('kernel watch overflow, removal or directory move; reopen required')
                parent = self.paths.get(wd)
                if parent is None: raise RuntimeError('unknown kernel watch descriptor')
                path = os.path.join(parent,name) if name else parent
                if mask & 0x40000000 and mask & (0x40|0x80|0x200) and any(p==path or p.startswith(path+os.sep) for p in self.paths.values()):
                    raise RuntimeError('watched ancestor moved or removed')
                self.dirty.add(path)
        return self.dirty

    def acknowledge(self): self.dirty.clear()

    def close(self):
        if self.fd is not None: os.close(self.fd)
        self.fd = None
        self.paths.clear()

    def __del__(self):
        try:self.close()
        except (OSError,AttributeError):pass

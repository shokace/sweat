"""Filesystem boundary for an executable and a separate binary map.

Pair writers publish the executable then the map. Recovery publishes only
the map under the same lock. Readers reject a mismatched pair even in the
short interval between two renames. No multi-file atomicity assumed.
"""

import os
import re
import stat
import sys
from pathlib import Path

from . import pair_format as fmt
from .pair_format import MAX_CODE, MAX_MAP, require

UNSAFE = {"CON", "PRN", "AUX", "NUL"} | {
    p + str(i) for i in range(10) for p in ("LPT", "COM")
}
MAP_SUFFIX = ".trs"
LEGACY_SUFFIX = ".swt"
MAP_SUFFIXES = (MAP_SUFFIX, LEGACY_SUFFIX)
_STEM = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_ .-]{0,123}")


def valid_map_name(name):
    """Use the same leaf grammar for CLI paths and untrusted workspace names."""
    if type(name) is not str or len(name) > 128:
        return False
    stem, _, ext = name.rpartition(".")
    return (
        "." + ext in MAP_SUFFIXES and _STEM.fullmatch(stem) is not None
        and ".." not in name and not stem.endswith((" ", "."))
        and not stem.lower().endswith(MAP_SUFFIXES)
        and stem.split(".")[0].rstrip().upper() not in UNSAFE
    )


def _leaf(path):
    path = Path(path)
    require(valid_map_name(path.name), "choose a plain .trs or .swt map filename")
    return path


def other_map(path):
    """The two names address the same companion and must share write authority."""
    return path.with_suffix(LEGACY_SUFFIX if path.suffix == MAP_SUFFIX else MAP_SUFFIX)


def check_map_slot(path):
    other = other_map(path)
    require(not _exists(other), f"{other.name} already exists. Keep one map per name")


def paths(path, target, kind):
    path = _leaf(path)
    require(
        target in fmt.ALL_TARGETS and kind in fmt.KINDS,
        "unknown target or presentation",
    )
    ext = ".bin" if kind == "bare" else ".exe" if target.startswith("windows-") else ""
    return path.with_suffix(ext), path


def _ordinary(st):
    require(
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not (
            getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ),
        "expected a single-link regular file",
    )


def _revision(st):
    """Track permission changes and same-byte replacements while staging."""
    return st.st_dev, st.st_ino, st.st_mode, st.st_ctime_ns, st.st_mtime_ns, st.st_nlink


def read(path, maximum):
    st = path.lstat()
    _ordinary(st)
    require(st.st_size <= maximum, "file exceeds size limit")
    fd = os.open(
        path,
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0),
    )
    with os.fdopen(fd, "rb") as f:
        now = os.fstat(fd)
        _ordinary(now)
        require(os.path.samestat(st, now), "file was replaced")
        data = f.read(st.st_size)
        require(len(data) == st.st_size and not f.read(1), "file size changed")
    return data


def load(path, *, observations=False, guard=None, cache=None):
    from .pair import _parsed

    path = _leaf(path)
    sidecar = read(path, MAX_MAP)
    if not sidecar.startswith(fmt.MAGIC):
        from . import recover_record

        if sidecar.startswith(recover_record.MAGIC):
            require(observations, "descriptive map. Use inspect, verify, read, context or MCP map")
            return recover_record.load(path, sidecar, guard, cache=cache)
    decoded = fmt.decode(sidecar)
    spec = decoded[0]
    app, _ = paths(path, spec["target"], spec["kind"])
    try:
        binary = read(app, MAX_CODE)
    except FileNotFoundError:
        raise ValueError(
            f"missing companion {app.name}. A map has no application bytes"
        ) from None
    return _parsed(binary, sidecar, decoded)


def _write(path, data, execute):
    with path.open("xb") as f:
        if type(data) is bytes:
            f.write(data)
        else:
            # A reviewed patch to a large file can be streamed without
            # materializing the file or allocating an executable-sized buffer.
            data.write_to(f)
        f.flush()
        os.fsync(f.fileno())
    path.chmod(0o700 if execute else 0o600)


def _exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _keep_origin(path, *copies):
    """Preserve origin labels on edited downloads, including any rollback copy."""
    if sys.platform == "darwin":
        import ctypes
        import errno

        api = ctypes.CDLL(None, use_errno=True)
        attr = b"com.apple.quarantine"
        buf = ctypes.create_string_buffer(65536)
        n = api.getxattr(os.fsencode(path), attr, buf, len(buf), 0, 1)
        if n < 0 and ctypes.get_errno() == errno.ENOATTR:
            return
        require(n >= 0, "cannot inspect download origin")
        for item in copies:
            require(
                api.setxattr(os.fsencode(item), attr, buf, n, 0, 1) == 0,
                "cannot retain download origin",
            )
    elif os.name == "nt":
        try:
            with Path(str(path) + ":Zone.Identifier").open("rb") as f:
                data = f.read(65537)
        except FileNotFoundError:
            return
        require(len(data) <= 65536, "invalid origin metadata")
        for item in copies:
            Path(str(item) + ":Zone.Identifier").write_bytes(data)


def _matches(path, data):
    if type(data) is bytes:
        return read(path, max(MAX_MAP, MAX_CODE)) == data
    from .recover_file import Source

    actual = Source(path)
    return actual.size == data.size and actual.digest == data.digest


def _undo(path, data, old, backup, installed):
    conflict = "publication interrupted by another writer"
    require(_exists(path), conflict)
    current = path.lstat()
    require(
        os.path.samestat(current, installed)
        and (os.name != "posix" or current.st_mode == installed.st_mode),
        conflict,
    )
    if old is None and _exists(backup):
        # A POSIX creation can fail between linking the fresh destination and
        # removing the staged name. These are our two names for one inode.
        original = backup.lstat()
        require(
            os.path.samestat(original, installed) and original.st_nlink == 2,
            conflict,
        )
        path.unlink()
        return
    require(_matches(path, data), conflict)
    if old is None:
        path.unlink()
    else:
        require(read(backup, MAX_MAP) == old, "backup changed")
        os.replace(backup, path)


def _unchanged(path, data, original):
    require(_matches(path, data), "file changed during publication")
    require(
        _revision(path.lstat()) == _revision(original),
        "file metadata changed during publication",
    )


class _Publication:
    """One per-map lock and a rollback journal for the files we install."""

    def __init__(self, meta):
        self.parent = meta.parent
        self.root = self.parent.lstat()
        require(stat.S_ISDIR(self.root.st_mode), "use a direct workspace directory")
        # Share one journal with older writers, including across extension changes.
        check_map_slot(meta)
        self.meta = meta
        self.lock = self.parent / ("." + meta.stem + LEGACY_SUFFIX + ".sweat-lock")
        self.pending = {}
        self.committed = []
        self.pinned = {}

    def check_root(self):
        require(os.path.samestat(self.root, self.parent.lstat()), "workspace changed")

    def owned(self):
        self.check_root()
        current = self.lock.lstat()
        require(
            os.path.samestat(self.lock_stat, current) and stat.S_ISDIR(current.st_mode),
            "transaction directory replaced",
        )

    def pin(self, path):
        """Refuse cleanup or rollback if another writer changes this file."""
        current = path.lstat()
        self.pinned[path] = _revision(current)
        return current

    def __enter__(self):
        try:
            self.lock.mkdir(mode=0o700)
        except FileExistsError:
            raise ValueError(
                "pair is locked. Inspect " + self.lock.name + " before recovery"
            ) from None
        self.lock_stat = self.lock.lstat()
        self.owned()
        return self

    def stage(self, name, dest, data, old, execute=False):
        staged = self.lock / (name + ".next")
        backup = self.lock / (name + ".old")
        self.pending[dest] = staged, data, old, backup
        _write(staged, data, execute)
        if old is not None:
            _write(backup, old, execute)
            _keep_origin(dest, staged, backup)
        return staged, backup

    def install(self, dest, original):
        check_map_slot(self.meta)
        staged, data, old, backup = self.pending[dest]
        installed = staged.lstat()
        _ordinary(installed)
        if old is not None:
            _unchanged(dest, old, original)
            os.replace(staged, dest)
            self.committed.append((dest, data, old, backup, installed))
        else:
            # A non-replacing link closes the race with a concurrent creator.
            if os.name == "nt":
                os.rename(staged, dest)
            else:
                os.link(staged, dest)
            self.committed.append((dest, data, None, staged, installed))
        self.pinned.pop(staged, None)
        if old is None and os.name != "nt":
            staged.unlink()

    def __exit__(self, exc_type, exc, traceback):
        # Leave the lock and backups for inspection if ownership or undo fails.
        self.owned()
        for path, revision in self.pinned.items():
            require(
                _exists(path) and _revision(path.lstat()) == revision,
                "publication interrupted by another writer",
            )
        if exc_type is not None:
            for item in reversed(self.committed):
                _undo(*item)
            self.owned()
        for staged, _, _, backup in self.pending.values():
            staged.unlink(missing_ok=True)
            backup.unlink(missing_ok=True)
        self.lock.rmdir()


def publish_map(path, sidecar, guard, *, previous=None):
    """Publish a validated recovery map. The caller guards its source and authority."""
    path = _leaf(path)
    require(type(sidecar) is bytes and 0 < len(sidecar) <= MAX_MAP, "invalid map bytes")
    if previous is not None:
        require(
            type(previous) is bytes and 0 < len(previous) <= MAX_MAP,
            "invalid previous map bytes",
        )
    require(callable(guard), "a publication guard is required")
    tx = _Publication(path)
    original = path.lstat() if previous is not None else None
    guard()
    tx.check_root()
    if previous is None:
        require(not _exists(path), "destination already exists")
    else:
        _unchanged(path, previous, original)

    with tx:
        staged, backup = tx.stage("map", path, sidecar, previous)
        staged_stat = tx.pin(staged)
        if previous is not None:
            backup_stat = tx.pin(backup)
        guard()
        tx.owned()
        if previous is None:
            require(not _exists(path), "destination already exists")
        else:
            _unchanged(backup, previous, backup_stat)
        _unchanged(staged, sidecar, staged_stat)
        tx.install(path, original)

        # Linking or renaming changes ctime. Pin the installed revision before
        # rereading so a late replacement cannot be accepted or rolled back.
        published = tx.pin(path)
        require(
            os.path.samestat(published, staged_stat)
            and published.st_mode == staged_stat.st_mode
            and published.st_mtime_ns == staged_stat.st_mtime_ns,
            "published map changed",
        )
        require(read(path, MAX_MAP) == sidecar, "published bytes differ")
        guard()
        check_map_slot(path)


def publish(path, p, commit, guard=None):
    """The commit digest covers the map, which itself commits to the whole binary."""
    from .pair import parse

    p = parse(p.binary, p.sidecar)
    require(
        type(commit) is str and (commit == "new" or fmt.SHA.fullmatch(commit)),
        "expected new or the reviewed pair artifact",
    )
    out, meta = paths(path, p.spec["target"], p.spec["kind"])
    tx = _Publication(meta)
    executable = p.spec["kind"] != "bare"

    def gate():
        tx.check_root()
        if guard is not None:
            guard()
            tx.check_root()
        check_map_slot(meta)
        if commit == "new":
            require(not (_exists(out) or _exists(meta)), "destination already exists")
            return None
        current = load(meta)
        require(current.artifact == commit, "pair changed since review")
        for key in ("project", "target", "kind", "origin"):
            require(current.spec[key] == p.spec[key], "pair identity changed")
        return current

    current = gate()
    if current and current.artifact == p.artifact:
        return p
    with tx:
        original = {item: item.lstat() for item in (out, meta)} if current else {}
        for st in original.values():
            _ordinary(st)
        if current and os.name == "posix":
            # Editing a file must never turn a disabled image into a runnable one.
            executable = executable and bool(original[out].st_mode & stat.S_IXUSR)
        update_app = not current or current.binary != p.binary
        if update_app:
            tx.stage(
                "app", out, p.binary, current.binary if current else None, executable
            )
        tx.stage("map", meta, p.sidecar, current.sidecar if current else None)
        gate()
        tx.owned()
        if update_app:
            tx.install(out, original.get(out))
        tx.install(meta, original.get(meta))
        require(load(meta).artifact == p.artifact, "published bytes differ")
        # A source may change or a request may be cancelled during the final
        # reload and renames. Backups still exist at this point.
        if guard is not None:
            guard()
            tx.owned()
        check_map_slot(meta)
        return p

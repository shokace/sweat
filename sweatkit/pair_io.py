"""Filesystem boundary for an executable and a separate binary map.

Writers stage both siblings, publish the executable then the map, and restore
the old file on ordinary failures. Readers reject a mismatched pair even in
the short interval between the two renames. No multi-file atomicity assumed.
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


def _leaf(path):
    path = Path(path)
    require(
        re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_ .-]{0,123}\.swt", path.name)
        and ".." not in path.name
        and not path.stem.endswith((" ", "."))
        and not path.stem.lower().endswith(".swt")
        and path.name.split(".")[0].rstrip().upper() not in UNSAFE,
        "choose a plain .swt map filename",
    )
    return path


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
        data = f.read(maximum + 1)
        require(len(data) == st.st_size, "file size changed")
    return data


def load(path):
    from .pair import _parsed

    path = _leaf(path)
    sidecar = read(path, MAX_MAP)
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
        f.write(data)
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
    require(read(path, max(MAX_MAP, MAX_CODE)) == data, conflict)
    if old is None:
        path.unlink()
    else:
        require(read(backup, MAX_MAP) == old, "backup changed")
        os.replace(backup, path)


def publish(path, p, commit, guard=None):
    """The commit digest covers the map, which itself commits to the whole binary."""
    from .pair import parse

    p = parse(p.binary, p.sidecar)
    require(
        type(commit) is str and (commit == "new" or fmt.SHA.fullmatch(commit)),
        "expected new or the reviewed pair artifact",
    )
    out, meta = paths(path, p.spec["target"], p.spec["kind"])
    parent = meta.parent
    root = parent.lstat()
    lock = parent / ("." + meta.name + ".sweat-lock")
    staged = lock / "app.next"
    staged_map = lock / "map.next"
    backup = lock / "app.old"
    backup_map = lock / "map.old"
    executable = p.spec["kind"] != "bare"
    require(stat.S_ISDIR(root.st_mode), "use a direct workspace directory")

    def check_root():
        require(os.path.samestat(root, parent.lstat()), "workspace changed")

    def gate():
        check_root()
        if guard is not None:
            guard()
            check_root()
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
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise ValueError(
            "pair is locked. Inspect " + lock.name + " before recovery"
        ) from None
    lock_stat = lock.lstat()
    committed = []
    keep = False

    def owned():
        check_root()
        require(
            os.path.samestat(lock_stat, lock.lstat())
            and stat.S_ISDIR(lock.lstat().st_mode),
            "transaction directory replaced",
        )

    try:
        owned()
        original = {item: item.lstat() for item in (out, meta)} if current else {}
        for st in original.values():
            _ordinary(st)
        if current and os.name == "posix":
            # Editing a file must never turn a disabled image into a runnable one.
            executable = executable and bool(original[out].st_mode & stat.S_IXUSR)
        update_app = not current or current.binary != p.binary
        if update_app:
            _write(staged, p.binary, executable)
            if current:
                _write(backup, current.binary, executable)
                _keep_origin(out, staged, backup)
        _write(staged_map, p.sidecar, False)
        if current:
            _write(backup_map, current.sidecar, False)
            _keep_origin(meta, staged_map, backup_map)
        gate()
        owned()

        def install(staged_file, dest, data, old, saved):
            installed = staged_file.lstat()
            _ordinary(installed)
            if current:
                require(read(dest, MAX_MAP) == old, "file changed during publication")
                require(
                    _revision(dest.lstat()) == _revision(original[dest]),
                    "file metadata changed during publication",
                )
                os.replace(staged_file, dest)
                committed.append((dest, data, old, saved, installed))
            else:
                # A non-replacing link closes the race with a concurrent creator.
                if os.name == "nt":
                    os.rename(staged_file, dest)
                else:
                    os.link(staged_file, dest)
                committed.append((dest, data, None, staged_file, installed))
                if os.name != "nt":
                    staged_file.unlink()

        if update_app:
            install(staged, out, p.binary, current.binary if current else None, backup)
        install(
            staged_map,
            meta,
            p.sidecar,
            current.sidecar if current else None,
            backup_map,
        )
        require(load(meta).artifact == p.artifact, "published bytes differ")
        # A source may change or a request may be cancelled during the final
        # reload and renames. Backups still exist at this point.
        if guard is not None:
            guard()
            owned()
        return p
    except BaseException:
        try:
            owned()
            for item in reversed(committed):
                _undo(*item)
        except BaseException:
            keep = True
            raise
        raise
    finally:
        if not keep:
            owned()
            for item in (staged, staged_map, backup, backup_map):
                item.unlink(missing_ok=True)
            lock.rmdir()

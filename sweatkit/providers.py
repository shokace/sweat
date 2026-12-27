"""Host-owned, exact-pair service grants for the Sweat reactor.

Construction and discovery only validate data. The live boundary is a call
inside an explicitly entered Providers context. Service names, events and
payloads never supply a filename, SQL expression, symbol or executable.
"""

import hashlib
import os
import re
import stat
import struct
import tempfile
import threading
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from . import modules
from .model import check

OK, DENIED, INVALID, NOT_FOUND, EXISTS, TOO_LARGE, IO_ERROR, BUSY, PROVIDER_ERROR = range(9)
_STATUS = (
    "ok",
    "denied",
    "invalid",
    "not_found",
    "exists",
    "too_large",
    "io_error",
    "busy",
    "provider_error",
)
_OPS = {
    "document": ("read", "create"),
    "sqlite": ("get", "put", "delete"),
    "clock": ("unix_ns", "monotonic_ns"),
}
MAX_BYTES = modules.MAX_SPAN
MAX_KEY = 65535
_APPLICATION_ID = 0x53575431
_SCHEMA = "CREATE TABLE sweat_kv_v1 (k BLOB PRIMARY KEY, v BLOB NOT NULL) WITHOUT ROWID"


def _pair(interface, method):
    return (
        type(interface) is str
        and modules.valid_name(interface)
        and type(method) is str
        and modules.SEGMENT.fullmatch(method)
    )


def _grant(spec):
    check(
        type(spec) is dict and all(type(v) is str for v in spec.values()),
        "grant must be a flat object of strings",
    )
    kind = spec.get("kind")
    if kind == "native":
        check(
            set(spec) == {"kind", "path", "sha256"}
            and re.fullmatch("[0-9a-f]{64}", spec["sha256"]),
            "native service requires a path and exact lowercase SHA-256",
        )
    else:
        check(kind in _OPS and spec.get("op") in _OPS[kind], "unknown service kind or operation")
        fields = {"kind", "op"} if kind == "clock" else {"kind", "op", "path"}
        check(set(spec) == fields, "missing or unexpected service grant fields")
    out = spec.copy()
    if "path" in spec:
        text = spec["path"]
        path = Path(text)
        check(
            text.isprintable()
            and path.is_absolute()
            and path.name
            and ".." not in path.parts
            and not text.startswith(("//", "\\\\")),
            "grant a fixed absolute local file path",
        )
        if os.name == "nt":
            reserved = (
                os.path.isreserved(text) if hasattr(os.path, "isreserved") else path.is_reserved()
            )
            check(
                all(":" not in part for part in path.parts[1:]) and not reserved,
                "grant a regular local file",
            )
        out["path"] = path
    return out


def _regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise PermissionError
    return info


@contextmanager
def _reader(path):
    # Reject symlinks, pipes and devices before opening. Recheck the file
    # identity after opening, including on platforms without O_NOFOLLOW.
    before = _regular(path)
    flags = os.O_RDONLY
    for bit in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY"):
        flags |= getattr(os, bit, 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        after = os.fstat(stream.fileno())
        if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
            raise PermissionError
        yield stream


def _document(spec, data, capacity):
    path = spec["path"]
    if spec["op"] == "read":
        if data:
            return INVALID, b""
        with _reader(path) as stream:
            payload = stream.read(capacity + 1)
        return (OK, payload) if len(payload) <= capacity else (TOO_LARGE, b"")
    # Same-directory hard link is an atomic create-if-absent. No overwrite,
    # even when another process wins publication after the data is written.
    try:
        path.lstat()
    except FileNotFoundError:
        pass
    else:
        return EXISTS, b""
    fd, tmp = tempfile.mkstemp(prefix=".sweat-document-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)
    return OK, b""


def _database(path, op):
    # SQLite may delete an unrelated file at a journal name even on first
    # use. A live or interrupted writer owns that name until it is cleared.
    for suffix in ("-journal", "-wal", "-shm"):
        other = Path(str(path) + suffix)
        try:
            _regular(other)
        except FileNotFoundError:
            continue
        raise BlockingIOError
    try:
        info = _regular(path)
    except FileNotFoundError:
        if op != "put":
            raise
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
        info = _regular(path)
    if info.st_nlink != 1:
        raise PermissionError
    return info


def _transaction(db, op, key, value, capacity, empty):
    db.execute("PRAGMA trusted_schema=OFF")
    if op == "get":
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
    else:
        db.execute("BEGIN IMMEDIATE")
    app = db.execute("PRAGMA application_id").fetchone()[0]
    schema = db.execute("SELECT sql FROM sqlite_master LIMIT 2").fetchall()
    if empty and not app and not schema:
        if op != "put":
            return NOT_FOUND, b""
        db.execute(_SCHEMA)
        db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
    elif app != _APPLICATION_ID or schema != [(_SCHEMA,)]:
        raise PermissionError
    if op == "get":
        row = db.execute(
            "SELECT CASE WHEN length(v)<=? THEN v END FROM sweat_kv_v1 WHERE k=?", (capacity, key)
        ).fetchone()
        if row is None:
            return NOT_FOUND, b""
        if row[0] is None:
            return TOO_LARGE, b""
        if type(row[0]) is not bytes:
            return IO_ERROR, b""
        return OK, row[0]
    if op == "delete":
        removed = db.execute("DELETE FROM sweat_kv_v1 WHERE k=?", (key,)).rowcount
        return (OK if removed else NOT_FOUND), b""
    db.execute("INSERT OR REPLACE INTO sweat_kv_v1 (k,v) VALUES (?,?)", (key, value))
    return OK, b""


def _sqlite(spec, data, capacity):
    import sqlite3

    path, op = spec["path"], spec["op"]
    if op == "put":
        n = int.from_bytes(data[:2], "little")
        if not n or len(data) < 2 + n:
            return INVALID, b""
        key, value = data[2 : 2 + n], data[2 + n :]
    else:
        if not 1 <= len(data) <= MAX_KEY:
            return INVALID, b""
        key, value = data, None
    before = _database(path, op)
    mode = "ro" if op == "get" else "rw"
    try:
        uri = path.as_uri() + "?mode=" + mode
        with closing(sqlite3.connect(uri, uri=True, timeout=0.1, isolation_level=None)) as db, db:
            if not os.path.samestat(before, _regular(path)):
                raise PermissionError
            return _transaction(db, op, key, value, capacity, before.st_size == 0)
    except sqlite3.Error as exc:
        # sqlite_errorcode is present starting in Python 3.11.
        code = getattr(exc, "sqlite_errorcode", 0) & 255
        busy = code in (5, 6) or (not code and "locked" in str(exc).lower())
        return (BUSY if busy else IO_ERROR), b""


class _Native:
    """One trusted in-process library. No service-defined loading behavior."""

    def __init__(self, path, digest):
        import ctypes as c

        self._directory = tempfile.TemporaryDirectory(prefix="sweat-provider-")
        self._library = None
        self._call = None
        try:
            # Hash while copying to a private, exclusive staging file. dlopen
            # sees exactly these approved bytes even if the source is replaced.
            suffix = ".dll" if os.name == "nt" else ".so"
            image = Path(self._directory.name) / ("provider" + suffix)
            hashed = hashlib.sha256()
            with _reader(path) as original, image.open("xb") as target:
                left = os.fstat(original.fileno()).st_size
                while left:
                    block = original.read(min(left, 1 << 20))
                    if not block:
                        raise PermissionError
                    hashed.update(block)
                    target.write(block)
                    left -= len(block)
                if original.read(1):
                    raise PermissionError
            if hashed.hexdigest() != digest:
                raise PermissionError
            self._library = c.CDLL(str(image))
            entry = self._library.sweat_service_v1
            byte_ptr = c.POINTER(c.c_uint8)
            u32 = c.c_uint32
            entry.argtypes = (
                c.c_char_p,
                c.c_char_p,
                u32,
                byte_ptr,
                u32,
                byte_ptr,
                u32,
                c.POINTER(u32),
            )
            entry.restype = u32
            self._call = entry
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            if self._library is not None:
                import _ctypes

                handle = self._library._handle
                self._call = self._library = None
                if os.name == "nt":
                    _ctypes.FreeLibrary(handle)
                else:
                    _ctypes.dlclose(handle)
        finally:
            self._directory.cleanup()

    def invoke(self, interface, method, event, data, capacity):
        import ctypes as c

        # Do not expose a pointer to the app's shared memory, even when
        # input and response use the same region in the reactor.
        source = (c.c_uint8 * max(1, len(data))).from_buffer_copy(data or b"\0")
        target = (c.c_uint8 * max(1, capacity))()
        size = c.c_uint32()
        status = self._call(
            interface.encode("ascii"),
            method.encode("ascii"),
            event,
            source,
            len(data),
            target,
            capacity,
            c.byref(size),
        )
        if status:
            return (status if status < len(_STATUS) else PROVIDER_ERROR), b""
        if size.value > capacity:
            return TOO_LARGE, b""
        return OK, c.string_at(target, size.value)


class Providers:
    """An operator's grant table, frozen at construction and reusable by context."""

    def __init__(self, grants):
        check(type(grants) is dict, "expected an object keyed by interface/method")
        self._grants = {}
        for name, spec in grants.items():
            check(type(name) is str and name.count("/") == 1, "expected interface/method")
            interface, method = name.split("/")
            check(_pair(interface, method), "invalid interface/method")
            self._grants[interface, method] = _grant(spec)
        self._lock = threading.RLock()
        self._stack = None
        self._libraries = {}

    @staticmethod
    def describe():
        """Return discovery metadata alone, with no host or grant details."""
        return {
            "grant": "Exact interface/method key. All other pairs are denied.",
            "status": {name: i for i, name in enumerate(_STATUS)},
            "max_bytes": MAX_BYTES,
            "document": {
                "fields": ["op", "path"],
                "ops": list(_OPS["document"]),
                "input": "read empty, create bytes at a fresh name",
            },
            "sqlite": {
                "fields": ["op", "path"],
                "ops": list(_OPS["sqlite"]),
                "input": "get/delete raw key, put u16le key length + key + value",
                "max_key_bytes": MAX_KEY,
            },
            "clock": {"fields": ["op"], "ops": list(_OPS["clock"]), "output": "u64le ns"},
            "native": {
                "fields": ["path", "sha256"],
                "entry": "sweat_service_v1",
                "trust": "exact library digest, full in-process privileges",
            },
        }

    def __enter__(self):
        with self._lock:
            check(self._stack is None, "provider context already active")
            self._stack = ExitStack()
            return self

    def close(self):
        with self._lock:
            stack, self._stack = self._stack, None
            self._libraries.clear()
            if stack is not None:
                stack.close()

    def __exit__(self, *_):
        self.close()

    def call(self, interface, method, event, data, capacity):
        """Return a short unsigned status and bytes, never a partial response."""
        if (
            not _pair(interface, method)
            or type(event) is not int
            or not 0 <= event <= 0xFFFFFFFF
            or type(data) is not bytes
            or type(capacity) is not int
            or capacity < 0
        ):
            return INVALID, b""
        with self._lock:
            spec = self._grants.get((interface, method))
            if spec is None or self._stack is None:
                return DENIED, b""
            if capacity > MAX_BYTES or len(data) > MAX_BYTES:
                return TOO_LARGE, b""
            kind = spec["kind"]
            try:
                if kind == "document":
                    return _document(spec, data, capacity)
                if kind == "sqlite":
                    return _sqlite(spec, data, capacity)
                if kind == "clock":
                    if data:
                        return INVALID, b""
                    if capacity < 8:
                        return TOO_LARGE, b""
                    now = time.time_ns() if spec["op"] == "unix_ns" else time.monotonic_ns()
                    if not 0 <= now < 1 << 64:
                        return IO_ERROR, b""
                    return OK, struct.pack("<Q", now)
                key = spec["path"], spec["sha256"]
                if key not in self._libraries:
                    lib = _Native(*key)
                    self._stack.callback(lib.close)
                    self._libraries[key] = lib
                return self._libraries[key].invoke(interface, method, event, data, capacity)
            except PermissionError:
                return DENIED, b""
            except FileNotFoundError:
                return NOT_FOUND, b""
            except FileExistsError:
                return EXISTS, b""
            except BlockingIOError:
                return BUSY, b""
            except (OSError, ImportError, AttributeError):
                return (PROVIDER_ERROR if kind == "native" else IO_ERROR), b""

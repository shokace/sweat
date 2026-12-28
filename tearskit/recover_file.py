"""Read one unchanged regular file. A recovery operation never opens it for writing."""

import hashlib
import os
import stat
import struct
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

from . import pair_io as io
from .pair_format import MAX_CODE, require

# Only files eligible for native editing need a resident snapshot.
WINDOWS = os.name == "nt"
BLOCK = 1 << 20
MAX_LENGTH = (1 << 63) - 1
PAGE = 64 << 10
MAX_SCAN = 64 << 20


class ScanLimit(Exception):
    """Keep the whole-file binding when the optional metadata budget runs out."""


class Window:
    """Checked, cached reads instead of mapping a possibly changing file into memory."""

    def __init__(self, read, size, base=0):
        self.read = read
        self.size = size
        self.base = base

    def __len__(self):
        return self.size

    def __getitem__(self, key):
        if type(key) is int:
            if not 0 <= key < self.size:
                raise IndexError
            return self.read(self.base + key, 1)[0]
        require(key.step is None, "invalid metadata window")
        start, end, _ = key.indices(self.size)
        return self.read(self.base + start, max(0, end - start))

    def startswith(self, prefix):
        return self[:len(prefix)] == prefix

    def find(self, marker, start, end):
        index = self[start:end].find(marker)
        return -1 if index < 0 else start + index


def unpack_fields(layout, data, offset=0):
    """Unpack a fixed-size metadata record, even across two cached pages."""
    if isinstance(layout, str):
        layout = struct.Struct(layout)
    if isinstance(data, Window):
        return layout.unpack(data[offset:offset + layout.size])
    return layout.unpack_from(data, offset)


def sibling(binary, suffix=None, *, extension=io.MAP_SUFFIX):
    """Derive a plain map name. No record can redirect a reader to another path."""
    name = binary.name
    require(extension in io.MAP_SUFFIXES, "choose .trs or .swt")
    if suffix is None:
        suffix = Path(name).suffix
        if suffix.lower() not in (".exe", ".bin"):
            suffix = ""
    require(
        type(suffix) is str and suffix.lower() in ("", ".exe", ".bin")
        and name.endswith(suffix) and len(name) > len(suffix),
        "invalid binary suffix",
    )
    return io._leaf(binary.with_name(name[:len(name) - len(suffix)] + extension)), suffix


def companion(path, suffix):
    require(
        type(suffix) is str and suffix.lower() in ("", ".exe", ".bin"),
        "invalid binary suffix",
    )
    return io._leaf(path).with_suffix(suffix)


class Source:
    """A checked snapshot for small images or a guarded window on a large file."""

    def __init__(self, path, guard=None, *, cache=None):
        self.path = path
        self.guard = guard
        self.root = path.parent.lstat()
        require(stat.S_ISDIR(self.root.st_mode), "use a direct workspace directory")
        initial = path.lstat()
        io._ordinary(initial)
        self.initial = initial
        self.revision = io._revision(initial)
        self.handle_revision = None if WINDOWS else self.revision
        self.size = initial.st_size
        require(0 <= self.size <= MAX_LENGTH, "unsupported file size")
        self.digest, self.data = self._hash(self.size <= MAX_CODE, cache=cache)
        self._snapshot = self.digest, self.data

    def _check(self, st):
        io._ordinary(st)
        require(
            io._revision(st) == self.revision and st.st_size == self.size,
            "binary changed during recovery",
        )

    def _check_handle(self, st):
        # Windows can report different timestamps and extension-derived execute
        # bits on a path and an open handle. Pin each view separately, and bind
        # both to the same file identity and byte count on every open.
        io._ordinary(st)
        require(os.path.samestat(self.initial, st) and st.st_size == self.size,
                "binary changed during recovery")
        revision = io._revision(st)
        if self.handle_revision is None:
            self.handle_revision = revision
        require(revision == self.handle_revision, "binary changed during recovery")

    def check(self):
        if self.guard is not None:
            self.guard()
        require(os.path.samestat(self.root, self.path.parent.lstat()), "workspace changed")
        self._check(self.path.lstat())

    @contextmanager
    def _open(self):
        self.check()
        fd = os.open(
            self.path,
            os.O_RDONLY | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
        with os.fdopen(fd, "rb") as stream:
            self._check_handle(os.fstat(fd))
            yield stream
            self._check_handle(os.fstat(fd))
        self.check()

    def _hash(self, collect, *, cache=None):
        digest = hashlib.sha256()
        left = self.size
        with self._open() as stream:
            if collect:
                # The resident path is already bounded by MAX_CODE. Read it
                # once, with one extra byte to detect an unexpected extension.
                if self.guard is not None:
                    self.guard()
                data = stream.read(left)
                require(len(data) == left and not stream.read(1), "binary length changed during recovery")
                if cache is not None:
                    return cache._hash_input(data)
                return hashlib.sha256(data).hexdigest(), data
            while left:
                if self.guard is not None:
                    self.guard()
                chunk = stream.read(min(left, BLOCK))
                require(chunk, "binary shortened during recovery")
                digest.update(chunk)
                left -= len(chunk)
            require(not stream.read(1), "binary grew during recovery")
        return digest.hexdigest(), None

    def recheck(self):
        message = "binary content changed"
        require((self.digest, self.data) == self._snapshot, message)
        if self.data is None:
            require(self._hash(False)[0] == self.digest, message)
            return
        # Compare every byte directly to the immutable image hashed on open.
        # Metadata alone is insufficient even for a cache hit.
        with self._open() as stream:
            if self.guard is not None:
                self.guard()
            require(stream.read(self.size) == self.data and not stream.read(1), message)

    @contextmanager
    def metadata(self):
        if self.data is not None:
            yield self.data
            return
        with self._open() as stream:
            cache = OrderedDict()
            remaining = MAX_SCAN

            def read(start, size):
                nonlocal remaining
                if size > 2 << 20:
                    raise ScanLimit
                chunks = []
                while size:
                    page, offset = divmod(start, PAGE)
                    if page not in cache:
                        if remaining < PAGE:
                            raise ScanLimit
                        remaining -= PAGE
                        if self.guard is not None:
                            self.guard()
                        stream.seek(page * PAGE)
                        data = stream.read(PAGE)
                        require(len(data) == min(PAGE, self.size - page * PAGE),
                                "short metadata window")
                        if len(cache) == 16:
                            cache.popitem(last=False)
                        cache[page] = data
                    cache.move_to_end(page)
                    n = min(size, PAGE - offset)
                    chunks.append(cache[page][offset:offset + n])
                    size -= n
                    start += n
                return b"".join(chunks)

            yield Window(read, self.size)

    def __len__(self):
        return self.size

    def __getitem__(self, window):
        # Same bounded slice interface as Pair.binary for context and read.
        require(isinstance(window, slice) and window.step is None, "use a file window")
        start, end, _ = window.indices(self.size)
        require(0 <= end - start <= 4096, "invalid file window")
        if self.data is not None:
            return self.data[start:end]
        with self._open() as stream:
            stream.seek(start)
            data = stream.read(end - start)
            require(len(data) == end - start, "short file window")
            return data

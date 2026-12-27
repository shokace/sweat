"""Operator-pinned CMSIS-SVD lookups and declaration previews for CLI and Code Mode."""

import argparse
import json
import os
import stat
from pathlib import Path

from . import svd, svd_bind
from .model import check

# Leave room for Code Mode to quote wide integers in its 12 KiB model-facing reply.
_PAGE_BYTES = 11 << 10


def _read(file_path):
    """Read one bounded regular file, refusing special files and final symlinks."""
    check(isinstance(file_path, (str, Path)), "expected a local SVD filename")
    path = Path(file_path)
    check(
        not str(path).startswith(("//", "\\\\")) and "://" not in str(file_path),
        "expected a local SVD filename",
    )
    before = path.lstat()
    check(stat.S_ISREG(before.st_mode), "expected a regular SVD file without a symlink")
    check(0 < before.st_size <= svd.MAX_BYTES, "invalid SVD file size")

    def opener(name, flags):
        for flag in ("O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY"):
            flags |= getattr(os, flag, 0)
        return os.open(name, flags)

    def verify(stream):
        current = os.fstat(stream.fileno())
        check(
            stat.S_ISREG(current.st_mode)
            and os.path.samestat(before, current)
            and current.st_size == before.st_size
            and current.st_mtime_ns == before.st_mtime_ns,
            "SVD file changed while opening or reading",
        )

    with open(path, "rb", opener=opener) as stream:
        verify(stream)
        data = stream.read(svd.MAX_BYTES + 1)
        verify(stream)
    check(len(data) == before.st_size, "SVD file changed while reading")
    return data


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _page(result, start):
    """Keep complete records and a resumable cursor even for verbose vendor metadata."""
    for key in ("records", "fields", "enumerations"):
        if key in result:
            rows = result[key]
            result["start"] = start
            # Reserve space for the next cursor before adding rows.
            used = _size({**result, key: [], "next": svd.MAX_ROWS})
            for index, row in enumerate(rows):
                used += _size(row) + 1
                if used > _PAGE_BYTES:
                    check(index > 0, "SVD record exceeds the lookup reply bound")
                    result[key] = rows[:index]
                    result["next"] = start + index
                    break
            break
    return result


class Map:
    """Parse once at host setup. Only the data methods are available to guest requests."""

    def __init__(self, file_path):
        self._source = svd.Svd(_read(file_path))

    def info(self):
        info = self._source.info()
        for key in ("vendor", "version"):
            if len(info[key] or "") > 96:
                info[key] = info[key][:96]
                info.setdefault("truncated", []).append(key)
        return info

    def svd(self, query="", address=None, path=None, value=None, start=0, limit=12):
        check(type(query) is str, "expected a text SVD query")
        check(
            bool(query) + (address is not None) + (path is not None) <= 1,
            "choose one SVD selector from query, address or path",
        )
        check(value is None or path is not None, "SVD value requires an exact path")
        check(
            type(start) is int
            and 0 <= start <= svd.MAX_ROWS
            and type(limit) is int
            and 1 <= limit <= svd.MAX_PAGE,
            "invalid SVD page",
        )
        if path is None:
            result = self._source.find(query, address, limit=limit, start=start)
        elif value is None:
            result = self._source.get(path, limit=limit, start=start)
        else:
            result = self._source.decode(path, value, limit=limit, start=start)
        result["map"] = self.info()
        return _page(result, start)

    def register_plan(self, path, name="module.register", offset=0, target=None):
        # A proposal is indivisible. A field's siblings can invalidate the whole binding.
        return svd_bind.propose(
            self._source, path, name=name, offset=svd._number(offset), target=target
        )


class _Once(argparse.Action):
    """Disallow a second option silently replacing the first selector or value."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "may be supplied only once")
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


def options(sub):
    q = sub.add_parser(
        "svd",
        help="inspect one local CMSIS-SVD map without device access",
        description="Inspect vendor register metadata or preview a complete SWT5 register declaration.",
        allow_abbrev=False,
    )
    q.add_argument("file", metavar="FILE", help="local CMSIS-SVD XML file, up to 8 MiB")
    select = q.add_mutually_exclusive_group()
    select.add_argument("--query", action=_Once, help="search names, descriptions and effects")
    select.add_argument("--address", action=_Once, help="find registers at an unsigned address")
    select.add_argument("--path", action=_Once, help="exact register or field path")
    action = q.add_mutually_exclusive_group()
    action.add_argument("--value", action=_Once, help="decode a whole register word at --path")
    action.add_argument(
        "--plan", nargs=0, action=_Once, help="preview a register binding for --path"
    )
    q.add_argument("--name", action=_Once, help="--plan destination, default module.register")
    q.add_argument("--offset", action=_Once, help="--plan private shadow byte offset, default 0")
    q.add_argument("--target", action=_Once, help="--plan optional freestanding ISA check")
    q.add_argument("--start", action=_Once, type=int, help="lookup page start, default 0")
    q.add_argument("--limit", action=_Once, type=int, help="lookup page size, 1–64, default 12")


def execute(a):
    if a.plan:
        check(a.path, "--plan requires --path")
        check(a.start is None and a.limit is None, "--plan always returns the complete register")
        return Map(a.file).register_plan(
            a.path,
            name="module.register" if a.name is None else a.name,
            offset=0 if a.offset is None else a.offset,
            target=a.target,
        )
    check(
        a.name is None and a.offset is None and a.target is None,
        "--name, --offset and --target require --plan",
    )
    check(a.value is None or a.path, "--value requires --path")
    return Map(a.file).svd(
        query=a.query or "",
        address=a.address,
        path=a.path,
        value=a.value,
        start=0 if a.start is None else a.start,
        limit=12 if a.limit is None else a.limit,
    )

"""Guarded equal-width changes to a new, independently mapped file.

A preview hashes and inspects a virtual read-only view. Only an approved
save creates the destination. The old pair is never opened for writing.
"""

import hashlib
import os
import re
import stat
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from . import pair_format as fmt, pair_io as io, recover_record
from .pair_format import require
from .pair_workspace import leaf
from .recover_file import BLOCK, Window, companion, sibling


def literal(value):
    require(type(value) is str and len(value) <= 8192 and re.fullmatch(r"(?:[0-9a-fA-F]{2})+", value),
            "supply 1..4096 bytes of literal hex")
    return bytes.fromhex(value)


class Overlay:
    """Source with a small ordered set of substitutions at file offsets."""

    def __init__(self, source, replacements):
        self.source = source
        self.size = source.size
        self.replacements = replacements
        self.digest = self._stream(None)

    def _apply(self, start, data):
        out = None
        for offset, replacement in self.replacements:
            left = max(offset, start)
            right = min(offset + len(replacement), start + len(data))
            if left < right:
                if out is None:
                    out = bytearray(data)
                out[left - start:right - start] = replacement[left - offset:right - offset]
        return data if out is None else bytes(out)

    def _stream(self, output):
        before = hashlib.sha256()
        after = hashlib.sha256()
        with self.source._open() as stream:
            for start in range(0, self.size, BLOCK):
                if self.source.guard:
                    self.source.guard()
                size = min(self.size - start, BLOCK)
                data = stream.read(size)
                require(len(data) == size, "source shortened")
                before.update(data)
                chunk = self._apply(start, data)
                after.update(chunk)
                if output is not None:
                    output.write(chunk)
            require(not stream.read(1), "source grew")
        require(before.hexdigest() == self.source.digest, "source changed")
        return after.hexdigest()

    def write_to(self, output):
        require(self._stream(output) == self.digest, "copy differs from preview")

    @contextmanager
    def metadata(self):
        with self.source.metadata() as original:
            if isinstance(original, bytes):
                yield self._apply(0, original)
            else:
                def read(start, size):
                    return self._apply(start, original[start:start + size])
                yield Window(read, self.size)


@dataclass(frozen=True)
class Copy:
    original: recover_record.Record
    source_map: Path
    path: Path
    data: object
    sidecar: bytes
    changed: int
    labels: list
    recover_source: bool = False
    review: tuple = ()
    digest: str = ""
    cache: object = None

    @property
    def destination(self):
        return companion(self.path, self.original._facts["suffix"])

    @cached_property
    def artifact(self):
        return fmt.sha(self.sidecar)

    @cached_property
    def binary_sha256(self):
        if self.digest:
            return self.digest
        return fmt.sha(self.data) if isinstance(self.data, bytes) else self.data.digest

    def report(self):
        report = dict(source=self.source_map.name, source_artifact=self.original.artifact,
                    source_sha256=self.original.binary.digest, binary=self.destination.name,
                    map=self.path.name, binary_sha256=self.binary_sha256, artifact=self.artifact,
                    format="SWTR1", binary_bytes=self.original.length, changed_bytes=self.changed,
                    labels=self.labels, executed=False)
        if self.recover_source:
            report["recover_source"] = self.original.info()
        if self.review:
            report["replacements"] = list(self.review)
        return report

    def guard(self, *, installed=False):
        self.original.binary.recheck()
        io.check_map_slot(self.path)
        if self.recover_source:
            io.check_map_slot(self.source_map)
        if self.recover_source and not installed:
            require(not io._exists(self.source_map), "source map already exists")
        else:
            require(io.read(self.source_map, fmt.MAX_MAP) == self.original.sidecar, "source map changed")

    def save(self, base, reviewed):
        require(self.artifact == reviewed and base == self.original.artifact, "review the copy preview")
        out, src = self.destination, self.original.binary.path
        tx = io._Publication(self.path)
        self.guard()
        execute = bool(src.lstat().st_mode & stat.S_IXUSR) and os.access(src, os.X_OK)
        # One rollback journal covers every new file. Take both per-map locks
        # for combined recovery and copy, without ever staging the input binary.
        lock = io._Publication(self.source_map) if self.recover_source else nullcontext()
        with lock as source_lock, tx:
            staged, _ = tx.stage("app", out, self.data, None, execute)
            meta, _ = tx.stage("map", self.path, self.sidecar, None)
            io._keep_origin(src, staged)
            if source_lock:
                recovered, _ = tx.stage("source", self.source_map, self.original.sidecar, None)
                io._keep_origin(src, recovered, meta)
                io._unchanged(recovered, self.original.sidecar, tx.pin(recovered))
            else:
                io._keep_origin(self.source_map, meta)
            for pending, data in ((staged, self.data), (meta, self.sidecar)):
                st = tx.pin(pending)
                io._unchanged(pending, data, st)
            self.guard()
            tx.owned()
            require(not io._exists(out) and not io._exists(self.path), "destination already exists")
            if source_lock:
                source_lock.owned()
                tx.install(self.source_map, None)
            tx.install(out, None)
            tx.install(self.path, None)
            require(io.load(self.path, observations=True, cache=self.cache).artifact == reviewed,
                    "copy changed")
            self.guard(installed=True)
            if source_lock:
                source_lock.owned()
            tx.owned()


def inputs(request, source, base, *, recover=False, binary_sha256=None):
    path = request.api.root / leaf(request.file)
    original = request.api.root / leaf(source)
    io.check_map_slot(path)
    require(path != original and not io._exists(path), "use a fresh destination")
    if recover:
        from . import pair_recover

        proposal = pair_recover.preview(
            original.with_suffix(""), binary_sha256, destination=original,
            guard=request.guard, cache=request.api.cache,
        )
        require(proposal.method == "observed", "use the separate SWT6 recovery workflow")
        p = proposal.mapped
        require(base == p.artifact or (base is None and not request.commit),
                "supply the reviewed source map artifact")
        require(not request.commit or binary_sha256 == p.binary.digest,
                "supply the reviewed source binary SHA-256")
    else:
        require(binary_sha256 is None, "supply binary_sha256 only for combined recovery")
        raw = io.read(original, fmt.MAX_MAP)
        require(fmt.sha(raw) == base, "unexpected source artifact")
        require(raw.startswith(recover_record.MAGIC), "use variant and edit for an SWT6 pair")
        p = recover_record.load(original, raw, request.guard, cache=request.api.cache, input_snapshot=True)
    dest = companion(path, p._facts["suffix"])
    require(sibling(dest, extension=path.suffix)[0] == path and not io._exists(dest),
            "use a fresh matching binary name")
    mode = p.binary.path.lstat().st_mode
    require(not mode & (stat.S_ISUID | stat.S_ISGID), "privileged files are not supported")
    if hasattr(os, "listxattr"):
        require("security.capability" not in os.listxattr(p.binary.path, follow_symlinks=False),
                "privileged files are not supported")
    return original, path, p


def preview(request, source, base, changes):
    original, path, p = inputs(request, source, base)
    require(fmt.seq(changes, 16, "changes"), "supply at least one change")
    replacements, labels = [], []
    end = total = changed = 0
    for change in changes:
        fields = ("name", "offset", "expect", "hex")
        fmt.keys(change, fields, fields)
        offset = fmt.number(change["offset"], p.length, "use ordered disjoint file offsets", end)
        before, after = literal(change["expect"]), literal(change["hex"])
        end = offset + len(before)
        total += len(before)
        require(len(before) == len(after) and end <= p.length and total <= 32768,
                "use equal lengths within the file, up to 32768 bytes total")
        require(before == p.binary[offset:end], "expected bytes do not match")
        require(before != after, "range is unchanged")
        changed += sum(a != b for a, b in zip(before, after))
        replacements.append((offset, after))
        labels.append(dict(name=change["name"], kind="data", offset=offset, size=len(before),
                           note=f"Edited bytes from map {base}.", links=[]))

    # A header or a name can change. Observe the new bytes independently.
    # Never transplant descriptions from a different digest.
    data = Overlay(p.binary, replacements)
    result = recover_record.create(data, p.values["suffix"], cache=request.api.cache)
    sidecar = recover_record._encode(dict(result.values, annotations=labels))
    p.binary.check()
    return Copy(p, original, path, data, sidecar, changed, labels)

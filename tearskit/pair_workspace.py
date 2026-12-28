"""Confinement and per-connection transactions for a selected SWT6 workspace."""

import os
import re
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from . import mcp_stdio, pair, pair_io
from .direct import check

MAX_DRAFTS = 4
MAX_STAGED = 64 << 20
DRAFT_SECONDS = 900
REQUEST_SECONDS = 30
MAX_FILES = 50_000
DIGEST = re.compile("[0-9a-f]{64}")
FILENAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .-]*\.swt")
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("LPT", "COM") for i in range(10)}


def leaf(name):
    check(
        type(name) is str
        and len(name) <= 128
        and FILENAME.fullmatch(name)
        and ".." not in name
        and not name[:-4].endswith((" ", "."))
        and not name[:-4].lower().endswith(".swt")
        and name.split(".")[0].rstrip().upper() not in RESERVED,
        "use one plain ASCII .swt filename in this workspace",
    )
    return name


def ordinary(st):
    check(
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "expected a single-link regular file",
    )


def bounded(value, low, high, field):
    check(type(value) is int and low <= value <= high, f"use {field} in {low}..{high}")
    return value


def query_text(query):
    check(type(query) is str and len(query) <= 256, "query must be short text")
    return query.casefold()


@dataclass(frozen=True)
class Draft:
    """Only immutable bytes and the original file identities cross requests."""

    file: str
    artifact: str
    source: tuple
    image: tuple
    spec: dict
    chunks: bytes
    expires: float

    def size(self):
        return (
            sum(map(len, self.image))
            + len(self.chunks)
            + len(mcp_stdio._compact(self.spec).encode())
        )


class Workspace:
    def __init__(self, root, write=False):
        self.root = Path(root).expanduser().resolve(strict=True)
        self.identity = self.root.stat()
        check(stat.S_ISDIR(self.identity.st_mode), "expected an existing workspace")
        self.write = write
        self.drafts = {}
        # Opt in only when an MCP connection will reuse verified observations.
        self.cache = None

    def check_root(self):
        st = self.root.lstat()
        check(
            stat.S_ISDIR(st.st_mode) and os.path.samestat(st, self.identity),
            "workspace was replaced",
        )

    def load(self, name, missing=False, *, observation_guard=None):
        self.check_root()
        path = self.root / leaf(name)
        try:
            ordinary(path.lstat())
        except FileNotFoundError:
            if missing:
                return None
            raise ValueError("no such map in this workspace") from None
        # The pair reader also checks both siblings and the embedded identity.
        return pair_io.load(path, observations=observation_guard is not None,
                            guard=observation_guard, cache=self.cache)

    def expire(self):
        now = time.monotonic()
        for token in list(self.drafts):
            if self.drafts[token].expires <= now:
                del self.drafts[token]

    def stage(self, previous, draft):
        self.expire()
        check(not previous or previous in self.drafts, "expired draft")
        others = [v for k, v in self.drafts.items() if k != previous]
        check(
            len(others) < MAX_DRAFTS and draft.size() + sum(d.size() for d in others) <= MAX_STAGED,
            "draft storage full, finish or discard an earlier preview",
        )
        token = secrets.token_hex(16)
        self.drafts[token] = draft
        self.drafts.pop(previous, None)
        return token


class Transaction:
    """Validate publication authority separately from data operations."""

    def __init__(self, api, arguments):
        self.api = api
        self.deadline = time.monotonic() + REQUEST_SECONDS
        self.guard()
        self.file = leaf(arguments["file"]) if "file" in arguments else None
        self.commit = arguments.get("commit")
        if "commit" in arguments:
            check(
                api.write,
                "preview only, start the server with --write to allow commits",
            )
            check(
                self.file
                and type(self.commit) is str
                and (self.commit == "new" or DIGEST.fullmatch(self.commit)),
                "commit requires file and either new or the original artifact SHA-256",
            )
        self.token = arguments.get("draft")
        self.staging = arguments.get("stage", False)
        check(type(self.staging) is bool, "stage must be a boolean")
        if self.staging:
            check(self.file and not self.commit, "stage requires file without commit")
        self.prior = None
        if "draft" in arguments:
            check(
                type(self.token) is str and self.token in api.drafts,
                "unknown or expired draft",
            )
            self.prior = api.drafts[self.token]
            check(self.file == self.prior.file, "draft belongs to another file")
        self.original = self.current = None
        self.artifact = "new"
        self.source = ()
        self.pending_spec = None
        self.chunks = bytearray()

    def guard(self):
        check(not mcp_stdio.cancelled(), "request cancelled")
        check(time.monotonic() < self.deadline, "request deadline exceeded")
        self.api.check_root()

    def check_source(self):
        if self.source:
            name, digest = self.source
            p = self.api.load(name)
            check(p.artifact == digest, "stale source artifact, inspect both siblings again")
            return p

    def publication_guard(self):
        self.guard()
        self.check_source()
        self.guard()

    def open(self):
        if not self.file:
            return
        self.original = self.current = self.api.load(
            self.file, missing=True, observation_guard=self.guard
        )
        if self.original is not None:
            self.artifact = self.original.artifact
            if not isinstance(self.original, pair.Pair):
                check(not self.staging and not self.prior,
                      "descriptive maps do not support retained drafts")
        check(
            not self.commit or self.commit == self.artifact,
            "stale artifact or wrong destination",
        )
        if self.prior:
            check(
                self.prior.artifact == self.artifact,
                "stale draft, reopen the saved pair",
            )
            self.source = self.prior.source
            self.check_source()
            if self.prior.image:
                self.current = pair.parse(*self.prior.image)
            else:
                self.pending_spec = self.prior.spec
                self.chunks.extend(self.prior.chunks)

    def discard(self):
        check(
            self.token and not self.commit and not self.staging,
            "discard needs only file and draft",
        )
        del self.api.drafts[self.token]
        return {"status": "discarded"}

    def complete(self, result):
        """Called only after validating output size and finishing all operations."""
        self.guard()
        p = self.current
        partial = self.pending_spec is not None
        changed = partial or (p is not None and p.artifact != self.artifact)
        observed = p is not None and not isinstance(p, pair.Pair)
        if observed:
            p.binary.check()
        response = {"result": result, "status": "preview" if changed else "read"}
        if self.file:
            response["artifact"] = self.artifact
        if self.commit:
            check(changed, "nothing to commit")
            check(not partial, "finish the byte upload before committing")
            response.update(
                status="saved", artifact=p.artifact, binary_sha256=p.info()["binary_sha256"]
            )
            self.publication_guard()
            if observed:
                pair_io.publish_map(self.api.root / self.file, p.sidecar,
                                    p.binary.recheck, previous=self.original.sidecar)
            else:
                pair.publish(self.api.root / self.file, p, self.commit, guard=self.publication_guard)
            self.api.drafts.pop(self.token, None)
        elif self.staging or self.token:
            check(changed, "no changes to stage")
            self.publication_guard()
            next_draft = Draft(
                self.file,
                self.artifact,
                self.source,
                () if partial else (p.binary, p.sidecar),
                self.pending_spec,
                bytes(self.chunks),
                time.monotonic() + DRAFT_SECONDS,
            )
            response["draft"] = self.api.stage(self.token, next_draft)
        else:
            check(not partial, "finish the byte upload or retain it with stage=true")
        if changed and not partial and not self.commit:
            response["preview"] = p.artifact
        if self.source and p is not None and p.spec["origin"]:
            response["origin"] = p.spec["origin"]
        return response

    def files(self, query="", limit=64, start=0):
        q = query_text(query)
        bounded(limit, 1, 128, "limit")
        bounded(start, 0, MAX_FILES, "start")
        if not hasattr(self, "_files"):
            names = []
            with os.scandir(self.api.root) as items:
                for i, item in enumerate(items):
                    check(i < MAX_FILES, "select a smaller workspace")
                    if not i % 256:
                        self.guard()
                    try:
                        leaf(item.name)
                        # DirEntry.stat reports zero links on Windows.
                        ordinary(os.stat(item.path, follow_symlinks=False))
                    except (OSError, ValueError):
                        continue
                    names.append(item.name)
            self._files = sorted(names)
        return [v for v in self._files if q in v.casefold()][start : start + limit]

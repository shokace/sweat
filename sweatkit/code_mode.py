"""Two local MCP tools. Only the transaction host can write a program.

Data batches and ephemeral Monty sessions call the same listed data methods.
No raw file handles, object capabilities, mounts or os callbacks cross the boundary.
"""

import json
import math
import os
import re
import stat
import subprocess as sp
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from . import (
    direct,
    hardware,
    images,
    mcp_catalog,
    mcp_env,
    mcp_stdio,
    model,
    modules,
    translate,
    wire,
)
from .mcp_binary import Draft, bounded, text
from .mcp_catalog import MAX_CODE
from .mcp_graph import GraphSession
from .model import check

MAX_RETURN = 12 << 10
FILENAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .-]*\.swt(?:\.exe)?", re.I | re.ASCII)
RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{n}{i}" for n in ("LPT", "COM") for i in range(10)
}
LIMITS = dict(
    max_memory=16 << 20,
    max_feed_duration_secs=1.5,
    max_turn_duration_secs=1.0,
    max_suspensions=1024,
    max_recursion_depth=96,
    max_total_sleep_secs=0,
)


def clean(value, limit, *, final=False):
    """Check types and cumulative size before the response can authorize a write.

    Avoid building a giant JSON string for repeated references or nested output.
    Convert wide integers only at the model-facing boundary.
    """
    left = limit

    def normalize(v, depth):
        nonlocal left
        left -= 1
        check(left >= 0 and depth < 32, "value too large or deeply nested")
        if type(v) is str:
            left -= len(v.encode("utf-8"))
            check(left >= 0, "value too large, return only the selected fields")
            return v
        if type(v) is int:
            check(v.bit_length() <= 256, "integer too large")
            return str(v) if final and abs(v) >= 1 << 53 else v
        if type(v) is float:
            check(math.isfinite(v), "non-finite result")
            return v
        if type(v) is bool or v is None:
            return v
        if type(v) in (list, tuple):
            check(len(v) <= left, "array too large")
            return [normalize(item, depth + 1) for item in v]
        if type(v) is dict:
            check(
                len(v) <= left and all(type(k) is str for k in v),
                "use JSON objects with string keys",
            )
            return {normalize(k, depth + 1): normalize(item, depth + 1) for k, item in v.items()}
        raise ValueError("use only JSON data, encode bytes as hex")

    out = normalize(value, 0)
    size = len(json.dumps(out, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())
    check(size <= limit, "response too large, filter or summarize in the sandbox")
    return out, size


def leaf(name):
    check(
        type(name) is str
        and len(name) <= 128
        and FILENAME.fullmatch(name)
        and ".." not in name
        and name.split(".")[0].rstrip().upper() not in RESERVED,
        "use a plain ASCII .swt filename in this workspace",
    )
    return name


def ordinary(st):
    check(
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "expected a single-link regular .swt file",
    )
    check(st.st_size <= images.MAX_FILE, "program too large")


class Request:
    def __init__(self, api):
        self.api = api
        self.end = time.monotonic() + 15
        self.calls = 512
        self.transfer = 4 << 20
        self.remaining = 32 << 20
        self.visits = 4_000_000
        self.failure = None
        self.draft = None
        self.file = None
        self.artifact = None
        self.filenames = None
        self.bridge = None

    def guard(self):
        check(not self.failure, self.failure or "request failed")
        check(not mcp_stdio.cancelled(), "request cancelled")
        check(time.monotonic() < self.end, "request deadline exceeded")
        self.api.check_root()

    def work(self, count):
        self.guard()
        self.visits -= count
        check(self.visits >= 0, "record work budget exceeded, batch edits or narrow the request")

    def path(self, name):
        return self.api.root / leaf(name)

    def read(self, name, *, missing=False):
        path = self.path(name)
        self.guard()
        try:
            if os.name == "nt":
                ordinary(path.lstat())
                fd = os.open(path, os.O_RDONLY | os.O_BINARY)
            else:
                root = os.open(self.api.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    self.api.check_root(os.fstat(root))
                    ordinary(os.stat(name, dir_fd=root, follow_symlinks=False))
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
                finally:
                    os.close(root)
        except FileNotFoundError:
            if missing:
                return None
            raise ValueError("no such Sweat file") from None
        with os.fdopen(fd, "rb") as f:
            ordinary(os.fstat(f.fileno()))
            raw = f.read(min(images.MAX_FILE, self.remaining) + 1)
        self.remaining -= len(raw)
        check(len(raw) <= images.MAX_FILE and self.remaining >= 0, "workspace read budget exceeded")
        return raw

    def files(self, query="", limit=64, start=0):
        q = text(query).casefold()
        bounded(limit, 1, 512)
        bounded(start, 0, 50000)
        if self.filenames is None:
            names = []
            with os.scandir(self.api.root) as items:
                for i, item in enumerate(items):
                    check(i < 50000, "select a smaller workspace")
                    try:
                        leaf(item.name)
                        # Windows DirEntry.stat reports zero links even for regular files.
                        ordinary(os.stat(item.path, follow_symlinks=False))
                    except (OSError, ValueError):
                        continue
                    names.append(item.name)
            self.filenames = sorted(names)
        return [v for v in self.filenames if q in v.casefold()][start : start + limit]

    def hardware(self):
        return self.api.hw

    def select(self, name, commit):
        self.file = leaf(name)
        raw = self.read(name, missing=True)
        self.artifact = images.digest(raw) if raw is not None else None
        if commit is not None:
            check(
                commit == (self.artifact or "new"),
                "stale artifact or wrong destination, inspect again",
            )
        if (
            raw is not None
            and model.MAGIC in raw
            and (modules.MAGIC not in raw or raw.index(model.MAGIC) < raw.index(modules.MAGIC))
        ):
            self.draft = GraphSession(raw)
        else:
            self.draft = Draft(self, self.api.hw, raw)

    def operation(self, name, args, kw):
        if name == "files":
            return self.files(*args, **kw)
        if name == "hardware":
            return self.hardware(*args, **kw)
        if name == "devices":
            from .peripherals import probe

            return probe(*args, **kw)
        if name == "profile":
            from . import target_profile

            return target_profile.inspect(*args, **kw)
        if name in ("platforms", "platform"):
            from . import platforms

            method = platforms.catalog if name == "platforms" else platforms.describe
            return method(*args, **kw)
        if name in ("svd", "register_plan"):
            check(
                self.api.register_map is not None, "start Sweat with --svd FILE to pin a device map"
            )
            return getattr(self.api.register_map, name)(*args, **kw)
        if name in ("describe", "pack", "unpack"):
            return getattr(wire, name)(*args, **kw)
        check(self.draft is not None, "supply file outside the plan")
        if name == "init":
            check(
                isinstance(self.draft, Draft) and self.draft.index is None,
                "select a fresh file for sw.init()",
            )
            self.draft = GraphSession(None)
            self.bridge = None
            return self.draft.init(*args, target=self.api.hw["target"], **kw)
        if name in mcp_catalog.BRIDGE:
            if self.bridge is None:
                self.bridge = translate.Bridge(self)
            return getattr(self.bridge, name)(*args, **kw)
        supported = (
            mcp_catalog.GRAPH if isinstance(self.draft, GraphSession) else mcp_catalog.ALLOWED
        )
        check(name in supported, "method unavailable for this format, use search")
        return getattr(self.draft, name)(*args, **kw)

    def bind(self, name):
        def invoke(*args, **kw):
            try:
                self.guard()
                self.calls -= 1
                check(self.calls >= 0, "host call budget exceeded, use sw.edit with a batch")
                _, size = clean([args, kw], min(self.transfer, 1 << 20))
                self.transfer -= size
                result = self.operation(name, args, kw)
                value, size = clean(result, min(self.transfer, 1 << 20))
                self.transfer -= size
                return value
            except Exception as exc:
                # A guest catching an exception cannot revive a failed transaction.
                if not self.failure:
                    self.failure = safe_error(exc)
                raise ValueError(self.failure) from None

        return invoke

    def finish(self, value, commit):
        self.guard()
        result, _ = clean(value, MAX_RETURN, final=True)
        changed = self.draft is not None and self.draft.changed()
        response = dict(result=result, status="preview" if changed else "read")
        if self.artifact:
            response["artifact"] = self.artifact
        if changed:
            self.draft.validate()
        if commit is not None:
            check(changed, "nothing to commit")
            self.draft.verify()
            self.guard()
            receipt = self.draft.publish(self.path(self.file), self.api.hw, self.guard)
            response.update(
                status="saved",
                artifact=receipt["artifact"],
                revision=receipt["revision"],
                bytes=receipt["bytes"],
            )
        return response


def safe_error(exc):
    if isinstance(exc, (ValueError, TypeError, KeyError, IndexError, OverflowError)):
        message = str(exc).replace("\x00", "")[:512]
        # Never disclose paths from the host's history or writer locks.
        if not any(k in message for k in ("/", "\\", ":~")):
            return message or "invalid operation"
    if isinstance(exc, (OSError, sp.SubprocessError)):
        return "workspace, signing or environment operation failed"
    return "invalid or unsupported Sweat request"


class API:
    def __init__(
        self, root, write=False, *, direct_only=False, device=None, io_once=None, svd=None
    ):
        self.root = Path(root).resolve(strict=True)
        self.write = write
        self.direct_only = direct_only
        check(device is None or device in modules.DEVICES, "unsupported device ISA")
        self.device = device
        self.register_map = None
        if svd is not None:
            from .register_maps import Map

            self.register_map = Map(svd)
        self.io_once = io_once
        self.io_used = False
        if io_once is not None:
            check(
                direct_only
                and not write
                and device is None
                and type(io_once) is str
                and re.fullmatch("[0-9a-f]{64}", io_once),
                "use one exact hardware receipt with a data-only server",
            )
        self.identity = self.root.stat()
        check(stat.S_ISDIR(self.identity.st_mode), "expected an existing workspace")
        self.stack = ExitStack()
        self.pool = None
        self._hw = None

    @property
    def hw(self):
        if self._hw is None:
            self._hw = hardware.probe()
        return self._hw

    def check_root(self, st=None):
        info = st if st is not None else self.root.lstat()
        check(
            stat.S_ISDIR(info.st_mode) and os.path.samestat(info, self.identity),
            "workspace was replaced",
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self.stack.close()
        self.pool = None

    def tools(self):
        return mcp_catalog.tools(self.write, self.direct_only, io_once=self.io_once is not None)

    def _apply_io(self, r, options):
        # A physical action can never be combined with a failed save, a guest
        # expression or a second call. Consume the operator's grant before I/O.
        from .device import Binding

        check(self.io_once is not None and not self.io_used, "no unused operator authorization")
        check(
            isinstance(r.draft, Draft) and r.draft.old and type(options) is dict,
            "select a saved SWT5 file and supply binding options",
        )
        job = Binding(r.draft.old, **options)
        check(job.receipt == self.io_once, "hardware receipt mismatch")
        r.guard()
        self.io_used = True
        result = job.apply(self.io_once, limit=4, guard=r.guard)
        # The receipt binds paths, wiring and input. Keep the constrained trace
        # without repeating potentially long port names in the response.
        return dict(
            status="applied",
            artifact=r.artifact,
            receipt=job.receipt,
            result=clean(result["execution"], MAX_RETURN, final=True)[0],
        )

    def _run(self, code, request=None, inputs=None):
        check(
            type(code) is str and code.strip() and len(code.encode()) <= MAX_CODE,
            "provide 1..16384 bytes of Python",
        )
        if self.pool is None:
            check(mcp_env.ready(), "run sweat mcp --setup to install the sandbox")
        import pydantic_monty as m

        if self.pool is None:
            self.pool = self.stack.enter_context(
                m.Monty(
                    binary_path=str(mcp_env.executable(Path(sys.prefix), "monty")),
                    min_processes=1,
                    max_processes=1,
                    request_timeout=5.0,
                    checkout_timeout=5.0,
                )
            )
        bindings = {}
        if request is not None:
            methods = mcp_catalog.ALLOWED | mcp_catalog.GRAPH
            bindings["sweat"] = m.ExternalModule({k: request.bind(k) for k in methods})
            code = "import sweat as sw\n" + code
        try:
            with self.pool.checkout(limits=LIMITS, external_modules=bindings) as session:
                return session.feed_run(code, inputs=inputs, print_callback=lambda *_: None)
        except Exception as exc:
            if request and request.failure:
                raise ValueError(request.failure) from None
            if type(exc).__module__.startswith("pydantic_monty"):
                raise ValueError(str(exc)[:512]) from None
            raise ValueError("sandbox failed or exceeded its limits") from None

    def call(self, name, arguments):
        try:
            check(type(arguments) is dict, "tool arguments must be an object")
            check(
                not self.direct_only or "code" not in arguments,
                "data-only server, use query or ops",
            )
            if name == "search":
                if "code" in arguments:
                    check(set(arguments) == {"code"}, "use either code or query to search")
                    value = self._run(arguments["code"], inputs={"catalog": mcp_catalog.catalog()})
                    return dict(result=clean(value, MAX_RETURN, final=True)[0])
                check(set(arguments) <= {"query", "start", "limit"}, "use query, start and limit")
                return mcp_catalog.search(
                    arguments.get("query", ""),
                    arguments.get("start", 0),
                    arguments.get("limit", 12),
                )
            check(
                name == "execute"
                and ("code" in arguments) != ("ops" in arguments)
                and set(arguments) <= {"code", "ops", "file", "commit"},
                "execute expects ops or code with optional file and commit",
            )
            commit = arguments.get("commit")
            if "commit" in arguments:
                check(self.write, "server is preview only, restart with --write to allow commits")
                check(
                    "file" in arguments
                    and type(commit) is str
                    and re.fullmatch("new|[0-9a-f]{64}", commit),
                    "commit needs file and either new or the last artifact digest",
                )
            r = Request(self)
            if "file" in arguments:
                r.select(arguments["file"], commit)
            if "ops" in arguments:
                ops, _ = clean(arguments["ops"], direct.MAX_BATCH)
                if (
                    type(ops) is list
                    and len(ops) == 1
                    and type(ops[0]) is list
                    and len(ops[0]) == 2
                    and ops[0][0] == "apply_io"
                ):
                    return self._apply_io(r, ops[0][1])
                value = direct.run(r, ops, mcp_catalog.ALLOWED | mcp_catalog.GRAPH)
            else:
                value = self._run(arguments["code"], request=r)
            return r.finish(value, commit)
        except (KeyboardInterrupt, SystemExit):
            raise
        except ValueError as exc:
            message = (
                str(exc).replace(str(self.root), "<workspace>").replace(str(Path.home()), "<home>")
            )
            raise ValueError(message[:512]) from None
        except Exception as exc:
            raise ValueError(safe_error(exc)) from None

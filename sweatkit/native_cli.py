"""CLI routes shared with the SWT4 editor. JSON is a transaction, never a project file."""

import dataclasses
import json
import secrets
import sys
from pathlib import Path

from . import author, history, native, runtime
from .hardware import probe
from .images import readfile
from .modules import (
    FIELDS,
    MAX_DOCUMENT,
    MAX_SPAN,
    PLATFORMS,
    Index,
    Item,
    check,
    number,
)
from .sim import simulate
from .starters import TEMPLATES, starter

COMMANDS = (
    "new",
    "context",
    "edit",
    "bits",
    "link",
    "simulate",
    "test",
    "export",
    "serve",
    "layout",
    "disasm",
    "request",
)
TARGET_CHOICES = (*PLATFORMS, native.PORTABLE)


def options(sub):
    q = sub.add_parser("templates", help="list editable starting points")
    for cmd, help_text in zip(
        COMMANDS,
        (
            "write a new native .swt module program",
            "look up a module, instruction, caller, or file offset",
            "apply an atomic module transaction from stdin",
            "set a named bit range in one operand",
            "import a module and its dependencies from another .swt",
            "trace native records in a bounded simulator",
            "verify embedded cases against native execution",
            "write a freestanding binary, linkable object or portable file",
            "run a local packet, HTTP or WebSocket service",
            "pack or inspect a memory window by field name",
            "read the instruction map and native bytes",
            "send a local service request and process its response",
        ),
    ):
        q = sub.add_parser(cmd, help=help_text)
        q.add_argument("file", type=Path)
        if cmd in ("new", "export"):
            q.add_argument("--target", choices=TARGET_CHOICES)
        if cmd == "new":
            q.add_argument("--template", choices=TEMPLATES, default="blank")
            q.add_argument("--bits", type=int, choices=(32, 64))
            q.add_argument("--stdin", action="store_true", help="read initial edit transaction")
        if cmd in ("context", "disasm"):
            q.add_argument("name", nargs="?")
            for key in ("pc", "offset"):
                q.add_argument("--" + key, type=lambda v: int(v, 0))
            q.add_argument("--search")
            q.add_argument("--depth", type=int, default=1)
            q.add_argument("--limit", type=int, default=32)
            q.add_argument("--start", type=int, default=0)
        if cmd in ("edit", "bits", "link"):
            q.add_argument("--base", required=True)
            q.add_argument("--artifact")
            q.add_argument("--dry-run", action="store_true")
            q.add_argument(
                "--test",
                action="store_true",
                help="require all case records to pass prior to saving",
            )
        if cmd == "edit":
            q.add_argument("--json", help="short inline transaction instead of stdin")
            q.add_argument(
                "--binary",
                action="store_true",
                help="replace all items with the raw records from stdin",
            )
        if cmd == "link":
            q.add_argument("library", type=Path)
            q.add_argument("module")
            q.add_argument("--as", dest="alias")
        if cmd == "bits":
            q.add_argument("name")
            q.add_argument("bit", type=int)
            q.add_argument("value", type=number)
            q.add_argument("--width", type=int, default=1)
            q.add_argument("--arg")
        if cmd in ("simulate", "layout", "request"):
            fmt = q.add_mutually_exclusive_group()
            fmt.add_argument("--hex", help="input window as hex bytes")
            fmt.add_argument("--stdin", action="store_true", help="read binary input")
        if cmd == "simulate":
            q.add_argument("a", type=number, nargs="?", default=0)
            q.add_argument("b", type=number, nargs="?", default=0)
            q.add_argument("--steps", type=int, default=1000000)
            q.add_argument("--trace", type=int, default=0)
            q.add_argument("--function")
        if cmd == "layout":
            q.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
            q.add_argument("--raw", action="store_true")
        if cmd == "serve":
            q.add_argument("--protocol", choices=("udp", "tcp", "http", "ws"), default="http")
            q.add_argument("--port", type=int, default=0)
            q.add_argument(
                "--limit",
                type=int,
                default=0,
                help="stop after N messages (zero until interrupted)",
            )
            q.add_argument(
                "--panel",
                action="store_true",
                help="show a native panel through the local HTTP adapter",
            )
            q.add_argument(
                "--stateful",
                action="store_true",
                help="retain the memory window and pass one word and message length as arguments",
            )
            q.add_argument(
                "--raw",
                action="store_true",
                help="reply with modified buffer instead of decimal result",
            )
        if cmd == "request":
            q.add_argument("--protocol", choices=("udp", "tcp", "http", "ws"), default="http")
            q.add_argument("--port", type=int, required=True)
        if cmd == "export":
            q.add_argument("out", type=Path)
            q.add_argument(
                "--format",
                choices=("bin", "obj", "header", "hex", "portable", "map", "firmware"),
                required=True,
            )
            q.add_argument("--address", type=lambda s: int(s, 0), default=0)
            q.add_argument("--stack", type=lambda s: int(s, 0))
            q.add_argument("--memory", type=lambda s: int(s, 0))
            q.add_argument("--symbol", default="sweat_main")


def read_json(s=None):
    if s is None:
        raw = sys.stdin.buffer.read(2 * MAX_DOCUMENT + 1)
        check(len(raw) <= 2 * MAX_DOCUMENT, "transaction too large")
        s = raw.decode()

    def unique(pairs):
        obj = dict(pairs)
        check(len(obj) == len(pairs), "repeated JSON key")
        return obj

    try:
        return json.loads(s, object_pairs_hook=unique)
    except RecursionError as exc:
        raise ValueError("transaction nesting too deep") from exc


def initial(a):
    hw = probe()
    target = a.target or hw["target"]
    bits = a.bits or (32 if target in ("thumbv7m", "rv32im", "xtensa") else None)
    p = starter(a.template, bits)
    if a.stdin:
        p = author.patch(p, read_json())
    return native.publish(a.file, p, target, hw)


def input_bytes(a):
    if a.hex is not None:
        return bytes.fromhex(a.hex)
    if a.stdin:
        data = sys.stdin.buffer.read(MAX_SPAN + 1)
        check(len(data) <= MAX_SPAN, "maximum 8 MiB")
        return data


def layout(a, index):
    data = input_bytes(a)
    out = bytearray(data if data is not None else index.span)
    check(index.span <= len(out) <= MAX_SPAN, "input does not cover the memory layout")
    fields = {}
    for v in index.p.items:
        if v.op == "field":
            off, kind = v.args
            fields[v.name] = dict(offset=off, type=kind, size=FIELDS[kind])
    for assign in a.set:
        key, sep, n = assign.partition("=")
        check(sep and key in fields, "expected an existing FIELD=VALUE")
        value = number(n)
        off = fields[key]["offset"]
        size = fields[key]["size"]
        check(value < 1 << (8 * size), "field value too large")
        out[off : off + size] = value.to_bytes(size, "little")
    if a.raw:
        sys.stdout.buffer.write(out)
        return
    for v in fields.values():
        off = v["offset"]
        v["value"] = str(int.from_bytes(out[off : off + v["size"]], "little"))
    return dict(span=index.span, fields=fields, hex=out.hex())


def apply(a, c):
    if a.cmd == "set":
        return author.modify(c.p, a.id, number(a.value))
    if a.cmd == "bits":
        return author.modify(c.p, a.name, a.value, a.arg, a.bit, a.width)
    if a.cmd == "edit":
        if not a.binary:
            return author.patch(c.p, read_json(a.json))
        check(a.json is None, "choose binary or JSON")
        raw = sys.stdin.buffer.read(MAX_DOCUMENT + 1)
        check(len(raw) <= MAX_DOCUMENT, "records exceed 8 MiB")
        rows = []
        i = 0
        while i < len(raw):
            size = int.from_bytes(raw[i : i + 4], "little")
            check(10 <= size <= len(raw) - i, "invalid record size")
            rows.append(Item.decode(raw[i : i + size]))
            i += size
        return dataclasses.replace(c.p, items=tuple(rows))
    if a.cmd == "link":
        return author.link(c.p, native.extract(readfile(a.library)).p, a.module, a.alias)
    if a.cmd == "restore":
        return native.previous(a.file, c.p, a.revision)
    if a.cmd == "merge":
        other = native.extract(readfile(a.other))
        common = {e["revision"] for e in native.timeline(a.other, other.p)}
        rev = next(
            (e["revision"] for e in native.timeline(a.file, c.p) if e["revision"] in common), None
        )
        check(rev, "no common local base")
        a.merged = other.revision
        return author.merge(native.previous(a.file, c.p, rev), c.p, other.p)
    raise ValueError("use sweat edit for module program edits")


def execute(a, raw):
    c = native.extract(raw)
    cmd = a.cmd
    if cmd == "inspect":
        return author.describe(c)
    if cmd == "verify":
        return native.verified(c)
    if cmd == "trace":
        return author.context(c, a.id, depth=2)
    if cmd in ("context", "disasm"):
        name = a.name
        if (
            cmd == "disasm"
            and name is None
            and a.pc is None
            and a.offset is None
            and a.search is None
        ):
            name = c.p.entry
        return author.context(c, name, a.offset, a.pc, a.search, a.depth, a.limit, a.start)
    if cmd == "records":
        sys.stdout.buffer.write(b"".join(v.encode() for v in c.p.items))
        return
    if cmd == "diff":
        other = native.extract(readfile(a.other))
        return dict(
            same_project=c.p.project == other.p.project,
            same_revision=c.revision == other.revision,
            same_artifact=c.raw == other.raw,
            **author.difference(c.p, other.p),
        )
    if cmd == "history":
        return dict(
            storage=history.mode(),
            project=c.p.project.hex(),
            revisions=native.timeline(a.file, c.p),
        )
    if cmd == "layout":
        return layout(a, c.index)
    if cmd == "simulate":
        s = simulate(
            c.index, a.a, a.b, input_bytes(a), limit=a.steps, trace=a.trace, entry=a.function
        )
        s["memory"] = s["memory"].hex()
        if not a.trace:
            s.pop("visits")
        return s
    hw = probe()
    if cmd == "plan":
        return dict(
            source=c.target,
            revision=c.revision,
            hardware=hw,
            **native.plan(c.index, a.target or hw["target"], hw),
        )
    if cmd == "run":
        return runtime.execute(c, hw, a.args)
    if cmd == "test":
        if c.index.physical:
            for case in c.index.cases:
                aa, bb, data, expect, after = case.args
                result = simulate(c.index, aa, bb, data)
                check(
                    int(result["result"]) == expect and (not after or result["memory"] == after),
                    "shadow test failed at " + case.name,
                )
            return dict(
                passed=len(c.index.cases),
                revision=c.revision,
                target=c.target,
                scope="simulated MMIO shadow registers only, no hardware or native launch",
            )
        return dict(
            **runtime.cases(c.index, hw, runtime.local_variant(c, hw)),
            source_target=c.target,
            scope="host CPU and simulator, no physical board",
        )
    if cmd == "live":
        return runtime.live(a, hw)
    if cmd == "request":
        from .network import request

        return request(a, c, hw, input_bytes(a) or b"")
    if cmd == "serve":
        from .network import serve

        return serve(a, hw)
    if cmd == "export":
        from .objects import export

        return export(a, c, hw)
    if cmd in ("adapt", "fork", "checkpoint"):
        p = dataclasses.replace(c.p, project=secrets.token_bytes(16)) if cmd == "fork" else c.p
        return native.publish(
            a.out, p, a.target or hw["target"], hw, source=a.file, checkpoint=cmd == "checkpoint"
        )
    if cmd == "optimize":
        from .tuning import optimize

        return optimize(a, c, hw)
    check(hasattr(a, "base"), "unsupported command for SWT5 module programs")
    check(c.revision == a.base, "stale semantic revision")
    check(not a.artifact or a.artifact == c.artifact, "stale target artifact")
    native.verified(c)
    p = apply(a, c)
    idx = Index(p)
    if getattr(a, "test", False):
        runtime.cases(idx, hw)
    if getattr(a, "dry_run", False):
        return dict(
            dry_run=True,
            revision=p.revision(),
            changes=author.difference(c.p, p),
            **native.plan(idx, c.target, hw),
        )
    return native.publish(a.file, p, c.target, hw, old=c, merged=getattr(a, "merged", None))

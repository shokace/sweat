"""SWT5 portable module records. Their binary encoding is the authoring surface."""

import re
import secrets
import struct
from collections import defaultdict, deque
from dataclasses import dataclass

from .images import digest
from .model import TARGETS, check

VERSION = "0.7.1"
DEVICES = ("thumbv7m", "rv32im", "aarch64", "x86_64", "xtensa")
PLATFORMS = TARGETS + DEVICES
SIZES = ((4096, 16384), (65536, 524288), (524288, 4194304))
MAGIC = b"SWT5:MODULES:v1!"
SLOT = b"SWT5:TEXT:SLOT!!"
HEADER = struct.Struct("<16s4I32s")
DOC = struct.Struct("<16sBBHI")
RECORD = struct.Struct("<IBBHH")
MAX_ITEMS = 65535
MAX_DOCUMENT = 8 << 20
MAX_SPAN = 8 << 20
FIELDS = {"u8": 1, "u16": 2, "u32": 4, "u64": 8}
CONTROLS = ("button", "slider", "toggle", "number", "value", "progress")
REG = tuple("r%d" % i for i in range(6)) + ("n",)
SEGMENT = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,62}")
# A bus stream is the subsequence of members that reference one bus.
# This stays in the same binary as its data producers and field declarations.
IO_FORMS = {
    "bus": "protocol address hz mode",
    "pin": "bus role level",
    "pause": "bus us",
    "send": "bus bytes",
    "transfer": "bus bytes field count",
    "expect": "bus field pattern mask",
    "sendmem": "bus field count",
    "repeat": "bus count bytes",
    "invoke": "bus function",
}
MMIO_FORMS = {
    "register": "field address access read_action write_action",
    "bitfield": "reg lsb width access read_action write_action",
    "rdio": "dst reg",
    "wrio": "reg src",
}
DEVICE_CODE = {"rdio", "wrio", "wait_cycles"}
# Each operand is self-delimiting. Never change wire order. Extend at the end.
FORMS = {
    "module": "",
    "fn": "",
    "const": "word",
    "field": "offset type",
    "window": "caption",
    **{op: "field event min max initial caption" for op in CONTROLS},
    "case": "a b input expected after",
    "native": "isa bytes",
    "lit": "dst imm",
    "mov": "dst src",
    **{op: "dst lhs rhs" for op in ("add", "sub", "mul", "and", "or", "xor")},
    **{op: "dst src small" for op in ("addi", "subi")},
    **{op: "dst src shift" for op in ("shl", "shr", "sar")},
    **{
        op: "dst src"
        for op in ("not", "neg", "rev16", "rev32", "rev64", "z8", "z16", "s8", "s16", "s32")
    },
    "read": "dst field",
    "write": "field src",
    "at8": "dst index",
    "put8": "index src",
    "jump": "step",
    "jz": "src step",
    "jnz": "src step",
    **{op: "lhs rhs step" for op in ("je", "jne", "jlt", "jge", "jslt", "jsge")},
    "call": "function",
    "ret": "src",
    "nop": "",
    "fence": "",
    "asset": "route mime bytes",
    "udiv": "dst lhs rhs",
    "umod": "dst lhs rhs",
    "madd": "dst lhs rhs addend",
    "ror": "dst src shift",
    "extract": "dst src shift width",
    "sum8": "dst",
    **{op: "dst lhs rhs" for op in ("fadd", "fsub", "fmul", "fdiv")},
    **{op: "dst index" for op in ("at16", "at32", "at64")},
    **{op: "index src" for op in ("put16", "put32", "put64")},
    **IO_FORMS,
    **MMIO_FORMS,
    "wait_cycles": "imm",
    "canvas": "width height caption",
    "service": "interface method event field count",
    "seed": "field bytes",
}
OPS = list(FORMS)
SIG = {op: f.split() for op, f in FORMS.items()}
CODE = (
    set(OPS[OPS.index("lit") :])
    - {"asset", "register", "bitfield", "canvas", "service", "seed"}
    - IO_FORMS.keys()
)
REFTYPES = {"field", "step", "function", "bus", "reg"}
IMMS = {"imm", "small", "shift"}
BLOBS = {"bytes", "input", "after", "pattern", "mask"}
TEXT = {"type", "caption", "isa", "route", "mime", "protocol", "role"}
TEXT.update({"access", "read_action", "write_action"})
READS = {"lhs", "rhs", "src", "index", "addend"}
NUMBERS = {"a", "b", "word", "width", "offset", "initial", "max", "min", "event", "expected"}
NUMBERS.update({"address", "hz", "mode", "level", "us", "count", "lsb"})
UID = "<I"


def valid_name(s):
    return isinstance(s, str) and len(s) <= 191 and all(SEGMENT.fullmatch(p) for p in s.split("."))


def number(v):
    if type(v) is str and len(v) <= 20:
        v = int(v, 0)
    check(type(v) is int and 0 <= v < 1 << 64, "expected an unsigned 64-bit integer")
    return v


def printable(s, n):
    return type(s) is str and s.isprintable() and len(s.encode()) <= n


def operand(kind, v):
    if kind in READS or kind == "dst":
        check(v in REG and not (kind == "dst" and v == "n"), "expected register for " + kind)
    elif kind in REFTYPES or (kind in IMMS and valid_name(v)):
        check(valid_name(v), "expected a record path for " + kind)
    elif kind == "interface":
        check(valid_name(v), "expected a qualified service interface")
    elif kind == "method":
        check(type(v) is str and SEGMENT.fullmatch(v), "expected a service method identifier")
    elif kind in BLOBS:
        if type(v) is str:
            v = bytes.fromhex(v)
        check(type(v) is bytes and len(v) <= MAX_DOCUMENT, "bad byte string")
    elif kind in TEXT:
        check(printable(v, 79), "expected printable " + kind)
    else:
        v = number(v)
    return v


@dataclass(frozen=True)
class Item:
    name: str
    op: str
    args: tuple = ()
    note: str = ""

    @property
    def parent(self):
        return self.name.rpartition(".")[0]

    def values(self):
        return dict(zip(SIG[self.op], self.args))

    def refs(self):
        return [
            v for k, v in self.values().items() if k in REFTYPES or (k in IMMS and type(v) is str)
        ]

    def row(self):
        args = [
            a.hex() if type(a) is bytes else str(a) if type(a) is int and a >= 2**53 else a
            for a in self.args
        ]
        return [self.name, self.op, *args] + ([{"note": self.note}] if self.note else [])

    @classmethod
    def parse(cls, row):
        check(isinstance(row, (list, tuple)) and len(row) >= 2, "expected [path, op, arguments...]")
        name, op, *args = row
        check(valid_name(name), "invalid path")
        check(type(op) is str and op in FORMS, "unknown operation at " + name)
        note = ""
        if args and type(args[-1]) is dict:
            meta = args.pop()
            check(set(meta) == {"note"}, "only note metadata is supported")
            note = meta["note"]
        check(printable(note, 1024), "invalid note at " + name)
        check(len(args) == len(SIG[op]), name + " expects " + op + " " + FORMS[op])
        return cls(name, op, tuple(operand(k, v) for k, v in zip(SIG[op], args)), note)

    def encode(self):
        label = self.name.encode()
        note = self.note.encode()
        data = bytearray(label + note)
        for arg in self.args:
            if type(arg) is int:
                data.extend(struct.pack("<BQ", 0, arg))
            elif type(arg) is str:
                s = arg.encode()
                data.extend(bytes((1, len(s))) + s)
            else:
                data.extend(struct.pack("<BI", 2, len(arg)) + arg)
        return (
            RECORD.pack(
                RECORD.size + len(data), OPS.index(self.op), len(label), len(note), len(self.args)
            )
            + data
        )

    @classmethod
    def decode(cls, data):
        n, num, l, c, argc = RECORD.unpack_from(data)
        check(
            n == len(data) and num < len(OPS) and argc == len(SIG[OPS[num]]),
            "invalid module record",
        )
        i = RECORD.size
        name = data[i : i + l].decode()
        i += l
        note = data[i : i + c].decode()
        i += c
        args = []
        for _ in range(argc):
            t = data[i]
            i += 1
            if t == 0:
                args.append(struct.unpack_from("<Q", data, i)[0])
                i += 8
            elif t == 1:
                k = data[i]
                i += 1
                args.append(data[i : i + k].decode())
                i += k
            elif t == 2:
                k = struct.unpack_from(UID, data, i)[0]
                i += 4
                args.append(data[i : i + k])
                i += k
            else:
                raise ValueError("unknown operand type")
        check(i == n, "record length mismatch")
        item = cls.parse([name, OPS[num], *args, {"note": note}])
        check(data == item.encode(), "noncanonical operand")
        return item


@dataclass(frozen=True)
class Program:
    project: bytes
    bits: int
    entry: str
    items: tuple

    def encode(self):
        check(
            len(self.project) == 16 and type(self.bits) is int and self.bits in (32, 64),
            "expected 32 or 64 bits",
        )
        check(
            valid_name(self.entry) and 0 < len(self.items) <= MAX_ITEMS, "bad entry or item count"
        )
        return (
            DOC.pack(self.project, self.bits, len(self.entry), 0, len(self.items))
            + self.entry.encode()
            + b"".join(v.encode() for v in self.items)
        )

    @classmethod
    def decode(cls, raw):
        try:
            project, bits, n, reserved, count = DOC.unpack_from(raw)
            check(
                0 < count <= MAX_ITEMS and not reserved and len(raw) <= MAX_DOCUMENT,
                "invalid module directory",
            )
            i = DOC.size
            entry = raw[i : i + n].decode()
            i += n
            items = []
            for _ in range(count):
                size = struct.unpack_from(UID, raw, i)[0]
                check(RECORD.size <= size <= len(raw) - i, "truncated record")
                items.append(Item.decode(raw[i : i + size]))
                i += size
            p = cls(project, bits, entry, tuple(items))
            check(i == len(raw) and p.encode() == raw, "noncanonical document")
            return p
        except (IndexError, struct.error) as error:
            raise ValueError("truncated module data") from error

    @classmethod
    def new(cls, bits, entry, rows):
        return cls(secrets.token_bytes(16), bits, entry, tuple(map(Item.parse, rows)))

    def portable(self):
        data = self.encode()
        return HEADER.pack(MAGIC, 0, 0, len(data), 0, bytes.fromhex(digest(data))) + data

    def revision(self):
        return digest(b"raw\0" + self.portable())


def check_flow(seq):
    # Definitely assigned on every path. A call replaces r0 and clobbers r1..5.
    labels = {v.name: i for i, v in enumerate(seq)}
    check(seq and seq[-1].op in ("jump", "ret"), "each function must end with jump or ret")
    initial = 0b1000011
    incoming = {0: initial}
    todo = deque([0])
    while todo:
        i = todo.popleft()
        v = seq[i]
        d = v.values()
        state = incoming[i]
        reads = [d[k] for k in d if k in READS]
        if v.op == "call":
            reads += ["r0", "r1"]
            state = 0b1000001
        for r in reads:
            check(incoming[i] & (1 << REG.index(r)), f"{v.name} reads unassigned {r}")
        if "dst" in d:
            state |= 1 << REG.index(d["dst"])
        targets = [] if v.op in ("ret", "jump") else [i + 1]
        if "step" in d:
            targets.append(labels[d["step"]])
        for j in targets:
            mask = incoming.get(j, 127) & state
            if incoming.get(j) != mask:
                incoming[j] = mask
                todo.append(j)
    check(len(incoming) == len(seq), "unreachable instruction in " + seq[0].parent)


class Index:
    """One linear scan plus bounded data-flow checks, independent of host format."""

    def __init__(self, p):
        check(all(valid_name(v.name) for v in p.items), "invalid record path")
        check(len(p.encode()) <= MAX_DOCUMENT, "document exceeds 8 MiB")
        self.p = p
        self.by = {v.name: v for v in p.items}
        check(len(self.by) == len(p.items), "duplicate path")
        self.functions = {v.name: [] for v in p.items if v.op == "fn"}
        check(p.entry in self.functions, "missing entry function")
        self.children = defaultdict(list)
        self.users = defaultdict(list)
        self.edges = defaultdict(list)
        self.offset = {}
        self.calls = defaultdict(set)
        self.controls = []
        self.cases = []
        self.title = ""
        self.canvas = None
        self.services = {}
        self.seeds = []
        mailboxes = set()
        initializers = []
        self.span = 0
        self.opaque = False
        self.assets = {}
        self.buses = {v.name: [] for v in p.items if v.op == "bus"}
        self.registers = {v.name: [] for v in p.items if v.op == "register"}
        self.physical = any(v.op in DEVICE_CODE for v in p.items)
        off = DOC.size + len(p.entry)
        for v in p.items:
            self.offset[v.name] = (off, len(v.encode()))
            off += self.offset[v.name][1]
            parent = self.by.get(v.parent)
            self.children[v.parent].append(v.name)
            if v.op == "module":
                check(not v.parent, "modules need one name")
            elif v.op in CODE or v.op == "native":
                check(parent and parent.op == "fn", "expected module.function.step for " + v.name)
                self.functions[v.parent].append(v)
            else:
                check(parent and parent.op == "module", "expected module.member for " + v.name)
            for name in v.refs():
                check(name in self.by, v.name + " has missing reference " + name)
                self.users[name].append(v.name)
                self.edges[v.name].append(name)
            a = v.values()
            for k, value in a.items():
                if k in NUMBERS:
                    check(value < 1 << p.bits, v.name + " too large for word")
                if k in IMMS:
                    if type(value) is str:
                        check(self.by[value].op == "const", "expected constant " + value)
                        value = self.by[value].args[0]
                    check(
                        value < {"imm": 1 << p.bits, "small": 4096, "shift": p.bits}[k],
                        v.name + " immediate out of range",
                    )
                if k == "field":
                    check(self.by[value].op == "field", "expected memory field")
                if k == "bus":
                    check(value in self.buses, "expected a bus declaration")
                    self.buses[value].append(v)
                if k == "reg":
                    check(value in self.registers, "expected a peripheral register")
                    if v.op == "bitfield":
                        self.registers[value].append(v)
                if k == "step":
                    check(
                        self.by[value].parent == v.parent and self.by[value].op in CODE,
                        "branch outside function",
                    )
                if k == "function":
                    check(value in self.functions, "missing function " + value)
                    if v.op == "call":
                        self.calls[v.parent].add(value)
            if v.op == "extract":
                n = self.resolve(v)[2]
                check(1 <= a["width"] <= p.bits - n, "bit extract outside word")
            if v.op == "wait_cycles":
                check(
                    p.bits == 32 and 1 <= self.resolve(v)[0] <= 0x3FFFFFFF,
                    "cycle delay must be 1..1073741823 at 32 bits",
                )
            if v.op in ("at64", "put64"):
                check(p.bits == 64, "64-bit memory access requires 64-bit words")
            if v.op == "field":
                offset, kind = v.args
                check(kind in FIELDS and FIELDS[kind] * 8 <= p.bits, "bad field type")
                size = FIELDS[kind]
                check(offset % size == 0 and offset + size <= MAX_SPAN, "field alignment or span")
                self.span = max(self.span, offset + size)
            elif v.op in ("service", "seed"):
                offset, kind = self.by[a["field"]].args
                if v.op == "service":
                    check(kind == "u32", "service header starts at a u32 field")
                    event = a["event"]
                    check(
                        0 < event <= 0xFFFFFFFF and event not in self.services,
                        "expected a distinct positive u32 service event",
                    )
                    self.services[event] = v
                    end = offset + 8 + a["count"]
                    mailboxes.add((offset, end))
                else:
                    check(a["bytes"], "empty service initializer")
                    self.seeds.append(v)
                    end = offset + len(a["bytes"])
                    initializers.append((offset, end))
                check(end <= MAX_SPAN, "service memory exceeds 8 MiB")
                self.span = max(self.span, end)
            elif v.op == "canvas":
                width, height, caption = v.args
                check(not self.title and caption, "one nonempty canvas or window required")
                check(
                    1 <= width <= 4096 and 1 <= height <= 4096 and width * height * 4 <= MAX_SPAN,
                    "canvas must fit 1..4096 pixels per axis and 8 MiB",
                )
                self.canvas = v
                self.title = caption
                self.span = max(self.span, width * height * 4)
            elif v.op == "window":
                check(not self.title and a["caption"], "one nonempty window title required")
                self.title = a["caption"]
            elif v.op in CONTROLS:
                check(self.by[a["field"]].args[1] == "u32", "controls bind u32 fields")
                check(
                    len(a["caption"].encode()) <= 71 and a["caption"],
                    "expected 1..71 caption bytes",
                )
                check(
                    0 <= a["min"] <= a["initial"] <= a["max"] <= 0xFFFFFFFF
                    and a["event"] <= 0xFFFFFFFF,
                    "bad control bounds",
                )
                if v.op == "toggle":
                    check((a["min"], a["max"]) == (0, 1), "toggle needs bounds 0..1")
                self.controls.append(v)
            elif v.op == "asset":
                path, mime, body = v.args
                check(
                    re.fullmatch(r"/[A-Za-z0-9_./-]*", path)
                    and ".." not in path
                    and path not in self.assets,
                    "invalid or duplicate asset route",
                )
                check(
                    mime
                    in (
                        "text/html",
                        "text/css",
                        "text/plain",
                        "application/json",
                        "application/javascript",
                        "image/png",
                        "image/jpeg",
                        "image/svg+xml",
                        "application/octet-stream",
                    ),
                    "unsupported media type",
                )
                self.assets[path] = (mime, body)
            elif v.op == "native":
                check(a["isa"] in DEVICES and len(a["bytes"]) > 0, "invalid freestanding section")
                self.opaque = True
            elif v.op == "case":
                check(
                    not a["after"] or len(a["after"]) == len(a["input"]),
                    "case result memory length mismatch",
                )
                self.cases.append(v)
            elif v.op == "rev64":
                check(p.bits == 64, "rev64 needs 64-bit words")
        check(
            len(self.controls) <= 32
            and bool(self.controls) == bool(self.title and not self.canvas),
            "expected one window with 1..32 controls or none",
        )
        check(not self.seeds or self.services, "seed needs a service declaration")
        for ranges, error in (
            (mailboxes, "overlapping service mailboxes"),
            (initializers, "overlapping seed records"),
        ):
            ordered = sorted(ranges)
            check(all(left[1] <= right[0] for left, right in zip(ordered, ordered[1:])), error)
        if self.registers:
            from .mmio import validate as validate_registers

            validate_registers(self)
        if self.buses:
            from .bus import validate

            for name in self.buses:
                self.span = max(self.span, validate(self, name)["span"])
        for entry in self.cases:
            check(
                self.span <= len(entry.args[2]) <= MAX_SPAN,
                "test data too short or long in " + entry.name,
            )
        for name, seq in self.functions.items():
            check(seq, "empty function " + name)
            if any(v.op == "native" for v in seq):
                check(
                    all(v.op == "native" for v in seq),
                    "opaque and portable instructions cannot mix within a function",
                )
            else:
                check_flow(seq)
        levels = {}

        def height(name, depth=1):
            check(depth <= 64, "call cycle or depth over 64 at " + name)
            if name not in levels:
                levels[name] = 1 + max((height(c, depth + 1) for c in self.calls[name]), default=0)
            return levels[name]

        check(max(height(name) for name in self.functions) <= 64, "call depth over 64")
        self.depth = max(levels.values())

    def descriptor(self):
        data = struct.pack("<II80s", self.span, len(self.controls), self.title.encode())
        if self.canvas:
            return data + struct.pack("<II", *self.canvas.args[:2])
        for control in self.controls:
            field, event, lo, hi, initial, title = control.args
            data += struct.pack(
                "<6I72s",
                CONTROLS.index(control.op) + 1,
                self.by[field].args[0],
                event,
                lo,
                hi,
                initial,
                title.encode(),
            )
        return data

    def resolve(self, v):
        return tuple(
            self.by[arg].args[0] if kind in IMMS and type(arg) is str else arg
            for kind, arg in zip(SIG[v.op], v.args)
        )


def api():
    return dict(
        format="SWT5",
        version=VERSION,
        targets=PLATFORMS,
        word_bits=[32, 64],
        registers=REG,
        entry="word(a, b, uint8_t *buffer, n); r0=a r1=b, n read only",
        record="path, op, positional arguments, optional {note: text}",
        operators=[dict(id=i, op=name, args=SIG[name]) for i, name in enumerate(OPS)],
        max_items=MAX_ITEMS,
        max_span=MAX_SPAN,
        field_bytes=FIELDS,
        native="architecture-bound opaque functions are freestanding exports only",
        buses="Order by bus reference. Inspect with io. Physical transfers require a separate binding.",
        services="Named events with operator-supplied providers. Simulate with scenario. Real calls use interact.",
    )

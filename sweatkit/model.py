"""SWT4 snapshots and backward-compatible journal decoding."""

import hashlib
import secrets
import struct
from dataclasses import dataclass

MAGIC = b"SWT4:PORTABLE:v1"
CAPACITY = 32768
MAX_NODES = 256
MAX_HISTORY = 500
CHECKPOINT = b"SWT4:CHECKPOINT!"
COMPACT = 1 << 31
ZERO = bytes(32)
HEADER = struct.Struct("<16sIIII32s")
STATE = struct.Struct("<IIII")
RECORD = struct.Struct("<IHH6IQ24s")
DELTA = struct.Struct("<32s32sIIII")
TARGETS = (
    "macos-arm64",
    "macos-x86_64",
    "linux-arm64",
    "linux-x86_64",
    "windows-arm64",
    "windows-x86_64",
)
# Wire order is permanent. Arguments are stable IDs, never native pointers.
SPEC = [
    ("constant", ""),
    ("input", ""),
    ("length", ""),
    ("sum8", ""),
    ("byte", "index"),
    ("add", "a b"),
    ("sub", "a b"),
    ("mul", "a b"),
    ("div", "a b"),
    ("mod", "a b"),
    ("and", "a b"),
    ("or", "a b"),
    ("xor", "a b"),
    ("shl", "value bits"),
    ("shr", "value bits"),
    ("equal", "a b"),
    ("less", "a b"),
    ("signed_less", "a b"),
    ("select", "test yes no"),
    ("frame", ""),
    ("buttons", ""),
    ("state", "next"),
    ("clear", "rgb"),
    ("rect", "x y width height rgb"),
    ("circle", "x y radius rgb"),
    ("pixel", "x y rgb"),
    ("min", "a b"),
    ("max", "a b"),
    ("popcount", "value"),
    ("swap64", "value"),
    ("le32", "index"),
    ("be32", "index"),
    ("stdout_byte", "value"),
]
OPS = {name: i for i, (name, _) in enumerate(SPEC)}
DRAW = {"clear", "rect", "circle", "pixel"}
EFFECT = DRAW | {"stdout_byte"}


def check(yes, msg):
    if not yes:
        raise ValueError(msg)


def catalog():
    return [
        dict(
            op=name,
            opcode=i,
            inputs=args.split(),
            immediate=name in ("constant", "state"),
            effect="canvas"
            if name in DRAW
            else "stdout"
            if name == "stdout_byte"
            else "persistence"
            if name == "state"
            else "input"
            if name in ("input", "length", "byte", "sum8", "le32", "be32", "buttons", "frame")
            else "pure",
        )
        for i, (name, args) in enumerate(SPEC)
    ]


@dataclass(frozen=True)
class Node:
    id: int
    op: str
    inputs: tuple = ()
    value: int = 0
    label: str = ""

    def encode(self):
        check(0 < self.id < 2**32 and self.op in OPS, "invalid node ID or operation")
        opcode = OPS[self.op]
        check(len(self.inputs) == len(SPEC[opcode][1].split()), f"wrong arity at {self.id}")
        check(all(0 < k < 2**32 for k in self.inputs), "invalid input reference")
        check(
            0 <= self.value < 2**64 and (not self.value or self.op in ("state", "constant")),
            "only constant and state accept a u64 immediate",
        )
        label = self.label.encode("utf8")
        check(
            len(label) <= 24 and self.label.isprintable(),
            "label must be printable, up to 24 UTF-8 bytes",
        )
        return RECORD.pack(
            self.id,
            opcode,
            len(self.inputs),
            *self.inputs,
            *([0] * (6 - len(self.inputs))),
            self.value,
            label,
        )

    @classmethod
    def decode(cls, raw):
        k, op, n, *rest = RECORD.unpack(raw)
        check(op < len(SPEC) and n <= 6, "unknown operation or bad arity")
        node = cls(k, SPEC[op][0], tuple(rest[:n]), rest[6], rest[7].rstrip(b"\0").decode("utf8"))
        check(node.encode() == raw, "noncanonical node")
        return node


@dataclass(frozen=True)
class Graph:
    nodes: dict
    output: int
    width: int = 0
    height: int = 0

    def encode(self):
        check(1 <= len(self.nodes) <= MAX_NODES, "node capacity exceeded or empty graph")
        check(self.output in self.nodes, "missing output")
        check(
            (self.width == self.height == 0)
            or (
                1 <= self.width <= 4096
                and 1 <= self.height <= 4096
                and self.width * self.height <= 4194304
            ),
            "canvas must fit 4,194,304 pixels and 4096 per dimension",
        )
        data = bytearray(STATE.pack(self.width, self.height, len(self.nodes), self.output))
        for k, v in sorted(self.nodes.items()):
            check(k == v.id, "inconsistent node id")
            data.extend(v.encode())
            check(v.op not in DRAW or self.width, "canvas dimensions required")
            check(
                v.op != "stdout_byte" or not self.width,
                "stream output and canvas cannot share stdout",
            )
            for i in v.inputs:
                check(i in self.nodes, f"{k} references missing node {i}")
                check(i < k or v.op == "state", "only delayed state edges may point forward")
        return bytes(data)


@dataclass(frozen=True)
class Revision:
    project: bytes
    graph: Graph
    parent: bytes = ZERO
    merged: bytes = ZERO

    def encode(self):
        return self.project + self.parent + self.merged + self.graph.encode()

    @property
    def digest(self):
        return hashlib.sha256(b"SWT4:logical\0" + self.encode()).digest()

    @property
    def id(self):
        return self.digest.hex()


def changes(a, b):
    return sorted(k for k in a.nodes.keys() | b.nodes.keys() if a.nodes.get(k) != b.nodes.get(k))


def evolve(chain, g, merged=ZERO):
    check(chain[0].graph != g, "no logical change")
    return [Revision(chain[0].project, g, chain[0].digest, merged)] + chain


def create(g):
    return [Revision(secrets.token_bytes(16), g)]


def pack(chain):
    """Legacy payload, only used for verification and compatibility tests."""
    check(len(chain) <= MAX_HISTORY, "history full, use checkpoint to continue in a fresh file")
    out = bytearray(chain[0].encode())
    for new, old in zip(chain, chain[1:]):
        ids = changes(new.graph, old.graph)
        out.extend(
            DELTA.pack(
                old.parent,
                old.merged,
                old.graph.width,
                old.graph.height,
                old.graph.output,
                len(ids) | COMPACT,
            )
        )
        for k in ids:
            out.extend(
                old.graph.nodes[k].encode()
                if k in old.graph.nodes
                else struct.pack("<IH", k, 0xFFFF)
            )
    if chain[-1].parent != ZERO:
        out.extend(CHECKPOINT)
    check(
        len(out) <= CAPACITY - HEADER.size,
        "embedded history full, use checkpoint to continue in a fresh file",
    )
    return bytes(out)


def unpack(data):
    check(160 <= len(data) <= CAPACITY - HEADER.size, "bad payload length")
    project, parent, merged = data[:16], data[16:48], data[48:80]
    w, h, n, output = STATE.unpack_from(data, 80)
    check(0 < n <= MAX_NODES and 96 + 64 * n <= len(data), "invalid node count")
    pos = 96
    nodes = {}
    for _ in range(n):
        v = Node.decode(data[pos : pos + 64])
        check(v.id not in nodes, "duplicate node")
        nodes[v.id] = v
        pos += 64
    head = Revision(project, Graph(nodes, output, w, h), parent, merged)
    check(head.encode() == data[:pos], "invalid ordering")
    chain = [head]
    while pos < len(data):
        if data[pos:] == CHECKPOINT:
            check(chain[-1].parent != ZERO, "invalid checkpoint")
            return chain
        check(len(chain) < MAX_HISTORY and pos + DELTA.size <= len(data), "damaged journal")
        p, m, w, h, output, count = DELTA.unpack_from(data, pos)
        pos += DELTA.size
        compact = bool(count & COMPACT)
        count &= ~COMPACT
        check(
            count <= 2 * MAX_NODES and pos + count * (6 if compact else 64) <= len(data),
            "invalid undo record",
        )
        nodes = dict(nodes)
        last = 0
        for _ in range(count):
            check(pos + 6 <= len(data), "truncated undo entry")
            k, op = struct.unpack_from("<IH", data, pos)
            size = 6 if compact and op == 0xFFFF else 64
            check(pos + size <= len(data), "truncated undo entry")
            raw = data[pos : pos + size]
            pos += size
            check(k > last, "duplicate or unordered edit")
            last = k
            if size == 6 or (not compact and raw[4:] == bytes(60)):
                check(k in nodes, "invalid deletion")
                del nodes[k]
            else:
                v = Node.decode(raw)
                check(nodes.get(k) != v, "empty change")
                nodes[k] = v
        old = Revision(project, Graph(nodes, output, w, h), p, m)
        check(old.digest == chain[-1].parent, "broken revision chain")
        chain.append(old)
    check(chain[-1].parent == ZERO, "missing ancestor")
    return chain


def merge(left, right):
    check(left[0].project == right[0].project, "unrelated programs")
    # The other file supplies snapshots for its own branch, including previous
    # merge points. Prefer the most recent such point over an older fork.
    ours = {v.digest for v in left}
    known = ours | {v.merged for v in left if v.merged != ZERO}
    base = next((v for v in right if v.digest in known), None)
    check(base is not None, "no common ancestor")
    if base.digest == left[0].digest and base.digest != right[0].digest:
        return right[: right.index(base)] + left
    check(base.digest != right[0].digest, "revision already included")

    def resolve(key, a, b, c):
        check(b == c or a == b or a == c, f"conflict at {key}")
        return c if a == b else b

    a, b, c = base.graph, left[0].graph, right[0].graph
    nodes = {}
    for k in sorted(a.nodes.keys() | b.nodes.keys() | c.nodes.keys()):
        v = resolve(k, a.nodes.get(k), b.nodes.get(k), c.nodes.get(k))
        if v:
            nodes[k] = v
    canvas = resolve("canvas", (a.width, a.height), (b.width, b.height), (c.width, c.height))
    return evolve(
        left,
        Graph(nodes, resolve("output", a.output, b.output, c.output), *canvas),
        right[0].digest,
    )


def page(chain, target, kernel, gpu, *, legacy=False):
    # Keep ABI 1 offsets stable. Both former ancestry fields are zero.
    head = chain[0]
    doc = pack(chain) if legacy else Revision(head.project, head.graph).encode()
    meta = struct.pack("<IIII", TARGETS.index(target) + 1, kernel, int(gpu), len(doc))
    return (MAGIC + meta + hashlib.sha256(meta + doc).digest() + doc).ljust(CAPACITY, b"\0")


def extract(blob):
    off = blob.find(MAGIC)
    check(off >= 0 and off + CAPACITY <= len(blob), "no complete SWT4 portable section")
    _, t, k, g, n, digest = HEADER.unpack_from(blob, off)
    check(
        1 <= t <= len(TARGETS) and k <= 2 and g <= 1 and n <= CAPACITY - 64,
        "unsupported host settings",
    )
    doc = blob[off + 64 : off + 64 + n]
    check(hashlib.sha256(blob[off + 16 : off + 32] + doc).digest() == digest, "corrupt section")
    check(not any(blob[off + 64 + n : off + CAPACITY]), "unexpected trailing section data")
    return unpack(doc), TARGETS[t - 1], k, g, off

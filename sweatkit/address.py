"""Read-only, byte-exact ownership of an extracted Sweat artifact.

The factories consume a decoded carrier or a decoded current graph and its
original file. They never run a host. A matched instruction range means the
bytes at the expected file position agree with the emitter. Verify the whole
artifact separately before authorizing an edit or executing anything.

Offsets are absolute file bytes. A PC is a byte relative to generated text,
never a process address. Zero-length operands and elided instructions occupy
no bytes, so they have no region. An empty operand still owns its tag and
length. Large record streams and instruction ranges use compact start tables.
Only the selected records expand into individual wire fields.
"""

import struct
from array import array
from bisect import bisect_right
from typing import NamedTuple

from . import model, modules, native
from .model import check


class _Span(NamedTuple):
    offset: int
    size: int
    kind: str
    field: str
    owner: object = None
    arg: object = None
    encoding: str = "bytes"

    @property
    def end(self):
        return self.offset + self.size


def _numbers(pos, kind, fields, owner=None):
    for field, n in fields:
        yield _Span(pos, n, kind, field, owner, encoding=f"u{8 * n}")
        pos += n


def _padded_text(pos, capacity, text, kind, field, owner, arg=None):
    n = len(text.encode("utf-8"))
    if n:
        yield _Span(pos, n, kind, field, owner, arg, "utf8")
    if n < capacity:
        yield _Span(pos + n, capacity - n, "padding", field, owner)


def _header(pos, graph):
    yield _Span(pos, 16, "header", "magic", encoding="ascii")
    fields = (
        (("target", 4), ("kernel", 4), ("gpu", 4), ("document_bytes", 4))
        if graph
        else (
            ("target", 1),
            ("variant", 3),
            ("code_bytes", 4),
            ("document_bytes", 4),
            ("descriptor_bytes", 4),
        )
    )
    yield from _numbers(pos + 16, "header", fields)
    yield _Span(pos + 32, 32, "checksum", "sha256")


def _descriptor(pos, index):
    yield from _numbers(pos, "descriptor", (("memory_span", 4), ("control_count", 4)))
    window = next((v.name for v in index.p.items if v.op in ("window", "canvas")), None)
    yield from _padded_text(pos + 8, 80, index.title, "descriptor", "title", window, "caption")
    pos += 88
    if index.canvas:
        for i, key in enumerate(("width", "height")):
            yield _Span(pos + i * 4, 4, "descriptor", key, index.canvas.name, key, "u32")
    for item in index.controls:
        yield _Span(pos, 4, "descriptor", "kind", item.name, encoding="u32")
        for i, arg in enumerate(modules.SIG[item.op][:-1], 1):
            field = "field_offset" if arg == "field" else arg
            yield _Span(pos + i * 4, 4, "descriptor", field, item.name, arg, "u32")
        yield from _padded_text(
            pos + 24, 72, item.args[-1], "descriptor", "caption", item.name, "caption"
        )
        pos += 96


def _document(pos, program):
    yield _Span(pos, 16, "document", "project")
    fields = (("bits", 1), ("entry_size", 1), ("reserved", 2), ("record_count", 4))
    yield from _numbers(pos + 16, "document", fields)
    yield _Span(pos + modules.DOC.size, len(program.entry), "document", "entry", encoding="utf8")


_RECORD = (("size", 4), ("opcode", 1), ("path_size", 1), ("note_size", 2), ("arg_count", 2))


def _record(raw, pos, item):
    """Split one canonical SWT5 record without copying strings or large assets."""
    name = item.name
    _, _, path, note, _ = modules.RECORD.unpack_from(raw, pos)
    yield from _numbers(pos, "record", _RECORD, name)
    pos += modules.RECORD.size
    yield _Span(pos, path, "record", "path", name, encoding="utf8")
    pos += path
    if note:
        yield _Span(pos, note, "record", "note", name, encoding="utf8")
        pos += note
    for arg in modules.SIG[item.op]:
        tag = raw[pos]
        yield _Span(pos, 1, "tag", "tag", name, arg, "u8")
        pos += 1
        if tag == 0:
            length, encoding = 8, "u64"
        else:
            if tag == 1:
                width, length, encoding = 1, raw[pos], "utf8"
            else:
                check(tag == 2, "invalid SWT5 operand tag")
                width, length, encoding = 4, struct.unpack_from("<I", raw, pos)[0], "bytes"
            yield _Span(pos, width, "length", "length", name, arg, f"u{8 * width}")
            pos += width
        if length:
            yield _Span(pos, length, "operand", "value", name, arg, encoding)
            pos += length


def _node(pos, node):
    key = node.id
    yield from _numbers(pos, "record", (("id", 4), ("opcode", 2), ("arity", 2)), key)
    args = model.SPEC[model.OPS[node.op]][1].split()
    for i in range(6):
        start = pos + 8 + 4 * i
        if i < len(args):
            yield _Span(start, 4, "operand", "input", key, args[i], "u32")
        else:
            yield _Span(start, 4, "padding", f"input_{i}", key)
    if node.op in ("constant", "state"):
        yield _Span(pos + 32, 8, "operand", "value", key, "value", "u64")
    else:
        yield _Span(pos + 32, 8, "padding", "value", key)
    yield from _padded_text(pos + 40, 24, node.label, "record", "label", key)


class AddressMap:
    """Use for_native(carrier) or for_graph(raw, revision_or_graph, page_offset)."""

    def __init__(self, raw):
        self.size = len(raw)
        self.text_offset = None
        self.text_size = 0
        self.text_status = "graph"
        self._raw = raw
        self._fixed = []
        self._owned = {}
        self._index = None

    def _fill(self, start, end, kind, field):
        if end > start:
            self._fixed.append(_Span(start, end - start, kind, field))

    def _finish(self):
        self._fixed.sort(key=lambda row: row.offset)
        pos = 0
        for row in self._fixed:
            check(row.offset == pos and row.size > 0, "invalid or overlapping byte ownership")
            pos = row.end
            if row.owner is not None:
                self._owned.setdefault(row.owner, []).append(row)
        check(pos == self.size, "incomplete byte ownership")
        self._starts = [row.offset for row in self._fixed]
        return self

    @classmethod
    def for_graph(cls, raw, snapshot, offset):
        """Map SWT4's current page. Journal bytes never belong to live nodes."""
        check(
            type(offset) is int
            and 0 <= offset <= len(raw) - model.CAPACITY
            and raw.startswith(model.MAGIC, offset),
            "expected SWT4 page offset",
        )
        graph = snapshot if isinstance(snapshot, model.Graph) else snapshot.graph
        doc = offset + model.HEADER.size
        end = doc + model.HEADER.unpack_from(raw, offset)[4]
        state = doc + 80
        records = state + model.STATE.size
        tail = records + len(graph.nodes) * model.RECORD.size
        check(
            tail <= end <= offset + model.CAPACITY
            and model.STATE.unpack_from(raw, state)
            == (graph.width, graph.height, len(graph.nodes), graph.output)
            and (isinstance(snapshot, model.Graph) or raw.startswith(snapshot.project, doc)),
            "page does not match SWT4 snapshot",
        )
        m = cls(raw)
        m._nodes = graph.nodes.copy()
        m._fill(0, offset, "host", "wrapper")
        m._fixed.extend(_header(offset, True))
        m._fixed.append(_Span(doc, 16, "document", "project"))
        for pos, field in ((doc + 16, "parent"), (doc + 48, "merged")):
            kind = "padding" if raw.startswith(model.ZERO, pos) else "history"
            m._fixed.append(_Span(pos, 32, kind, field))
        fields = (("width", 4), ("height", 4), ("record_count", 4), ("output", 4))
        m._fixed.extend(_numbers(state, "document", fields))
        # Use wire IDs, never the iteration order of an in-memory node dict.
        seen = set()
        for pos in range(records, tail, model.RECORD.size):
            key = struct.unpack_from("<I", raw, pos)[0]
            node = m._nodes.get(key)
            check(
                node is not None and key not in seen and raw.startswith(node.encode(), pos),
                "SWT4 node does not match page",
            )
            seen.add(key)
            m._fixed.extend(_node(pos, node))
        m._fill(tail, end, "history", "journal")
        m._fill(end, offset + model.CAPACITY, "padding", "page")
        m._fill(offset + model.CAPACITY, len(raw), "host", "wrapper")
        return m._finish()

    @classmethod
    def for_native(cls, c):
        """Map a decoded SWT5 carrier, including text only at a matched slot."""
        m = cls(c.raw)
        m._index = c.index
        m._doc = c.doc
        _, _, _, n, desc, _ = modules.HEADER.unpack_from(c.raw, c.directory)
        end = c.doc + n
        m._fixed.extend(_header(c.directory, False))
        if desc:
            m._fixed.extend(_descriptor(c.directory + modules.HEADER.size, c.index))
        m._fixed.extend(_document(c.doc, c.p))
        m._records = array("I", (c.doc + c.index.offset[v.name][0] for v in c.p.items))
        m._fill(m._records[0], end, "_records", "stream")
        m._layout(c, end)
        return m._finish()

    def _layout(self, c, end):
        if c.target == native.PORTABLE:
            self.text_status = "portable"
            return
        self.text_status = "unavailable"
        if c.target in modules.DEVICES:
            self._fill(0, c.directory, "opaque", "prefix")
            if (
                not c.directory
                and end + len(c.image.data) == self.size
                and self._raw.startswith(c.image.data, end)
            ):
                self._text(c.image, end)
            else:
                self._fill(end, self.size, "opaque", "unmatched_text")
            return
        # Derive slot size from checked wire lengths. Re-encoding a multi-MiB
        # document just to locate its desktop slot would duplicate all assets.
        for slot, (codecap, mapcap) in enumerate(modules.SIZES):
            if len(c.image.data) <= codecap and end - c.directory <= mapcap:
                try:
                    _, text, table = native.template(c.target, slot, bool(c.index.canvas))
                except (ValueError, OSError):
                    break
                if (
                    table != c.directory
                    or table + mapcap > self.size
                    or text + codecap > self.size
                    or not self._raw.startswith(c.image.data, text)
                ):
                    break
                self._text(c.image, text)
                blocks = [
                    (table, end, table + mapcap, "directory"),
                    (text, text + self.text_size, text + codecap, "text"),
                ]
                pos = 0
                for start, used, stop, field in sorted(blocks):
                    self._fill(pos, start, "host", "wrapper")
                    kind = "opaque" if any(memoryview(self._raw)[used:stop]) else "padding"
                    self._fill(used, stop, kind, field)
                    pos = stop
                self._fill(pos, self.size, "host", "wrapper")
                return
        # Data-only extraction is allowed on an older or foreign host. Never
        # search the file for a plausible instruction sequence in that case.
        self._fill(0, c.directory, "host", "unmatched")
        self._fill(end, self.size, "host", "unmatched")

    def _text(self, image, base):
        self.text_offset = base
        self.text_size = len(image.data)
        self.text_status = "matched"
        self._fill(base, base + self.text_size, "_text", "slot")
        self._ranges = image.ranges
        self._pcs = array("I")
        self._steps = []
        pos = 0
        for name, (start, end) in self._ranges.items():
            check(pos <= start <= end <= self.text_size, "invalid instruction range")
            if pos < start:
                self._pcs.append(pos)
                self._steps.append(None)
            if start < end:
                self._pcs.append(start)
                self._steps.append(name)
            pos = end
        if pos < self.text_size:
            self._pcs.append(pos)
            self._steps.append(None)
        self._pcs.append(self.text_size)

    def _code(self, name, start, end):
        op = self._index.by[name].op if name is not None else None
        field = {None: "gap", "fn": "prologue", "native": "bytes"}.get(op, "instruction")
        encoding = "native" if op == "native" else "generated"
        arg = "bytes" if op == "native" else None
        return _Span(self.text_offset + start, end - start, "code", field, name, arg, encoding)

    def _iter(self, offset):
        check(type(offset) is int and 0 <= offset < self.size, "offset outside file")
        for k in range(bisect_right(self._starts, offset) - 1, len(self._fixed)):
            block = self._fixed[k]
            if block.kind == "_records":
                first = max(0, bisect_right(self._records, offset) - 1)
                for i in range(first, len(self._records)):
                    item = self._index.p.items[i]
                    for row in _record(self._raw, self._records[i], item):
                        if row.end > offset:
                            yield row
            elif block.kind == "_text":
                first = max(0, bisect_right(self._pcs, offset - self.text_offset) - 1)
                for i in range(first, len(self._steps)):
                    yield self._code(self._steps[i], self._pcs[i], self._pcs[i + 1])
            else:
                yield block

    def _public(self, row):
        result = row._asdict()
        if row.owner is not None:
            lookup = self._index.by if self._index else self._nodes
            result["op"] = lookup[row.owner].op
        if row.kind == "code":
            result["pc"] = row.offset - self.text_offset
        return result

    def at(self, offset, bit=0):
        """Return the containing region and the relative byte and bit within it.

        Input bit selects 0..7 of the requested byte, least significant first.
        The result's offset and size always describe the entire region.
        """
        check(type(bit) is int and 0 <= bit < 8, "bit must be 0..7")
        row = next(self._iter(offset))
        result = self._public(row)
        byte = offset - row.offset
        result.update(byte=byte, bit=8 * byte + bit)
        if row.kind == "code":
            result["pc"] += byte
        return result

    def pc(self, pc, bit=0):
        """Resolve a generated-text byte, never a virtual or load address."""
        check(self.text_offset is not None, "native text unavailable for this file")
        check(type(pc) is int and 0 <= pc < self.text_size, "PC outside native text")
        return self.at(self.text_offset + pc, bit)

    def regions(self, offset=0, limit=32):
        """Page forward from the region containing offset. Resume at next."""
        check(type(limit) is int and 1 <= limit <= 256, "region limit must be 1..256")
        rows = []
        for row in self._iter(offset):
            rows.append(self._public(row))
            if len(rows) == limit:
                break
        return {"regions": rows, "next": row.end if row.end < self.size else None}

    def owned(self, owner):
        """Return one record's exact regions, including descriptor and CPU mirrors."""
        if self._index is None:
            if type(owner) is str and len(owner) <= 10 and owner.isascii() and owner.isdecimal():
                owner = int(owner)
            check(type(owner) is int and owner in self._nodes, "unknown SWT4 node ID")
        else:
            check(type(owner) is str and owner in self._index.by, "unknown SWT5 path")
        rows = list(self._owned.get(owner, ()))
        if self._index is not None:
            pos = self._doc + self._index.offset[owner][0]
            rows.extend(_record(self._raw, pos, self._index.by[owner]))
            if self.text_offset is not None and owner in self._ranges:
                start, end = self._ranges[owner]
                if start < end:
                    rows.append(self._code(owner, start, end))
        return [self._public(r) for r in sorted(rows, key=lambda row: row.offset)]

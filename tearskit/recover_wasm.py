"""Recover WebAssembly v1 file spans, including records nested inside sections.

Expressions stay opaque. This checks metadata framing, not program validity.
"""

from .recover_file import Window

_HEADER = b"\0asm\x01\0\0\0"
_SECTIONS = (
    "custom", "type", "import", "function", "table", "memory", "global",
    "export", "start", "element", "code", "data", "data_count", "tag",
)
# The tag and data count sections have non-numeric positions in the file.
_ORDER = (1, 2, 3, 4, 5, 13, 6, 7, 8, 9, 12, 10, 11)
_KINDS = ("function", "table", "memory", "global", "tag")
_VALUES = (0x7F, 0x7E, 0x7D, 0x7C, 0x7B, 0x70, 0x6F)


def _check(ok):
    if not ok:
        raise ValueError


class _Budget:
    # Shared by all sections and nested records, regardless of input size.
    records = 65534  # Reserve one map row for the header.
    strings = 2 << 20


class _Reader:
    def __init__(self, data, pos, end, budget):
        self.data, self.pos, self.end, self.budget = data, pos, end, budget

    def byte(self):
        _check(self.pos < self.end)
        self.pos += 1
        return self.data[self.pos - 1]

    def u32(self):
        value = 0
        for shift in range(0, 35, 7):
            byte = self.byte()
            _check(shift < 28 or byte < 16)
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError

    def block(self):
        size = self.u32()
        start = self.pos
        self.pos += size
        _check(self.pos <= self.end)
        return _Reader(self.data, start, self.pos, self.budget)

    def string(self):
        part = self.block()
        self.budget.strings -= part.end - part.pos
        _check(self.budget.strings >= 0)
        return self.data[part.pos:part.end].decode("utf-8")

    def count(self, minimum=1):
        n = self.u32()
        self.budget.records -= n
        _check(self.budget.records >= 0 and n * minimum <= self.end - self.pos)
        return n

    def sections(self):
        while self.pos < self.end:
            self.budget.records -= 1
            _check(self.budget.records >= 0)
            yield self.pos, self.byte(), self.block()

    def finish(self):
        _check(self.pos == self.end)


def _empty_signature(r):
    _check(r.byte() == 0x60)
    total = 0
    for _ in range(2):  # Parameter and result types.
        n = r.count()
        total += n
        _check(all(r.byte() in _VALUES for _ in range(n)))
    return total == 0


def _descriptor(r, kind, type_count):
    if kind in (1, 2):
        if kind == 1:
            _check(r.byte() in (0x70, 0x6F))
        flags = r.byte()
        _check(flags in (0, 1) or (kind == 2 and flags == 3))
        low = r.u32()
        high = r.u32() if flags & 1 else low
        _check(low <= high and (kind == 1 or high <= 65536))
    elif kind == 3:
        _check(r.byte() in _VALUES and r.byte() in (0, 1))
    else:
        _check(kind == 4 and r.byte() == 0 and r.u32() < type_count)


def _function_names(section):
    names = {}
    seen = False
    for _, kind, part in section.sections():
        if kind != 1:
            continue
        _check(not seen)
        seen = True
        last = -1
        for _ in range(part.count(2)):
            index = part.u32()
            _check(index > last)
            names[index] = part.string()
            last = index
        part.finish()
    return names


def _row(name, start, end, note, kind="data"):
    return dict(name=name, kind=kind, offset=start, size=end - start, note=note)


def _body(r, index):
    body = r.block()
    offset = body.pos
    locals_count = 0
    for _ in range(body.count(2)):
        locals_count += body.u32()
        _check(locals_count < 1 << 32 and body.byte() in _VALUES)
    _check(body.pos < body.end)  # Leave the entire expression unread.
    return _row(f"wasm.function.{index}", offset, body.end,
                f"WebAssembly function {index} body including locals", "function")


def _segments(r, data, counts):
    """Check data or element metadata as far as the first opaque expression."""
    total = r.count(2 if data else 3)
    for _ in range(total):
        mode = r.u32()
        _check(mode <= (2 if data else 7))
        if mode & 1 == 0:  # Active segment with an offset expression.
            target = r.u32() if mode & 2 else 0
            _check(target < counts[2 if data else 1] and r.end - r.pos >= 2)
            break
        if data:
            r.block()
        elif mode < 4:
            _check(r.byte() == 0)
            for _ in range(r.count()):
                _check(r.u32() < counts[0])
        else:
            _check(r.byte() in (0x70, 0x6F))
            if r.count():
                break
    else:
        r.finish()
    return total


def _describe(data):
    file = _Reader(data, len(_HEADER), len(data), _Budget())
    rows = [_row("wasm.header", 0, file.pos, "WebAssembly magic and version 1")]
    types, functions, bodies = [], [], []
    counts = [0] * len(_KINDS)
    imports = data_segments = 0
    names = start = data_count = None
    exports = {}
    previous = -1
    for offset, section, r in file.sections():
        if section:
            position = _ORDER.index(section)
            _check(position > previous)
            previous = position
        label = _SECTIONS[section]
        if section == 0:
            custom = r.string()
            if custom.isprintable() and custom:
                label += "." + custom
            if custom == "name":
                _check(names is None)
                names = _function_names(r)
        rows.append(_row("wasm." + label, offset, r.end, "WebAssembly section"))
        if section == 0:
            continue
        if section == 1:
            types = [_empty_signature(r) for _ in range(r.count(3))]
        elif section == 2:
            for _ in range(r.count(4)):
                pos = r.pos
                module, field, kind = r.string(), r.string(), r.byte()
                _check(kind < len(counts))
                counts[kind] += 1
                if kind == 0:
                    functions.append(r.u32())
                else:
                    _descriptor(r, kind, len(types))
                if field and module.isprintable() and field.isprintable():
                    name = f"{module}.{field}" if module else field
                    rows.append(_row("wasm.import." + name, pos, r.pos,
                                     f"WebAssembly {_KINDS[kind]} import record"))
            imports = len(functions)
        elif section == 3:
            functions.extend(r.u32() for _ in range(r.count()))
            counts[0] = len(functions)
        elif section in (4, 5, 13):
            kind = {4: 1, 5: 2, 13: 4}[section]
            n = r.count(2)
            counts[kind] += n
            for _ in range(n):
                _descriptor(r, kind, len(types))
        elif section == 6:
            n = r.count(3)
            counts[3] += n
            if n:
                _descriptor(r, 3, len(types))
                continue  # The first global's initializer is opaque.
        elif section == 7:
            seen = set()
            for _ in range(r.count(3)):
                pos = r.pos
                name, kind, index = r.string(), r.byte(), r.u32()
                _check(name not in seen and kind < len(counts) and index < counts[kind])
                seen.add(name)
                if name and name.isprintable():
                    rows.append(_row("wasm.export." + name, pos, r.pos,
                                     f"WebAssembly {_KINDS[kind]} export record"))
                    if kind == 0:
                        exports.setdefault(index, name)
        elif section == 8:
            start = r.u32()
        elif section in (9, 11):
            n = _segments(r, section == 11, counts)
            if section == 11:
                data_segments = n
            continue
        elif section == 12:
            data_count = r.u32()
        elif section == 10:
            _check(r.count(3) == len(functions) - imports)
            bodies = [_body(r, i) for i in range(imports, len(functions))]
            rows.extend(bodies)
        r.finish()

    _check(data_count is None or data_count == data_segments)
    _check(len(bodies) == len(functions) - imports)
    _check(all(t < len(types) for t in functions))
    _check(start is None or (start < len(functions) and types[functions[start]]))
    names = names or {}
    _check(all(i < len(functions) for i in names))
    for index, row in enumerate(bodies, imports):
        name = exports.get(index) or names.get(index)
        if name and name.isprintable():
            row["name"] = name
            row["note"] += " (export)" if index in exports else " (name section)"
    entry = None if start is None or start < imports else bodies[start - imports]["offset"]
    return dict(format="WebAssembly", architecture="wasm", entry=entry, ranges=rows)


def describe(data: bytes):
    """Return file-relative metadata or None for unknown or malformed framing."""
    if not isinstance(data, (bytes, Window)) or not data.startswith(_HEADER):
        return None
    try:
        return _describe(data)
    except ValueError:
        return None

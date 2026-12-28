"""Read file-backed Mach-O metadata for a descriptive map, without loading code.

Thin offsets are local to a bounded slice until a row is emitted. Universal
files have per-slice entry labels and no single process entry. Entry and
symbol rows mark one byte because neither LC_MAIN nor nlist supplies a size.
"""

import struct
from typing import Optional, Union

from .recover_file import Window, unpack_fields


# Each slice has its own byte order and word size, independent of the fat table.
_THIN = {
    b"\xce\xfa\xed\xfe": ("<", False),
    b"\xfe\xed\xfa\xce": (">", False),
    b"\xcf\xfa\xed\xfe": ("<", True),
    b"\xfe\xed\xfa\xcf": (">", True),
}
_FAT = {
    b"\xca\xfe\xba\xbe": (">", False),
    b"\xbe\xba\xfe\xca": ("<", False),
    b"\xca\xfe\xba\xbf": (">", True),
    b"\xbf\xba\xfe\xca": ("<", True),
}
_CPUS = {
    7: "i386",
    12: "arm",
    18: "ppc",
    0x01000007: "x86_64",
    0x0100000C: "arm64",
    0x01000012: "ppc64",
    0x0200000C: "arm64_32",
}
# mach_header.filetype describes the image, independently of LC_MAIN or its host.
_KINDS = {
    1: "object", 2: "executable", 3: "fvmlib", 4: "core",
    5: "preload", 6: "dylib", 7: "dylinker", 8: "bundle",
    9: "dylib-stub", 10: "dsym", 11: "kext-bundle", 12: "fileset",
}
# These linkedit_data_command records describe opaque table extents.
_LINKEDIT = {
    0x1D: ("os.signature", "Mach-O signature region (unverified)"),
    0x1E: ("os.split_info", "Mach-O split segment information"),
    0x26: ("os.function_starts", "Mach-O function starts table"),
    0x29: ("os.data_in_code", "Mach-O data-in-code table"),
    0x2B: ("os.dylib_requirements", "Mach-O library signing requirements"),
    0x2E: ("os.linker_hints", "Mach-O linker optimization hints"),
    0x80000033: ("os.exports", "Mach-O exports trie"),
    0x80000034: ("os.fixups", "Mach-O chained fixups"),
}
_ZERO_FILL = (0x01, 0x0C, 0x12)  # S_ZEROFILL, S_GB_ZEROFILL, S_THREAD_LOCAL_ZEROFILL
_MAX_SLICES = 32
_MAX_COMMANDS = 2048
_MAX_SECTIONS = 2048
_MAX_RANGES = 16384
_MAX_SYMBOLS = 131072  # Records inspected across the entire file.
_MAX_NAME = 191  # Bound each string lookup even in an unterminated table.


def _check(valid):
    if not valid:
        raise ValueError


def _name(raw):
    text = raw.partition(b"\0")[0].decode("utf-8", "replace")
    return text if text.isprintable() and "\ufffd" not in text else ""


def _row(name, offset, size, note, kind="data"):
    return {"name": name, "kind": kind, "offset": offset, "size": size, "note": note}


class _Slice:
    def __init__(self, view, base, rows, expected_arch=None):
        self.view = view
        self.base = base
        self.rows = rows
        self.sections = []
        self.segments = []
        self.tables = {}
        self.entry = self.symtab = None
        layout = _THIN.get(bytes(view[:4]))
        _check(layout is not None)
        self.order, self.wide = layout
        cpu, subtype, kind, count, extent = self.fields("5I", 4)
        _check(cpu in _CPUS and bool(cpu & 0x01000000) == self.wide)
        _check(expected_arch is None or expected_arch == (cpu, subtype))
        _check(kind in _KINDS and 0 < count <= _MAX_COMMANDS)
        self.arch = _CPUS[cpu]
        self.subtype = subtype
        self.bits = 64 if self.wide else 32
        self.kind = _KINDS[kind]
        self.prefix = self.arch + "." if expected_arch is not None else ""
        pos = 32 if self.wide else 28
        self.header_end = pos + extent
        _check(8 * count <= extent and self.header_end <= len(view))
        if self.prefix:
            self.add("slice", 0, len(view), "Universal Mach-O slice")
        self.add("os.header", 0, self.header_end, "Mach-O header and load commands")
        self.commands(pos, count)
        for section in self.sections:
            if section is not None:
                _, length, off, _ = section
                _check(not self.overlaps_table(off, length))
        if self.entry is not None:
            _check(self.header_end <= self.entry < len(view))
            _check(any(a <= self.entry < b for a, b in self.segments))
            _check(not self.overlaps_table(self.entry, 1))
            self.add("entry", self.entry, 1, "LC_MAIN entry point, extent unknown", "function")

    def commands(self, pos, count):
        for _ in range(count):
            _check(pos + 8 <= self.header_end)
            cmd, size = self.fields("II", pos)
            _check(size >= 8 and size % (8 if self.wide else 4) == 0)
            _check(pos + size <= self.header_end)
            if cmd in (1, 0x19):  # LC_SEGMENT, LC_SEGMENT_64
                _check(cmd == (0x19 if self.wide else 1))
                self.segment(pos, size)
            elif cmd == 0x80000028:  # LC_MAIN
                _check(size == 24 and self.entry is None)
                (self.entry,) = self.fields("Q", pos + 8)
            elif cmd == 2:  # LC_SYMTAB
                _check(size == 24 and self.symtab is None)
                self.symtab = self.fields("4I", pos + 8)
                sym, n, strings, length = self.symtab
                extent = n * (16 if self.wide else 12)
                self.table("os.symtab", sym, extent, "Mach-O symbol table")
                self.table("os.strtab", strings, length, "Mach-O symbol strings")
            elif cmd in _LINKEDIT:
                _check(size == 16)
                off, length = self.fields("II", pos + 8)
                name, note = _LINKEDIT[cmd]
                self.table(name, off, length, note)
            pos += size
        _check(pos == self.header_end)

    def fields(self, fmt, pos):
        return unpack_fields(self.order + fmt, self.view, pos)

    def add(self, name, off, size, note, kind="data"):
        if size:
            _check(off + size <= len(self.view) and len(self.rows) < _MAX_RANGES)
            self.rows.append(_row(self.prefix + name, self.base + off, size, note, kind))

    def overlaps_table(self, off, size):
        return any(off < end and start < off + size for start, end in self.tables.values())

    def table(self, name, off, size, note):
        if size:
            _check(name not in self.tables and self.header_end <= off)
            _check(not self.overlaps_table(off, size))
            self.tables[name] = (off, off + size)
            self.add(name, off, size, note)

    def segment(self, pos, size):
        fixed, stride, word = (72, 80, "Q") if self.wide else (56, 68, "I")
        _check(size >= fixed)
        raw, va, mem, off, length, _, _, count, segment_flags = self.fields(
            "16s" + 4 * word + "4I", pos + 8
        )
        _check(size == fixed + stride * count and len(self.sections) + count <= _MAX_SECTIONS)
        _check(length <= mem and va + mem <= 1 << self.bits)
        mapped = va + (mem - length if segment_flags & 1 else 0)  # SG_HIGHVM
        segment = _name(raw)
        if length:
            self.add(segment or "segment", off, length, "Mach-O file-backed segment")
            self.segments.append((off, off + length))
        for i in range(count):
            sect, parent, addr, n, start, _, _, _, flags = self.fields(
                "16s16s" + 2 * word + "5I", pos + fixed + i * stride
            )
            # n_sect is a one-based index counting even empty and virtual sections.
            if not n or (flags & 0xFF) in _ZERO_FILL:
                self.sections.append(None)
                continue
            _check(max(self.header_end, off) <= start and start + n <= off + length)
            _check(va <= addr and addr + n <= va + mem)
            name = _name(sect) or "section"
            group = _name(parent) or segment
            self.add(group + "." + name if group else name, start, n, "Mach-O section")
            if addr - mapped != start - off:
                # Keep the explicit file range, but do not translate conflicting addresses.
                addr = None
            code = bool(flags & 0x80000400) or name == "__text"
            self.sections.append((addr, n, start, "function" if code else "data"))

    def symbols(self):
        """N_SECT supplies a location but no size. Keep only unambiguous labels."""
        sym, count, strings, length = self.symtab
        record = struct.Struct(self.order + ("IBBHQ" if self.wide else "IBBHI"))
        available = _MAX_RANGES - len(self.rows)
        labels = {}
        for i in range(count):
            index, typ, ordinal, _, value = unpack_fields(record, self.view, sym + i * record.size)
            if (typ & 0xEE) != 0x0E or not 0 < ordinal <= len(self.sections):
                continue  # Ignore debug records, imports, absolute and indirect symbols.
            section = self.sections[ordinal - 1]
            if section is None or not 0 < index < length:
                continue
            addr, size, off, kind = section
            if addr is None or not addr <= value < addr + size:
                continue
            start = strings + index
            end = min(start + _MAX_NAME + 1, strings + length)
            raw = bytes(self.view[start:end])
            if b"\0" not in raw:
                continue
            name = _name(raw)
            if not name:
                continue
            location = (off + value - addr, kind)
            if name in labels:
                if labels[name] != location:
                    labels[name] = None
            elif len(labels) < available:
                labels[name] = location
        for name, location in labels.items():
            if location is not None:
                off, kind = location
                note = (
                    "Mach-O symbol in instruction section, extent unknown"
                    if kind == "function"
                    else "Mach-O symbol in data section, extent unknown"
                )
                self.add(name, off, 1, note, kind)


def _universal(view, rows, order, wide):
    (count,) = unpack_fields(order + "I", view, 4)
    record = struct.Struct(order + ("IIQQII" if wide else "5I"))
    end = 8 + count * record.size
    _check(0 < count <= _MAX_SLICES and end <= len(view))
    rows.append(_row("fat.header", 0, end, "Universal Mach-O header and slice table"))
    slices = []
    seen = set()
    for i in range(count):
        cpu, subtype, off, size, align, *_ = unpack_fields(record, view, 8 + i * record.size)
        arch = (cpu, subtype)
        _check(arch not in seen)
        seen.add(arch)
        _check(align < (64 if wide else 32) and off % (1 << align) == 0)
        _check(end <= off and size >= 28 and off + size <= len(view))
        slices.append((off, size, arch))
    # Validate disjoint extents before examining any slice. Never recurse into fat files.
    slices.sort()
    for off, size, _ in slices:
        _check(off >= end)
        end = off + size

    def part(off, size):
        if isinstance(view, Window):
            return Window(view.read, size, view.base + off)
        return view[off:off + size]

    return [_Slice(part(off, size), off, rows, arch) for off, size, arch in slices]


def _populate_identity(identity, slices, universal):
    first = slices[0]
    identity.update(
        kind=first.kind if all(s.kind == first.kind for s in slices) else "mixed",
        bits=first.bits if all(s.bits == first.bits for s in slices) else None,
        architectures=list(dict.fromkeys(s.arch for s in slices)),
    )
    if universal:
        identity["slices"] = [
            dict(architecture=s.arch, subtype=s.subtype, kind=s.kind, bits=s.bits)
            for s in slices
        ]
    else:
        identity.pop("slices", None)  # A reused output dict may describe a previous fat file.


def describe(data: Union[bytes, Window], *, layout_only=False, identity=None) -> Optional[dict]:
    """Return whole-file ranges, or None for invalid input.

    layout_only omits symbol labels but validates the same table extents.
    On success, identity receives kind, bits and distinct architectures in file
    order. Universal files also report individual slices, with "mixed" for a
    differing overall kind and None for an inconsistent overall bit width.
    """
    try:
        view = data if isinstance(data, Window) else memoryview(data)
        fat = _FAT.get(bytes(view[:4]))
        rows = []
        slices = _universal(view, rows, *fat) if fat else [_Slice(view, 0, rows)]
        # Give structural metadata priority. Never inspect a partial table for unique names.
        if not layout_only:
            budget = _MAX_SYMBOLS
            for image in slices:
                if image.symtab and image.symtab[1] <= budget and len(rows) < _MAX_RANGES:
                    budget -= image.symtab[1]
                    image.symbols()
        if identity is not None:
            _populate_identity(identity, slices, fat is not None)
        return {
            "format": "Universal Mach-O" if fat else "Mach-O",
            "architecture": "universal" if fat else slices[0].arch,
            "entry": None if fat else slices[0].entry,
            "ranges": rows,
        }
    except (ValueError, struct.error):
        return None

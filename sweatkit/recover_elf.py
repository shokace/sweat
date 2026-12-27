"""Read ELF file extents and explicit symbol evidence without loading the image.

Only ordinary ELF32/64 tables are supported. Extended section indices and
counts exceed the header budgets. Compressed contents are never expanded.
"""

import struct
from typing import NamedTuple, Optional

from .recover_file import unpack_fields


# Reject oversized header tables. Symbol inspection and output each have one
# budget for the entire file, independent of the number of symbol tables.
_MAX_PROGRAMS = 256
_MAX_SECTIONS = 4096
_MAX_SYMBOLS = 65536
_MAX_LABELS = 4096
_MAX_NAME = 191

_FORMATS = {
    1: ("16xHHIIIIIHHHHHH", "8I", "10I", "IIIBBH"),
    2: ("16xHHIQQQIHHHHHH", "II6Q", "II4QIIQQ", "IBBHQQ"),
}
_MACHINES = {
    2: "sparc", 3: "x86", 4: "m68k", 8: "mips", 20: "ppc", 21: "ppc64",
    40: "arm", 43: "sparc64", 50: "ia64", 62: "x86_64", 83: "avr",
    94: "xtensa", 183: "arm64", 247: "bpf",
}
_SEGMENTS = {
    1: "PT_LOAD", 2: "PT_DYNAMIC", 3: "PT_INTERP", 4: "PT_NOTE",
    6: "PT_PHDR", 7: "PT_TLS", 0x6474E550: "PT_GNU_EH_FRAME",
    0x6474E552: "PT_GNU_RELRO",
}
_SYMTABS = {2: "SHT_SYMTAB", 11: "SHT_DYNSYM"}
_STRTAB, _NOBITS = 3, 8
_EXECINSTR, _TLS, _COMPRESSED = 4, 0x400, 0x800


class _Section(NamedTuple):
    name: int
    type: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    alignment: int
    stride: int

    @property
    def backed(self):
        return self.type not in (0, _NOBITS) and self.size > 0


def _row(name, offset, size, note, kind="data"):
    return dict(name=name, kind=kind, offset=offset, size=size, note=note)


def _name(data, strings, index):
    """Never search outside the linked string table or copy a long name."""
    if not strings or strings.flags & _COMPRESSED or not 0 < index < strings.size:
        return None
    start = strings.offset + index
    stop = min(start + _MAX_NAME + 1, strings.offset + strings.size)
    end = data.find(b"\0", start, stop)
    if end <= start:
        return None
    try:
        name = data[start:end].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return name if name.isprintable() and not name.isspace() else None


def _valid_sections(data, sections, names, symbol, limit, reserved):
    if sections and any(sections[0]):  # Only extended numbering uses slot zero.
        return False
    if names and (names >= len(sections) or sections[names].type != _STRTAB):
        return False
    spans = list(reserved)
    for section in sections:
        if not section.type:
            continue
        if names and section.name and not sections[names].flags & _COMPRESSED:
            if section.name >= sections[names].size:
                return False
        align = section.alignment
        if align and (align & (align - 1) or section.address % align):
            return False
        if section.address + section.size > limit:
            return False
        if section.type == _NOBITS:
            continue
        end = section.offset + section.size
        if end > len(data):
            return False
        if section.size:
            spans.append((section.offset, end))
        if section.flags & _COMPRESSED:
            continue
        if section.type == _STRTAB and section.size:
            if data[section.offset] or data[end - 1]:
                return False
        if section.type in _SYMTABS and (
            section.stride != symbol.size
            or section.size < symbol.size
            or section.size % symbol.size
            or section.info > section.size // symbol.size
            or section.link >= len(sections)
            or sections[section.link].type != _STRTAB
        ):
            return False
    # Segments can contain sections and headers. Sections cannot share bytes.
    boundary = 0
    for start, end in sorted(spans):
        if start < boundary:
            return False
        boundary = end
    return True


def _symbols(data, sections, record, relocatable, arm):
    remaining, labels = _MAX_SYMBOLS, _MAX_LABELS
    for table in sections:
        if table.type not in _SYMTABS or table.flags & _COMPRESSED:
            continue
        strings = sections[table.link]
        count = min(remaining, table.size // record.size)
        remaining -= count
        for i in range(1, count):  # STN_UNDEF at index zero
            fields = unpack_fields(record, data, table.offset + i * record.size)
            if record.size == 16:
                index, value, size, info, _, target = fields
            else:
                index, info, _, target, value, size = fields
            ty = info & 15
            if ty not in (1, 2) or not size or not 0 < target < len(sections):
                continue
            section = sections[target]
            if not section.backed or section.flags & (_TLS | _COMPRESSED):
                continue
            if section.type in _SYMTABS or section.type == _STRTAB:
                continue
            if ty == 2:
                if not section.flags & _EXECINSTR:
                    continue
                if arm:
                    value &= ~1  # ARM function values can carry the Thumb state bit.
            delta = value if relocatable else value - section.address
            if delta < 0 or delta + size > section.size:
                continue
            name = _name(data, strings, index)
            if name:
                evidence = "STT_FUNC" if ty == 2 else "STT_OBJECT"
                note = f"ELF {_SYMTABS[table.type]} symbol {i} records {evidence} {name!r}."
                kind = "function" if ty == 2 else "data"
                yield _row(name, section.offset + delta, size, note, kind)
                labels -= 1
                if not labels:
                    return


def describe(data: bytes, *, readonly=None, layout_only=False, identity=None) -> Optional[dict]:
    """Return file offsets from a standard ELF object, executable or shared image.

    After verifying the full observations, callers can request layout_only to
    skip symbol enumeration. Symbol table and mapping checks still apply.
    """
    if len(data) < 16 or not data.startswith(b"\x7fELF") or data[6] != 1:
        return None
    cls, encoding = data[4:6]
    if cls not in _FORMATS or encoding not in (1, 2):
        return None
    order = "<" if encoding == 1 else ">"
    header, program, section, symbol = (struct.Struct(order + f) for f in _FORMATS[cls])
    if len(data) < header.size:
        return None
    (typ, machine, version, entry, ph, sh, _, size, ps, pn, ss, sn, names) = (
        unpack_fields(header, data)
    )
    if typ not in (1, 2, 3) or version != 1 or size != header.size:
        return None

    bits = 32 if cls == 1 else 64
    limit = 1 << bits
    arch = _MACHINES.get(machine, f"elf-machine-{machine}")
    if machine in (243, 258):
        arch = ("riscv" if machine == 243 else "loongarch") + str(bits)
    endian = "little" if encoding == 1 else "big"
    kind = {1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN"}[typ]
    rows = [_row("elf.header", 0, size, f"ELF{bits} {endian}-endian {kind} header.")]
    reserved = [(0, size)]
    for label, start, stride, count, record, maximum in (
        ("program", ph, ps, pn, program, _MAX_PROGRAMS),
        ("section", sh, ss, sn, section, _MAX_SECTIONS),
    ):
        if not count:
            if start or stride not in (0, record.size):
                return None
            continue
        end = start + stride * count
        if start < size or stride != record.size or count > maximum or end > len(data):
            return None
        reserved.append((start, end))
        note = f"ELF {label} header table."
        rows.append(_row(f"elf.{label}_headers", start, end - start, note))

    sections = [_Section(*unpack_fields(section, data, sh + i * ss)) for i in range(sn)]
    if not _valid_sections(data, sections, names, symbol, limit, reserved):
        return None
    strings = sections[names] if names else None
    for i, item in enumerate(sections):
        if item.backed:
            name = _name(data, strings, item.name)
            note = f"ELF section {i}" + (f" named {name!r}" if name else "")
            note += " (SHF_EXECINSTR)." if item.flags & _EXECINSTR else "."
            rows.append(_row(name or f"elf.section.{i}", item.offset, item.size, note))

    # An entry is an address, not a size or a function boundary. Only a
    # consistent file-backed executable load mapping can identify its byte.
    candidates = set()
    has_entry = typ in (2, 3) and entry != 0
    if machine == 40:
        entry &= ~1
    for i in range(pn):
        fields = unpack_fields(program, data, ph + i * ps)
        if cls == 1:
            ty, off, addr, _, length, memory, flags, align = fields
        else:
            ty, flags, off, addr, _, length, memory, align = fields
        if not ty:
            continue
        if length and off + length > len(data):
            return None
        if ty in (1, 7):  # PT_LOAD, PT_TLS
            if length > memory or addr + memory > limit:
                return None
            if align and (align & (align - 1) or (addr - off) % align):
                return None
        if ty == 1 and has_entry and addr <= entry < addr + memory:
            delta = entry - addr
            candidates.add(off + delta if flags & 1 and delta < length else None)
        if length:
            label = _SEGMENTS.get(ty, f"type {ty:#x}")
            access = "".join(c if flags & bit else "-" for c, bit in zip("RWX", (4, 2, 1)))
            note = f"ELF {label} segment {i} ({access}), file-backed bytes."
            rows.append(_row(f"elf.segment.{i}", off, length, note))

    if not layout_only:
        rows.extend(_symbols(data, sections, symbol, typ == 1, machine == 40))
    if readonly is not None and cls == 2 and encoding == 1 and data[7] in (0, 3):
        # Collect only plain, allocated, read-only text data. Never trust the
        # spelling of a section name in a sidecar as authority to edit bytes.
        segments = [unpack_fields(program, data, ph + i * ps) for i in range(pn)]
        for item in sections:
            if (item.type != 1 or item.flags != 2 or not item.size
                    or _name(data, strings, item.name) != ".rodata"):
                continue
            start, end = item.offset, item.offset + item.size
            owners = [p for p in segments if p[0] and p[5]
                      and p[2] < end and p[2] + p[5] > start]
            if len(owners) == 1:
                ty, flags, off, addr, _, length, _, _ = owners[0]
                if (ty == 1 and flags == 4 and off <= start and end <= off + length
                        and item.address == addr + start - off):
                    readonly.append((start, end))
    if identity is not None:
        # ET_DYN covers shared libraries and position-independent executables.
        # Preserve the declared type rather than guessing based on the suffix.
        identity.update(bits=bits, byte_order=endian, kind=kind)
    return {
        "format": "ELF",
        "architecture": arch,
        "entry": candidates.pop() if len(candidates) == 1 else None,
        "ranges": rows,
    }

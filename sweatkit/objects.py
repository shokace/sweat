"""Write linkable position-independent functions and unflashed device images."""

import json
import os
import re
import struct
import tempfile
from pathlib import Path

from .images import digest, locked
from .machine import Image
from .modules import check


def align(n, a):
    return (n + a - 1) & -a


def symbols(im, prefix):
    check(re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,62}", prefix), "invalid external symbol")
    result = []
    for fn, end in im.ends.items():
        name = prefix if fn == im.index.p.entry else prefix + "__" + fn.replace(".", "__")
        pos = im.starts[fn]
        result.append((name, pos, end - pos))
    check(
        len(set(x[0] for x in result)) == len(result), "ambiguous external names; rename a function"
    )
    return result


def elf(im, prefix):
    # All internal references are resolved within one section using PC-relative branches.
    arch = im.isa
    short = arch in ("rv32im", "thumbv7m", "xtensa")
    thumb = arch == "thumbv7m"
    machine = {"xtensa": 94, "rv32im": 243, "thumbv7m": 40, "aarch64": 183, "x86_64": 62}[arch]
    header = struct.Struct("<16sHHIIIIIHHHHHH" if short else "<16sHHIQQQIHHHHHH")
    sh = struct.Struct("<10I" if short else "<IIQQQQIIQQ")
    sym = struct.Struct("<IIIBBH" if short else "<IBBHQQ")
    strings = bytearray(b"\0")
    syms = bytearray(sym.size)

    def symbol(name, offset, size, kind):
        nameoff = len(strings)
        strings.extend(name.encode() + b"\0")
        syms.extend(
            sym.pack(nameoff, offset, size, kind, 0, 1)
            if short
            else sym.pack(nameoff, kind, 0, 1, offset, size)
        )

    if thumb:
        symbol("$t", 0, 0, 0)
    if arch == "aarch64":
        symbol("$x", 0, 0, 0)
    global_start = len(syms) // sym.size
    for name, start, size in symbols(im, prefix):
        symbol(name, start | int(thumb), size, 0x12)
    names = b"\0.text\0.symtab\0.strtab\0.shstrtab\0.note.GNU-stack\0"
    content = bytearray(header.size)
    sections = bytearray(sh.size)

    def section(name, kind, flags, data, alignment, link=0, info=0, entsize=0):
        pos = align(len(content), alignment)
        content.extend(bytes(pos - len(content)))
        sections.extend(
            sh.pack(
                names.index(name), kind, flags, 0, pos, len(data), link, info, alignment, entsize
            )
        )
        content.extend(data)

    section(b".text", 1, 6, im.data, 16)
    section(b".symtab", 2, 0, syms, 4 if short else 8, 3, global_start, sym.size)
    section(b".strtab", 3, 0, strings, 1)
    section(b".shstrtab", 3, 0, names, 1)
    section(b".note.GNU-stack", 1, 0, b"", 1)
    content.extend(bytes((-len(content)) % 8))
    ident = b"\x7fELF" + bytes([1 if short else 2, 1, 1])
    content[: header.size] = header.pack(
        ident,
        1,
        machine,
        1,
        0,
        0,
        len(content),
        0x05000000 if thumb else 0x300 if arch == "xtensa" else 0,
        header.size,
        0,
        0,
        sh.size,
        6,
        4,
    )
    return bytes(content + sections)


def macho(im, prefix):
    # Single section with no split-at-symbol attribute. Calls within it stay in range.
    syms = bytearray()
    strings = bytearray(b"\0")
    for name, start, _ in symbols(im, prefix):
        syms.extend(struct.pack("<IBBHQ", len(strings), 0xF, 1, 0, start))
        strings.extend(b"_" + name.encode() + b"\0")
    strings.extend(bytes((-len(strings)) % 8))
    arm = im.isa == "aarch64"
    count = len(syms) // 16
    commands = 152 + 24 + 24 + 80
    offset = align(32 + commands, 16)
    symoff = align(offset + len(im.data), 8)
    data = bytearray(
        struct.pack(
            "<8I",
            0xFEEDFACF,
            0x100000C if arm else 0x1000007,
            0 if arm else 3,
            1,
            4,
            commands,
            0,
            0,
        )
    )
    data.extend(
        struct.pack("<II16s4Q4I", 0x19, 152, b"", 0, len(im.data), offset, len(im.data), 7, 5, 1, 0)
    )
    data.extend(
        struct.pack(
            "<16s16sQQ8I",
            b"__text",
            b"__TEXT",
            0,
            len(im.data),
            offset,
            4,
            0,
            0,
            0x80000400,
            0,
            0,
            0,
        )
    )
    data.extend(struct.pack("<6I", 0x32, 24, 1, 12 << 16, 0, 0))
    data.extend(struct.pack("<6I", 2, 24, symoff, count, symoff + len(syms), len(strings)))
    data.extend(struct.pack("<20I", 11, 80, 0, 0, 0, count, count, 0, *([0] * 12)))
    data.extend(bytes(offset - len(data)))
    data.extend(im.data)
    data.extend(bytes(symoff - len(data)))
    return bytes(data + syms + strings)


def coff(im, prefix):
    syms = bytearray()
    strings = bytearray()
    for name, start, _ in symbols(im, prefix):
        if len(name) <= 8:
            key = name.encode()
        else:
            key = struct.pack("<II", 0, len(strings) + 4)
            strings.extend(name.encode() + b"\0")
        syms.extend(struct.pack("<8sIHHBB", key, start, 1, 0x20, 2, 0))
    hdr = struct.pack(
        "<HHIIIHH",
        0xAA64 if im.isa == "aarch64" else 0x8664,
        1,
        0,
        60 + len(im.data),
        len(syms) // 18,
        0,
        0,
    )
    text = struct.pack("<8sIIIIIIHHI", b".text", 0, 0, len(im.data), 60, 0, 0, 0, 0, 0x60500020)
    return hdr + text + im.data + bytes(syms) + struct.pack("<I", len(strings) + 4) + bytes(strings)


def obj(im, prefix):
    return (
        macho
        if im.target.startswith("macos-")
        else coff
        if im.target.startswith("windows-")
        else elf
    )(im, prefix)


def header(im, prefix):
    word = f"uint{im.bits}_t"
    # Buffer register is volatile from the caller's perspective (e.g. MMIO).
    lines = [
        "#pragma once",
        "#include <stdint.h>",
        *(
            [
                "#if !defined(__XTENSA_CALL0_ABI__)",
                '#error "Sweat Xtensa requires the CALL0 ABI"',
                "#endif",
            ]
            if im.isa == "xtensa"
            else []
        ),
        "#ifdef __cplusplus",
        'extern "C" {',
        "#endif",
        f"#define {prefix}_SPAN {im.index.span}u",
    ]
    for name, _, _ in symbols(im, prefix):
        lines.append(f"{word} {name}({word} a, {word} b, volatile uint8_t *memory, {word} length);")
    lines.extend(["#ifdef __cplusplus", "}", "#endif", ""])
    return "\n".join(lines).encode()


def firmware(im, address, stack, memory):
    check(im.isa in ("thumbv7m", "rv32im"), "firmware supports thumbv7m and rv32im")
    check(
        stack is not None and memory is not None,
        "provide the board's --stack and --memory addresses",
    )
    check(
        0 <= address < 1 << 32
        and 0 < stack < 1 << 32
        and 0 <= memory < 1 << 32
        and memory + im.index.span <= 1 << 32
        and memory % 4 == 0,
        "invalid board addresses",
    )
    check(address + len(im.data) + 88 <= 1 << 32, "firmware outside 32-bit space")
    if im.isa == "thumbv7m":
        check(address % 128 == 0 and stack % 8 == 0, "align vectors to 128 and stack to 8 bytes")
        halt = address + 77
        vectors = struct.pack("<16I", stack, address + 65, *([halt] * 14))
        stub = struct.pack(
            "<8H2I",
            0x2000,
            0x2100,
            0x4A02,
            0x4B03,
            0xF000,
            0xF806,
            0xE7FE,
            0xBF00,
            memory,
            im.index.span,
        )
        return vectors + stub + im.data
    check(address % 4 == 0 and stack % 16 == 0, "align code to 4 and stack to 16 bytes")

    def load(r, v):
        return [
            (v + 2048) & 0xFFFFF000 | (r << 7) | 0x37,
            ((v & 4095) << 20) | (r << 15) | (r << 7) | 0x13,
        ]

    return (
        struct.pack(
            "<10I",
            *load(2, stack),
            0x513,
            0x593,
            *load(12, memory),
            *load(13, im.index.span),
            0x8000EF,
            0x6F,
        )
        + im.data
    )


def ihex(data, base):
    check(0 <= base and base + len(data) <= 1 << 32, "invalid HEX address range")
    lines = []

    def line(off, kind, raw):
        row = struct.pack(">BHB", len(raw), off, kind) + raw
        lines.append(":" + row.hex().upper() + f"{(-sum(row)) & 255:02X}")

    upper = None
    at = 0
    while at < len(data):
        addr = base + at
        if addr >> 16 != upper:
            upper = addr >> 16
            line(0, 4, upper.to_bytes(2, "big"))
        count = min(16, len(data) - at, 65536 - (addr & 65535))
        line(addr & 65535, 0, data[at : at + count])
        at += count
    line(0, 1, b"")
    return ("\n".join(lines) + "\n").encode()


def save(path, data):
    check(not path.is_symlink() and not path.exists(), "choose a fresh export path")
    with locked(path):
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            src = Path(tmp) / "data"
            src.write_bytes(data)
            src.chmod(0o600)
            with src.open("rb+") as f:
                os.fsync(f.fileno())
            os.link(src, path)


def export(a, c, hw):
    target = a.target or (hw["target"] if c.target == "portable" else c.target)
    kind = a.format
    if kind == "portable":
        target = "portable"
        data = c.p.portable()
    else:
        im = Image(c.index, target, c.image.variant if c.target == target and c.image else 0)
        if kind == "obj":
            data = obj(im, a.symbol)
        elif kind == "header":
            data = header(im, a.symbol)
        elif kind == "bin":
            data = im.data
        elif kind == "firmware":
            data = firmware(im, a.address, a.stack, a.memory)
        elif kind == "hex":
            data = ihex(
                im.data
                if a.stack is None and a.memory is None
                else firmware(im, a.address, a.stack, a.memory),
                a.address,
            )
        elif kind == "map":
            data = json.dumps(
                dict(
                    project=c.p.project.hex(),
                    revision=c.revision,
                    target=target,
                    symbols=symbols(im, a.symbol),
                    registers=im.registers,
                    code_sha256=digest(im.data),
                    offsets={
                        path: [start, end - start] for path, (start, end) in im.ranges.items()
                    },
                ),
                separators=(",", ":"),
            ).encode()
        else:
            raise ValueError("unknown export format")
    save(a.out, data)
    return dict(
        file=str(a.out),
        format=kind,
        target=target,
        revision=c.revision,
        sha256=digest(data),
        bytes=len(data),
        opaque=c.index.opaque,
    )

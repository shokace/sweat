"""Whole-image reader for first-party native desktop projects.

The image is already complete. Read the OS headers to verify target, entry
and linear file mapping. No header writing, relocation or instruction generation.
"""

import io
import struct
import zipfile
from pathlib import Path

from .pair_format import TARGETS, require, sha

MARKER = b"SWT6:IMAGE:v1!!!"
PROBES_SHA256 = "778760835eb6cb58941fe57d1740f1ef3cdf178a3237e03c15aeed612b9cde8b"
HOME = Path(__file__).resolve().parents[1]
BANK = HOME / "packs" / "probes-v1.zip"
if not BANK.exists() and (HOME / "support" / "probes-v1.zip").is_file():
    BANK = HOME / "support" / "probes-v1.zip"


def _fields(data, pos, fmt):
    record = struct.Struct("<" + fmt)
    require(0 <= pos <= len(data) - record.size, "image header outside file")
    return record.unpack_from(data, pos)


def _elf(data, arm):
    require(data.startswith(b"\x7fELF\x02\x01\x01"), "expected ELF64 little endian")
    typ, machine, version, entry, first, _, _, size, stride, count = _fields(
        data, 16, "HHIQQQIHHH"
    )
    require(
        typ in (2, 3)
        and machine == (183 if arm else 62)
        and version == 1
        and size == 64
        and stride == 56
        and 0 < count <= 256
        and first >= 64,
        "unsupported ELF type, architecture or program table",
    )
    segments = []
    for i in range(count):
        ty, flags, off, addr, _, extent, mem, alignment = _fields(
            data, first + stride * i, "IIQQQQQQ"
        )
        if ty != 1:
            continue
        require(
            extent <= mem
            and off + extent <= len(data)
            and (
                alignment <= 1
                or not alignment & (alignment - 1)
                and addr % alignment == off % alignment
            )
            and flags & 3 != 3,
            "invalid ELF load segment",
        )
        if extent:
            segments.append((off, extent, addr, bool(flags & 1)))
    base = _flat(data, segments)
    return base, entry - base, len(data), segments


def _pe(data, arm):
    require(data.startswith(b"MZ"), "expected Windows executable")
    (start,) = _fields(data, 60, "I")
    signature, cpu, n, _, _, _, size, flags = _fields(data, start, "4sHHIIIHH")
    require(
        start >= 64
        and signature == b"PE\0\0"
        and cpu == (0xAA64 if arm else 0x8664)
        and 0 < n <= 96
        and size >= 112
        and flags & 2
        and not flags & 0x2000,
        "unsupported PE type or architecture",
    )
    header = start + 24
    magic, entry, base, alignment, rawalign = _fields(data, header, "H14xI4xQII")
    total, headers = _fields(data, header + 56, "II")
    require(
        magic == 0x20B
        and base % 65536 == 0
        and base
        and 512 <= rawalign <= 65536
        and not rawalign & (rawalign - 1)
        and alignment >= rawalign
        and not alignment & (alignment - 1)
        and header + size + n * 40 <= headers <= len(data) <= total
        and headers % rawalign == 0,
        "invalid PE32+ header or file alignment",
    )
    segments = [(0, headers, base, False)]
    for i in range(n):
        pos = header + size + 40 * i
        virtual, addr, length, off, access = _fields(data, pos + 8, "IIII12xI")
        require(
            not (access & 0x20000000 and access & 0x80000000)
            and addr % alignment == 0
            and addr + max(virtual, length) <= total,
            "invalid PE section",
        )
        if length:
            require(
                off % rawalign == 0 and length % rawalign == 0,
                "invalid PE file offsets",
            )
            segments.append((off, length, base + addr, bool(access & 0x20000000)))
    require(base == _flat(data, segments), "invalid PE base")
    return base, entry, len(data), segments


def _macho(data, arm):
    magic, cpu, _, kind, n, extent, _, _ = _fields(data, 0, "8I")
    require(
        magic == 0xFEEDFACF
        and cpu == (0x100000C if arm else 0x1000007)
        and kind == 2
        and 0 < n <= 512
        and extent + 32 <= len(data),
        "unsupported Mach-O type or architecture",
    )
    pos = 32
    entry = sig = None
    segments = []
    for _ in range(n):
        cmd, size = _fields(data, pos, "II")
        require(
            size >= 8 and size % 8 == 0 and pos + size <= 32 + extent,
            "invalid Mach-O command",
        )
        if cmd == 25:
            addr, mem, off, length, _, access, count, _ = _fields(
                data, pos + 24, "QQQQIIII"
            )
            require(
                size == 72 + 80 * count and length <= mem and access & 6 != 6,
                "invalid Mach-O segment",
            )
            if length:
                segments.append((off, length, addr, bool(access & 4)))
        elif cmd == 0x80000028:
            require(size == 24 and entry is None, "invalid Mach-O entry")
            (entry,) = _fields(data, pos + 8, "Q")
        elif cmd == 29:
            require(size == 16 and sig is None, "invalid signature command")
            sig, length = _fields(data, pos + 8, "II")
            require(
                sig + length == len(data)
                and length >= 20
                and data[sig : sig + 4] == b"\xfa\xde\x0c\xc0",
                "invalid signature extent",
            )
        pos += size
    require(
        pos == extent + 32 and entry is not None and sig is not None,
        "supply the complete signed Mac image with its entry and signature",
    )
    return _flat(data, segments), entry, sig, segments


def _flat(data, segments):
    require(segments and segments[0][0] == 0, "missing mapped header")
    base = segments[0][2]
    cursor = 0
    for off, size, va, _ in segments:
        require(
            off == cursor and off + size <= len(data) and va == base + off,
            "image requires a linear, fully file-backed layout",
        )
        cursor = off + size
    require(cursor == len(data) and base + cursor <= 1 << 64, "unmapped image region")
    return base


def layout(spec, data):
    target = spec["target"]
    require(
        target in TARGETS
        and spec["kind"] == "image"
        and data.count(MARKER) == 1
        and MARKER in data[:4096],
        "expected a first-party SWT6 whole image",
    )
    system, cpu = target.split("-")
    reader = {"macos": _macho, "linux": _elf, "windows": _pe}[system]
    base, entry, sig, segments = reader(data, cpu == "arm64")
    rows = {r["name"]: r for r in spec["ranges"]}
    row = rows.get("entry", {})
    require(
        row.get("kind") == "function"
        and row["offset"] == entry
        and entry + row["size"] <= sig
        and (cpu != "arm64" or entry % 4 == 0)
        and any(
            x and off <= entry and entry + row["size"] <= off + size
            for off, size, _, x in segments
        ),
        "map the OS entry as a function named entry",
    )
    require(
        any(
            r["kind"] == "data" and r["offset"] == 0 and r["size"] <= entry
            for r in spec["ranges"]
        ),
        "describe the image header as data",
    )
    if sig != len(data):
        require(
            any(
                r["kind"] == "data"
                and r["offset"] == sig
                and r["size"] == len(data) - sig
                for r in spec["ranges"]
            ),
            "describe the entire OS signature as data",
        )
    return base, entry, sig


def example(target):
    """Read an existing complete example and its matching sidecar. No synthesis."""
    from . import pair

    require(target in TARGETS, "choose a desktop target for the bundled example")
    data = BANK.read_bytes()
    require(sha(data) == PROBES_SHA256, "native sample bank differs from release")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        prefix = target + "/Probe"
        p = pair.parse(
            archive.read(prefix + (".exe" if target.startswith("windows-") else "")),
            archive.read(prefix + ".swt"),
        )
    require(
        p.spec["target"] == target and p.spec["kind"] == "image",
        "unexpected native sample",
    )
    return p

"""Recognize a conventional non-solid NSIS overlay without running its installer.

Only the bounded stored or raw-DEFLATE manifest is expanded. Member data stays opaque. Never
evaluate an installer script, resolve an installation path or write a member.
All returned offsets refer to the original on-disk installer.
"""

import re
import struct
import zlib

from .recover_file import unpack_fields

MAGIC = b"\xef\xbe\xad\xdeNullsoftInst"
MAX_HEADER = 2 << 20
MAX_MEMBERS = 1024
CHUNK = 64 << 10


def _row(name, offset, size, note):
    return dict(name="nsis." + name, kind="data", offset=offset, size=size, note=note)


def _block(data, pos, end):
    if pos + 4 > end:
        return None
    word, = unpack_fields("<I", data, pos)
    length = word & 0x7fffffff
    if length > end - pos - 4:
        return None
    return pos + 4, length, bool(word >> 31)


def _inflate(data, block, limit):
    offset, length, compressed = block
    if length > MAX_HEADER or (not compressed and length > limit):
        return None
    stream = zlib.decompressobj(-15) if compressed else None
    output = bytearray()
    for i in range(0, length, CHUNK):
        chunk = data[offset + i:offset + min(length, i + CHUNK)]
        if stream is not None:
            try:
                chunk = stream.decompress(chunk, limit + 1 - len(output))
            except zlib.error:
                return None
            if stream.unconsumed_tail or stream.unused_data or len(chunk) > limit - len(output):
                return None
        output.extend(chunk)
    if stream is not None and not stream.eof:
        return None
    return bytes(output)


def _filenames(header):
    """Collect literal output names by data-block offset from a 32-bit header."""
    names = {}
    if len(header) < 44:
        return names
    entries, count, strings, _, end = struct.unpack_from("<5I", header, 20)
    if not (44 <= entries <= strings < end <= len(header)
            and count <= 65536 and entries + count * 28 == strings):
        return names
    unicode_names = header[strings:strings + 2] == b"\0\0"
    width = 2 if unicode_names else 1
    for i in range(count):
        kind, _, index, block = struct.unpack_from("<4I", header, entries + 28 * i)
        if kind != 20 or index > (end - strings) // width:
            continue
        start = strings + index * width
        value = header[start:min(end, start + 260 * width)]
        try:
            name = value.decode("utf-16le" if unicode_names else "latin1").split("\0", 1)[0]
        except UnicodeDecodeError:
            continue
        if name.isprintable() and re.fullmatch(r"[^/\\:]{1,255}", name):
            names.setdefault(block, set()).add(name)
    return {pos: next(iter(group)) for pos, group in names.items() if len(group) == 1}


def describe(data, start, *, layout_only=False):
    if start + 28 > len(data) or data[start + 4:start + 20] != MAGIC:
        return []
    flags, header_size, archive_size = unpack_fields("<I16xII", data, start)
    if archive_size < 32 or start + archive_size > len(data):
        return []
    rows = [_row("package", start, archive_size, "NSIS Windows installer overlay.")]
    if layout_only or not 0 < header_size <= MAX_HEADER:
        return rows
    end = start + archive_size - (0 if flags & 4 else 4)
    first = _block(data, start + 28, end)
    if first is None:
        return rows
    header = _inflate(data, first, header_size)
    if header is None or len(header) != header_size:
        return rows
    names = _filenames(header)
    base = pos = first[0] + first[1]
    rows.append(_row("manifest", start + 28, pos - start - 28,
                     f"NSIS metadata, {len(header)} bytes expanded."))
    for i in range(MAX_MEMBERS):
        block = _block(data, pos, end)
        if block is None:
            break
        offset, size, compressed = block
        name = names.get(pos - base)
        label = f"block.{i}" if not name else "member." + name
        note = "Compressed block" if compressed else "Stored block"
        if name:
            note += " for " + name
        rows.append(_row(label, pos, size + 4, note))
        pos = offset + size
    return rows

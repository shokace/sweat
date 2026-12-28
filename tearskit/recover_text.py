"""Find direct, case-sensitive text encodings at byte offsets in a recovery source."""

import json

from . import pair_format as fmt
from .pair_format import require
from .recover_file import MAX_LENGTH, Source

ENCODINGS = ("utf-8", "utf-16le", "utf-16be")
MAX_TEXT = 256
MAX_PAGE = 64
MAX_SCAN = 16 << 20
CHUNK = 64 << 10
CONTEXT = 64
MAX_BYTES = 8 << 10


def _hits(data, first, stop, patterns, remaining):
    # The first remaining + 1 starts per encoding suffice even when all three
    # coincide. The extra start tells us where to resume a full page.
    hits = {}
    for name, needle in patterns:
        pos = first
        for _ in range(remaining + 1):
            pos = data.find(needle, pos, stop + len(needle) - 1)
            if pos < 0:
                break
            hits.setdefault(pos, []).append((name, needle))
            pos += 1  # Include overlapping occurrences, even at odd file offsets.
    for pos, alternatives in sorted(hits.items()):
        yield pos, alternatives


def _printable(value):
    for i, char in enumerate(value):
        if char == "\ufffd" or not char.isprintable():
            return value[:i]
    return value


def _item(data, base, pos, name, needle, text):
    left = max(0, pos - CONTEXT)
    if name != "utf-8":
        left += (pos - left) % 2  # Align to this occurrence, not the file.
    right = pos + len(needle)
    # Keep only the adjacent printable run. A split character at the outside
    # of either window or invalid surrounding bytes cannot spoil the match.
    before = _printable(data[left:pos].decode(name, "replace")[::-1])[::-1]
    after = _printable(data[right:right + CONTEXT].decode(name, "replace"))
    offset = base + pos
    return dict(offset=offset, size=len(needle), encoding=name, hex=needle.hex(),
                context=before + text + after, context_offset=offset - len(before.encode(name)))


def validate(text, encoding, start, limit):
    """Check file-independent literal options before reading any file bytes."""
    fmt.text(text, MAX_TEXT, f"use 1..{MAX_TEXT} UTF-8 bytes of printable literal text", False)
    require(type(encoding) is str and encoding in ("auto", *ENCODINGS),
            "use auto, utf-8, utf-16le or utf-16be")
    fmt.number(start, MAX_LENGTH, "invalid start file offset")
    fmt.number(limit, MAX_PAGE, f"limit must be 1..{MAX_PAGE}", 1)


def locate(source, text, *, encoding="auto", start=0, limit=12, guard=None):
    """Page exact matches by file position, with at most one item per byte start.

    Auto lists ties in ENCODINGS order. An explicit encoding selects that
    interpretation even at ambiguous offsets. All candidate starts in
    [start, scanned_to) have been covered. Resume at next, even on empty pages,
    until complete. Each call reads at most 16 MiB and returns at most 8 KiB
    of compact UTF-8 JSON.
    """
    require(isinstance(source, Source), "use a recovery source")
    validate(text, encoding, start, limit)
    fmt.number(start, source.size, "invalid start file offset")
    require(guard is None or callable(guard), "expected a local cancellation callback")
    if guard is None:
        guard = source.guard

    def check():
        if guard is not None:
            require(not guard(), "request cancelled")

    def page(cursor):
        check()
        complete = cursor == source.size
        return dict(items=items, next=None if complete else cursor,
                    complete=complete, scanned_to=cursor)

    names = ENCODINGS if encoding == "auto" else (encoding,)
    patterns = [(name, text.encode(name)) for name in names]
    # Defer starts until every encoding and its trailing context fit, or EOF.
    reserve = max(len(needle) for _, needle in patterns) - 1 + CONTEXT
    items = []
    room = MAX_BYTES - 128  # Envelope including two 63-bit file positions.
    cursor = start
    read_to = max(0, start - CONTEXT)
    end = min(source.size, read_to + MAX_SCAN)
    tail = b""
    with source._open() as stream:
        stream.seek(read_to)
        while cursor < source.size and read_to < end:
            check()
            count = min(CHUNK, end - read_to)
            chunk = stream.read(count)
            require(len(chunk) == count, "short text window")
            base = read_to - len(tail)
            data = tail + chunk
            read_to += count
            stop = read_to if read_to == source.size else max(cursor, read_to - reserve)
            for pos, candidates in _hits(data, cursor - base, stop - base,
                                          patterns, limit - len(items)):
                if len(items) == limit:
                    return page(base + pos)
                name, needle = candidates[0]
                item = _item(data, base, pos, name, needle, text)
                if len(candidates) > 1:
                    item["alternatives"] = [
                        dict(encoding=codec, size=len(raw), hex=raw.hex())
                        for codec, raw in candidates[1:]
                    ]
                encoded = json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()
                room -= len(encoded) + 1
                if room < 0:
                    return page(base + pos)
                items.append(item)
            cursor = stop
            tail = data[max(0, cursor - base - CONTEXT):]
        return page(cursor)

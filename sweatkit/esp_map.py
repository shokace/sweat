"""Resolve any byte of an ESP RAM transfer to a structured owner.

Paths starting with @ describe the envelope and entry ABI. All other paths
belong to an ordinary SWT record. Addresses refer to the initial load image.
"""

from . import esp_entry, modules
from .model import check


def _spans(trial):
    from .esp_ram import ENTRY, TEXT, WINDOW

    (dram, data), (iram, text) = trial.segments
    code_offset = 40 + len(data)

    def span(at, size, name, kind, addr=None, purpose=None):
        out = dict(image_offset=at, size=size, path=name, kind=kind)
        if addr is not None:
            out["address"] = addr
        if purpose:
            out["purpose"] = purpose
        return out

    yield span(
        0,
        8,
        "@image.header",
        "header",
        purpose="Image magic, segment count, mode and ROM entry address",
    )
    yield span(
        8,
        16,
        "@image.hardware",
        "header",
        purpose="Chip identifier, revision bounds and checksum flags",
    )
    yield span(24, 8, "@image.data", "header", purpose="Initial DRAM address and byte count")
    for start, name, size in (
        (0, "a", 4),
        (4, "b", 4),
        (8, "length", 4),
        (12, "frame_size", 4),
        (16, "link", 4),
        (20, "start_ticks", 4),
        (24, "repeat_marker", 4),
        (28, "reserved", 12),
        (40, "tag", 12),
        (52, "result", 4),
        (56, "cycles", 4),
        (60, "fnv1a", 4),
    ):
        yield span(32 + start, size, "@control." + name, "control", dram + start)

    length = trial.report["window_bytes"]
    # Partition aliases into non-overlapping spans. Iterating the active
    # dictionary emits at most four names even for 65,000 overlapping fields.
    boundaries = {0: [], length: []}
    for v in trial.image.index.p.items:
        if v.op == "field":
            n, kind = v.args
            boundaries.setdefault(n, []).append((v.name, True))
            boundaries.setdefault(n + modules.FIELDS[kind], []).append((v.name, False))
    live = {}
    start = 0
    for end, changes in sorted(boundaries.items()):
        if end > start:
            name = next(iter(live), "@window.data")
            row = span(
                32 + WINDOW + start,
                end - start,
                name,
                "field" if live else "data",
                dram + WINDOW + start,
            )
            if len(live) > 1:
                from itertools import islice

                row.update(aliases=list(islice(live, 4)), alias_count=len(live))
            yield row
        for path, adding in changes:
            if adding:
                live[path] = True
            else:
                del live[path]
        start = end
    if len(data) > WINDOW + length:
        start = WINDOW + length
        yield span(32 + start, len(data) - start, "@window.align", "padding", dram + start)
    yield span(
        code_offset - 8, 8, "@image.code", "header", purpose="Initial IRAM address and byte count"
    )
    for item in esp_entry.Table:
        n = int(item)
        yield span(code_offset + n, 4, "@table." + item.name.lower(), "literal", iram + n)
    top = ENTRY
    for region in esp_entry.regions(trial.image.isa, trial.link, trial.repeat):
        n = ENTRY + region["offset"]
        size = region["size"]
        yield span(
            code_offset + n, size, "@" + region["name"], "startup", iram + n, region["purpose"]
        )
        top = n + size
    if top < TEXT:
        yield span(code_offset + top, TEXT - top, "@entry.reserve", "padding", iram + top)
    cursor = 0
    for path, (start, end) in trial.image.ranges.items():
        if start > cursor:
            yield span(
                code_offset + TEXT + cursor,
                start - cursor,
                "@text.align",
                "padding",
                trial.base + cursor,
            )
        if end > start:
            row = span(code_offset + TEXT + start, end - start, path, "code", trial.base + start)
            row["pc"] = start
            if trial.stored_offset is not None:
                row["swt_offset"] = trial.stored_offset + start
            yield row
        cursor = end
    if TEXT + cursor < len(text):
        yield span(
            code_offset + TEXT + cursor,
            len(text) - TEXT - cursor,
            "@text.tail",
            "padding",
            trial.base + cursor,
        )
    at = code_offset + len(text)
    if at < len(trial.raw) - 33:
        yield span(at, len(trial.raw) - 33 - at, "@image.align", "padding")
    yield span(len(trial.raw) - 33, 1, "@image.xor", "checksum")
    yield span(len(trial.raw) - 32, 32, "@image.digest", "checksum")


def locate(trial, record=None, address=None, offset=None):
    check(
        sum(v is not None for v in (record, address, offset)) == 1, "choose a single map selector"
    )
    if record is not None:
        check(type(record) is str and 0 < len(record) <= 191, "expected a record name")
        if record in trial.image.ranges:
            start, end = trial.image.ranges[record]
            row = dict(
                path=record,
                pc=start,
                address=trial.base + start,
                size=end - start,
                image_offset=40
                + len(trial.segments[0][1])
                + trial.base
                - trial.segments[1][0]
                + start,
                kind="code",
            )
            if trial.stored_offset is not None:
                row["swt_offset"] = trial.stored_offset + start
        else:
            row = next((r for r in _spans(trial) if r["path"] == record), None)
    else:
        key, point = (
            ("address", modules.number(address))
            if address is not None
            else ("image_offset", modules.number(offset))
        )
        row = next(
            (r for r in _spans(trial) if key in r and r[key] <= point < r[key] + r["size"]), None
        )
    check(row is not None, "outside the loaded regions or no mapped record")
    start = row["image_offset"]
    row["hex"] = trial.raw[start : start + min(64, row["size"])].hex()
    return row

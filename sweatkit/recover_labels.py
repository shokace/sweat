"""Make an independent copy with fixed-width, reviewed ELF display data.

This is intentionally separate from SWT6 instruction editing. File offsets
are validated against the ELF itself. Only a new sibling pair can be saved.
"""

import os
import re
import stat
import sys

from . import mcp_stdio, pair_format as fmt, recover_elf, recover_record
from .pair_format import require
from .recover_edit import Copy, inputs, literal

_MAX_TEXT = 4096


def _encoding(data, offset):
    if re.fullmatch(rb"[\x20-\x7e\r\n\t]+", data):
        return "ascii"
    if not offset % 2 and re.fullmatch(rb"(?:[\x20-\x7e\r\n\t]\0)+", data):
        return "utf-16le"
    raise ValueError("use printable ASCII text or its aligned UTF-16LE encoding")


def _locate(data, item, start, end):
    """Resolve a literal only if exactly one eligible location can be selected."""
    fmt.keys(item, ("name", "find", "replace", "encoding", "pad"), ("name", "find", "replace"))
    old, new = item["find"], item["replace"]
    for text in (old, new):
        require(type(text) is str and 0 < len(text) <= _MAX_TEXT
                and re.fullmatch(r"[\x20-\x7e\r\n\t]+", text), "use printable ASCII label text")
    pad = item.get("pad", False)
    require(type(pad) is bool, "pad must be a boolean")
    if pad:
        new = new.ljust(len(old))
    require(len(old) == len(new), "keep the same width or set pad:true for a shorter replacement")
    encoding = item.get("encoding", "auto")
    require(encoding in ("auto", "ascii", "utf-8", "utf-16le"), "unsupported label encoding")
    codecs = ("utf-8", "utf-16le") if encoding == "auto" else (encoding,)
    matches = []
    for codec in codecs:
        before = old.encode(codec)
        pos = data.find(before, start, end)
        if pos >= 0:
            require(data.find(before, pos + 1, end) < 0 and not matches,
                    "ambiguous label, inspect the matches and use offset, expect and hex")
            matches.append((pos, before, new.encode(codec)))
    require(matches, "no matching label in .rodata")
    offset, before, after = matches[0]
    # A suffix or fragment could be a shared part of a larger string. Make
    # the caller inspect such cases and use the explicit byte form instead.
    unit = 1 if len(before) == len(old) else 2
    zero = bytes(unit)
    stop = offset + len(before)
    require((offset == start or (offset >= start + unit and data[offset-unit:offset] == zero))
            and stop + unit <= end and data[stop:stop+unit] == zero,
            "not a complete terminated literal, inspect and use offset, expect and hex")
    return offset, before, after


def _replace(data, changes, base):
    readonly = []
    elf = recover_elf.describe(data, readonly=readonly, layout_only=True)
    require(elf and elf["architecture"] in ("x86_64", "arm64") and elf["entry"] is not None
            and len(readonly) == 1, "need a supported ELF with a separate read-only .rodata")
    low, high = readonly[0]
    require(fmt.seq(changes, 16, "label changes"), "supply at least one label")
    view = memoryview(data)
    parts = []
    cursor = 0
    annotations = []
    review = []
    total = 0
    changed = 0
    for item in changes:
        if type(item) is dict and "find" in item:
            offset, before, after = _locate(data, item, *readonly[0])
            fmt.number(offset, high, "use ordered .rodata file offsets", low)
            review.append(dict(name=item["name"], offset=offset, size=len(before),
                               encoding=_encoding(before, offset), expect=before.hex(), hex=after.hex()))
        else:
            keys = ("name", "offset", "expect", "hex")
            fmt.keys(item, keys, keys)
            offset = fmt.number(item["offset"], high, "use ordered .rodata file offsets", low)
            before = literal(item["expect"])
            after = literal(item["hex"])
        total += len(before)
        low = offset + len(before)
        require(total <= _MAX_TEXT and low <= high and len(before) == len(after),
                "use equal lengths within .rodata, up to 4096 bytes total")
        require(before == data[offset:low], "label expected bytes do not match")
        require(before != after, "label is unchanged")
        encoding = _encoding(before, offset)
        require(_encoding(after, offset) == encoding, "keep the original text encoding")
        parts.extend((view[cursor:offset], after))
        cursor = low
        changed += sum(a != b for a, b in zip(before, after))
        annotations.append(dict(name=item["name"], kind="data", offset=offset, size=len(after),
                                note=f"Reviewed {encoding} text change from map {base}.", links=[]))
    parts.append(view[cursor:])
    return b"".join(parts), changed, annotations, tuple(review)


def preview(request, source, base, changes, *, recover=False, binary_sha256=None):
    require(sys.platform == "linux", "ELF label copies require Linux")
    require(type(recover) is bool, "recover must be a boolean")
    original, path, p = inputs(request, source, base, recover=recover, binary_sha256=binary_sha256)
    values = p._facts
    require(values["suffix"] == "" and values["size"] <= fmt.MAX_CODE and values["format"] == "ELF",
            "use an ELF recovery map up to 8 MiB")
    src = p.binary
    require(src.path.lstat().st_mode & stat.S_IXUSR and os.access(src.path, os.X_OK),
            "use an ordinary executable")
    cache = request.api.cache
    # The next request may approve exactly the preview it just inspected.
    # Reopen the source and compare both complete siblings, all literal
    # arguments and both destinations. Never reuse a handle or deadline.
    key = (source, request.file, recover, mcp_stdio._compact(changes), p.sidecar, src.data)
    prior, request.previous_label = request.previous_label, None
    if request.commit and prior and key == prior[0]:
        src.check()
        return Copy(p, original, path, *prior[1], cache=cache)
    known = cache._observations(src)
    if known is None:
        known = values if recover else recover_record.create(src, "", cache=cache)._facts
    require(dict(values, annotations=[]) == known, "observations differ from the file")
    # The verified layout excludes metadata and overlapping file sections
    # from .rodata. Equal-width label changes preserve those observations.
    data, changed, labels, review = _replace(src.data, changes, p.artifact)
    digest = fmt.sha(data)
    edited = dict(values, sha256=digest, annotations=values["annotations"] + labels)
    sidecar = cache._label_map(edited, known)
    src.check()
    output = data, sidecar, changed, labels, recover, review, digest
    if not request.commit:
        request.label_preview = key, output
    return Copy(p, original, path, *output, cache=cache)

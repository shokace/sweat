"""Make an independent copy with fixed-width, reviewed ELF display data.

This is intentionally separate from SWT6 instruction editing. File offsets
are validated against the ELF itself. Only a new sibling pair can be saved.
"""

import os
import re
import stat
import sys

from . import pair_format as fmt, recover_elf, recover_record
from .pair_format import require
from .recover_edit import Copy, inputs, literal

_MAX_TEXT = 4096


def _encoding(data, offset):
    if re.fullmatch(rb"[\x20-\x7e\r\n\t]+", data):
        return "ascii"
    if not offset % 2 and re.fullmatch(rb"(?:[\x20-\x7e\r\n\t]\0)+", data):
        return "utf-16le"
    raise ValueError("use printable ASCII text or its aligned UTF-16LE encoding")


def _replace(data, changes, base):
    readonly = []
    elf = recover_elf.describe(data, readonly=readonly)
    require(elf and elf["architecture"] in ("x86_64", "arm64") and elf["entry"] is not None
            and len(readonly) == 1, "need a supported ELF with a separate read-only .rodata")
    low, high = readonly[0]
    require(fmt.seq(changes, 16, "label changes"), "supply at least one label")
    out = bytearray(data)
    annotations = []
    total = 0
    changed = 0
    for item in changes:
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
        out[offset:low] = after
        changed += sum(a != b for a, b in zip(before, after))
        annotations.append(dict(name=item["name"], kind="data", offset=offset, size=len(after),
                                note=f"Reviewed {encoding} text change from map {base}.", links=[]))
    return bytes(out), changed, annotations


def preview(request, source, base, changes):
    require(sys.platform == "linux", "ELF label copies require Linux")
    original, path, p = inputs(request, source, base)
    values = p.values
    require(values["suffix"] == "" and values["size"] <= fmt.MAX_CODE and values["format"] == "ELF",
            "use an ELF recovery map up to 8 MiB")
    src = p.binary
    require(src.path.lstat().st_mode & stat.S_IXUSR and os.access(src.path, os.X_OK),
            "use an ordinary executable")
    observed = recover_record.create(src, "")
    require(dict(values, annotations=[]) == observed.values, "observations differ from the file")
    data, changed, labels = _replace(src.data, changes, base)
    sidecar = recover_record._encode(dict(values, sha256=fmt.sha(data),
                                          annotations=values["annotations"] + labels))
    src.check()
    return Copy(p, original, path, data, sidecar, changed, labels)

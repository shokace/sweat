"""Recover SWT6 whole-image descriptions from existing, unchanged file bytes."""

from typing import Optional

from . import pair_format as fmt
from . import pair_image


def _ranges(entry, signature, length):
    def data(name, start, end, note=""):
        return dict(name=name, kind="data", offset=start, size=end - start, note=note)

    # The OS gives an entry offset, but no function boundary. Use the smallest
    # positive span the map permits without guessing the extent of the code.
    rows = [
        data("os.header", 0, entry, "Header and any other bytes before the OS entry."),
        {
            "name": "entry",
            "kind": "function",
            "offset": entry,
            "size": 1,
            "note": "OS entry offset only. Function extent unknown.",
        },
    ]
    if entry + 1 < signature:
        rows.append(data("image.bytes", entry + 1, signature))
    if signature < length:
        rows.append(data("os.signature", signature, length))
    return rows


def recognize(binary: bytes) -> Optional[tuple[dict, int, int]]:
    """Return (spec, file offset, length) for a supported SWT6 whole image.

    Only a full match in the pinned example bank restores author metadata.
    Other images leave project identity and map defaults to the caller.
    """
    if (
        type(binary) is not bytes
        or len(binary) > fmt.MAX_CODE
        or pair_image.MARKER not in binary[:4096]
    ):
        return None

    readers = {
        "linux": pair_image._elf,
        "macos": pair_image._macho,
        "windows": pair_image._pe,
    }
    for target in fmt.TARGETS:
        system, cpu = target.split("-")
        try:
            _, entry, signature, _ = readers[system](binary, cpu == "arm64")
            if not 0 < entry < signature:
                return None
            spec = {
                "target": target,
                "kind": "image",
                "ranges": _ranges(entry, signature, len(binary)),
            }
            pair_image.layout(spec, binary)
        except ValueError:
            continue

        probe = pair_image.example(target)
        if binary == probe.binary:
            return probe.spec, probe.start, probe.length
        return spec, 0, len(binary)
    return None

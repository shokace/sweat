"""Read application coordinates and ABI fields from a pinned desktop host."""

import struct
from functools import lru_cache

from . import pair_format as fmt
from . import pair_host as host

# Application length, memory span, title, width and height. host.validate checks
# the entire descriptor, including target, mode, reserved bytes and padding.
_FIELDS = struct.Struct("<20xI40xI4x80sII")


@lru_cache(maxsize=1)
def _layouts():
    """Index trusted descriptor locations. Several templates share a file size."""
    layouts = {}
    for target in fmt.TARGETS:
        for kind in ("console", "canvas"):
            for capacity in fmt.SLOTS:
                blank, start, table, address, _ = host.template(target, kind, capacity)
                layouts.setdefault(len(blank), []).append(
                    (target, kind, start, table, address)
                )
    return layouts


def recognize(binary: bytes):
    """Return (description, file offset, application length) or None.

    Only the descriptor supplies the length, including any trailing zeros.
    As in pair.parse, the macOS signature is opaque and remains untouched.
    """
    if (
        type(binary) is not bytes
        or len(binary) > fmt.MAX_CODE
        or host.ABI not in binary
    ):
        return None
    for target, kind, start, table, address in _layouts().get(len(binary), ()):
        length, span, title, width, height = _FIELDS.unpack_from(binary, table)
        spec = {
            "target": target,
            "kind": kind,
            "span": span,
            "ranges": [
                {"name": "application", "kind": "code", "offset": 0, "size": length}
            ],
        }
        try:
            if kind == "canvas":
                spec.update(
                    width=width,
                    height=height,
                    title=title.rstrip(b"\0").decode("utf-8"),
                )
            normalized = fmt.normalize(spec, length)
            host.validate(normalized, binary, start, length, address)
        except ValueError:
            continue
        return spec, start, length
    return None

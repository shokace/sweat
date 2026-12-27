"""Reversible SWT records on the two-tool interface.

A wire row uses the bytes in the file itself, without a second intermediate
format. Hex carries them through JSON. Encoding does not authorize an edit.
"""

import re
import struct

from . import images, model, modules, semantics
from .model import check

MAX_PACKET = 128 << 10


def binary(value, maximum=MAX_PACKET):
    check(
        type(value) is str
        and 0 < len(value) <= maximum * 2
        and len(value) % 2 == 0
        and re.fullmatch("[0-9A-Fa-f]+", value),
        f"expected 1..{maximum} bytes of contiguous hex",
    )
    return bytes.fromhex(value)


def opcode(format, op):
    check(type(format) is str and format in ("SWT4", "SWT5"), "choose SWT4 or SWT5")
    if type(op) is int:
        names = modules.OPS if format == "SWT5" else model.SPEC
        check(0 <= op < len(names), "unknown opcode")
        return names[op] if format == "SWT5" else names[op][0]
    check(
        type(op) is str and op in (modules.SIG if format == "SWT5" else model.OPS),
        "unknown operation",
    )
    return op


def describe(op, format="SWT5", bits=None):
    return semantics.describe(format, opcode(format, op), bits)


def _node(row):
    check(
        type(row) is dict
        and "op" in row
        and "id" in row
        and set(row) <= {"op", "id", "inputs", "value", "label"},
        "use {id,op,inputs?,value?,label?}",
    )
    op = opcode("SWT4", row["op"])
    inputs = row.get("inputs", [])
    check(
        type(inputs) is list and type(row.get("label", "")) is str,
        "use an input list and text label",
    )
    return model.Node(
        modules.number(row["id"]),
        op,
        tuple(map(modules.number, inputs)),
        modules.number(row.get("value", 0)),
        row.get("label", ""),
    )


def pack(row, format="SWT5"):
    if format == "SWT4":
        v = _node(row)
    else:
        check(format == "SWT5" and type(row) is list and len(row) >= 2, "use [path,op,...args]")
        v = modules.Item.parse([row[0], opcode(format, row[1]), *row[2:]])
    data = v.encode()
    check(len(data) <= MAX_PACKET, "record too large for this request")
    return data.hex()


def rows(raw, format):
    check(format in ("SWT4", "SWT5"), "choose SWT4 or SWT5")
    result = []
    pos = 0
    try:
        while pos < len(raw):
            if format == "SWT4":
                n = model.RECORD.size
                node = model.Node.decode(raw[pos : pos + n])
                row = dict(
                    id=node.id,
                    op=node.op,
                    inputs=list(node.inputs),
                    value=node.value,
                    label=node.label,
                )
            else:
                n = struct.unpack_from("<I", raw, pos)[0]
                check(modules.RECORD.size <= n <= len(raw) - pos, "invalid record length")
                row = modules.Item.decode(raw[pos : pos + n]).row()
            pos += n
            result.append(row)
    except (IndexError, struct.error, UnicodeError):
        raise ValueError("truncated or malformed wire record") from None
    return result


def unpack(hex, format="SWT5"):
    result = rows(binary(hex), format)
    check(len(result) == 1, "expected exactly one wire record")
    return result[0]


def chunk(raw, start, limit):
    check(
        type(start) is int and 0 <= start <= len(raw) and type(limit) is int and 1 <= limit <= 4096,
        "use a valid start and limit 1..4096",
    )
    end = min(start + limit, len(raw))
    return dict(
        size=len(raw),
        start=start,
        hex=raw[start:end].hex(),
        sha256=images.digest(raw),
        next=end if end < len(raw) else None,
    )

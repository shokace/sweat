"""Encode bounded offline device computations from a validated SWT5 index.

Each little-endian 16-byte instruction contains the permanent SWT5 opcode,
destination, up to three input registers in signature order, width, function
start, immediate and exclusive function end. Unused fields are zero. Indices
count instructions. Field width is in bytes and extract width is in bits.
Static fields resolve to byte offsets. Branches and calls resolve to absolute
instruction indices. No CPU instruction bytes or host pointers are accepted.
"""

import struct
from functools import lru_cache

from . import modules
from .model import check

MAX_CODE = 65536
MAX_SPAN = 32768
MAX_STEPS = 200000
INSTRUCTION = struct.Struct("<6BHII")
_SUPPORTED = modules.CODE - modules.DEVICE_CODE - {"rev64", "at64", "put64"}


def _instruction(index, item, first, end, labels):
    check(item.op in _SUPPORTED, "unsupported 32-bit device instruction at " + item.name)
    dst = width = immediate = 0
    reads = []
    for kind, value in zip(modules.SIG[item.op], index.resolve(item)):
        if kind == "dst":
            dst = modules.REG.index(value)
        elif kind in modules.READS:
            reads.append(modules.REG.index(value))
        elif kind == "field":
            immediate, field_type = index.by[value].args
            width = modules.FIELDS[field_type]
        elif kind == "width":
            width = value
        elif kind in modules.IMMS:
            immediate = value
        elif kind in ("step", "function"):
            immediate = labels[value]
        else:
            raise ValueError("unrecognized device operand at " + item.name)
    reads.extend([0] * (3 - len(reads)))
    return INSTRUCTION.pack(modules.OPS.index(item.op), dst, *reads, width, first, immediate, end)


def encode(index, entries):
    """Return instruction bytes and start indices for the reachable functions.

    Calls go strictly forward to keep structural validation on the device
    linear and prevent recursion. Equal heights retain declaration order.
    Branches within a function can go in either direction. The caller budgets
    sum8 at one extra step per 32 bytes rounded up, plus the instruction cost.
    """
    if isinstance(entries, str):
        entries = [entries]
    required = set()
    for name in entries:
        check(type(name) is str and name in index.functions, "unknown device entry function")
        required.add(name)
    if not required:
        return b"", {}
    check(index.p.bits == 32 and not index.opaque, "device compute requires structured 32-bit code")
    check(index.span <= MAX_SPAN, "device compute memory exceeds 32 KiB")
    pending = list(required)
    while pending:
        for target in index.calls.get(pending.pop(), ()):
            if target not in required:
                required.add(target)
                pending.append(target)

    @lru_cache(None)
    def height(fn):
        return 1 + max((height(target) for target in index.calls.get(fn, ())), default=0)

    ordered = sorted((fn for fn in index.functions if fn in required), key=height, reverse=True)
    starts = {}
    labels = {}
    count = 0
    for name in ordered:
        sequence = index.functions[name]
        starts[name] = labels[name] = count
        count += len(sequence)
        check(count <= MAX_CODE // INSTRUCTION.size, "device compute exceeds 64 KiB")
        for pc, item in enumerate(sequence, starts[name]):
            labels[item.name] = pc
    code = bytearray()
    for name, first in starts.items():
        sequence = index.functions[name]
        for item in sequence:
            code.extend(_instruction(index, item, first, first + len(sequence), labels))
    return bytes(code), starts

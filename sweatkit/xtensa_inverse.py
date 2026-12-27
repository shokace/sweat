"""Recognize single-record edits in Sweat's little-endian Xtensa encoding.

The short literal decoder covers only canonical instructions emitted by
Xtensa.lit and Xtensa.addi. Small domains (registers, shifts and compatible
operators) come from the encoding schema. Check each candidate by running
the real encoder at the original PC before the caller revalidates the image.
"""

from collections import ChainMap
from copy import copy
from dataclasses import replace

from . import modules
from .inverse import _change, _signed, inputs
from .model import check
from .xtensa import Xtensa

_PORTABLE = (
    modules.CODE - modules.DEVICE_CODE - {"at64", "put64", "rev64", "fadd", "fsub", "fmul", "fdiv"}
)


def _word(data):
    return int.from_bytes(data, "little")


def _number(data, literal):
    """Recover a materialized word or an additive delta, with no table search."""
    n = 0
    pos = 0
    while pos < len(data):
        width = 2 if data[pos] & 8 else 3
        check(pos + width <= len(data), "partial Xtensa instruction")
        w = _word(data[pos : pos + width])
        if literal and pos == 0:
            if width == 2 and w & 0x8F == 0x0C:
                n = (w & 0x70) | (w >> 12)
                if n >= 96:
                    n -= 128
            elif width == 3 and w & 0xF00F == 0xA002:
                n = _signed((w & 0xF00) | (w >> 16), 12)
            else:
                raise ValueError("missing Xtensa MOVI")
        elif width == 3 and w & 0xF00F in (0xC002, 0xD002):
            n += _signed(w >> 16, 8) * (256 if w & 0x1000 else 1)
        elif width == 2 and w & 15 == 11:
            n += (w >> 4) & 15 or -1
        elif literal and width == 3 and w & 0xEF000F == 0x010000:
            n <<= 32 - (((w >> 16) & 16) | ((w >> 4) & 15))
        elif not literal and pos == 0 and len(data) == 2 and w & 0xF00F == 0xD:
            return 0
        else:
            raise ValueError("unsupported Xtensa number")
        pos += width
    return n & 0xFFFFFFFF if literal else n


def _offset(data, size):
    if len(data) == 2:
        return (data[1] >> 4) * 4
    if len(data) == 3:
        return data[2] * size
    # Large fields use a literal followed by ADD.N and a zero-offset access.
    return _number(data[: -(4 if size == 4 else 5)], True)


def _target(origin, op, data):
    if op == "call":
        # A call to an opaque function also saves and restores a4/a5.
        offset = 4 if len(data) == 11 else 0
        word = _word(data[offset : offset + 3])
        return ((origin + offset) & ~3) + 4 + 4 * _signed(word >> 6, 18)
    word = _word(data[-3:])
    if op == "jump" or len(data) == 6:
        return origin + len(data) + 1 + _signed(word >> 6, 18)
    if op in ("jz", "jnz"):
        return origin + 4 + _signed(word >> 12, 12)
    return origin + 4 + _signed(word >> 16, 8)


def _numeric(image, step, wanted):
    index = image.index
    sources = {key: (index.by[name], arg) for key, name, arg in inputs(index, step)}
    op = step.op
    values = index.resolve(step)
    if op in ("lit", "addi", "subi"):
        n = _number(wanted, op == "lit")
        if op == "subi":
            n = -n
        if n != values[-1] and 0 <= n < (1 << 32 if op == "lit" else 4096):
            yield _change(*sources["imm" if op == "lit" else "small"], n)
    elif op in ("read", "write"):
        field, arg = sources["field"]
        old, kind = field.args
        size = modules.FIELDS[kind]
        offset = _offset(wanted, size)
        if old != offset and offset % size == 0 and 0 <= offset <= modules.MAX_SPAN - size:
            yield _change(field, arg, offset)
    elif op in ("shl", "shr", "sar", "ror", "extract"):
        width = values[3] if op == "extract" else 1
        for n in range(33 - width):
            if n != values[2]:
                yield _change(*sources["shift"], n)
        if op == "extract":
            for n in range(1, 33 - values[2]):
                if n != width:
                    yield _change(*sources["width"], n)
    elif op.startswith("j") or op == "call":
        target = _target(image.starts[step.name], op, wanted)
        if op == "call":
            labels = (fn for fn in index.functions if fn != step.parent)
        else:
            labels = (v.name for v in index.functions[step.parent])
        # Every operation and function is nonempty. Only one label can land
        # on this address. Never accept a jump to padding or into a record.
        for label in labels:
            if image.starts[label] == target:
                if label != step.args[-1]:
                    yield _change(step, modules.SIG[op][-1], label)
                break


def _choices(image, step, wanted):
    try:
        yield from _numeric(image, step, wanted)
    except ValueError:
        pass  # A new opcode can have a different instruction shape.
    sig = modules.SIG[step.op]
    for i, kind in enumerate(sig):
        if kind in modules.READS or kind == "dst":
            for r in modules.REG:
                if r != step.args[i] and (kind != "dst" or r != "n"):
                    yield _change(step, kind, r)
    for op in _PORTABLE:
        if op != step.op and modules.SIG[op] == sig:
            yield replace(step, op=op)


class _Probe:
    """Emit just the modified range. Keep original PC and forward/backward choice."""

    bits = 32

    def __init__(self, image, step):
        self.origin = image.starts[step.name]
        self.addresses = image.starts
        self.step = step
        self.data = bytearray()
        self.starts = {}
        self.index = copy(image.index)
        self.overlay = {}
        self.index.by = ChainMap(self.overlay, image.index.by)
        self.encoder = Xtensa(self)
        self.encoder.frame = bool(image.index.calls.get(step.parent))

    @property
    def pc(self):
        return self.origin + len(self.data)

    def fix(self, label, size, encode):
        data = encode(self.addresses[label] - self.pc)
        check(len(data) == size, "bad instruction width")
        self.data.extend(data)

    def matches(self, candidate, wanted):
        self.overlay.clear()
        if candidate.name == self.step.name:
            step = candidate
        else:
            self.overlay[candidate.name] = candidate
            step = self.step
        self.data.clear()
        self.starts.clear()
        if step.op.startswith("j"):
            label = step.args[-1]
            if self.addresses[label] <= self.origin:
                self.starts[label] = self.addresses[label]
        args = [
            self.encoder.reg[v] if t in modules.READS or t == "dst" else v
            for t, v in zip(modules.SIG[step.op], self.index.resolve(step))
        ]
        self.encoder.emit(step.op, *args)
        return self.data == wanted


def lift(image, name, wanted):
    """Return one verified Item, refusing unknown or ambiguous edits."""
    check(image.isa == "xtensa" and image.bits == 32, "expected Xtensa CALL0")
    check(type(name) is str and name in image.index.by, "unknown instruction path")
    step = image.index.by[name]
    check(step.op in _PORTABLE, "choose a portable Xtensa instruction")
    lo, hi = image.ranges[name]
    check(
        type(wanted) is bytes and 0 < len(wanted) == hi - lo <= 64 and wanted != image.data[lo:hi],
        "expected changed bytes for one same-sized Xtensa instruction range",
    )
    probe = _Probe(image, step)
    result = set()
    for candidate in _choices(image, step, wanted):
        if probe.matches(candidate, wanted):
            result.add(candidate)
            if len(result) > 1:
                break
    check(len(result) == 1, "no unique portable inverse, supply one via record or edit the owner")
    return result.pop()

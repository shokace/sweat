"""Lift an edit to a known Sweat instruction back into a portable record.

These are candidate decoders for our own encoders, not a disassembler. The
caller must validate the entire new graph, re-emit the image, and check that
the selected step exactly reproduces the requested bytes. There is never a
fallback that writes unrecognized machine bytes into a host.
"""

from collections import ChainMap
from copy import copy
from dataclasses import replace

from . import modules
from .model import check

# Memory-mapped I/O must remain an explicit register/step edit. It cannot
# enter the portable inverse through an alternate opcode or a via record.
_PORTABLE = modules.CODE - modules.DEVICE_CODE


def _le(data):
    return int.from_bytes(data, "little")


def _thumb_small(data):
    a, b = _le(data[:2]), _le(data[2:4])
    return ((a & 0x400) << 1) | ((b >> 4) & 0x700) | (b & 255)


def _literal(isa, data, bits):
    if isa == "x86_64":
        return _le(data[-(8 if len(data) >= 9 else 4) :])
    if isa == "thumbv7m" and len(data) == 2:
        return data[0]
    value = 0
    for pos in range(0, len(data), 4):
        part = data[pos : pos + 4]
        w = _le(part)
        if isa == "aarch64":
            shift = 16 * ((w >> 21) & 3)
            chunk = ((w >> 5) & 0xFFFF) << shift
            if pos == 0:
                value = chunk if w & (1 << 30) else ~chunk
            else:
                value = (value & ~(0xFFFF << shift)) | chunk
        elif isa == "thumbv7m":
            value |= (((w & 15) << 12) | _thumb_small(part)) << (4 * pos)
        else:
            # RV32 LUI + signed ADDI. Either can stand alone.
            if w & 127 == 0x37:
                value = w & 0xFFFFF000
            else:
                value += int.from_bytes(part, "little", signed=True) >> 20
    return value & ((1 << bits) - 1)


def _small(isa, data, current, op):
    if isa == "x86_64":
        return _le(data[-(4 if current >= 128 else 1) :])
    if isa == "aarch64":
        return (_le(data) >> 10) & 4095
    if isa == "thumbv7m":
        return _thumb_small(data)
    if len(data) > 4:
        return _literal(isa, data[:-4], 32)
    k = int.from_bytes(data, "little", signed=True) >> 20
    return k if op == "addi" else -k


def _field(isa, data, current, size, op, bits):
    if isa == "x86_64":
        return _le(data[-(4 if current > 127 else 1) :]) if current else 0
    if isa == "aarch64":
        if len(data) > 4:
            # A 32-bit MOVN complements only the low word. Treating the
            # address as a 64-bit literal would turn 0x1ffff into a huge offset.
            return _literal(isa, data[:-4], bits)
        return ((_le(data) >> 10) & 4095) * size
    if isa == "thumbv7m":
        if len(data) > 4:
            return _literal(isa, data[:-4], 32)
        if len(data) == 4:
            return _le(data[2:]) & 4095
        return ((_le(data) >> 6) & 31) * size
    if len(data) > 4:
        return _literal(isa, data[:-8], 32)
    w = _le(data)
    return w >> 20 if op == "read" else ((w >> 7) & 31) | ((w >> 25) << 5)


def _signed(value, width):
    sign = 1 << (width - 1)
    return (value ^ sign) - sign


def _destination(image, step, data):
    """Decode only the displacement of an existing Sweat jump or call."""
    origin = image.starts[step.name]
    end = origin + len(data)
    direct = step.op in ("jump", "call")
    if image.isa == "x86_64":
        # A call has a trailing move from RAX after its five-byte rel32.
        pc = origin + 5 if direct else end
        return pc + _signed(_le(data[1:5] if direct else data[-4:]), 32)
    word = _le(data[-4:])
    if image.isa == "aarch64":
        delta = _signed(word & 0x3FFFFFF, 26) if direct else _signed((word >> 5) & 0x7FFFF, 19)
        return end - 4 + 4 * delta
    if image.isa == "thumbv7m":
        first, second = word & 0xFFFF, word >> 16
        sign = (first >> 10) & 1
        i1 = 1 ^ sign ^ ((second >> 13) & 1)
        i2 = 1 ^ sign ^ ((second >> 11) & 1)
        delta = (
            (sign << 24) | (i1 << 23) | (i2 << 22) | ((first & 1023) << 12) | ((second & 2047) << 1)
        )
        return end + _signed(delta, 25)
    # RV32IM lowers every supported branch to a final JAL.
    delta = (
        ((word >> 31) << 20)
        | (word & 0xFF000)
        | (((word >> 20) & 1) << 11)
        | (((word >> 21) & 1023) << 1)
    )
    return end - 4 + _signed(delta, 21)


def inputs(index, step):
    """Map numeric inputs to their direct record or referenced constant/field."""
    refs = []
    for arg, value in step.values().items():
        if arg == "field":
            refs.append((arg, value, "offset"))
        elif arg in modules.IMMS and type(value) is str:
            refs.append((arg, index.by[value].name, "word"))
        elif arg in modules.IMMS or arg == "width":
            refs.append((arg, step.name, arg))
    return refs


def _change(v, key, value):
    args = list(v.args)
    args[modules.SIG[v.op].index(key)] = value
    return replace(v, args=tuple(args))


def _matcher(image, step, wanted):
    """Compare one emitted step, rechecking allocation only when it can change."""
    seq = image.index.functions[step.parent]
    position = seq.index(step)
    tmp = copy(image)
    tmp.data, tmp.fixups = bytearray(), []
    tmp.index = copy(image.index)
    substitutions = {}
    tmp.index.by = ChainMap(substitutions, image.index.by)

    def prepare(sequence):
        tmp.data.clear()
        encoder = type(image.encoder)(tmp)
        encoder.begin(sequence)
        return encoder

    base = prepare(seq)
    x86 = image.isa == "x86_64"
    initial = base.alias.get(position, ()) if x86 else ()

    def emits(encoder, v, aliases):
        tmp.data.clear()
        tmp.fixups.clear()
        values = list(tmp.index.resolve(v))
        for i, k in enumerate(modules.SIG[v.op]):
            if k in modules.READS or k == "dst":
                values[i] = encoder.reg[values[i]]
        for k in aliases:
            values[k] = 0
        encoder.emit(v.op, *values)
        for pos, n, name, fix in tmp.fixups:
            tmp.data[pos : pos + n] = fix(image.starts[name] - image.starts[step.name] - pos)
        return tmp.data == wanted

    def matches(candidate):
        substitutions.clear()
        if candidate.name != step.name:
            # Resolve the original instruction against its new declaration,
            # including the address AND the access opcode of a memory field.
            substitutions[candidate.name] = candidate
            return emits(base, step, initial)
        sig = modules.SIG[step.op]
        changed_register = any(
            old != new and (kind in modules.READS or kind == "dst")
            for kind, old, new in zip(sig, step.args, candidate.args)
        )
        if step.op == "ret" and (x86 or image.isa == "thumbv7m"):
            # Ret may include a new register restore mask or saved stack size.
            changed = list(seq)
            changed[position] = candidate
            encoder = prepare(changed)
            return emits(encoder, candidate, encoder.alias.get(position, ()) if x86 else ())
        if x86 and sig and sig[0] == "dst" and (changed_register or step.op != candidate.op):
            # Reject nonmatches cheaply before repeating the return-chain
            # allocation pass. RAX can own the output and its dying left input.
            options = [(), (0,)]
            if len(sig) > 1 and sig[1] in modules.READS:
                options.append((0, 1))
            if not any(emits(base, candidate, aliases) for aliases in options):
                return False
            changed = list(seq)
            changed[position] = candidate
            encoder = prepare(changed)
            return emits(encoder, candidate, encoder.alias.get(position, ()))
        return emits(base, candidate, initial)

    return matches


def _candidates(image, step, wanted):
    idx, isa, bits, op = image.index, image.isa, image.bits, step.op
    values = idx.resolve(step)
    sources = {key: (idx.by[name], arg) for key, name, arg in inputs(idx, step)}
    if op in ("lit", "addi", "subi"):
        n = _literal(isa, wanted, bits) if op == "lit" else _small(isa, wanted, values[-1], op)
        if 0 <= n < (1 << bits if op == "lit" else 4096) and n != values[-1]:
            yield _change(*sources["imm" if op == "lit" else "small"], n)
    elif op in ("read", "write"):
        field, key = sources["field"]
        old, kind = field.args
        size = modules.FIELDS[kind]
        off = _field(isa, wanted, old, size, op, bits)
        if off != old and off % size == 0 and 0 <= off <= modules.MAX_SPAN - size:
            yield _change(field, key, off)
    elif op in ("shl", "shr", "sar", "ror", "extract"):
        for j, k in enumerate(modules.SIG[op]):
            if k not in ("shift", "width"):
                continue
            for n in range(1 if k == "width" else 0, bits + (k == "width")):
                if n == values[j]:
                    continue
                if op == "extract" and n + values[3 if j == 2 else 2] > bits:
                    continue
                yield _change(*sources[k], n)
    elif op.startswith("j") or op == "call":
        target = _destination(image, step, wanted)
        # Only existing labels in this function, or whole functions on a
        # call. The normal graph verifier still checks liveness and cycles.
        if op == "call":
            names = (name for name in idx.functions if name != step.parent)
        else:
            names = (v.name for v in idx.functions[step.parent])
        for label in names:
            if label != step.args[-1] and image.starts[label] == target:
                yield _change(step, modules.SIG[op][-1], label)
    for j, k in enumerate(modules.SIG[op]):
        if k not in modules.READS and k != "dst":
            continue
        for reg in modules.REG:
            if reg != step.args[j] and (k != "dst" or reg != "n"):
                yield _change(step, k, reg)
    for other in modules.OPS:
        if other == op or other not in _PORTABLE or modules.SIG[other] != modules.SIG[op]:
            continue
        if bits == 32 and other in ("at64", "put64", "rev64"):
            continue
        yield replace(step, op=other)


def lift(image, name, wanted, via=None):
    idx = image.index
    check(type(name) is str and name in idx.by, "unknown instruction path")
    step = idx.by[name]
    check(step.op in _PORTABLE, "choose a portable instruction or edit the record directly")
    start, end = image.ranges[name]
    check(
        type(wanted) is bytes and 0 < len(wanted) == end - start,
        "replace exactly one instruction range without changing its size",
    )
    check(wanted != image.data[start:end], "instruction bytes are unchanged")
    if via is not None:
        v = modules.Item.parse(via)
        check(
            v.name == name or v.name in {p for _, p, _ in inputs(idx, step)},
            "via must replace this step or a referenced constant or field",
        )
        check(
            v.op in _PORTABLE if v.name == name else v.op == idx.by[v.name].op,
            "expected a structured instruction, field or constant",
        )
        return v
    if image.isa == "xtensa":
        from . import xtensa_inverse

        return xtensa_inverse.lift(image, name, wanted)
    matches = _matcher(image, step, wanted)
    candidates = set()
    for candidate in _candidates(image, step, wanted):
        try:
            if matches(candidate):
                candidates.add(candidate)
                if len(candidates) > 1:
                    break
        except ValueError:
            continue  # A same-signature operation can be unavailable on this ISA.
    check(
        len(candidates) == 1, "no unique portable inverse, supply one via record or edit the owner"
    )
    return candidates.pop()

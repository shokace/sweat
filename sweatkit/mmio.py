"""Peripheral declarations, shadow-register simulation and freestanding loads/stores.

Desktop programs never receive these absolute instructions. Only a separate
freestanding export materializes them. The simulator owns a synthetic byte
window, never a device mapping and never an arbitrary process pointer.
"""

from . import modules
from .model import check

ACCESS = ("read-only", "write-only", "read-write", "writeOnce", "read-writeOnce")
READ = {"read-only", "read-write", "read-writeOnce"}
WRITE = set(ACCESS) - {"read-only"}
READ_ACTION = ("none", "clear", "set", "modify", "modifyExternal")
WRITE_ACTION = (
    "none",
    "oneToClear",
    "oneToSet",
    "oneToToggle",
    "zeroToClear",
    "zeroToSet",
    "zeroToToggle",
    "clear",
    "set",
    "modify",
)


def location(index, reg):
    v = index.by[reg]
    field, address, access, read, write = v.args
    offset, kind = index.by[field].args
    return dict(
        register=reg,
        field=field,
        offset=offset,
        address=address,
        type=kind,
        bytes=modules.FIELDS[kind],
        access=access,
        read_action=read,
        write_action=write,
    )


def _policy(v):
    access, read, write = v.args[-3:]
    check(
        access in ACCESS and read in READ_ACTION and write in WRITE_ACTION,
        "unknown MMIO access or action at " + v.name,
    )
    check(read == "none" or access in READ, "write-only register has a read action")
    check(write == "none" or access in WRITE, "read-only register has a write action")


def validate(index):
    ranges = []
    for reg, fields in index.registers.items():
        _policy(index.by[reg])
        r = location(index, reg)
        n = r["bytes"]
        addr = r["address"]
        check(
            addr % n == 0 and addr + n <= 1 << index.p.bits,
            "misaligned or oversized register " + reg,
        )
        ranges.append((addr, addr + n, r["offset"], r["offset"] + n, reg))
        occupied = 0
        for item in fields:
            _policy(item)
            _, lo, width, access, _, _ = item.args
            check(
                0 <= lo < 8 * n and 1 <= width <= 8 * n - lo,
                "bitfield outside register at " + item.name,
            )
            mask = ((1 << width) - 1) << lo
            check(not occupied & mask, "overlapping bitfield at " + item.name)
            occupied |= mask
            check(
                not (
                    (access in READ and r["access"] not in READ)
                    or (access in WRITE and r["access"] not in WRITE)
                ),
                "field access exceeds register access at " + item.name,
            )
    for start in (0, 2):
        end = 0
        for row in sorted(ranges, key=lambda v: v[start]):
            check(row[start] >= end, "overlapping hardware or shadow address at " + row[4])
            end = row[start + 1]
    for v in index.p.items:
        if v.op in ("rdio", "wrio"):
            info = location(index, v.values()["reg"])
            check(
                info["access"] in (READ if v.op == "rdio" else WRITE),
                "register does not permit " + v.op + " at " + v.name,
            )


def _modify(old, value, mask, access, read, write, reading):
    if reading:
        if read == "none":
            return old
        check(read in ("clear", "set"), "register has an unmodeled read action")
        return 0 if read == "clear" else mask
    if access == "read-only":
        return old
    if write == "none":
        return value
    if write in ("clear", "set"):
        return 0 if write == "clear" else mask
    check(write != "modify", "register has an unmodeled write action")
    selected = value if write.startswith("one") else value ^ mask
    if write.endswith("Clear"):
        return old & ~selected
    if write.endswith("Set"):
        return old | selected
    return old ^ selected


def simulate_register(index, memory, op, args, writes, event):
    reading = op == "rdio"
    reg = args[1] if reading else args[0]
    item = index.by[reg]
    info = location(index, reg)
    pos, n = info["offset"], info["bytes"]
    old = int.from_bytes(memory[pos : pos + n], "little")
    full = (1 << (8 * n)) - 1
    value = old if reading else args[1] & full
    affected = full
    result = 0
    policy = item.args[-3:]
    for v in [*index.registers[reg], item]:
        if v == item:
            mask = affected
            policy = item.args[-3:]
        else:
            _, lo, width, *policy = v.args
            mask = ((1 << width) - 1) << lo
            affected &= ~mask
        if not mask:
            continue
        if not reading and policy[0] in ("writeOnce", "read-writeOnce"):
            check(v.name not in writes, "repeated write to a write-once register")
            writes.add(v.name)
        if reading and policy[0] not in READ:
            value &= ~mask
        result |= _modify(old & mask, value & mask, mask, *policy, reading) & mask
    if not reading and info["access"] in ("writeOnce", "read-writeOnce"):
        check(reg + "!" not in writes, "repeated write to a write-once register")
        writes.add(reg + "!")
    memory[pos : pos + n] = result.to_bytes(n, "little")
    event.update(port=reg, address=info["address"], width=n, offset=pos, shadow=result)
    if reading:
        return value
    event["write"] = value.to_bytes(n, "little").hex()
    return None


def emit(e, op, first, second):
    """Emit one naturally aligned volatile transfer plus its address setup."""
    im = e.im
    check(im.target in modules.DEVICES, "peripheral access requires a device image")
    read = op == "rdio"
    r, reg = (first, second) if read else (second, first)
    info = location(im.index, reg)
    width, addr = info["bytes"], info["address"]
    if im.isa == "xtensa":
        e.mmio(op, first, second)
    elif im.isa == "thumbv7m":
        e.lit(12, addr)
        base = {1: 0xF880, 2: 0xF8A0, 4: 0xF8C0}[width] | (0x10 if read else 0)
        e.pair(base | 12, r << 12)
    elif im.isa == "rv32im":
        e.lit(5, addr)
        if read:
            e.i(r, 5, 0, {1: 4, 2: 5, 4: 2}[width], 3)
        else:
            e.store(r, 5, 0, {1: 0, 2: 1, 4: 2}[width])
    elif im.isa == "aarch64":
        e.lit(9, addr)
        base = {1: 0x39000000, 2: 0x79000000, 4: 0xB9000000, 8: 0xF9000000}[width]
        e.word(base | (int(read) << 22) | (9 << 5) | r)
    elif im.isa == "x86_64":
        # RAX is the emitter's temporary. MMIO breaks straight-line result coalescing.
        check(r != 0, "unexpected peripheral register alias")
        e.out([0x48, 0xB8])
        e.out(addr.to_bytes(8, "little"))
        prev = e.mem
        try:
            e.mem = 0
            e.memop(r, width, read)
        finally:
            e.mem = prev
    else:
        raise ValueError("no peripheral encoder for this target")

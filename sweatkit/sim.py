"""Independent, bounded record interpreter for tests, traces and device simulation.
Ordinary executable launches do not include or call this module.
"""

import math
import operator
import struct
from collections import Counter

from .modules import FIELDS, MAX_SPAN, READS, SIG, check, number

BINARY = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "and": operator.and_,
    "or": operator.or_,
    "xor": operator.xor,
    "addi": operator.add,
    "subi": operator.sub,
    "shl": operator.lshift,
    "shr": operator.rshift,
}
BRANCH = {"je": operator.eq, "jne": operator.ne, "jlt": operator.lt, "jge": operator.ge}


def signed(v, bits):
    return (v ^ (1 << (bits - 1))) - (1 << (bits - 1))


def simulate(
    index, a=0, b=0, data=None, limit=1_000_000, trace=0, entry=None, charge=None, peripheral=None
):
    check(not index.opaque, "opaque instructions require a target-specific test harness")
    check(1 <= limit <= 100_000_000 and 0 <= trace <= 4096, "invalid simulation limit")
    memory = bytearray(index.span if data is None else data)
    check(index.span <= len(memory) <= MAX_SPAN, "incorrect input span")
    bits = index.p.bits
    mask = (1 << bits) - 1
    regs = {"r0": number(a) & mask, "r1": number(b) & mask, "n": len(memory)}
    labels = {v.name: i for seq in index.functions.values() for i, v in enumerate(seq)}
    calls = []
    events = []
    visits = Counter()
    writes = set()
    fn = entry or index.p.entry
    check(fn in index.functions, "unknown function")
    pc = 0
    for tick in range(limit):
        v = index.functions[fn][pc]
        pc += 1
        visits[v.name] += 1
        op = v.op
        args = [regs[x] if k in READS else x for k, x in zip(SIG[op], index.resolve(v))]
        event = {"step": v.name, "op": op}
        if len(events) < trace:
            events.append(event)
        done = False
        value = None
        if op == "wait_cycles":
            event["cycles"] = args[0]
        elif op in ("rdio", "wrio") and peripheral is not None:
            value = peripheral(op, args)
        elif op in ("rdio", "wrio"):
            from .mmio import simulate_register

            value = simulate_register(index, memory, op, args, writes, event)
        elif op == "sum8":
            if charge:
                charge(len(memory))
            value = sum(memory)
        elif op == "udiv":
            value = args[1] // args[2] if args[2] else 0
        elif op == "umod":
            value = args[1] % args[2] if args[2] else args[1]
        elif op == "madd":
            value = args[1] * args[2] + args[3]
        elif op == "ror":
            value = (args[1] >> args[2]) | (args[1] << (bits - args[2]))
        elif op == "extract":
            value = (args[1] >> args[2]) & ((1 << args[3]) - 1)
        elif op in ("fadd", "fsub", "fmul", "fdiv"):
            fmt = "<f" if bits == 32 else "<d"
            left, right = [struct.unpack(fmt, k.to_bytes(bits // 8, "little"))[0] for k in args[1:]]
            if op == "fdiv" and not right:
                f = (
                    math.copysign(math.inf, left * math.copysign(1, right))
                    if left and not math.isnan(left)
                    else math.nan
                )
            else:
                f = {
                    "fadd": operator.add,
                    "fsub": operator.sub,
                    "fmul": operator.mul,
                    "fdiv": operator.truediv,
                }[op](left, right)
            try:
                raw = struct.pack(fmt, f)
            except OverflowError:
                raw = struct.pack(fmt, math.copysign(math.inf, f))
            value = int.from_bytes(raw, "little")
        elif op in ("lit", "mov"):
            value = args[1]
        elif op in BINARY:
            value = BINARY[op](args[1], args[2])
        elif op == "not":
            value = ~args[1]
        elif op == "neg":
            value = -args[1]
        elif op == "sar":
            value = signed(args[1], bits) >> args[2]
        elif op in ("z8", "z16", "s8", "s16", "s32"):
            size = int(op[1:])
            value = args[1] & ((1 << size) - 1)
            if op[0] == "s":
                value = signed(value, size)
        elif op.startswith("rev"):
            size = int(op[3:]) // 8
            value = int.from_bytes(args[1].to_bytes(bits // 8, "little")[:size], "big")
        elif op in ("read", "write") or op.startswith(("at", "put")):
            load = op == "read" or op.startswith("at")
            where = args[1 if load else 0]
            if op in ("read", "write"):
                offset, kind = index.by[where].args
                size = FIELDS[kind]
            else:
                size = int(op[2 if load else 3 :]) // 8
                offset = where * size
            event.update(offset=offset, width=size)
            if load:
                value = (
                    int.from_bytes(memory[offset : offset + size], "little")
                    if offset + size <= len(memory)
                    else 0
                )
            elif offset + size <= len(memory):
                out = (args[1] & ((1 << (8 * size)) - 1)).to_bytes(size, "little")
                memory[offset : offset + size] = out
                event["write"] = out.hex()
        elif op == "call":
            calls.append((fn, pc))
            fn = args[0]
            pc = 0
        elif op == "ret":
            if calls:
                fn, pc = calls.pop()
                regs = {"r0": args[0], "n": len(memory)}
            else:
                done = True
        elif op.startswith("j"):
            if op == "jump":
                take = True
            elif op in ("jz", "jnz"):
                take = (args[0] == 0) == (op == "jz")
            elif op in ("jslt", "jsge"):
                take = (signed(args[0], bits) < signed(args[1], bits)) == (op == "jslt")
            else:
                take = BRANCH[op](args[0], args[1])
            event["taken"] = take
            if take:
                pc = labels[args[-1]]
        elif op in ("nop", "fence"):
            pass
        else:
            raise ValueError("unimplemented simulation at " + v.name)
        if value is not None:
            regs[args[0]] = value & mask
            event["register"] = args[0]
            event["value"] = str(value & mask)
        if done:
            return dict(
                result=str(args[0]),
                memory=bytes(memory),
                steps=tick + 1,
                trace=events,
                visits=visits,
                trace_truncated=bool(trace and tick + 1 > trace),
            )
    raise ValueError(f"simulation exceeded {limit} steps at {v.name}")

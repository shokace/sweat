"""Little-endian Thumb-2 (ARMv7-M) and RV32IM freestanding functions."""

import struct

from .machine import Encoder, signed, u32
from .modules import check


def half(n):
    return struct.pack("<H", n)


class Thumb(Encoder):
    def registers(self):
        return (0, 1, 4, 5, 6, 7, 3)

    def names(self):
        return ["r%d" % i for i in self.registers()]

    def h(self, w):
        self.out(half(w))

    def pair(self, l, r):
        self.h(l)
        self.h(r)

    def begin(self, seq):
        super().begin(seq)
        self.saved = sum(1 << self.reg[k] for k in self.used if self.reg[k] >= 4)
        if self.frame and bin(self.saved).count("1") % 2 == 0:
            self.saved |= 8  # save n too, to maintain 8-byte SP alignment at calls
        if self.saved or self.frame:
            self.h(0xB400 | self.saved | (int(self.frame) << 8))

    def lit(self, d, n):
        if n < 256 and d < 8:
            self.h(0x2000 | (d << 8) | n)
            return
        for i in range(2 if n > 65535 else 1):
            t = n >> (16 * i)
            self.pair(
                (0xF2C0 if i else 0xF240) | ((t >> 12) & 15) | ((t & 0x800) >> 1),
                (d << 8) | ((t & 0x700) << 4) | (t & 255),
            )

    def branch(self, target, call=False):
        def patch(delta):
            v = signed(delta - 4, 25)
            s = v >> 24
            j1 = 1 ^ s ^ ((v >> 23) & 1)
            j2 = 1 ^ s ^ ((v >> 22) & 1)
            return half(0xF000 | (s << 10) | ((v >> 12) & 1023)) + half(
                (0xD000 if call else 0x9000) | (j1 << 13) | (j2 << 11) | ((v >> 1) & 2047)
            )

        self.im.fix(target, 4, patch)

    def emit(self, op, *a):
        h = self.h
        if op == "sum8":
            for value in (
                0xB413,
                0x2000,
                0x2100,
                0x4299,
                0xD204,
                0x5C54,
                0x1900,
                0x1C49,
                0x4299,
                0xD3FA,
                0x4684,
                0xBC13,
                0x4660 | a[0],
            ):
                h(value)
        elif op in ("udiv", "umod"):
            d, l, r = a
            h(0x2800 | (r << 8))
            h(0xD002 if op == "udiv" else 0xD004)
            self.pair(0xFBB0 | l, 0xF0F0 | ((d if op == "udiv" else 12) << 8) | r)
            if op == "umod":
                self.pair(0xFB0C, (l << 12) | (d << 8) | 16 | r)
            h(0xE000)
            if op == "udiv":
                self.lit(d, 0)
            else:
                self.emit("mov", d, l)
        elif op == "madd":
            d, l, r, k = a
            self.pair(0xFB00 | l, (k << 12) | (d << 8) | r)
        elif op == "ror":
            d, s, k = a
            if k:
                self.pair(0xEA4F, ((k >> 2) << 12) | (d << 8) | ((k & 3) << 6) | 48 | s)
            else:
                self.emit("mov", d, s)
        elif op == "extract":
            d, s, k, width = a
            self.pair(0xF3C0 | s, ((k >> 2) << 12) | (d << 8) | ((k & 3) << 6) | (width - 1))
        elif op in ("at16", "put16", "at32", "put32"):
            read = op.startswith("at")
            d, i = a if read else a[::-1]
            k = 1 if op.endswith("16") else 2
            self.pair(0xEA4F, 0x0C13 | (k << 6))  # lsr r12,r3,#k
            h(0x4560 | i)
            h(0xD202 if read else 0xD201)
            self.pair(
                (0xF822 if k == 1 else 0xF842) | (16 if read else 0), (d << 12) | (k << 4) | i
            )
            if read:
                h(0xE000)
                self.lit(d, 0)
        elif op == "lit":
            self.lit(*a)
        elif op == "mov":
            h(0x4600 | (a[1] << 3) | a[0])
        elif op in ("add", "sub", "and", "or", "xor", "mul"):
            d, l, r = a
            base = {
                "add": 0xEB00,
                "sub": 0xEBA0,
                "and": 0xEA00,
                "or": 0xEA40,
                "xor": 0xEA80,
                "mul": 0xFB00,
            }[op]
            self.pair(base | l, (0xF000 if op == "mul" else 0) | (d << 8) | r)
        elif op in ("addi", "subi"):
            d, s, k = a
            self.pair(
                (0xF200 if op == "addi" else 0xF2A0) | s | ((k & 0x800) >> 1),
                (d << 8) | ((k & 0x700) << 4) | (k & 255),
            )
        elif op in ("shl", "shr", "sar"):
            d, s, k = a
            if not k:
                self.emit("mov", d, s)
            else:
                h({"shl": 0, "shr": 0x800, "sar": 0x1000}[op] | (k << 6) | (s << 3) | d)
        elif op in ("neg", "not", "rev16", "rev32", "z8", "z16", "s8", "s16", "s32"):
            d, s = a
            base = {
                "neg": 0x4240,
                "not": 0x43C0,
                "rev16": 0xBA40,
                "rev32": 0xBA00,
                "z8": 0xB2C0,
                "z16": 0xB280,
                "s8": 0xB240,
                "s16": 0xB200,
                "s32": 0x4600,
            }[op]
            h(base | (s << 3) | d)
            if op == "rev16":
                self.emit("z16", d, d)
        elif op in ("read", "write"):
            r, name = a if op == "read" else a[::-1]
            off, size = self.field(name)
            if off // size < 32:
                h(
                    {1: 0x7000, 2: 0x8000, 4: 0x6000}[size]
                    | ((op == "read") << 11)
                    | ((off // size) << 6)
                    | (2 << 3)
                    | r
                )
            else:
                base = {1: 0xF802, 2: 0xF822, 4: 0xF842}[size] | ((op == "read") << 4)
                if off < 4096:
                    self.pair(base | 0x80, (r << 12) | off)
                else:
                    self.lit(12, off)
                    self.pair(base, (r << 12) | 12)
        elif op in ("at8", "put8"):
            d, i = a if op == "at8" else a[::-1]
            h(0x4298 | i)  # cmp i,r3
            if op == "at8":
                h(0xD201)
                h(0x5C10 | (i << 6) | d)
                h(0xE000)
                self.lit(d, 0)
            else:
                h(0xD200)
                h(0x5410 | (i << 6) | d)
        elif op in ("call", "jump"):
            self.branch(a[0], op == "call")
        elif op in ("je", "jne", "jge", "jlt", "jsge", "jslt", "jz", "jnz"):
            if op in ("jz", "jnz"):
                h(0x2800 | (a[0] << 8))
            else:
                h(0x4280 | (a[1] << 3) | a[0])
            inverse = {
                "jz": 1,
                "jnz": 0,
                "je": 1,
                "jne": 0,
                "jge": 3,
                "jlt": 2,
                "jsge": 11,
                "jslt": 10,
            }[op]
            h(0xD001 | (inverse << 8))
            self.branch(a[-1])
        elif op == "ret":
            if a[0] != 0:
                self.emit("mov", 0, a[0])
            if self.saved or self.frame:
                h(0xBC00 | self.saved | (int(self.frame) << 8))
            if not self.frame:
                h(0x4770)
        elif op == "nop":
            h(0xBF00)
        elif op == "fence":
            self.pair(0xF3BF, 0x8F5F)
        else:
            raise ValueError("unavailable on Thumb-2: " + op)


class RiscV(Encoder):
    def registers(self):
        return (10, 11, 14, 15, 16, 17, 13)

    def names(self):
        return ["a%d" % (i - 10) for i in self.registers()]

    def begin(self, seq):
        super().begin(seq)
        if self.frame:
            self.i(2, 2, -16)
            self.store(1, 2, 12, 2)

    def i(self, d, s, v, fn=0, op=0x13):
        self.word(((v & 4095) << 20) | (s << 15) | (fn << 12) | (d << 7) | op)

    def r(self, d, l, r, fn=0, hi=0):
        self.word((hi << 25) | (r << 20) | (l << 15) | (fn << 12) | (d << 7) | 0x33)

    def store(self, r, base, k, fn):
        self.word(
            ((k & 0xFE0) << 20) | (r << 20) | (base << 15) | (fn << 12) | ((k & 31) << 7) | 0x23
        )

    def lit(self, d, v):
        hi = (v + 2048) & 0xFFFFF000
        if hi:
            self.word(hi | (d << 7) | 0x37)
        if not hi or v & 4095:
            self.i(d, d if hi else 0, v)

    def jump(self, label, call):
        def patch(delta):
            t = signed(delta, 21)
            return u32(
                ((t >> 20) << 31)
                | (((t >> 1) & 1023) << 21)
                | (((t >> 11) & 1) << 20)
                | (t & 0xFF000)
                | (call << 7)
                | 0x6F
            )

        self.im.fix(label, 4, patch)

    def skip(self, l, r, cond, n):
        check(0 < n < 32 and n % 4 == 0, "invalid skip")
        self.word((r << 20) | (l << 15) | (cond << 12) | (n << 7) | 0x63)

    def emit(self, op, *a):
        if op == "wait_cycles":
            self.lit(6, a[0])
            self.word(0xB00022F3)  # CSRRS t0, mcycle, zero
            self.r(5, 5, 6)
            self.word(0xB0002373)
            self.r(6, 6, 5, 0, 0x20)
            self.word(0xFE034CE3)  # BLT t1, zero, -8
        elif op == "sum8":
            self.i(5, 0, 0)
            self.i(6, 0, 0)
            self.skip(5, 13, 7, 24)
            self.r(7, 12, 5)
            self.i(7, 7, 0, 4, 3)
            self.r(6, 6, 7)
            self.i(5, 5, 1)
            self.word(0xFEDFF06F)  # jal zero,-20
            self.i(a[0], 6, 0)
        elif op in ("udiv", "umod"):
            d, l, r = a
            if op == "umod":
                self.r(d, l, r, 7, 1)
            else:
                self.i(5, 0, 0)
                self.skip(r, 0, 0, 8)
                self.r(5, l, r, 5, 1)
                self.i(d, 5, 0)
        elif op == "madd":
            d, l, r, k = a
            self.r(5, l, r, 0, 1)
            self.r(d, 5, k)
        elif op == "ror":
            d, s, k = a
            self.emit("shr", 5, s, k)
            self.emit("shl", 6, s, (32 - k) % 32)
            self.r(d, 5, 6, 6)
        elif op == "extract":
            d, s, k, width = a
            self.emit("shl", d, s, 32 - k - width)
            self.emit("shr", d, d, 32 - width)
        elif op in ("at16", "put16", "at32", "put32"):
            read = op.startswith("at")
            d, i = a if read else a[::-1]
            k = 1 if op.endswith("16") else 2
            self.emit("shr", 5, 13, k)
            if read:
                self.i(6, 0, 0)
            self.skip(i, 5, 7, 16)
            self.emit("shl", 5, i, k)
            self.r(5, 12, 5)
            if read:
                self.i(6, 5, 0, 5 if k == 1 else 2, 3)
                self.i(d, 6, 0)
            else:
                self.store(d, 5, 0, k)
        elif op == "lit":
            self.lit(*a)
        elif op == "mov":
            self.i(*a, 0)
        elif op in ("add", "sub", "mul", "and", "or", "xor"):
            self.r(
                *a,
                {"add": 0, "sub": 0, "mul": 0, "and": 7, "or": 6, "xor": 4}[op],
                32 if op == "sub" else 1 if op == "mul" else 0,
            )
        elif op in ("addi", "subi"):
            d, s, k = a
            if -2048 <= (k if op == "addi" else -k) < 2048:
                self.i(d, s, k if op == "addi" else -k)
            else:
                self.lit(5, k)
                self.r(d, s, 5, 0, 32 if op == "subi" else 0)
        elif op in ("shl", "shr", "sar"):
            d, s, k = a
            self.i(d, s, k + (1024 if op == "sar" else 0), 1 if op == "shl" else 5)
        elif op == "not":
            self.i(*a, -1, 4)
        elif op == "neg":
            self.r(a[0], 0, a[1], 0, 32)
        elif op in ("z8", "z16", "s8", "s16", "s32"):
            d, s = a
            shift = 32 - int(op[1:])
            if op == "z8":
                self.i(d, s, 255, 7)
            elif not shift:
                self.i(d, s, 0)
            else:
                self.emit("shl", d, s, shift)
                self.emit("sar" if op[0] == "s" else "shr", d, d, shift)
        elif op in ("rev16", "rev32"):
            d, s = a
            self.emit("z8", 5, s)
            for shift in range(8, 17 if op == "rev32" else 9, 8):
                self.emit("shl", 5, 5, 8)
                self.emit("shr", 6, s, shift)
                self.emit("z8", 6, 6)
                self.r(5, 5, 6, 6)
            if op == "rev32":
                self.emit("shl", 5, 5, 8)
                self.emit("shr", 6, s, 24)
                self.r(d, 5, 6, 6)
            else:
                self.i(d, 5, 0)
        elif op in ("read", "write"):
            r, name = a if op == "read" else a[::-1]
            off, size = self.field(name)
            base = 12
            if off >= 2048:
                self.lit(5, off)
                self.r(5, 12, 5)
                off = 0
                base = 5
            if op == "read":
                self.i(r, base, off, {1: 4, 2: 5, 4: 2}[size], 3)
            else:
                self.store(r, base, off, {1: 0, 2: 1, 4: 2}[size])
        elif op in ("at8", "put8"):
            d, i = a if op == "at8" else a[::-1]
            if op == "at8":
                self.i(6, 0, 0)
            self.skip(i, 13, 7, 12)
            self.r(5, 12, i)
            if op == "at8":
                self.i(6, 5, 0, 4, 3)
                self.i(d, 6, 0)
            else:
                self.store(d, 5, 0, 0)
        elif op in ("jump", "call"):
            self.jump(a[0], op == "call")
        elif op in ("je", "jne", "jlt", "jge", "jslt", "jsge", "jz", "jnz"):
            inv = {"je": 1, "jne": 0, "jlt": 7, "jge": 6, "jslt": 5, "jsge": 4, "jz": 1, "jnz": 0}[
                op
            ]
            self.skip(a[0], a[1] if len(a) == 3 else 0, inv, 8)
            self.jump(a[-1], False)
        elif op == "ret":
            if a[0] != 10:
                self.i(10, a[0], 0)
            if self.frame:
                self.i(1, 2, 12, 2, 3)
                self.i(2, 2, 16)
            self.word(0x8067)
        elif op in ("nop", "fence"):
            self.word(0x13 if op == "nop" else 0x0FF0000F)
        else:
            raise ValueError("unavailable on RV32IM: " + op)

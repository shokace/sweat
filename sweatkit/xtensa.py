"""Little-endian CALL0 functions for ESP32 LX6 and ESP32-S3 LX7.

Every constant is materialized in instructions. No literal pool, absolute
text address, ELF linker, SDK or register-window setup is needed. A caller
must use a four-byte aligned image and memory window, and a 16-byte aligned
stack. The four incoming arguments are a2, a3, a4 (memory) and a5 (length).
"""

from .machine import Encoder, signed
from .modules import check

# All instruction numbers below are written most significant digit first.
# The low byte comes first in the two- or three-byte machine encoding.
_BINARY = {
    "add": 0x800000,
    "addx2": 0x900000,
    "addx4": 0xA00000,
    "sub": 0xC00000,
    "mul": 0x820000,
    "and": 0x100000,
    "or": 0x200000,
    "xor": 0x300000,
    "udiv": 0xC20000,
    "umod": 0xE20000,
    "src": 0x810000,
}
_BRANCH = {"je": 1, "jne": 9, "jlt": 3, "jge": 11, "jslt": 2, "jsge": 10}
_MASK = (1 << 32) - 1


def _insn(value):
    return value.to_bytes(3, "little")


class Xtensa(Encoder):
    def registers(self):
        # a0 and a1 are return address and SP. Leave a12..a15 untouched.
        # Reserve a10 and a11 for temporaries.
        return (2, 3, 6, 7, 8, 9, 5)

    def names(self):
        return ["a%d" % i for i in self.registers()]

    def align(self):
        # CALL0 encodes word-aligned targets. One byte of padding is not
        # an instruction, so use 5 bytes in that case.
        n = -self.im.pc % 4
        if n in (1, 2):
            self.short(0xF03D)
        if n in (1, 3):
            self.w(0x0020F0)

    def begin(self, seq):
        super().begin(seq)
        if self.frame:
            self.addi(1, 1, -16)
            self.mem(False, 0, 1, 4, 12)

    def short(self, value):
        self.out(value.to_bytes(2, "little"))

    def w(self, value):
        self.out(_insn(value))

    def mov(self, dst, src):
        self.short(0xD | (dst << 4) | (src << 8))

    def binary(self, op, dst, lhs, rhs):
        term = (dst << 12) | (lhs << 8) | (rhs << 4)
        if op == "add":
            self.short(0xA | term)
        else:
            self.w(_BINARY[op] | term)

    def addi(self, dst, src, value):
        # ADDMI adds a signed byte shifted up by eight. Use a balanced
        # low digit so that every small SWT immediate needs <= 2 ops.
        low = ((value + 128) & 255) - 128
        high = (value - low) >> 8
        if high:
            self.w(0xD002 | (dst << 4) | (src << 8) | (signed(high, 8) << 16))
            if not low:
                return
            src = dst
        if low == -1 or 1 <= low <= 15:
            self.short(0xB | (dst << 12) | (src << 8) | (max(0, low) << 4))
        elif not low:
            self.mov(dst, src)
        else:
            self.w(0xC002 | (dst << 4) | (src << 8) | ((low & 255) << 16))

    def lit(self, dst, value):
        # Signed MOVI.N is asymmetric (-32..95). Split larger constants
        # from the bottom in balanced digits, keeping trailing zeros cheap.
        n = ((value + (1 << 31)) & _MASK) - (1 << 31)
        if -32 <= n <= 95:
            self.short(0xC | (dst << 8) | (n & 15) << 12 | (n & 0x70))
        elif -2048 <= n <= 2047:
            self.w(0xA002 | (dst << 4) | (n & 0xF00) | ((n & 255) << 16))
        elif not n & 255:
            shift = (n & -n).bit_length() - 1
            self.lit(dst, n >> shift)
            self.shift("shl", dst, dst, shift)
        else:
            low = ((n + 128) & 255) - 128
            high = (n - low) >> 8
            if -128 <= high <= 127:
                self.lit(dst, low)
                self.addi(dst, dst, high << 8)
            else:
                mid = ((high + 128) & 255) - 128
                self.lit(dst, (high - mid) >> 8)
                self.shift("shl", dst, dst, 16)
                self.addi(dst, dst, (mid << 8) + low)

    def shift(self, op, dst, src, k):
        if not k:
            self.mov(dst, src)
        elif op == "shl":
            v = 32 - k
            self.w(0x010000 | ((v & 16) << 16) | (dst << 12) | (src << 8) | ((v & 15) << 4))
        elif op == "shr" and k > 15:
            self.extract(dst, src, k, 32 - k)
        else:
            base = 0x210000 if op == "sar" else 0x410000
            self.w(base | ((k & 16) << 16) | (dst << 12) | ((k & 15) << 8) | (src << 4))

    def extract(self, dst, src, k, width):
        if width <= 16:
            self.w(
                0x040000
                | ((width - 1) << 20)
                | ((k & 16) << 12)
                | (dst << 12)
                | ((k & 15) << 8)
                | (src << 4)
            )
        elif k + width == 32:
            self.shift("shr", dst, src, k)
        else:
            self.shift("shl", dst, src, 32 - k - width)
            self.shift("shr", dst, dst, 32 - width)

    def mem(self, read, reg, base, size, offset=0):
        pos, remainder = divmod(offset, size)
        check(not remainder and 0 <= pos < 256, "invalid Xtensa memory offset")
        if size == 4 and pos < 16:
            self.short((8 if read else 9) | (reg << 4) | (base << 8) | (pos << 12))
        else:
            kind = {1: 0, 2: 1, 4: 2}[size] + (0 if read else 4)
            self.w(2 | (reg << 4) | (base << 8) | (kind << 12) | (pos << 16))

    def mmio(self, op, first, second):
        from .mmio import location

        read = op == "rdio"
        reg, port = (first, second) if read else (second, first)
        item = location(self.im.index, port)
        self.lit(10, item["address"])
        self.w(0x0020C0)  # MEMW orders earlier memory accesses before volatile I/O.
        self.mem(read, reg, 10, item["bytes"])

    def branch(self, label, call):
        if call:
            residue = self.im.pc & 3

            def encode(delta):
                # CALL0 is relative to the next aligned word after this PC.
                offset = delta + residue - 4
                check(offset % 4 == 0, "unaligned Xtensa function")
                return _insn(5 | (signed(offset // 4, 18) << 6))
        else:

            def encode(delta):
                return _insn(6 | (signed(delta - 4, 18) << 6))

        self.im.fix(label, 3, encode)

    def test(self, kind, lhs, rhs, distance):
        self.w(7 | (rhs << 4) | (lhs << 8) | (kind << 12) | (signed(distance - 4, 8) << 16))

    def zero(self, reg, nonzero, distance):
        self.w(0x16 | (int(nonzero) << 6) | (reg << 8) | (signed(distance - 4, 12) << 12))

    def indexed(self, op, first, second):
        read = op.startswith("at")
        reg, index = (first, second) if read else (second, first)
        scale = {"8": 0, "16": 1, "32": 2}[op[2 if read else 3 :]]
        # Compare with floor(n / width) before scaling. Both partial trailing
        # elements and unsigned index wraparound must be out of range.
        if scale:
            self.shift("shr", 10, 5, scale)
        if read:
            self.lit(11, 0)
        size = 1 << scale
        width = (2 if not scale else 3) + (2 if scale == 2 else 3)
        self.test(_BRANCH["jge"], index, 10 if scale else 5, 3 + width)
        self.binary(("add", "addx2", "addx4")[scale], 10, index, 4)
        self.mem(read, 11 if read else reg, 10, size)
        if read:
            self.mov(reg, 11)

    def emit(self, op, *a):
        if op == "lit":
            self.lit(*a)
        elif op == "mov":
            self.mov(*a)
        elif op in ("add", "sub", "mul", "and", "or", "xor"):
            self.binary(op, *a)
        elif op in ("addi", "subi"):
            dst, src, k = a
            self.addi(dst, src, k if op == "addi" else -k)
        elif op in ("shl", "shr", "sar"):
            self.shift(op, *a)
        elif op == "extract":
            self.extract(*a)
        elif op == "ror":
            dst, src, k = a
            if k:
                self.w(0x404000 | ((k & 15) << 8) | (k & 16))  # SSAI
                self.binary("src", dst, src, src)
            else:
                self.mov(dst, src)
        elif op in ("udiv", "umod"):
            dst, lhs, rhs = a
            if op == "udiv":
                self.lit(10, 0)
            else:
                self.mov(10, lhs)
            self.zero(rhs, False, 6)
            self.binary(op, 10, lhs, rhs)
            self.mov(dst, 10)
        elif op == "madd":
            dst, lhs, rhs, extra = a
            self.binary("mul", 10, lhs, rhs)
            self.binary("add", dst, 10, extra)
        elif op == "neg":
            self.w(0x600000 | (a[0] << 12) | (a[1] << 4))
        elif op == "not":
            self.lit(10, -1)
            self.binary("xor", *a, 10)
        elif op in ("z8", "z16"):
            self.extract(*a, 0, int(op[1:]))
        elif op in ("s8", "s16"):
            self.w(0x230000 | (a[0] << 12) | (a[1] << 8) | ((int(op[1:]) - 8) << 4))
        elif op == "s32":
            self.mov(*a)
        elif op in ("rev16", "rev32"):
            dst, src = a
            self.extract(10, src, 0, 8)
            for k in range(8, int(op[3:]), 8):
                self.shift("shl", 10, 10, 8)
                self.extract(11, src, k, 8)
                self.binary("or", dst if k + 8 == int(op[3:]) else 10, 10, 11)
        elif op == "sum8":
            # Use a4 as cursor and restore it from n, avoiding a third scratch.
            dst = a[0]
            self.lit(dst, 0)
            self.zero(5, False, 18)
            self.binary("add", 10, 4, 5)
            self.mem(True, 11, 4, 1)
            self.addi(4, 4, 1)
            self.binary("add", dst, dst, 11)
            self.test(_BRANCH["jne"], 4, 10, -7)
            self.binary("sub", 4, 4, 5)
        elif op in ("read", "write"):
            read = op == "read"
            reg, field = a if read else a[::-1]
            offset, size = self.field(field)
            base = 4
            if offset // size >= 256:
                self.lit(10, offset)
                self.binary("add", 10, 4, 10)
                base, offset = 10, 0
            self.mem(read, reg, base, size, offset)
        elif op in ("at8", "at16", "at32", "put8", "put16", "put32"):
            self.indexed(op, *a)
        elif op in ("jump", "call"):
            # External native functions obey CALL0, which permits clobbering
            # argument registers. Structured functions preserve a4/a5.
            save = op == "call" and self.im.index.functions[a[0]][0].op == "native"
            if save:
                self.mem(False, 4, 1, 4, 8)
                self.mem(False, 5, 1, 4, 4)
            self.branch(a[0], op == "call")
            if save:
                self.mem(True, 4, 1, 4, 8)
                self.mem(True, 5, 1, 4, 4)
        elif op in _BRANCH or op in ("jz", "jnz"):
            # Known nearby back edges can branch directly. Otherwise skip
            # an unconditional jump on the inverse condition.
            label = a[-1]
            delta = self.im.starts.get(label, -1 << 20) - self.im.pc
            if op in _BRANCH:
                if -128 <= delta - 4 < 128:
                    return self.test(_BRANCH[op], a[0], a[1], delta)
                self.test(_BRANCH[op] ^ 8, a[0], a[1], 6)
            else:
                if -2048 <= delta - 4 < 2048:
                    return self.zero(a[0], op == "jnz", delta)
                self.zero(a[0], op == "jz", 6)
            self.branch(label, False)
        elif op == "ret":
            if a[0] != 2:
                self.mov(2, a[0])
            if self.frame:
                self.mem(True, 0, 1, 4, 12)
                self.addi(1, 1, 16)
            self.short(0xF00D)
        elif op == "nop":
            self.short(0xF03D)
        elif op == "fence":
            self.w(0x0020C0)
        elif op == "wait_cycles":
            self.lit(11, a[0])
            self.w(0x03EAA0)  # RSR.CCOUNT a10
            self.binary("add", 10, 10, 11)
            self.w(0x03EAB0)
            self.binary("sub", 11, 11, 10)
            self.w(0xB96 | (signed(-10, 12) << 12))  # BLTZ a11 back to RSR
        else:
            raise ValueError("unavailable on Xtensa CALL0: " + op)

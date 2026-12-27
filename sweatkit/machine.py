"""Instruction encoders. No external assembler, dynamic linker or JIT on the edit path."""

import struct

from .modules import DEVICES, FIELDS, PLATFORMS, READS, REG, SIG, check


class Image:
    def __init__(self, index, target, variant=0):
        check(
            variant == 0
            or (variant in (1, 3) and target.endswith("-arm64"))
            or (variant in (2, 4) and target.endswith("-x86_64")),
            "invalid target features",
        )
        self.variant = variant
        self.bindings = {}
        check(target in PLATFORMS, "unsupported native target")
        check(
            not index.opaque or target in DEVICES, "opaque code only supports freestanding exports"
        )
        check(
            not index.physical or target in DEVICES,
            "absolute peripheral operations require a freestanding target",
        )
        self.target = target
        self.index = index
        self.bits = index.p.bits
        self.data = bytearray()
        self.fixups = []
        self.starts = {}
        self.ends = {}
        self.ranges = {}
        self.isa = (
            "aarch64"
            if target.endswith("arm64")
            else "x86_64"
            if target.endswith("x86_64")
            else target
        )
        if self.isa == "xtensa":
            from .xtensa import Xtensa

            check(self.bits == 32, "Xtensa requires a 32-bit project")
            encoder = Xtensa
        elif self.isa in ("thumbv7m", "rv32im"):
            from .micro import RiscV, Thumb

            check(self.bits == 32, "32-bit device requires a 32-bit project")
            encoder = Thumb if self.isa == "thumbv7m" else RiscV
        else:
            encoder = Arm64 if self.isa == "aarch64" else X64
        self.encoder = e = encoder(self)
        self.registers = dict(zip(REG, e.names()))
        # No entry trampoline. The first instruction belongs to the entry function.
        for name in [index.p.entry] + [f for f in index.functions if f != index.p.entry]:
            seq = index.functions[name]
            if self.isa == "xtensa":
                e.align()
            start = self.pc
            self.starts[name] = start
            if seq[0].op != "native":
                e.begin(seq)
            self.ranges[name] = (start, self.pc)
            for step, v in enumerate(seq):
                pos = self.pc
                self.starts[v.name] = pos
                if v.op == "native":
                    isa, data = v.args
                    check(
                        isa == self.isa
                        and len(data)
                        % {"thumbv7m": 2, "x86_64": 1, "aarch64": 4, "rv32im": 4, "xtensa": 1}[isa]
                        == 0,
                        "wrong architecture or alignment at " + v.name,
                    )
                    self.data.extend(data)
                else:
                    args = [
                        e.reg[a] if k in READS or k == "dst" else a
                        for k, a in zip(SIG[v.op], index.resolve(v))
                    ]
                    if self.isa == "x86_64" and step in e.alias:
                        for operand in e.alias[step]:
                            args[operand] = 0
                        self.bindings[v.name] = {v.args[0]: "rax" if self.bits == 64 else "eax"}
                    if v.op in ("rdio", "wrio"):
                        from .mmio import emit

                        emit(e, v.op, *args)
                    else:
                        e.emit(v.op, *args)
                self.ranges[v.name] = (pos, self.pc)
            self.ends[name] = self.pc
        for offset, size, name, fn in self.fixups:
            self.data[offset : offset + size] = fn(self.starts[name] - offset)
        self.data = bytes(self.data)

    @property
    def pc(self):
        return len(self.data)

    def fix(self, label, size, encode):
        self.fixups.append((self.pc, size, label, encode))
        self.data.extend(bytes(size))


def signed(n, bits):
    check(-(1 << (bits - 1)) <= n < (1 << (bits - 1)), "branch out of range")
    return n & ((1 << bits) - 1)


def u32(w):
    return struct.pack("<I", w)


class Encoder:
    def __init__(self, image):
        self.im = image
        self.out = image.data.extend
        self.bits = image.bits
        self.wide = self.bits == 64
        self.reg = dict(zip(REG, self.registers()))

    def begin(self, seq):
        self.frame = any(v.op == "call" for v in seq)
        self.used = {
            arg for v in seq for arg, k in zip(v.args, SIG[v.op]) if k in READS or k == "dst"
        }

    def field(self, name):
        offset, kind = self.im.index.by[name].args
        return offset, FIELDS[kind]

    def word(self, w):
        self.out(u32(w))


class Arm64(Encoder):
    def registers(self):
        return (0, 1, 4, 5, 6, 7, 3)

    def names(self):
        return [("x" if self.wide else "w") + str(i) for i in self.registers()]

    def begin(self, seq):
        super().begin(seq)
        if self.frame:
            self.word(0xA9BF7BFD)  # stp fp,lr,[sp,#-16]!
            self.word(0x910003FD)

    @property
    def sf(self):
        return int(self.wide) << 31

    def lit(self, d, n):
        halves = [(n >> i) & 0xFFFF for i in range(0, self.bits, 16)]
        flip = halves.count(65535) > halves.count(0)
        skip = 65535 if flip else 0
        parts = [i for i, h in enumerate(halves) if h != skip] or [0]
        for j, i in enumerate(parts):
            op = 0x72800000 if j else (0x12800000 if flip else 0x52800000)
            self.word(self.sf | op | (i << 21) | ((halves[i] ^ (skip if not j else 0)) << 5) | d)

    def mov(self, d, s, force=False):
        if force or d != s:
            self.word(self.sf | 0x2A0003E0 | (s << 16) | d)

    def branch(self, op, name, width=19, shift=5):
        self.im.fix(name, 4, lambda delta: u32(op | (signed(delta // 4, width) << shift)))

    def emit(self, op, *a):
        w = self.word
        sf = self.sf
        if op == "sum8":
            # 64 bytes per iteration. Widen unsigned pairs before accumulating.
            # x9/x10 cursor and remaining length, x11 sum, x12 tail byte.
            if self.im.variant == 3:
                # UADALP across 4 groups of 16 bytes, at most 128 blocks before
                # widening. Every halfword lane stays <= 128 * 510 = 65,280.
                for insn in (
                    0xAA0203E9,
                    0xAA0303EA if self.wide else 0x2A0303EA,
                    0xD280000B,
                    0xF101015F,
                    0x540003A3,
                    0xD280100D,
                    0xD346FD4C,
                    0xF140095F,
                    0x9A8D318C,
                    0xCB0C194A,
                    0x4F008400,
                    0x4F008401,
                    0x4F008402,
                    0x4F008403,
                    0xAD401524,
                    0xAD411D26,
                    0x6E206880,
                    0x6E2068A1,
                    0x6E2068C2,
                    0x6E2068E3,
                    0x91010129,
                    0xF100058C,
                    0x54FFFF01,
                    0x6E602800,
                    0x6E602842,
                    0x6E606820,
                    0x6E606862,
                    0x4EA28400,
                    0x6EB03800,
                    0x9E66000C,
                    0x8B0C016B,
                    0xF101015F,
                    0x54FFFCC2,
                    0xB40000AA,
                    0x3840152C,
                    0x8B0C016B,
                    0xF100054A,
                    0x54FFFFA1,
                ):
                    w(insn)
                self.mov(a[0], 11)
                return
            dot = self.im.variant == 1
            reduce = (
                (0x4F00E430, 0xAD401524, 0xAD411D26, 0x6E909480, 0x6E9094A1, 0x6E9094C2, 0x6E9094E3)
                if dot
                else (
                    0xAD401524,
                    0xAD411D26,
                    0x6E202884,
                    0x6E2028A5,
                    0x6E2028C6,
                    0x6E2028E7,
                    0x6E606880,
                    0x6E6068A1,
                    0x6E6068C2,
                    0x6E6068E3,
                )
            )
            for insn in (
                0xAA0203E9,
                0xAA0303EA if self.wide else 0x2A0303EA,
                0xD280000B,
                0xF101015F,
                0x540002A3 if dot else 0x54000303,
                0x4F000400,
                0x4F000401,
                0x4F000402,
                0x4F000403,
                *reduce,
                0x91010129,
                0xD101014A,
                0xF101015F,
                0x54FFFEE2 if dot else 0x54FFFE62,
                0x4EA18400,
                0x4EA38442,
                0x4EA28400,
                0x6EB03800,
                0x9E66000B,
                0xB40000AA,
                0x3840152C,
                0x8B0C016B,
                0xF100054A,
                0x54FFFFA1,
            ):
                w(insn)
            self.mov(a[0], 11)
        elif op in ("udiv", "umod"):
            d, l, r = a
            w(sf | 0x1AC00800 | (r << 16) | (l << 5) | (d if op == "udiv" else 9))
            if op == "umod":
                w(sf | 0x1B008000 | (r << 16) | (l << 10) | (9 << 5) | d)
        elif op == "madd":
            d, l, r, addend = a
            w(sf | 0x1B000000 | (r << 16) | (addend << 10) | (l << 5) | d)
        elif op == "ror":
            d, s, k = a
            w(sf | (sf >> 9) | 0x13800000 | (s << 16) | (k << 10) | (s << 5) | d)
        elif op == "extract":
            d, s, k, width = a
            w(sf | (sf >> 9) | 0x53000000 | (k << 16) | ((k + width - 1) << 10) | (s << 5) | d)
        elif op in ("fadd", "fsub", "fmul", "fdiv"):
            d, l, r = a
            prec = 0x400000 if self.wide else 0
            w(sf | prec | 0x1E270000 | (l << 5))
            w(sf | prec | 0x1E270001 | (r << 5))
            w(prec | 0x1E210800 | ({"fmul": 0, "fdiv": 1, "fadd": 2, "fsub": 3}[op] << 12))
            w(sf | prec | 0x1E260000 | d)
        elif op == "lit":
            self.lit(*a)
        elif op == "mov":
            self.mov(*a, force=True)
        elif op in ("add", "sub", "mul", "and", "or", "xor"):
            d, l, r = a
            base = {
                "add": 0x0B000000,
                "sub": 0x4B000000,
                "mul": 0x1B007C00,
                "and": 0x0A000000,
                "or": 0x2A000000,
                "xor": 0x4A000000,
            }[op]
            w(sf | base | (r << 16) | (l << 5) | d)
        elif op in ("addi", "subi"):
            d, s, k = a
            w(sf | (0x11000000 if op == "addi" else 0x51000000) | (k << 10) | (s << 5) | d)
        elif op in ("shl", "shr", "sar", "z8", "z16", "s8", "s16", "s32"):
            d, s = a[:2]
            lo = 0
            hi = self.bits - 1
            base = 0x13000000 if op in ("sar", "s8", "s16", "s32") else 0x53000000
            if op == "shl":
                lo = (-a[2]) % self.bits
                hi -= a[2]
            elif op in ("shr", "sar"):
                lo = a[2]
            else:
                hi = int(op[1:]) - 1
            w(sf | (sf >> 9) | base | (lo << 16) | (hi << 10) | (s << 5) | d)
        elif op in ("not", "neg"):
            d, s = a
            w(sf | (0x2A2003E0 if op == "not" else 0x4B0003E0) | (s << 16) | d)
        elif op in ("rev16", "rev32", "rev64"):
            d, s = a
            w({"rev16": 0x5AC00400, "rev32": 0x5AC00800, "rev64": 0xDAC00C00}[op] | (s << 5) | d)
            if op == "rev16":
                self.emit("z16", d, d)
        elif op in ("read", "write"):
            r, name = a if op == "read" else a[::-1]
            off, n = self.field(name)
            base = {1: 0x39000000, 2: 0x79000000, 4: 0xB9000000, 8: 0xF9000000}[n]
            if off // n < 4096:
                instr = base | ((off // n) << 10)
            else:
                self.lit(9, off)
                instr = (base - 0x01000000) | 0x00206800 | (9 << 16)
            w(instr | (int(op == "read") << 22) | (2 << 5) | r)
        elif op.startswith(("at", "put")):
            read = op.startswith("at")
            d, i = a if read else a[::-1]
            size = int(op[2 if read else 3 :]) // 8
            # Element index < floor(n / size), with the offset scaled by hardware.
            shift = size.bit_length() - 1
            base = (
                (shift << 30) | (0x38206840 if self.wide else 0x38204840) | (int(bool(shift)) << 12)
            )
            w(sf | 0x6B43001F | (shift << 10) | (i << 5))
            if read:
                w(0x54000062)
                w(base | 0x400000 | (i << 16) | d)
                w(0x14000002)
                self.lit(d, 0)
            else:
                w(0x54000042)
                w(base | (i << 16) | d)
        elif op in ("jump", "call"):
            self.branch(0x94000000 if op == "call" else 0x14000000, a[0], 26, 0)
        elif op in ("jz", "jnz"):
            self.branch(sf | (0x34000000 if op == "jz" else 0x35000000) | a[0], a[1])
        elif op in ("je", "jne", "jge", "jlt", "jslt", "jsge"):
            l, r, dest = a
            w(sf | 0x6B00001F | (r << 16) | (l << 5))
            self.branch(
                0x54000000 | {"je": 0, "jne": 1, "jge": 2, "jlt": 3, "jsge": 10, "jslt": 11}[op],
                dest,
            )
        elif op == "ret":
            self.mov(0, a[0], force=not self.wide)
            if self.frame:
                w(0xA8C17BFD)
            w(0xD65F03C0)
        elif op in ("nop", "fence"):
            w(0xD503201F if op == "nop" else 0xD5033FBF)
        else:
            raise ValueError("unsupported operation " + op)


class X64(Encoder):
    @property
    def windows(self):
        return self.im.target.startswith("windows-")

    def registers(self):
        # RAX is the result and an internal temporary. Preserve the buffer and n.
        return (1, 2, 10, 11, 7, 6, 9) if self.windows else (7, 6, 8, 9, 10, 11, 1)

    def names(self):
        display = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi"] + [
            "r%d" % i for i in range(8, 16)
        ]
        return [
            display[i] if self.wide else ("e" + display[i][1:] if i < 8 else display[i] + "d")
            for i in self.registers()
        ]

    def begin(self, seq):
        super().begin(seq)
        # Allocate the dying straight-line result chain directly in RAX. Only
        # coalesce a left input when no other operand in the suffix needs it.
        self.alias = {}
        pos = len(seq) - 1
        if seq[pos].op == "ret":
            live = set()
            target = 0
            direct = {
                "sum8",
                "madd",
                "read",
                "lit",
                "extract",
                "addi",
                "subi",
                "add",
                "sub",
                "and",
                "or",
                "xor",
                "mul",
                "ror",
                "neg",
                "not",
                "z8",
                "z16",
                "s8",
                "s16",
                "s32",
                "rev16",
                "rev32",
                "rev64",
                "shl",
                "shr",
                "sar",
                "fadd",
                "fsub",
                "fmul",
                "fdiv",
            }
            while pos > 0 and not self.im.index.users[seq[pos].name]:
                prev, current = seq[pos - 1 : pos + 1]
                if prev.op not in direct or prev.args[0] != current.args[target]:
                    break
                live.update(
                    arg
                    for i, (arg, kind) in enumerate(zip(current.args, SIG[current.op]))
                    if kind in READS and i != target
                )
                if prev.args[0] in live:
                    break
                self.alias.setdefault(pos, []).append(target)
                self.alias[pos - 1] = [0]
                pos -= 1
                if len(prev.args) < 2 or SIG[prev.op][1] not in READS:
                    break
                target = 1
        self.mem = 8 if self.windows else 2
        self.saved = [self.reg[name] for name in ("r4", "r5") if name in self.used and self.windows]
        for r in self.saved:
            self.out([0x50 + r])
        self.stack = (32 if self.windows else 0) + (8 if len(self.saved) % 2 == 0 else 0)
        if self.frame:
            self.out([0x48, 0x83, 0xEC, self.stack])

    def rex(self, reg, rm, w=None, idx=0, force=False):
        rex = (
            0x40
            | (8 if (self.wide if w is None else w) else 0)
            | ((reg >> 3) << 2)
            | ((idx >> 3) << 1)
            | (rm >> 3)
        )
        if rex != 0x40 or force:
            self.out([rex])

    def rr(self, opcode, d, s, w=None, byte=False):
        self.rex(s, d, w, force=byte and d >= 4)
        self.out(opcode if type(opcode) is tuple else [opcode])
        self.out([0xC0 | ((s & 7) << 3) | (d & 7)])

    def mov(self, d, s, force=False):
        if d != s or force:
            self.rr(0x89, d, s)

    def jump(self, label, opcode):
        self.out(opcode)
        self.im.fix(label, 4, lambda delta: u32(signed(delta - 4, 32)))

    def memop(self, r, size, load, off=0, index=None):
        if not load and size == 2:
            self.out([0x66])
        self.rex(r, self.mem, size == 8, index or 0, force=size == 1 and not load and r >= 4)
        if load and size < 4:
            self.out([0x0F, 0xB6 if size == 1 else 0xB7])
        else:
            self.out([0x8B if load else 0x88 if size == 1 else 0x89])
        mode = 0 if not off else (1 if off <= 127 else 2)
        self.out([(mode << 6) | ((r & 7) << 3) | (4 if index is not None else (self.mem & 7))])
        if index is not None:
            self.out([((size.bit_length() - 1) << 6) | ((index & 7) << 3) | (self.mem & 7)])
        if off:
            self.out(off.to_bytes(1 if mode == 1 else 4, "little"))

    def unrolled_sum(self, dst):
        """AVX2, four independent unsigned byte sums per 128-byte step."""
        n = self.reg["n"]
        # R10 and R11 can hold other Sweat values in a larger function.
        # Neither the buffer register nor the incoming length is modified.
        used = {self.reg[k] for k in self.used}
        keep = [r for r in (10, 11) if r in used]
        for r in keep:
            self.out([0x41, 0x50 + (r & 7)])

        def skip_zero():
            self.out([0x74, 0])
            return self.im.pc - 1

        def resume(at):
            self.im.data[at] = signed(self.im.pc - at - 1, 8)

        def repeat(start):
            self.out([0x75, signed(start - self.im.pc - 2, 8)])

        self.mov(10, n)
        self.rr(0x89, 0, self.mem, True)  # RAX cursor is always a 64-bit pointer.
        self.out(bytes.fromhex("c5f9efc0 c5f1efc9"))  # VEX.128 clears the high halves too.
        self.rr(0xC1, 10, 5)
        self.out([7])  # R10 = floor(n / 128)
        small = skip_zero()
        self.out(bytes.fromhex("c5e9efd2 c5e1efdb c5d9efe4"))
        block = self.im.pc
        # VPSADBW against zero, then VPADDQ into YMM1..4. Only YMM0..5
        # are needed, keeping the Windows nonvolatile XMM registers intact.
        self.out(
            bytes.fromhex(
                "c5fdf628   c5f5d4cd "
                "c5fdf66820 c5edd4d5 "
                "c5fdf66840 c5e5d4dd "
                "c5fdf66860 c5ddd4e5 "
                "4883e880 49ffca"  # sub rax,-128; dec r10
            )
        )
        repeat(block)
        self.out(bytes.fromhex("c5f5d4ca c5e5d4dc c5f5d4cb"))
        resume(small)

        # Up to three remaining complete vectors. Never read a partial vector.
        self.rr(0xF6, n, 0, False)
        self.out([96])
        fold = skip_zero()
        self.rr(0x89, 10, n, False)
        self.out(bytes.fromhex("41c1ea05 4183e203"))  # R10D = (n >> 5) & 3
        vector = self.im.pc
        self.out(bytes.fromhex("c5fdf628 c5f5d4cd 4883c020 41ffca"))
        repeat(vector)
        resume(fold)
        # Horizontal reduction, VMOVQ into RAX and VZEROUPPER.
        self.out(bytes.fromhex("c4e37d39ca01 c5e9d4c9 c5f970d14e c5e9d4d1 c4e1f97ed0 c5f877"))
        self.rr(0xF6, n, 0, False)
        self.out([31])
        done = skip_zero()
        self.mov(10, n)
        self.rr(0x83, 10, 4)
        self.out([0xE0])  # R10 = n rounded down to a multiple of 32
        tail = self.im.pc
        self.memop(11, 1, True, 0, 10)
        self.rr(0x01, 0, 11)
        self.rr(0xFF, 10, 0)
        self.rr(0x39, 10, n)
        repeat(tail)
        resume(done)
        for r in reversed(keep):
            self.out([0x41, 0x58 + (r & 7)])
        self.mov(dst, 0)

    def emit(self, op, *a):
        if op == "sum8":
            if self.im.variant == 4:
                self.unrolled_sum(a[0])
                return
            # SSE2: PSADBW against zero and 64-bit accumulators, then scalar tail.
            self.out([0x51, 0x41, 0x52, 0x41, 0x53])
            self.rr(0x89, 10, self.mem, True)
            self.mov(11, self.reg["n"])
            self.out(
                bytes.fromhex(
                    "31c0 4983fb40 724c c5fdefc0 c5f5efc9 c5edefd2 "
                    "c4c17df61a c4c17df66220 c5f5d4cb c5edd4d4 4983c240 4983eb40 4983fb40 73df "
                    "c5f5d4ca c4e37d39ca01 c5e9d4c9 c5f970d14e c5e9d4d1 c4e1f97ed0 c5f877 "
                    if self.im.variant == 2
                    else "31c0 4983fb20 7247 660fefc0 660fefc9 660fefd2 "
                    "f3410f6f1a f3410f6f6210 660ff6d8 660ff6e0 660fd4cb 660fd4d4 "
                    "4983c220 4983eb20 4983fb20 73d7 660fd4ca 660f70d14e 660fd4d1 66480f7ed0 "
                )
            )
            self.out(
                bytes.fromhex("4d85db 7412 4d01d3 410fb60a 4801c8 49ffc2 4d39da 75f1 415b 415a 59")
            )
            self.mov(a[0], 0)
        elif op in ("udiv", "umod"):
            d, l, r = a
            self.out([0x52, 0x41, 0x53])
            self.mov(0, l)
            self.mov(11, r)
            self.rr(0x31, 2, 2, False)
            self.rr(0x85, 11, 11)
            self.out([0x74, 0])
            at = self.im.pc
            self.rr(0xF7, 11, 6)
            if op == "umod":
                self.mov(0, 2)
            else:
                self.out([0xEB, 2])
            self.im.data[at - 1] = self.im.pc - at
            if op == "udiv":
                self.out([0x31, 0xC0])
            self.out([0x41, 0x5B, 0x5A])
            self.mov(d, 0)
        elif op == "madd":
            d, l, r, k = a
            self.mov(0, l)
            self.rr((0x0F, 0xAF), r, 0)
            self.rr(1, 0, k)
            self.mov(d, 0)
        elif op == "ror":
            d, s, k = a
            self.mov(d, s)
            self.rr(0xC1, d, 1)
            self.out([k])
        elif op == "extract":
            d, s, k, width = a
            if k + width <= 32:
                if d != s or (not k and width == 32):
                    self.rr(0x89, d, s, False)
                if k:
                    self.rr(0xC1, d, 5, False)
                    self.out([k])
                if width < 32:
                    short = width <= 7
                    if not d and not short:
                        self.out([0x25])
                    else:
                        self.rr(0x83 if short else 0x81, d, 4, False)
                    self.out(((1 << width) - 1).to_bytes(1 if short else 4, "little"))
            else:
                self.emit("shl", d, s, self.bits - k - width)
                self.emit("shr", d, d, self.bits - width)
        elif op in ("fadd", "fsub", "fmul", "fdiv"):
            d, l, r = a
            self.out([0x66])
            self.rr((0x0F, 0x6E), l, 0)
            self.out([0x66])
            self.rr((0x0F, 0x6E), r, 1)
            self.out(
                [
                    0xF2 if self.wide else 0xF3,
                    0x0F,
                    {"fadd": 0x58, "fsub": 0x5C, "fmul": 0x59, "fdiv": 0x5E}[op],
                    0xC1,
                ]
            )
            self.out([0x66])
            self.rr((0x0F, 0x7E), d, 0)
        elif op == "lit":
            d, n = a
            self.rex(0, d, n > 0xFFFFFFFF)
            self.out([0xB8 | (d & 7)])
            self.out(n.to_bytes(8 if n > 0xFFFFFFFF else 4, "little"))
        elif op == "mov":
            self.mov(*a, force=True)
        elif op in ("add", "sub", "and", "or", "xor", "mul"):
            d, l, r = a
            if d == r and d != l:
                if op == "sub":
                    self.mov(0, r)
                    r = 0
                else:
                    l, r = r, l
            self.mov(d, l)
            if op == "mul":
                self.rr((0x0F, 0xAF), r, d)
            else:
                self.rr({"add": 1, "sub": 0x29, "and": 0x21, "or": 9, "xor": 0x31}[op], d, r)
        elif op in ("addi", "subi"):
            d, s, n = a
            self.mov(d, s)
            self.rr(0x83 if n < 128 else 0x81, d, 0 if op == "addi" else 5)
            self.out(n.to_bytes(1 if n < 128 else 4, "little"))
        elif op in ("shl", "shr", "sar"):
            d, s, n = a
            self.mov(d, s)
            self.rr(0xC1, d, {"shl": 4, "shr": 5, "sar": 7}[op])
            self.out([n])
        elif op in ("z8", "z16", "s8", "s16", "s32"):
            d, s = a
            if op == "s32":
                if self.wide:
                    self.rr(0x63, s, d)
                else:
                    self.mov(d, s, force=True)
            else:
                self.rr(
                    (0x0F, {"z8": 0xB6, "z16": 0xB7, "s8": 0xBE, "s16": 0xBF}[op]),
                    s,
                    d,
                    self.wide and op.startswith("s"),
                    op.endswith("8"),
                )
        elif op in ("not", "neg"):
            d, s = a
            self.mov(d, s)
            self.rr(0xF7, d, 2 if op == "not" else 3)
        elif op in ("rev16", "rev32", "rev64"):
            d, s = a
            self.mov(d, s)
            if op == "rev16":
                self.out([0x66])
                self.rr(0xC1, d, 1, False)
                self.out([8])
                self.emit("z16", d, d)
            else:
                self.rex(0, d, op == "rev64")
                self.out([0x0F, 0xC8 | (d & 7)])
        elif op in ("read", "write"):
            r, name = a if op == "read" else a[::-1]
            off, size = self.field(name)
            self.memop(r, size, op == "read", off)
        elif op.startswith(("at", "put")):
            read = op.startswith("at")
            d, i = a if read else a[::-1]
            size = int(op[2 if read else 3 :]) // 8
            if size > 1:
                self.emit("shr", 0, self.reg["n"], size.bit_length() - 1)
                self.rr(0x39, i, 0)
            else:
                self.rr(0x39, i, self.reg["n"])
            self.rr(0x89, 0, i)
            if read:
                self.emit("lit", d, 0)
            self.out([0x73, 0])
            at = self.im.pc
            self.memop(d, size, read, index=0)
            self.im.data[at - 1] = self.im.pc - at
        elif op == "call":
            self.jump(a[0], [0xE8])
            self.mov(self.reg["r0"], 0)
        elif op == "jump":
            self.jump(a[0], [0xE9])
        elif op in ("jz", "jnz"):
            self.rr(0x85, a[0], a[0])
            self.jump(a[1], [0x0F, 0x84 if op == "jz" else 0x85])
        elif op in ("je", "jne", "jlt", "jge", "jslt", "jsge"):
            self.rr(0x39, a[0], a[1])
            self.jump(
                a[2],
                [
                    0x0F,
                    {"je": 0x84, "jne": 0x85, "jlt": 0x82, "jge": 0x83, "jslt": 0x8C, "jsge": 0x8D}[
                        op
                    ],
                ],
            )
        elif op == "ret":
            self.mov(0, a[0])
            if self.frame:
                self.out([0x48, 0x83, 0xC4, self.stack])
            for r in reversed(self.saved):
                self.out([0x58 + r])
            self.out([0xC3])
        elif op in ("nop", "fence"):
            self.out([0x90] if op == "nop" else [0x0F, 0xAE, 0xF0])
        else:
            raise ValueError("unsupported operation " + op)

"""Differential CPU and ABI tests. Optional dependency: unicorn."""

import random
import unittest

import unicorn as u
from unicorn import arm64_const as arm64
from unicorn import arm_const as arm
from unicorn import riscv_const as rv
from unicorn import x86_const as x

from sweatkit.machine import Image
from sweatkit.modules import Index, Program
from sweatkit.sim import simulate

TEXT = 0x10000
END = 0x1FFF0
BASE = 0x20000
STACK = 0x100000


def cpu(image, a, b, data, limit=100000, mmio=None):
    arch = image.isa
    if arch == "thumbv7m":
        em = u.Uc(u.UC_ARCH_ARM, u.UC_MODE_THUMB | u.UC_MODE_MCLASS)
        sp, lr, pc = arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC
        args = [arm.UC_ARM_REG_R0 + i for i in range(4)]
        saved = [arm.UC_ARM_REG_R4 + i for i in range(8)]
    elif arch == "rv32im":
        em = u.Uc(u.UC_ARCH_RISCV, u.UC_MODE_RISCV32)
        sp, lr, pc = rv.UC_RISCV_REG_SP, rv.UC_RISCV_REG_RA, rv.UC_RISCV_REG_PC
        args = [rv.UC_RISCV_REG_A0 + i for i in range(4)]
        saved = [rv.UC_RISCV_REG_S0, rv.UC_RISCV_REG_S1] + [
            rv.UC_RISCV_REG_S2 + i for i in range(10)
        ]
    elif arch == "aarch64":
        em = u.Uc(u.UC_ARCH_ARM64, u.UC_MODE_ARM)
        sp, lr, pc = arm64.UC_ARM64_REG_SP, arm64.UC_ARM64_REG_LR, arm64.UC_ARM64_REG_PC
        args = [arm64.UC_ARM64_REG_X0 + i for i in range(4)]
        saved = [arm64.UC_ARM64_REG_X19 + i for i in range(10)] + [arm64.UC_ARM64_REG_X29]
    else:
        em = u.Uc(u.UC_ARCH_X86, u.UC_MODE_64)
        sp, lr, pc = x.UC_X86_REG_RSP, None, x.UC_X86_REG_RIP
        args = [x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_RCX]
        saved = [
            x.UC_X86_REG_RBX,
            x.UC_X86_REG_RBP,
            x.UC_X86_REG_R12,
            x.UC_X86_REG_R13,
            x.UC_X86_REG_R14,
            x.UC_X86_REG_R15,
        ]
        if image.target.startswith("windows-"):
            saved += args[:2]
            args = [x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8, x.UC_X86_REG_R9]
    for i, r in enumerate(saved):
        em.reg_write(r, 0x76540 + i)
    thumb = int(arch == "thumbv7m")
    em.mem_map(TEXT, 0x10000, u.UC_PROT_READ | u.UC_PROT_EXEC)
    em.mem_write(TEXT, image.data)
    em.mem_map(BASE, max(0x1000, (len(data) + 4095) & ~4095), u.UC_PROT_READ | u.UC_PROT_WRITE)
    if data:
        em.mem_write(BASE, bytes(data))
    if mmio is not None:
        page, payload, events = mmio
        em.mem_map(page, 4096, u.UC_PROT_READ | u.UC_PROT_WRITE)
        em.mem_write(page, payload)

        def watch(_em, access, addr, size, value, _):
            events.append(
                (
                    access,
                    addr,
                    size,
                    value & ((1 << (8 * size)) - 1) if access == u.UC_MEM_WRITE else None,
                )
            )

        em.hook_add(u.UC_HOOK_MEM_READ | u.UC_HOOK_MEM_WRITE, watch, begin=page, end=page + 4095)
    em.mem_map(STACK - 0x10000, 0x11000, u.UC_PROT_READ | u.UC_PROT_WRITE)
    if lr:
        em.reg_write(sp, STACK)
        em.reg_write(lr, END | thumb)
    else:
        em.reg_write(sp, STACK - 8)
        em.mem_write(STACK - 8, END.to_bytes(8, "little"))
    for reg, val in zip(args, [a, b, BASE, len(data)]):
        em.reg_write(reg, val)
    try:
        em.emu_start(TEXT | thumb, END, count=limit)
    except u.UcError as e:
        raise AssertionError((arch, hex(em.reg_read(pc)), str(e), image.data.hex())) from e
    assert em.reg_read(pc) == END, (hex(em.reg_read(pc)), arch)
    assert em.reg_read(sp) == STACK
    if mmio is not None:
        expected = bytearray(payload)
        for access, addr, width, value in events:
            if access == u.UC_MEM_WRITE:
                pos = addr - page
                expected[pos : pos + width] = value.to_bytes(width, "little")
        assert em.mem_read(page, len(payload)) == expected
    for i, r in enumerate(saved):
        assert em.reg_read(r) == 0x76540 + i, (arch, i)
    return em.reg_read(args[0] if lr else x.UC_X86_REG_RAX), bytes(
        em.mem_read(BASE, len(data))
    ) if data else b""


def program(bits, seq, extra=()):
    rows = [["m", "module"], ["m.run", "fn"]]
    for i, row in enumerate(seq):
        rows.append(["m.run.i" + str(i), *row])
    return Index(Program.new(bits, "m.run", rows + list(extra)))


class NativeCPUs(unittest.TestCase):
    def test_device_registers_access_only_the_selected_physical_width(self):
        for target in ("thumbv7m", "rv32im", "aarch64", "x86_64"):
            for bits in [32, 64] if target in ("aarch64", "x86_64") else [32]:
                page = 0x40001000 if bits == 32 else 0x1040001000
                for n in (1, 2, 4, 8):
                    if n * 8 > bits:
                        continue
                    addr = page + 16
                    raw = bytes(range(24))
                    x = (1 << bits) - 7
                    rows = [
                        ["m.bank", "field", 0, f"u{8 * n}"],
                        ["m.port", "register", "m.bank", addr, "read-write", "none", "none"],
                    ]
                    idx = program(
                        bits,
                        [
                            ("rdio", "r4", "m.port"),
                            ("wrio", "m.port", "r0"),
                            ("fence",),
                            ("ret", "r4"),
                        ],
                        rows,
                    )
                    events = []
                    out, mem = cpu(Image(idx, target), x, 0, bytes(n), mmio=(page, raw, events))
                    self.assertEqual(out, int.from_bytes(raw[16 : 16 + n], "little"))
                    self.assertEqual(mem, bytes(n))
                    self.assertEqual(
                        events,
                        [
                            (u.UC_MEM_READ, addr, n, None),
                            (u.UC_MEM_WRITE, addr, n, x & ((1 << (8 * n)) - 1)),
                        ],
                        (target, n),
                    )
                    with self.assertRaisesRegex(ValueError, "freestanding"):
                        Image(idx, "linux-arm64")

    def compare(self, index, inputs):
        targets = ["linux-arm64", "linux-x86_64", "windows-x86_64"]
        if index.p.bits == 32:
            targets += ["rv32im", "thumbv7m"]
        images = [Image(index, t) for t in targets]
        for a, b, raw in inputs:
            ref = simulate(index, a, b, raw)
            expected = int(ref["result"]), ref["memory"]
            for im in images:
                actual = cpu(im, a, b, raw)
                self.assertEqual(
                    expected, actual, (im.target, a, b, index.p.items[:5], im.data.hex()[:300])
                )

    def test_full_alu(self):
        rand = random.Random(137)
        for bits in (32, 64):
            mask = (1 << bits) - 1
            cases = [(0, 0, b""), (mask, 0, b""), (0x7FFFE234, 0xFF00, b""), (1 << 31, 1, b"")]
            cases += [(rand.getrandbits(64), rand.getrandbits(64), b"") for _ in range(2)]
            for op in ("add", "sub", "mul", "and", "or", "xor"):
                for dest in ("r0", "r1", "r4"):
                    self.compare(program(bits, [(op, dest, "r0", "r1"), ("ret", dest)]), cases)
            for op in (
                "not",
                "neg",
                "rev16",
                "rev32",
                "z8",
                "z16",
                "s8",
                "s16",
                "s32",
                "mov",
                "rev64",
            ):
                if bits < 64 and op == "rev64":
                    continue
                self.compare(program(bits, [(op, "r5", "r0"), ("ret", "r5")]), cases)
            for op in ("addi", "subi", "shl", "shr", "sar"):
                for k in (
                    [0, 1, 7, bits - 1] if op in ("shl", "shr", "sar") else [1, 128, 2048, 4095]
                ):
                    self.compare(program(bits, [(op, "r3", "r0", k), ("ret", "r3")]), cases)
            for v in (0, 1, 65536, 0xABCD1234, 0xFFFF1234, mask, mask - 15, rand.getrandbits(bits)):
                self.compare(program(bits, [("lit", "r5", v), ("ret", "r5")]), cases[:1])

    def test_loop_and_call(self):
        for bits in (32, 64):
            p = program(
                bits,
                [
                    ("call", "m.next"),
                    ("lit", "r1", 0),
                    ("lit", "r5", 2),
                    ("je", "r1", "n", "m.run.i8"),
                    ("at8", "r4", "r1"),
                    ("add", "r0", "r0", "r4"),
                    ("addi", "r1", "r1", 1),
                    ("jump", "m.run.i3"),
                    ("mul", "r0", "r0", "r5"),
                    ("ret", "r0"),
                ],
                [
                    ("m.next", "fn"),
                    ("m.next.x", "xor", "r4", "r0", "r1"),
                    ("m.next.y", "ret", "r4"),
                ],
            )
            self.compare(p, [(17, 45, b"abc"), (33, 65535, bytes(range(256))), (1, 3, b"")])

    def test_comparisons(self):
        for bits in (32, 64):
            for op in ("je", "jne", "jge", "jlt", "jsge", "jslt", "jz", "jnz"):
                operands = ["r0"] if op in ("jz", "jnz") else ["r0", "r1"]
                p = program(
                    bits,
                    [
                        (op, *operands, "m.run.i3"),
                        ("lit", "r2", 10),
                        ("ret", "r2"),
                        ("lit", "r2", 21),
                        ("ret", "r2"),
                    ],
                )
                self.compare(
                    p, [(v, w, b"") for v, w in [(0, 0), (0, 1), (55, 32), ((1 << bits) - 1, 7)]]
                )

    def test_fields(self):
        for bits in (32, 64):
            for size in (1, 2, 4, 8):
                if size * 8 > bits:
                    continue
                for off in (0, 24, 216, 4000, 40000):
                    p = program(
                        bits,
                        [
                            ("nop",),
                            ("write", "m.x", "r0"),
                            ("fence",),
                            ("read", "r1", "m.x"),
                            ("ret", "r1"),
                        ],
                        [("m.x", "field", off, "u" + str(size * 8))],
                    )
                    self.compare(p, [(0xFE81A5027766CCDD, 0, bytes(off + size))])
            for dest in ("r0", "r5"):
                p = program(bits, [("put8", "r0", "r1"), ("at8", dest, "r0"), ("ret", dest)])
                self.compare(p, [(i, 0xAF, b"1234") for i in (0, 2, 3, 4, 0xFFFFFFFF, 0x100000002)])

    def test_extensions(self):
        for bits in (32, 64):
            inputs = [(0, 0, b""), (1 << 31, 0, b""), (1337, 11, b""), ((1 << bits) - 1, 7, b"")]
            for op in ("udiv", "umod", "madd"):
                for d in ("r0", "r1", "r3", "r5"):
                    self.compare(
                        program(
                            bits,
                            [(op, d, "r0", "r1", *(["r0"] if op == "madd" else [])), ("ret", d)],
                        ),
                        inputs,
                    )
            for k in (0, 1, bits - 1):
                for op in ("ror", "extract"):
                    self.compare(
                        program(
                            bits,
                            [
                                (op, "r3", "r0", k, *([bits - k] if op == "extract" else [])),
                                ("ret", "r3"),
                            ],
                        ),
                        inputs,
                    )
            for s in (8, 16, 32, 64):
                if s > bits:
                    continue
                for d in ("r0", "r4"):
                    p = program(
                        bits, [("put" + str(s), "r0", "r1"), ("at" + str(s), d, "r0"), ("ret", d)]
                    )
                    self.compare(
                        p,
                        [
                            (i, 0xFF12123456789ABC, bytes(range(17)))
                            for i in (0, 1, 2, 4, 8, 12, 10000000000)
                        ],
                    )
            self.compare(
                program(bits, [("sum8", "r3"), ("ret", "r3")]),
                [(0, 0, bytes([255]) * n) for n in (0, 1, 15, 16, 31, 32, 63, 64, 65, 1234)],
            )

    def test_float(self):
        import struct

        for bits in (32, 64):
            encode = lambda f: int.from_bytes(
                struct.pack("<f" if bits == 32 else "<d", f), "little"
            )
            for op in ("fadd", "fsub", "fmul", "fdiv"):
                module = program(bits, [(op, "r3", "r0", "r1"), ("ret", "r3")])
                for a, b in [(4.5, 2.0), (-13.25, 10.0)]:
                    a, b = encode(a), encode(b)
                    ref = int(simulate(module, a, b)["result"])
                    for t in ("aarch64", "x86_64", "windows-x86_64"):
                        self.assertEqual(cpu(Image(module, t), a, b, b"")[0], ref, (t, op))


class Firmware(unittest.TestCase):
    def test_from_reset_vector(self):
        from sweatkit.objects import firmware
        from sweatkit.starters import starter

        for arch in ("thumbv7m", "rv32im"):
            thumb = arch == "thumbv7m"
            name = "pl011" if thumb else "uart16550"
            im = Image(Index(starter(name)), arch)
            base = 0 if thumb else 0x80000000
            stack = 0x20010000 if thumb else 0x80100000
            port = 0x4000C000 if thumb else 0x10000000
            flash = firmware(im, base, stack, port)
            for busy in [False, True]:
                if thumb:
                    em = u.Uc(u.UC_ARCH_ARM, u.UC_MODE_THUMB | u.UC_MODE_MCLASS)
                    em.reg_write(arm.UC_ARM_REG_SP, int.from_bytes(flash[:4], "little"))
                    start = int.from_bytes(flash[4:8], "little")
                    stop = base + 76
                    reg = arm.UC_ARM_REG_R0
                else:
                    em = u.Uc(u.UC_ARCH_RISCV, u.UC_MODE_RISCV32)
                    start = base
                    stop = base + 36
                    reg = rv.UC_RISCV_REG_A0
                em.mem_map(base, 4096, u.UC_PROT_READ | u.UC_PROT_EXEC)
                em.mem_write(base, flash)
                em.mem_map(stack - 65536, 65536, u.UC_PROT_READ | u.UC_PROT_WRITE)
                em.mem_map(port, 4096, u.UC_PROT_READ | u.UC_PROT_WRITE)
                em.mem_write(port + (24 if thumb else 5), bytes([32 if busy == thumb else 0]))
                writes = []
                em.hook_add(
                    u.UC_HOOK_MEM_WRITE,
                    lambda uc, access, addr, n, value, arg: writes.append((addr, n, value)),
                    begin=port,
                    end=port + 4095,
                )
                em.emu_start(start, stop, count=200)
                self.assertEqual(em.reg_read(reg), int(not busy))
                self.assertEqual(writes, [] if busy else [(port, 4 if thumb else 1, 83)])


if __name__ == "__main__":
    unittest.main()

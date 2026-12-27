"""Compare the standalone 32-bit Arduino evaluator with Sweat's simulator."""

import ctypes as C
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sweatkit import device_compute as dc
from sweatkit import modules, sim
from sweatkit.starters import starter

CXX = shutil.which("clang++") or shutil.which("g++")
SUPPORTED = modules.CODE - modules.DEVICE_CODE - {"rev64", "at64", "put64"}


def program(*steps, members=()):
    return modules.Index(
        modules.Program.new(
            32,
            "m.main",
            [
                ["m", "module"],
                *members,
                ["m.main", "fn"],
                *[[f"m.main.i{i}", *step] for i, step in enumerate(steps)],
            ],
        )
    )


class EncoderTests(unittest.TestCase):
    def test_limit_and_unreachable_functions(self):
        i = program(
            ("call", "m.helper"),
            ("ret", "r0"),
            members=[
                ["m.helper", "fn"],
                ["m.helper.ret", "ret", "r0"],
                ["m.spare", "fn"],
                ["m.spare.ret", "ret", "r1"],
            ],
        )
        code, starts = dc.encode(i, ["m.main"])
        self.assertEqual(starts, {"m.main": 0, "m.helper": 2})
        self.assertEqual(struct.unpack_from("<6BHII", code), (49, 0, 0, 0, 0, 0, 0, 2, 2))
        self.assertEqual((code, starts), dc.encode(i, ["m.helper", "m.main", "m.main"]))
        self.assertEqual(dc.encode(i, []), (b"", {}))
        with self.assertRaises(ValueError):
            dc.encode(i, ["missing"])
        good = program(*([("nop",)] * 4095 + [("ret", "n")]))
        self.assertEqual(len(dc.encode(good, "m.main")[0]), 65536)
        bad = program(*([("nop",)] * 4096 + [("ret", "n")]))
        with self.assertRaises(ValueError):
            dc.encode(bad, "m.main")

    def test_reject_opaque_wide_and_large_window(self):
        for index in (
            modules.Index(starter()),
            program(("native", "rv32im", "00000000")),
            program(
                ("rdio", "r0", "m.port"),
                ("ret", "r0"),
                members=[
                    ["m.shadow", "field", 0, "u32"],
                    ["m.port", "register", "m.shadow", 0x40000000, "read-only", "none", "none"],
                ],
            ),
            program(("ret", "r0"), members=[["m.huge", "field", 32768, "u8"]]),
        ):
            with self.assertRaises(ValueError):
                dc.encode(index, [index.p.entry])


@unittest.skipUnless(CXX and os.name == "posix", "a POSIX C++ compiler is required")
class ComputeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        target = Path(temp.name) / "device.so"
        mode = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        subprocess.run(
            [
                CXX,
                "-std=c++11",
                "-O2",
                "-fno-exceptions",
                "-fno-rtti",
                "-fPIC",
                mode,
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pedantic",
                "-Wframe-larger-than=2048",
                str(Path(__file__).with_name("device_compute.cpp")),
                "-o",
                str(target),
            ],
            check=True,
            timeout=30,
        )
        cls.runtime = C.CDLL(str(target)).check_compute
        word, ptr = C.c_uint32, C.c_void_p
        cls.runtime.argtypes = [ptr, word, word, word, word, ptr, word, ptr, ptr]
        cls.runtime.restype = word

    def evaluate(self, code, entry=0, a=0, b=0, memory=b"", budget=dc.MAX_STEPS):
        # Deliberately unaligned inputs, with guard bytes on the memory window.
        image = C.create_string_buffer(b"!" + code)
        scratch = C.create_string_buffer(b"!" + memory + b"?")
        remaining, result = C.c_uint32(budget), C.c_uint32()
        status = self.runtime(
            C.byref(image, 1) if code else None,
            len(code),
            entry,
            a,
            b,
            C.byref(scratch, 1) if memory else None,
            len(memory),
            C.byref(remaining),
            C.byref(result),
        )
        self.assertEqual((scratch[0], scratch[-2]), (b"!", b"?"))
        self.assertEqual(image.raw[1:-1], code)
        return status, remaining.value, result.value, scratch.raw[1:-2]

    def compare(self, index, samples, fn=None):
        fn = fn or index.p.entry
        code, starts = dc.encode(index, [fn])
        for a, b, data in samples:
            charges = []
            expected = sim.simulate(index, a, b, data, entry=fn, charge=charges.append)
            spent = expected["steps"] + sum((n + 31) // 32 for n in charges)
            status, remaining, value, memory = self.evaluate(code, starts[fn], a, b, data)
            self.assertEqual(status, 7, (index.p.items, a, b))
            self.assertEqual(remaining, dc.MAX_STEPS - spent)
            self.assertEqual(value, int(expected["result"]), (index.p.items, a, b))
            self.assertEqual(memory, expected["memory"])

    def test_every_32_bit_opcode(self):
        rng = random.Random(381)
        cases = [(0, 0), (0xFFFFFFFF, 0), (0x80000000, 31), (0x1234FF80, 4), (7, 7)]
        cases.extend((rng.getrandbits(32), rng.getrandbits(32)) for _ in range(24))
        samples = [(a, b, b"") for a, b in cases]
        tested = set()

        def verify(index, inputs=samples):
            tested.update(v.op for seq in index.functions.values() for v in seq)
            self.compare(index, inputs)

        for op in ("add", "sub", "mul", "and", "or", "xor", "udiv", "umod"):
            verify(program((op, "r2", "r0", "r1"), ("ret", "r2")))
        for op in ("mov", "not", "neg", "rev16", "rev32", "z8", "z16", "s8", "s16", "s32"):
            verify(program((op, "r2", "r0"), ("ret", "r2")))
        for op in ("addi", "subi", "shl", "shr", "sar", "ror"):
            for n in (0, 4095 if op.endswith("i") else 31):
                verify(program((op, "r2", "r0", n), ("ret", "r2")))
        for pos, width in ((0, 32), (31, 1), (12, 8)):
            verify(program(("extract", "r2", "r0", pos, width), ("ret", "r2")))
        verify(program(("madd", "r2", "r0", "r1", "r0"), ("ret", "r2")))
        verify(program(("jump", "m.main.i1"), ("nop",), ("fence",), ("ret", "n")))
        for op in ("je", "jne", "jlt", "jge", "jslt", "jsge", "jz", "jnz"):
            args = ["r0"] if op in ("jz", "jnz") else ["r0", "r1"]
            verify(
                program((op, *args, "m.main.i2"), ("ret", "r1"), ("lit", "r3", 9), ("ret", "r3"))
            )
        for op in ("fadd", "fsub", "fmul", "fdiv"):
            pairs = [(3.5, 0.125), (1.0, 3.0), (-1.25, 2.5), (-1.0, -0.0), (0.0, 0.0)]
            inputs = [(*struct.unpack("<II", struct.pack("<ff", a, b)), b"") for a, b in pairs]
            verify(program((op, "r2", "r0", "r1"), ("ret", "r2")), inputs)
        for size in (8, 16, 32):
            inputs = [(i, 0xA1B2C3D4, b"abcde123z") for i in (0, 1, 2, 8, 9, 0xFFFFFFFF)]
            verify(
                program((f"put{size}", "r0", "r1"), (f"at{size}", "r2", "r0"), ("ret", "r2")),
                inputs + [(0, 42, b"")],
            )
            verify(
                program(
                    ("write", "m.v", "r1"),
                    ("read", "r2", "m.v"),
                    ("ret", "r2"),
                    members=[["m.v", "field", 4, f"u{size}"]],
                ),
                inputs,
            )
        verify(program(("sum8", "r2"), ("ret", "r2")), [(0, 0, bytes(range(255)))])
        verify(modules.Index(starter("sensor")), [(0, 0, b"\x01\x2c")])
        self.assertEqual(tested, SUPPORTED)

    def test_named_constants_and_real_starter_cases(self):
        for name in (
            "tool",
            "panel",
            "sensor",
            "driver",
            "loop",
            "filter",
            "pl011",
            "uart16550",
            "counter",
        ):
            with self.subTest(name=name):
                index = modules.Index(starter(name, bits=32))
                inputs = [(0xF1A2B3C4, 17, bytes(range(64)))]
                inputs.extend(item.args[:3] for item in index.cases)
                self.compare(index, inputs)
        self.compare(modules.Index(starter("sensor")), [(110, 0, b"\0\0")], "scale.convert")

    def test_budget_and_window_boundaries(self):
        code, _ = dc.encode(program(("sum8", "r0"), ("ret", "r0")), "m.main")
        data = bytes([255]) * dc.MAX_SPAN
        self.assertEqual(self.evaluate(code, memory=data, budget=1026)[:3], (7, 0, 32768 * 255))
        self.assertEqual(self.evaluate(code, memory=data, budget=1025)[:2], (3, 0))
        self.assertEqual(self.evaluate(code, memory=data, budget=15)[:2], (3, 0))
        self.assertFalse(self.evaluate(code, memory=data + b"x")[0] & 5)
        self.assertFalse(self.evaluate(code, budget=200001)[0] & 4)
        loop, _ = dc.encode(program(("jump", "m.main.i0")), "m.main")
        self.assertEqual(self.evaluate(loop, budget=73)[:2], (3, 0))
        maximum = dc.INSTRUCTION.pack(51, 0, 0, 0, 0, 0, 0, 0, 4096) * 4095
        maximum += dc.INSTRUCTION.pack(50, 0, 6, 0, 0, 0, 0, 0, 4096)
        self.assertEqual(self.evaluate(maximum, budget=4096)[:2], (7, 0))
        self.assertFalse(self.evaluate(maximum + bytes(16))[0])

    def test_depth_and_live_registers(self):
        members = []
        for i in range(1, 64):
            members.append([f"m.f{i}", "fn"])
            if i < 63:
                members.append([f"m.f{i}.call", "call", f"m.f{i + 1}"])
            members.append([f"m.f{i}.ret", "ret", "r0"])
        index = program(("call", "m.f1"), ("ret", "r0"), members=members)
        self.compare(index, [(123, 17, b"")])
        code, _ = dc.encode(index, "m.main")
        invalid = bytearray(code)
        invalid[18] = 1  # r1 is dead after the nested call.
        self.assertFalse(self.evaluate(bytes(invalid))[0] & 4)
        # Hand-built over-depth input cannot overrun the fixed-size stack.
        long = bytearray()
        for pos in range(0, 128, 2):
            long.extend(dc.INSTRUCTION.pack(49, 0, 0, 0, 0, 0, pos, pos + 2, pos + 2))
            long.extend(dc.INSTRUCTION.pack(50, 0, 0, 0, 0, 0, pos, 0, pos + 2))
        long.extend(dc.INSTRUCTION.pack(50, 0, 0, 0, 0, 0, 128, 0, 129))
        self.assertFalse(self.evaluate(bytes(long))[0] & 4)

    def test_malformed_operands_branches_and_truncation(self):
        self.assertEqual(self.evaluate(b"")[0], 1)
        index = program(("extract", "r2", "r0", 1, 3), ("ret", "r2"))
        code, _ = dc.encode(index, "m.main")
        for offset, value in ((0, 255), (1, 6), (2, 9), (3, 2), (5, 32), (6, 1), (8, 32), (12, 3)):
            bad = bytearray(code)
            bad[offset] = value
            self.assertFalse(self.evaluate(bytes(bad))[0] & 5, (offset, value))
        self.assertFalse(self.evaluate(code, entry=1)[0] & 6)
        self.assertFalse(self.evaluate(code[:-1])[0])
        for op, immediate, width in ((40, 2, 0), (49, 0, 0), (36, 1, 2), (37, 4, 4), (24, 32, 0)):
            binary = dc.INSTRUCTION.pack(op, 0, 0, 0, 0, width, 0, immediate, 2)
            binary += dc.INSTRUCTION.pack(50, 0, 0, 0, 0, 0, 0, 0, 2)
            self.assertFalse(self.evaluate(binary, memory=bytes(4))[0] & 5)

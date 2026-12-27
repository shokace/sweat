"""CALL0 encoding and optional differential execution on Espressif QEMU.

With the Espressif toolchain in PATH, link the generated ELF objects and
check every instruction against the independent vendor disassembler.
Set SWEAT_XTENSA_QEMU to Espressif qemu-system-xtensa for CPU-level tests.
No SDK is needed for the latter. No serial port or board is ever opened.
"""

import json
import os
import random
import shutil
import struct
import subprocess as sp
import tempfile
import threading
import time
import unittest
from pathlib import Path

from sweatkit import machine, modules, objects, sim, starters

QEMU = os.environ.get("SWEAT_XTENSA_QEMU")
# Test-only RAM maps. Keep code, data and stack in nonaliasing regions.
CHIPS = {
    "esp32": (0x40080000, 0x3FFB0000, 0x3FFDF000),
    "esp32s3": (0x40380000, 0x3FCB0000, 0x3FCEF000),
}


def sample(*steps, members=(), bits=32):
    return modules.Index(
        modules.Program.new(
            bits,
            "m.main",
            [
                ["m", "module"],
                *members,
                ["m.main", "fn"],
                *[[f"m.main.i{i}", *step] for i, step in enumerate(steps)],
            ],
        )
    )


def vectors():
    """Yield (Index, [(argument A, argument B, initial memory), ...])."""
    rng = random.Random(4905)
    pairs = [(0, 0), (0xFFFFFFFF, 0), (0x80000000, 31), (0x1234FF80, 4), (7, 7)]
    pairs.extend((rng.getrandbits(32), rng.getrandbits(32)) for _ in range(5))
    inputs = [(a, b, b"") for a, b in pairs]
    for dst in ("r0", "r1", "r5"):
        for op in ("add", "sub", "mul", "and", "or", "xor", "udiv", "umod"):
            yield sample((op, dst, "r0", "r1"), ("ret", dst)), inputs
        for op in ("mov", "not", "neg", "rev16", "rev32", "z8", "z16", "s8", "s16", "s32"):
            yield sample((op, dst, "r0"), ("ret", dst)), inputs
        yield sample(("madd", dst, "r0", "r1", "r0"), ("ret", dst)), inputs
    for op in ("addi", "subi", "shl", "shr", "sar", "ror"):
        for k in (
            (0, 1, 15, 16, 17, 31, 127, 128, 255, 256, 4095) if op.endswith("i") else range(32)
        ):
            yield sample((op, "r0", "r0", k), ("ret", "r0")), inputs
    for pos, width in ((0, 32), (31, 1), (12, 8), (16, 16), (4, 17), (1, 23), (0, 22)):
        yield sample(("extract", "r0", "r0", pos, width), ("ret", "r0")), inputs
    literals = [
        0,
        1,
        95,
        96,
        2047,
        2048,
        32767,
        32768,
        0xFFFF,
        0x3FF40000,
        0xA4C589DE,
        0x80000000,
        0x7FFFFFFF,
        0xFFFFFDFF,
        0xFFFFFFDE,
        0xFFFFFFE0,
        0xFFFFFFFF,
    ]
    for n in literals + [rng.getrandbits(32) for _ in range(128)]:
        yield sample(("lit", "r0", n), ("ret", "r0")), inputs[:1]
    for op in ("je", "jne", "jlt", "jge", "jslt", "jsge", "jz", "jnz"):
        args = ["r0"] if op in ("jz", "jnz") else ["r0", "r1"]
        yield (
            sample((op, *args, "m.main.i2"), ("ret", "r1"), ("lit", "r3", 9), ("ret", "r3")),
            inputs,
        )
    yield sample(("jump", "m.main.i1"), ("nop",), ("fence",), ("ret", "n")), inputs[:1]
    for size in (8, 16, 32):
        memory = [(i, 0xA1B2C3D4, b"abcde123z") for i in (0, 1, 2, 4, 8, 9, 0xFFFFFFFF)]
        yield (
            sample((f"put{size}", "r0", "r1"), (f"at{size}", "r0", "r0"), ("ret", "r0")),
            memory + [(0, 42, b"")],
        )
        for pos in (4, 128, 1024, 4096):
            yield (
                sample(
                    ("write", "m.v", "r1"),
                    ("read", "r2", "m.v"),
                    ("ret", "r2"),
                    members=[["m.v", "field", pos, f"u{size}"]],
                ),
                [(0xF1234567, 0xA1B2C3D4, bytes(pos + 4))],
            )
    yield (
        sample(("sum8", "r0"), ("ret", "r0")),
        [(0, 0, b""), (0, 0, b"x"), (0, 0, bytes(range(255)))],
    )
    for n in range(4):
        members = [
            ["m.inner", "fn"],
            ["m.inner.mul", "mul", "r0", "r0", "r1"],
            ["m.inner.end", "ret", "r0"],
            ["m.out", "fn"],
            ["m.out.call", "call", "m.inner"],
            ["m.out.end", "ret", "r0"],
        ]
        steps = [("neg", "r0", "r0")] * n
        yield sample(*steps, ("call", "m.out"), ("ret", "r0"), members=members), inputs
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
        index = modules.Index(starters.starter(name, bits=32))
        yield index, [(1, 2, bytes(range(64))), *(case.args[:3] for case in index.cases)]


# Independently assembled CALL0 test driver. Two preceding words contain the
# initial stack pointer and pointer to a table of 24-byte descriptors. Set
# a2..a5, CALLX0 the next function, save a2 and advance a12. The end marker
# records SP in the sentinel row. The harness writes only to simulated RAM.
_DRIVER = bytes.fromhex(
    "11feff c1feff b80c 162b01 281c 382c 483c 584c c00b00 295c c2cc18 c6f9ff 191c 06ffff"
)


def executable(start, code, base, data):
    """ELF32 with two load segments used solely by the QEMU kernel loader."""
    header = struct.pack(
        "<16sHHIIIIIHHHHHH", b"\x7fELF\1\1\1", 2, 94, 1, start + 8, 52, 0, 0x300, 52, 32, 2, 0, 0, 0
    )
    result = bytearray(header)
    pos = 52 + 2 * 32
    for addr, body, flags in ((start, code, 5), (base, data, 6)):
        result.extend(struct.pack("<8I", 1, pos, addr, addr, len(body), len(body), flags, 4))
        pos += len(body)
    return bytes(result + code + data)


def emulate(chip, code, data, sentinel):
    """Read guest memory over QEMU's stdin/stdout monitor. No listening socket."""
    start, base, sp_top = CHIPS[chip]
    with tempfile.TemporaryDirectory() as tmp:
        elf = Path(tmp) / "test.elf"
        elf.write_bytes(executable(start, code, base, data))
        result = Path(tmp) / "memory.bin"
        with sp.Popen(
            [
                QEMU,
                "-M",
                chip,
                "-display",
                "none",
                "-nic",
                "none",
                "-serial",
                "none",
                "-qmp",
                "stdio",
                "-kernel",
                str(elf),
            ],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
            text=True,
        ) as q:
            timer = threading.Timer(10, q.kill)
            timer.start()

            def response():
                while True:
                    line = q.stdout.readline()
                    if not line:
                        raise AssertionError("emulator ended: " + q.stderr.read()[:512])
                    item = json.loads(line)
                    if "event" not in item:
                        if "error" in item:
                            raise AssertionError(item)
                        return item

            def execute(command, **args):
                q.stdin.write(json.dumps({"execute": command, "arguments": args}) + "\n")
                q.stdin.flush()
                return response()

            try:
                response()
                execute("qmp_capabilities")
                end = time.monotonic() + 5
                while time.monotonic() < end:
                    execute("pmemsave", val=base, size=len(data), filename=str(result))
                    body = result.read_bytes()
                    if struct.unpack_from("<I", body, sentinel)[0] == sp_top:
                        return body
                    time.sleep(0.01)
                dump = execute("human-monitor-command", **{"command-line": "info registers"})
                raise AssertionError(f"no completion marker: {dump}")
            finally:
                timer.cancel()
                q.kill()


def check_qemu(test, chip, cases):
    start, base, top = CHIPS[chip]
    code = bytearray(struct.pack("<II", top, base) + _DRIVER)
    position = 24 * sum(len(inputs) for _, inputs in cases)
    rows = bytearray(position + 8)
    expected = []
    pos = 0
    for index, inputs in cases:
        image = machine.Image(index, "xtensa")
        code.extend(bytes(-len(code) % 4))
        fn = start + len(code)
        code.extend(image.data)
        for a, b, data in inputs:
            before = len(rows)
            rows.extend(b"ABCD" + data + b"EFGH")
            rows.extend(bytes(-len(rows) % 4))
            struct.pack_into("<6I", rows, pos, fn, a, b, base + before + 4, len(data), 0xDADA)
            result = sim.simulate(index, a, b, data)
            expected.append((index, pos, before, int(result["result"]), result["memory"]))
            pos += 24
    code.extend(bytes(-len(code) % 4))
    test.assertLess(len(code), 0x20000)
    test.assertLess(base + len(rows) + 4096, top)
    actual = emulate(chip, code, rows, position + 4)
    for index, pos, before, number, after in expected:
        desc = (chip, index.p.items, struct.unpack_from("<II", rows, pos + 4))
        test.assertEqual(struct.unpack_from("<I", actual, pos + 20)[0], number, desc)
        test.assertEqual(actual[before : before + 8 + len(after)], b"ABCD" + after + b"EFGH", desc)


class XtensaTests(unittest.TestCase):
    def test_instruction_bytes(self):
        image = machine.Image(sample(("add", "r0", "r0", "r1"), ("ret", "r0")), "xtensa")
        self.assertEqual(image.data.hex(), "3a220df0")
        self.assertEqual(
            image.registers, dict(r0="a2", r1="a3", r2="a6", r3="a7", r4="a8", r5="a9", n="a5")
        )
        self.assertIn(b"__XTENSA_CALL0_ABI__", objects.header(image, "entry"))
        with self.assertRaises(ValueError):
            machine.Image(sample(("ret", "r0"), bits=64), "xtensa")

    def test_one_encoding_per_structured_integer_record(self):
        tested = set()
        for index, _ in vectors():
            image = machine.Image(index, "xtensa")
            for fn, members in index.functions.items():
                self.assertEqual(image.starts[fn] % 4, 0)
                for member in members:
                    tested.add(member.op)
                    lo, hi = image.ranges[member.name]
                    self.assertGreater(hi, lo)
                    self.assertEqual(lo, image.starts[member.name])
        self.assertEqual(
            tested,
            modules.CODE
            - modules.DEVICE_CODE
            - {
                "rev64",
                "at64",
                "put64",
                "fadd",
                "fsub",
                "fmul",
                "fdiv",
            },
        )

    @unittest.skipUnless(QEMU, "set SWEAT_XTENSA_QEMU for Espressif QEMU")
    def test_cpu_and_memory(self):
        cases = list(vectors())
        for chip in CHIPS:
            with self.subTest(chip=chip):
                check_qemu(self, chip, cases)

    def test_device_access(self):
        for chip, (_, base, _) in CHIPS.items():
            for width in (8, 16, 32):
                size = width // 8
                with self.subTest(chip=chip, width=width):
                    # Point at the test's own guarded memory, never a real peripheral.
                    # One descriptor, one sentinel, four guard bytes, then the window.
                    index = sample(
                        ("rdio", "r2", "m.port"),
                        ("wrio", "m.port", "r1"),
                        ("rdio", "r3", "m.port"),
                        ("xor", "r0", "r2", "r3"),
                        ("ret", "r0"),
                        members=[
                            ["m.shadow", "field", 0, f"u{width}"],
                            [
                                "m.port",
                                "register",
                                "m.shadow",
                                base + 36,
                                "read-write",
                                "none",
                                "none",
                            ],
                        ],
                    )
                    image = machine.Image(index, "xtensa")
                    for i in range(3):
                        lo, hi = image.ranges[f"m.main.i{i}"]
                        suffix = image.data[lo:hi]
                        self.assertIn(bytes.fromhex("c02000"), suffix)  # MEMW
                        self.assertEqual(
                            len(suffix) - suffix.index(bytes.fromhex("c02000")),
                            5 if size == 4 else 6,
                        )
                    if QEMU:
                        check_qemu(self, chip, [(index, [(0, 0xFEEDC0DE, b"\x80" * size)])])

    def test_sdk_linking_and_disassembly(self):
        # A stock Espressif compiler in CALL0 mode provides a second consumer
        # of the ELF symbol table. None of these tools is an editor dependency.
        found = False
        for chip, (start, _, _) in CHIPS.items():
            prefix = "xtensa-" + chip + "-elf-"
            if not all(shutil.which(prefix + tool) for tool in ("gcc", "ld", "objcopy", "objdump")):
                continue
            found = True
            with self.subTest(chip=chip), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)

                def run(tool, *args):
                    return sp.run(
                        [prefix + tool, *args],
                        cwd=folder,
                        timeout=15,
                        check=True,
                        stdout=sp.PIPE,
                        stderr=sp.PIPE,
                    ).stdout

                image = machine.Image(modules.Index(starters.starter("sensor", bits=32)), "xtensa")
                (folder / "test.o").write_bytes(objects.obj(image, "entry"))
                (folder / "test.h").write_bytes(objects.header(image, "entry"))
                (folder / "caller.c").write_text(
                    '#include "test.h"\nunsigned wrap(void) { unsigned data[2] = {300, 0};'
                    "return entry(12, 30, (volatile uint8_t *)data, sizeof(data)); }\n"
                )
                run(
                    "gcc",
                    "-mabi=call0",
                    "-nostdlib",
                    "-ffreestanding",
                    "-O2",
                    "-Wl,-Ttext=" + hex(start) + ",-e,wrap",
                    "-o",
                    "app.elf",
                    "caller.c",
                    "test.o",
                )
                listing = run("objdump", "-d", "app.elf")
                for symbol in (b"<wrap>", b"<entry>", b"<entry__scale__convert>", b"call0"):
                    self.assertIn(symbol, listing)
                # The linker must preserve every byte in position-independent
                # text. Coalesce test functions into one section to keep the
                # tool count constant, with valid inter-function padding.
                block = bytearray()
                for index, _ in vectors():
                    data = machine.Image(index, "xtensa").data
                    block.extend(data)
                    block.extend(
                        (
                            b"",
                            bytes.fromhex("3df0f02000"),
                            bytes.fromhex("3df0"),
                            bytes.fromhex("f02000"),
                        )[-len(block) % 4]
                    )
                raw = machine.Image(sample(("native", "xtensa", bytes(block))), "xtensa")
                (folder / "all.o").write_bytes(objects.obj(raw, "all"))
                run("ld", "-Ttext", hex(start), "-e", "all", "-o", "all.elf", "all.o")
                run("objcopy", "-O", "binary", "-j", ".text", "all.elf", "text.bin")
                self.assertEqual(block, (folder / "text.bin").read_bytes())
                listing = run("objdump", "-d", "all.elf")
                self.assertNotIn(b".byte", listing)
                self.assertNotIn(b"ill", listing)
                self.assertNotIn(b"unknown", listing)
                self.assertIn(b"remu", listing)
                self.assertIn(b"memw", listing)
        if not found:
            self.skipTest("place Espressif GCC and binutils on PATH")

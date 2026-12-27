"""Run the standalone ESP stream reader against real Sweat partitions and damaged copies."""

import ctypes as c
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from sweatkit import device_compute, modules, onboard

CXX = shutil.which("c++")
ROOT = Path(__file__).resolve().parents[1]


def fixture():
    rows = [
        ["m", "module"],
        ["m.run", "fn"],
        ["m.count", "field", 0, "u8"],
        ["m.reading", "field", 2, "u8"],
        ["m.run.get", "read", "r0", "m.count"],
        ["m.run.inc", "addi", "r0", "r0", 1],
        ["m.run.save", "write", "m.count", "r0"],
        ["m.run.done", "ret", "r0"],
        ["m.bus", "bus", "i2c", 60, 100000, 0],
        ["m.high", "pin", "m.bus", "reset", 1],
        ["m.wait", "pause", "m.bus", 9],
        ["m.command", "send", "m.bus", "c0"],
        ["m.rx", "transfer", "m.bus", "7e", "m.reading", 2],
        ["m.test", "expect", "m.bus", "m.reading", "a0a0", "f0f0"],
        ["m.calc", "invoke", "m.bus", "m.run"],
        ["m.out", "sendmem", "m.bus", "m.count", 4],
        ["m.rep", "repeat", "m.bus", 67, "abcd"],
    ]
    index = modules.Index(modules.Program.new(32, "m.run", rows))
    return onboard.Partition(
        index, "esp32", {"sda": 21, "scl": 22, "reset": 25}, hex="07", period=50
    )


def edit(raw, offset, value, fmt="<I"):
    mutated = bytearray(raw)
    struct.pack_into(fmt, mutated, offset, value)
    struct.pack_into("<I", mutated, len(raw) - 4, zlib.crc32(mutated[:-4]))
    return bytes(mutated)


@unittest.skipUnless(os.name == "posix" and CXX, "requires POSIX and a C++ compiler")
class Standalone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        lib = Path(temp.name) / "runner.so"
        subprocess.run(
            [
                CXX,
                "-std=c++11",
                "-O2",
                "-fno-exceptions",
                "-fno-rtti",
                "-fPIC",
                "-dynamiclib" if sys.platform == "darwin" else "-shared",
                "-Wall",
                "-Wextra",
                "-pedantic",
                "-Werror",
                "-Wframe-larger-than=2048",
                "-I",
                ROOT / "host/SweatBridge",
                Path(__file__).with_name("device_runner.cpp"),
                "-o",
                lib,
            ],
            check=True,
            timeout=60,
        )
        cls.runtime = c.CDLL(str(lib)).device_run
        ptr, word = c.c_void_p, c.c_uint32
        cls.runtime.argtypes = [ptr, c.c_size_t, c.c_uint8, word, word, ptr, ptr, ptr]
        cls.runtime.restype = word
        cls.part = fixture()

    def evaluate(self, raw, chip=1, runs=1, fail_at=0):
        image = c.create_string_buffer(b"!" + raw + b"?")
        stats = (c.c_uint32 * 10)()
        events = (c.c_uint32 * 128)()
        memory = c.create_string_buffer(32768)
        status = self.runtime(
            c.byref(image, 1), len(raw), chip, runs, fail_at, stats, events, memory
        )
        self.assertEqual(image.raw, b"!" + raw + b"?\0")
        self.assertNotEqual(status, 3, "the runner retried a rejected operation")
        if status == 0:
            self.assertEqual(stats[7], 0, "validation failure triggered I/O")
        return (
            status,
            stats,
            [tuple(events[i : i + 4]) for i in range(0, min(stats[7], 32) * 4, 4)],
            memory.raw[: stats[5]],
        )

    def test_all_record_kinds_and_persistence(self):
        image = self.part.raw
        status, stats, events, memory = self.evaluate(image, runs=2)
        self.assertEqual(status, 2)
        self.assertEqual(tuple(stats[:2]), (50, 8))
        self.assertEqual(tuple(stats[3:6]), (9, 199996, 4))
        self.assertEqual(memory, b"\x09\x00\xa0\xa1")
        self.assertEqual(
            events[:7],
            [
                (1, 25, 1, 0),
                (2, 9, 0, 0),
                (3, 1, 0, zlib.crc32(b"\xc0")),
                (3, 1, 2, zlib.crc32(b"\x7e")),
                (3, 4, 0, zlib.crc32(b"\x08\0\xa0\xa1")),
                (3, 126, 0, zlib.crc32(b"\xab\xcd" * 63)),
                (3, 8, 0, zlib.crc32(b"\xab\xcd" * 4)),
            ],
        )
        self.assertEqual(events[11][-1], zlib.crc32(memory))
        self.assertEqual(self.evaluate(image.ljust(onboard.CAPACITY, b"\xff"))[0], 2)

    def test_reject_truncation_overflow_crc_and_dirty_flash(self):
        data = self.part.raw
        self.assertEqual(self.evaluate(data, chip=2)[0], 0)
        for size in (0, 1, 59, 60, 63, 64, len(data) // 2, len(data) - 1):
            self.assertEqual(self.evaluate(data[:size])[0], 0)
        for bad in (
            data + b"\xff",
            data.ljust(onboard.CAPACITY, b"\0"),
            data[:-1] + bytes([data[-1] ^ 1]),
        ):
            self.assertEqual(self.evaluate(bad)[0], 0)
        # Recalculate CRC after each mutation to exercise the structural checks.
        for offset in (0, 8, 12, 16, 20, 24, 28, 32, 36, 48, 52, 56):
            with self.subTest(offset=offset):
                self.assertEqual(self.evaluate(edit(data, offset, 0xFFFFFFFF))[0], 0)
        for ms in (1, 49, 3600001):
            self.assertEqual(self.evaluate(edit(data, 52, ms))[0], 0)

    def test_no_partial_actions_before_full_validation(self):
        p = self.part
        pos = {name: p.sections["script"][0] + offset for offset, _, name in p.steps}
        bad = [
            (p.sections["pins"][0] + 7, 5, "B"),
            (p.sections["compute"][0], 255, "B"),
            (p.sections["portable"][0], 0, "B"),
            (pos["m.high"] + 4, 1, "I"),
            (pos["m.high"] + 8, 2, "I"),
            (pos["m.wait"] + 4, 1000001, "I"),
            (pos["m.command"] + 4, 1, "I"),
            (pos["m.rx"] + 4, 0xFFFFFFFF, "I"),
            (pos["m.rx"] + 8, 0, "I"),
            (pos["m.test"] + 18, 0, "H"),
            (pos["m.test"] + 8, 128, "I"),
            (pos["m.calc"] + 4, 1, "I"),
            (pos["m.out"] + 8, 5, "I"),
            (pos["m.rep"], 255, "B"),
            (pos["m.rep"] + 1, 1, "B"),
            (pos["m.rep"] + 2, 0xFFFF, "H"),
            (pos["m.rep"] + 4, 0xFFFFFFFF, "I"),
            (pos["m.rep"] + 12, 0xFFFFFFFF, "I"),
        ]
        for offset, value, kind in bad:
            with self.subTest(offset=offset):
                self.assertEqual(self.evaluate(edit(p.raw, offset, value, "<" + kind))[0], 0)

    def test_runtime_failure_stops_and_prevents_replay(self):
        p = self.part
        for fail in (1, 3, 4, 5, 6, 7):
            status, stats, _, _ = self.evaluate(p.raw, runs=2, fail_at=fail)
            self.assertEqual((status, stats[7]), (1, fail))
        offset = p.sections["script"][0] + p.steps[4][0]
        status, stats, _, _ = self.evaluate(edit(p.raw, offset + 16, 0, "<B"))
        self.assertEqual((status, stats[1], stats[7]), (1, 4, 4))
        self.assertEqual(stats[2], p.index.offset["m.test"][0])

    def test_aggregate_limits_reject_entire_stream_before_pin_effects(self):
        p = self.part
        start, size = p.sections["script"]
        rows = {name: p.raw[start + k : start + k + n] for k, n, name in p.steps}

        def copies(row, count):
            stream = row * count
            image = bytearray(p.raw[:start] + stream + p.raw[start + size :])
            struct.pack_into("<II", image, 20, count, len(stream))
            return edit(image, 8, len(image))

        pause = bytearray(rows["m.wait"])
        struct.pack_into("<I", pause, 4, 1000000)
        for row, limit in (
            (pause, 5),
            (rows["m.command"], 4096),
            (rows["m.high"], 8192),
            (rows["m.calc"], 128),
        ):
            with self.subTest(op=row[0]):
                self.assertEqual(self.evaluate(copies(row, limit), runs=0)[0], 2)
                self.assertEqual(self.evaluate(copies(row, limit + 1))[0], 0)

    def test_compute_budget_is_shared_and_exhaustion_stops_later_writes(self):
        p = self.part
        start, size = p.sections["compute"]
        # A valid backward edge does not imply termination. A tight loop must stop.
        image = bytearray(p.raw)
        device_compute.INSTRUCTION.pack_into(
            image, start, modules.OPS.index("jump"), 0, 0, 0, 0, 0, 0, 0, size // 16
        )
        status, stats, _, _ = self.evaluate(edit(image, 8, len(image)))
        self.assertEqual((status, stats[1], stats[4], stats[7]), (1, 5, 0, 4))

    def test_zero_memory_spi_and_complete_pattern_chunks(self):
        rows = [
            ["m", "module"],
            ["m.run", "fn"],
            ["m.run.done", "ret", "r0"],
            ["m.bus", "bus", "spi", 0, 20000000, 3],
            ["m.stripe", "repeat", "m.bus", 1400, "abcdef"],
        ]
        index = modules.Index(modules.Program.new(32, "m.run", rows))
        packed = onboard.Partition(index, "esp32c3", {"sck": 4, "mosi": 6, "cs": 7})
        status, stats, events, memory = self.evaluate(packed.raw, chip=2)
        self.assertEqual((status, stats[0], memory), (2, 0, b""))
        self.assertEqual([x[1] for x in events], [4095, 105])
        self.assertEqual(stats[8], 4200)
        # Valid single operation but over the aggregate 2 MiB limit.
        repeat = packed.sections["script"][0]
        self.assertEqual(self.evaluate(edit(packed.raw, repeat + 4, 699051), chip=2)[0], 0)


if __name__ == "__main__":
    unittest.main()

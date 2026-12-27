"""Compatibility, ABI and tail checks for SWT5's optional AVX2 variant 4."""

import shutil
import struct
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

from sweatkit import hardware, native, tuning
from sweatkit.images import digest
from sweatkit.machine import Image
from sweatkit.modules import Index, Program
from sweatkit.sim import simulate
from sweatkit.starters import starter

ROOT = Path(__file__).resolve().parents[1]


def mixed(bits):
    # Keep every physical scratch register live across the first reduction.
    # Reuse the length and pointer, and try destinations that overlap with
    # temporary registers on either the Windows or the System V ABI.
    instructions = [
        ["lit", "r2", 7],
        ["lit", "r3", 19],
        ["lit", "r4", 89],
        ["lit", "r5", 397],
        ["sum8", "r0"],
        *[["add", "r0", "r0", src] for src in ("r1", "r2", "r3", "r4", "r5", "n")],
        ["sum8", "r2"],
        ["add", "r0", "r0", "r2"],
        ["sum8", "r4"],
        ["add", "r0", "r0", "r4"],
        ["lit", "r1", 0],
        ["at8", "r2", "r1"],
        ["add", "r0", "r0", "r2"],
        ["ret", "r0"],
    ]
    rows = [["m", "module"], ["m.run", "fn"]]
    rows.extend([f"m.run.i{i}", *args] for i, args in enumerate(instructions))
    return Index(Program.new(bits, "m.run", rows))


class UnrolledSum(unittest.TestCase):
    def test_feature_gate(self):
        for target in ("linux-x86_64", "macos-x86_64", "windows-x86_64"):
            self.assertEqual(tuning.available({"target": target, "features": []}), [0])
            self.assertEqual(tuning.available({"target": target, "features": ["avx2"]}), [0, 2, 4])
            for bits in (32, 64):
                self.assertTrue(Image(mixed(bits), target, 4).data)
        self.assertEqual(
            tuning.available({"target": "linux-arm64", "features": ["asimddp"]}), [0, 1, 3]
        )
        with self.assertRaises(ValueError):
            Image(Index(starter("sum")), "linux-arm64", 4)

    def test_legacy_sum_text(self):
        # Reconstructing an existing executable must still verify byte-for-byte.
        previous = {
            (
                "linux-x86_64",
                32,
                0,
            ): "93aca1626c317e764827d409200cbe3100715142f7c7e1d38607c4e3b9e51489",
            (
                "linux-x86_64",
                32,
                2,
            ): "57c6c8a31d280bc06e0bd51c8764810cd849da56905d06bfc7b00577f5399f51",
            (
                "linux-x86_64",
                64,
                0,
            ): "b30cd6f8573296b20bca70f9a4570685dea81bc6cad97a28ea35f41c67f0bcdd",
            (
                "linux-x86_64",
                64,
                2,
            ): "54a23a43b5e9360504285a4778de6fad179767cc38ef91a7fcebd617b9f6e852",
            (
                "windows-x86_64",
                32,
                0,
            ): "728f9377e33a9c76937457790690833b09122ad801a92ae0e23b793a0c9ad8c2",
            (
                "windows-x86_64",
                32,
                2,
            ): "6ce1fa22d746638d0b9da242ca4f775acd3e99c0b3bbd179cd3be20179beef65",
            (
                "windows-x86_64",
                64,
                0,
            ): "e2ac5ed5e28e07996cfddfbe2535fa83d327eff2c68de2a5c4fd0d3f6108212f",
            (
                "windows-x86_64",
                64,
                2,
            ): "9c3c67c186006289d6736a6d7534767ac113c8e61d0b1998eb55d51dc11e1aa2",
        }
        for (target, bits, variant), expected in previous.items():
            code = Image(Index(starter("sum", bits)), target, variant).data
            self.assertEqual(digest(code), expected, (target, bits, variant))

    @unittest.skipUnless(
        shutil.which("clang") and sys.platform != "win32", "needs Clang ELF support"
    )
    def test_independent_assembly(self):
        assembled = sp.check_output(
            [
                "clang",
                "--target=x86_64-linux-gnu",
                "-DUNROLLED",
                "-c",
                ROOT / "bench/hand_x86_64.S",
                "-o",
                "-",
            ]
        )
        code = Image(Index(starter("sum")), "linux-x86_64", 4).data
        self.assertEqual(assembled.count(code), 1)

    def test_avx2_native_tail_and_preserved_registers(self):
        hw = hardware.probe()
        if 4 not in tuning.available(hw):
            self.skipTest("requires native x86-64 AVX2")
        with tempfile.TemporaryDirectory() as d:
            for bits in (32, 64):
                path = Path(d) / (
                    f"test{bits}.swt.exe" if sys.platform == "win32" else f"test{bits}.swt"
                )
                index = mixed(bits)
                native.stage(path, index, hw["target"], 4)
                frames, answers = bytearray(), bytearray()
                for n in [*range(512), 1024, 8191, 8192, 8193]:
                    payload = bytes((17 + i * 29) % 256 for i in range(n))
                    frames.extend(struct.pack("<QQQ", 11, 23, n))
                    frames.extend(payload)
                    expected = int(simulate(index, 11, 23, payload)["result"])
                    answers.extend(struct.pack("<Q", expected))
                    answers.extend(payload)
                actual = sp.check_output([path, "--session"], input=frames, timeout=20)
                self.assertEqual(digest(actual), digest(answers), bits)


if __name__ == "__main__":
    unittest.main()

"""Desktop canvas ABI from actual SWT5 records, including deterministic capture."""

import os
import struct
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

from sweatkit import address, author, hardware, native, runtime
from sweatkit.modules import Index, Program

TARGET = hardware.probe()["target"]
EXT = ".swt.exe" if os.name == "nt" else ".swt"
CAPTION = "Pixel Δ"
PPM = b"P6\n2 2\n255\n"


def drawing(bits=32):
    # First pixel = frame, input and persistent counter. The next is one
    # packed RGBA word. The third pixel adds to its own previous value.
    rows = [
        ["draw", "module"],
        ["draw.screen", "canvas", 2, 2, CAPTION],
        ["draw.ticks", "field", 16, "u32"],
        ["draw.paint", "fn"],
        ["draw.paint.get", "read", "r2", "draw.ticks"],
        ["draw.paint.add", "addi", "r2", "r2", 3],
        ["draw.paint.save", "write", "draw.ticks", "r2"],
        ["draw.paint.start", "lit", "r3", 0],
        ["draw.paint.red", "put8", "r3", "r0"],
        ["draw.paint.green_offset", "lit", "r3", 1],
        ["draw.paint.green", "put8", "r3", "r1"],
        ["draw.paint.blue_offset", "lit", "r3", 2],
        ["draw.paint.blue", "put8", "r3", "r2"],
        ["draw.paint.top_right", "lit", "r3", 1],
        ["draw.paint.tint", "lit", "r4", 0x7FC0A060],
        ["draw.paint.color", "put32", "r3", "r4"],
        ["draw.paint.bottom_left", "lit", "r3", 8],
        ["draw.paint.old", "at8", "r4", "r3"],
        ["draw.paint.next", "addi", "r4", "r4", 1],
        ["draw.paint.persist", "put8", "r3", "r4"],
        ["draw.paint.done", "ret", "r2"],
    ]
    return Index(Program.new(bits, "draw.paint", rows))


def picture(n, buttons=0):
    return PPM + bytes([n, buttons & 255, 3 * n, 0x60, 0xA0, 0xC0, n, 0, 0, 0, 0, 0])


def wide():
    # A non-square frame crosses a PPM stripe in the middle of a row.
    rows = [
        ["grid", "module"],
        ["grid.surface", "canvas", 257, 65, "Edges"],
        ["grid.paint", "fn"],
        ["grid.paint.color", "lit", "r4", 0x00345678],
    ]
    for i in (0, 16383, 16384, 257 * 65 - 1):
        rows.extend(
            [
                [f"grid.paint.index{i}", "lit", "r3", i],
                [f"grid.paint.write{i}", "put32", "r3", "r4"],
            ]
        )
    rows.append(["grid.paint.end", "ret", "r0"])
    return Index(Program.new(32, "grid.paint", rows))


class CanvasDescriptor(unittest.TestCase):
    def test_pixel_prefix_and_state_suffix(self):
        for bits in (32, 64):
            idx = drawing(bits)
            self.assertEqual(idx.span, 20)
            self.assertEqual(
                idx.descriptor(), struct.pack("<II80sII", 20, 0, CAPTION.encode(), 2, 2)
            )
            copy = native.extract(idx.p.portable())
            self.assertEqual(copy.index.descriptor(), idx.descriptor())

    def test_validate_extent_and_exclusive_window(self):
        def surface(width, height, *extra):
            return Index(
                Program.new(
                    32,
                    "m.step",
                    [
                        ["m", "module"],
                        ["m.surface", "canvas", width, height, "Display"],
                        *extra,
                        ["m.step", "fn"],
                        ["m.step.end", "ret", "r0"],
                    ],
                )
            )

        self.assertEqual(surface(2048, 1024).span, 8 << 20)
        for w, h in ((0, 1), (4097, 1), (1, 4097), (2048, 1025)):
            with self.subTest(width=w, height=h), self.assertRaises(ValueError):
                surface(w, h)
        for extra in (["m.ui", "window", "Second"], ["m.more", "canvas", 1, 1, "Second"]):
            with self.assertRaises(ValueError):
                surface(1, 1, extra)


@unittest.skipUnless(
    (native.NATIVE_PACKS / (TARGET + "-0-canvas")).is_file(), "requires build_native.py canvas"
)
class NativeCanvas(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / ("test canvas" + EXT)
        native.stage(self.path, drawing(), TARGET)

    def invoke(self, *args, data=b"", status=0):
        proc = sp.run([self.path, *map(str, args)], input=data, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, (args, proc.stderr))
        return proc.stdout

    def test_capture_is_the_real_entry(self):
        for bits in (32, 64):
            with self.subTest(bits=bits):
                if bits == 64:
                    self.path = self.path.with_name("wide" + EXT)
                    native.stage(self.path, drawing(bits), TARGET)
                native.verified(native.extract(self.path.read_bytes()))
                self.assertEqual(self.invoke("--frame", 1), picture(1))
                self.assertEqual(self.invoke("--frame", 4, "--buttons", 529), picture(4, 529))
                self.assertEqual(
                    self.invoke("--frames", 4, "--buttons", 17),
                    b"".join(picture(n, 17) for n in range(1, 5)),
                )

    def test_non_square_frame_and_last_pixel(self):
        self.path = self.path.with_name("edges" + EXT)
        native.stage(self.path, wide(), TARGET)
        expected = bytearray(257 * 65 * 3)
        for i in (0, 16383, 16384, 257 * 65 - 1):
            expected[3 * i : 3 * i + 3] = bytes.fromhex("785634")
        self.assertEqual(self.invoke("--frame", 1), b"P6\n257 65\n255\n" + expected)

    def test_numeric_and_session_modes_do_not_open_windows(self):
        self.assertEqual(self.invoke(20, 3), b"3\n")
        raw = bytes([20, 3, 3, 0, 0x60, 0xA0, 0xC0, 0x7F, 1]) + bytes(7) + struct.pack("<I", 3)
        self.assertEqual(self.invoke(20, 3, "--raw"), raw)
        data = struct.pack("<QQQ", 20, 3, 20) + bytes(20)
        self.assertEqual(self.invoke("--session", data=data), struct.pack("<Q", 3) + raw)

    def test_edit_visible_next_frame_and_map(self):
        carrier = native.extract(self.path.read_bytes())
        binary = address.AddressMap.for_native(carrier)
        for off, arg in ((152, "width"), (156, "height")):
            location = binary.at(carrier.directory + off)
            self.assertEqual(location["owner"], "draw.screen")
            self.assertEqual(location["arg"], arg)
        self.assertIsNotNone(carrier.text_offset())
        with runtime.Live(self.path, hardware.probe()) as session:
            preview = runtime.CanvasSession(session)
            self.assertEqual(preview.tick(0, 3), picture(1, 3))
            tx = {"put": [["draw.paint.tint", "lit", "r4", 0xFF332211]]}
            updated = author.patch(carrier.p, tx)
            native.stage(self.path, Index(updated), TARGET)
            expected = picture(2, 4).replace(bytes.fromhex("60a0c0"), bytes.fromhex("112233"))
            self.assertEqual(preview.tick(0, 4), expected)
            self.assertEqual((session.swaps, preview.frames), (1, 2))

    def test_frame_limits_and_invalid_cli(self):
        for args in (
            ("--frame",),
            ("--frame", 0),
            ("--frame", -1),
            ("--frames", 100001),
            ("--frame", 1, "--stdin"),
            ("--frame", 1, "--buttons", 1 << 64),
            ("--window-frames", 0),
            ("--window-frames", 1, 2),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(*args, status=2), b"")

    @unittest.skipUnless(os.environ.get("SWEAT_WINDOW_TEST") == "1", "requires a desktop")
    def test_bounded_native_window(self):
        self.path = self.path.with_name("preview" + EXT)
        native.stage(self.path, wide(), TARGET)
        self.assertIn(self.invoke("--window-frames", 3), (b"0\n", b"1\n"))

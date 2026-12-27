"""The recovered label operation copies data only. No runnable test program."""

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import pair_cli, pair_io, pair_mcp, recover_record, recover_elf


def fixture(flags=4, section_flags=2, machine=62):
    # The supposed entry maps to the ELF header itself. There are no instructions.
    blob = bytearray(640)
    struct.pack_into("<16sHHIQQQIHHHHHH", blob, 0, b"\x7fELF\x02\x01\x01", 3, machine,
                     1, 4096, 64, 192, 0, 64, 56, 2, 64, 3, 2)
    for i, (offset, perm, length) in enumerate(((0, 5, 64), (512, flags, 64))):
        struct.pack_into("<II6Q", blob, 64 + 56 * i, 1, perm, offset, 4096 + offset,
                         0, length, length, 1)
    names = b"\0.rodata\0.shstrtab\0"
    struct.pack_into("<II4QII2Q", blob, 256, 1, 1, section_flags, 4608, 512, 64, 0, 0, 2, 0)
    struct.pack_into("<II4QII2Q", blob, 320, 9, 3, 0, 0, 608, len(names), 0, 0, 1, 0)
    blob[512:517] = b"Hello"
    blob[528:538] = "Title".encode("utf-16le")
    blob[608:608 + len(names)] = names
    return bytes(blob)


class LabelBoundaries(unittest.TestCase):
    def test_only_file_backed_readonly_rodata(self):
        for data, allowed in ((fixture(), True), (fixture(machine=183), True),
                              (fixture(5), False), (fixture(6), False),
                              (fixture(section_flags=6), False),
                              (fixture(section_flags=3), False),
                              (fixture().replace(b".rodata", b".hidden"), False)):
            result = []
            self.assertIsNotNone(recover_elf.describe(data, readonly=result))
            self.assertEqual(result, [(512, 576)] if allowed else [])

    def test_overlapping_mapping_denied(self):
        data = bytearray(fixture())
        struct.pack_into("<QQ", data, 64 + 32, 514, 514)
        result = []
        self.assertIsNotNone(recover_elf.describe(bytes(data), readonly=result))
        self.assertEqual(result, [])


@unittest.skipUnless(sys.platform == "linux", "Linux label copies")
class LabelCopies(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)
        self.source = self.root / "In"
        self.source.write_bytes(fixture())
        self.source.chmod(0o700)
        self.meta = self.root / "In.swt"
        op = ["recover", "In"]
        p = self.api.call("execute", dict(file="In.swt", ops=[op]))
        op.append(p["binary_sha256"])
        self.base = p["preview"]
        self.api.call("execute", dict(file="In.swt", ops=[op], commit=self.base))
        self.original = self.meta.read_bytes()
        self.change = dict(name="display", offset=512, expect=b"Hello".hex(), hex=b"World".hex())
        self.step = ["relabel", "In.swt", self.base, [self.change]]
        self.args = dict(file="Out.swt", ops=[self.step])

    def execute(self, **changes):
        return self.api.call("execute", {**self.args, **changes})

    def assert_untouched(self):
        self.assertEqual(self.source.read_bytes(), fixture())
        self.assertEqual(self.meta.read_bytes(), self.original)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.meta})

    def test_copy_binds_every_change_and_preserves_input(self):
        self.step[-1].append(dict(name="title", offset=528, expect="Title".encode("utf-16le").hex(),
                                  hex="Words".encode("utf-16le").hex()))
        before = self.execute()
        self.assertEqual(before, self.execute())
        self.assert_untouched()
        expected = bytearray(fixture())
        expected[512:517] = b"World"
        expected[528:538] = "Words".encode("utf-16le")
        count = sum(x != y for x, y in zip(fixture(), expected))
        self.assertEqual(before["result"]["changed_bytes"], count)
        self.assertFalse(before["result"]["executed"])
        saved = self.execute(commit=before["preview"])
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(saved["artifact"], before["preview"])
        self.assertEqual((self.root / "Out").read_bytes(), expected)
        result = self.api.call("execute", dict(file="Out.swt", ops=[["verify"]]))["result"]
        self.assertTrue(result["verified"])
        self.assertEqual(result["annotations"], 2)
        self.assertEqual(saved["binary_sha256"], result["binary_sha256"])
        self.assertEqual(self.source.read_bytes(), fixture())
        self.assertEqual(self.meta.read_bytes(), self.original)
        self.assertRaises(ValueError, self.execute, commit=before["preview"])

    def test_byte_guards_and_text_bounds(self):
        good = dict(self.change)
        for changes in (
            [], None, [good] * 2, [dict(good, name="file")], [dict(good, offset=True)],
            [dict(good, expect="ff")], [dict(good, expect="42" * 5)], [dict(good, hex="41")],
            [dict(good, offset=0)], [dict(good, offset=573)], [dict(good, hex="00" * 5)],
            [dict(good, hex="09" * 4097)], [dict(good, hex=good["expect"])],
            [dict(good, hex="AA BB CC DD EE")], [dict(good, hex="424242424")],
            [dict(good, hex={"ref": "x"})], [dict(good, extra="x")],
            [dict(good, offset=528, expect="5400", hex="4141")],
        ):
            self.step[-1] = changes
            with self.subTest(changes=str(changes)[:70]):
                self.assertRaises(ValueError, self.execute)
        self.assert_untouched()

    def test_stale_source_preview_and_existing_names(self):
        digest = self.execute()["preview"]
        for field in (dict(file="In.swt"), dict(file="In.exe.swt"), dict(file="x.bin.swt"),
                      dict(file="../Other.swt"), dict(file="Out.swt", stage=True),
                      dict(ops=[self.step, ["info"]]), dict(commit="new"),
                      dict(commit="0" * 64), dict(ops=[["relabel", "In.swt", "0" * 64, [self.change]]])):
            self.assertRaises(ValueError, self.execute, **field)
        self.change["hex"] = b"Other".hex()
        self.assertRaises(ValueError, self.execute, commit=digest)
        self.change["hex"] = b"World".hex()
        with pair_mcp.API(self.root) as ro:
            self.assertEqual(ro.call("execute", self.args)["status"], "preview")
            self.assertRaises(ValueError, ro.call, "execute", dict(self.args, commit=digest))
        self.assert_untouched()
        for leaf in ("Out", "Out.swt"):
            existing = self.root / leaf
            existing.write_bytes(b"protected")
            self.assertRaises(ValueError, self.execute, commit=digest)
            self.assertEqual(existing.read_bytes(), b"protected")
            existing.unlink()
        self.source.write_bytes(fixture() + b"x")
        self.assertRaises(ValueError, self.execute, commit=digest)
        self.assertFalse((self.root / "Out").exists())

    def test_revalidate_permissions_and_observations(self):
        for mode in (0o600, 0o4700, 0o2700):
            self.source.chmod(mode)
            self.assertRaises(ValueError, self.execute)
        self.source.chmod(0o700)
        with patch.object(os, "listxattr", return_value=["security.capability"]):
            self.assertRaises(ValueError, self.execute)
        values = recover_record.decode(self.original)
        values["observations"][-1]["note"] = "unverified"
        self.meta.write_bytes(recover_record._encode(values))
        self.step[2] = pair_io.load(self.meta, observations=True).artifact
        self.assertRaisesRegex(ValueError, "observations differ", self.execute)

    def test_late_failure_rolls_back_both_new_files(self):
        reviewed = self.execute()["preview"]
        with patch.object(pair_io, "load", side_effect=ValueError("late failure")):
            self.assertRaisesRegex(ValueError, "late failure", self.execute, commit=reviewed)
        self.assert_untouched()

    def test_text_window_and_printable_strings(self):
        def read(*options):
            p = pair_cli.parser().parse_args(["read", str(self.meta), "--file-offset", "512", *options])
            return pair_cli.execute(p)
        self.assertEqual(read("--text", "--size", "5")["text"], "Hello")
        labels = read("--strings", "--size", "30")["strings"]
        self.assertIn(dict(offset=512, text="Hello", encoding="ascii"), labels)
        self.assertIn(dict(offset=528, text="Title", encoding="utf-16LE"), labels)

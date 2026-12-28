"""Opt-in PE facts on inert metadata and read-only shipped fixtures."""

import json
import struct
import unittest
import zipfile

from tearskit.recover_file import Window
from tearskit.recover_pe import describe

if __package__:
    from . import test_recover_pe as pe
else:  # unittest discover -s tests
    import test_recover_pe as pe


DIRECTORY = pe.OPT + 96 + 14 * 8
COR = pe.EXPORT
ROOT = COR + 0x80


def cli_image(plus=False):
    """A COR20 header, metadata root and two streams in the file-backed section."""
    data = pe.image(plus)
    struct.pack_into("<H", data, pe.OPT + 68, 2)
    struct.pack_into("<II", data, DIRECTORY + (16 if plus else 0), 0x3000, 72)
    struct.pack_into("<IHHII", data, COR, 72, 2, 5, 0x3080, 96)
    struct.pack_into(
        "<4sHHII12sHH", data, ROOT, b"BSJB", 1, 1, 0, 12, b"v4.0.30319", 0, 2
    )
    struct.pack_into("<II4s", data, ROOT + 32, 64, 24, b"#~")
    struct.pack_into("<II12s", data, ROOT + 44, 88, 8, b"#Strings")
    struct.pack_into("<IBBBBQQ", data, ROOT + 64, 0, 2, 0, 0, 1, 0, 0)
    return data


class RecoverPEIdentity(unittest.TestCase):
    def test_layout_reads_no_export_import_or_coff_records(self):
        data = pe.coff()
        data[pe.OPT:0x600] = pe.exports()[pe.OPT:]
        struct.pack_into("<II", data, pe.OPT + 104, 0x3100, 40)
        struct.pack_into("<I", data, pe.EXPORT + 0x10C, 0x3130)
        struct.pack_into("<12s", data, pe.EXPORT + 0x130, b"Example.dll")
        data = bytes(data)
        full = describe(data)
        self.assertEqual(tuple(full), ("format", "architecture", "entry", "ranges"))
        self.assertEqual([row["name"] for row in full["ranges"]], [
            "headers", ".text", ".edata", "Blob", "Call@4", "pe.import.0",
            "Report", "global_variable", "LastByte",
        ])
        self.assertEqual(json.dumps(describe(data, identity={})), json.dumps(full))

        def headers_only(start, size):
            self.assertLessEqual(start + size, 0x200)
            return data[start:start + size]

        view = Window(headers_only, len(data))
        expected = dict(full, ranges=full["ranges"][:3])
        self.assertEqual(describe(view, layout_only=True), expected)
        self.assertEqual(describe(view, layout_only=True, identity={}), expected)

    def test_shipped_probes_and_hosts_have_separate_console_identity(self):
        console = dict(
            kind="executable", bits=64, subsystem="Windows console", subsystem_id=3
        )
        for archive in ("probes-v1.zip", "hosts-v1.zip"):
            with zipfile.ZipFile(pe.SUPPORT / archive) as files:
                for name in files.namelist():
                    if not name.startswith("windows-") or name.endswith(".swt"):
                        continue
                    with self.subTest(name=name):
                        data = files.read(name)
                        full = describe(data)
                        facts = {}
                        layout = describe(data, layout_only=True, identity=facts)
                        self.assertEqual(facts, console)
                        sections = [r for r in full["ranges"]
                                    if not r["name"].startswith("pe.import.")]
                        self.assertEqual(layout, dict(full, ranges=sections))
                        observed = describe(data, identity={})
                        self.assertEqual(json.dumps(observed), json.dumps(full))

    def test_kind_requires_evidence_and_preserves_numeric_subsystem(self):
        for flags, entry, subsystem, label, kind in (
            (0x2002, 0, 2, "Windows GUI", "dll"),
            (2, 0x1010, 2, "Windows GUI", "executable"),
            (2, 0x1010, 10, "EFI application", "executable"),
            (2, 0x1010, 12, "EFI runtime driver", "image"),
            (2, 0x1010, 0xFFFF, "Unknown", "image"),
            (0x1002, 0x1010, 3, "Windows console", "image"),
            (2, 0, 3, "Windows console", "image"),
            (2, 0x2000, 3, "Windows console", "image"),
            (2, 0x3000, 3, "Windows console", "image"),
        ):
            with self.subTest(flags=flags, entry=entry, subsystem=subsystem):
                data = pe.image()
                struct.pack_into("<H", data, pe.PE + 22, flags)
                struct.pack_into("<I", data, pe.OPT + 16, entry)
                struct.pack_into("<H", data, pe.OPT + 68, subsystem)
                facts = {"caller": 1}
                result = describe(bytes(data), identity=facts)
                self.assertEqual(result, describe(bytes(data)))
                self.assertEqual(facts, dict(caller=1, kind=kind, bits=32,
                                             subsystem=label, subsystem_id=subsystem))

    def test_invalid_layout_never_publishes_partial_identity(self):
        for offset, value in (
            (pe.OPT + 92, 17), (pe.SECTIONS + 40 + 12, 0x1000),
            (pe.SECTIONS + 80 + 20, 0x200), (pe.SECTIONS + 80 + 16, 0x201),
        ):
            data = cli_image()
            struct.pack_into("<I", data, offset, value)
            data = bytes(data)
            for layout_only in (False, True):
                with self.subTest(offset=offset, layout_only=layout_only):
                    facts = {"caller": 1}
                    result = describe(data, layout_only=layout_only, identity=facts)
                    self.assertIsNone(result)
                    self.assertEqual(facts, {"caller": 1})

    def test_default_reader_does_not_follow_cli_pointers(self):
        data = bytes(cli_image())

        def read(start, size):
            self.assertLessEqual(start + size, 0x200)
            self.assertFalse(start < DIRECTORY + 8 and start + size > DIRECTORY)
            return data[start:start + size]

        view = Window(read, len(data))
        self.assertEqual(describe(view), describe(data))
        self.assertEqual(describe(view, layout_only=True), describe(data))

    def test_cli_evidence_in_both_header_formats_and_bounded_windows(self):
        for plus in (False, True):
            data = bytes(cli_image(plus))
            expected = describe(data)

            def read(start, size):
                self.assertLessEqual(size, 40)
                self.assertGreaterEqual(start, 7)
                self.assertLessEqual(start + size, len(data) + 7)
                return data[start - 7:start - 7 + size]

            for source in (data, Window(read, len(data), base=7)):
                for layout_only in (False, True):
                    with self.subTest(plus=plus, source=type(source), layout=layout_only):
                        facts = {}
                        result = describe(source, layout_only=layout_only, identity=facts)
                        self.assertEqual(result, expected)
                        self.assertEqual(facts, dict(
                            kind="dll", bits=64 if plus else 32, subsystem="Windows GUI",
                            subsystem_id=2, cli_metadata=True,
                        ))

    def test_cli_root_requires_independent_backing_for_its_entire_length(self):
        for rva, offset, valid in (
            (0x3020, COR + 32, False),  # overlaps COR20
            (0x3048, COR + 72, True),   # immediately after COR20
            (0x1080, 0x280, False),     # raw padding outside the virtual section
            (0x31A0, 0x5A0, True),      # ends at the last backed byte
            (0x31A4, 0x5A4, False),     # spills four bytes into the overlay
        ):
            with self.subTest(rva=rva):
                data = cli_image()
                data[offset:offset + 96] = data[ROOT:ROOT + 96]
                struct.pack_into("<I", data, COR + 8, rva)
                facts = {}
                result = describe(bytes(data), layout_only=True, identity=facts)
                self.assertIsNotNone(result)
                self.assertEqual("cli_metadata" in facts, valid)

    def test_missing_or_ambiguous_cli_data_is_not_evidence(self):
        for pos, fmt, value in (
            (pe.OPT + 92, "I", 14), (DIRECTORY, "I", 0x2000),
            (DIRECTORY, "I", 0x31C0), (DIRECTORY + 4, "I", 71),
            (COR, "I", 73), (COR + 8, "I", 0x31F0),
            (COR + 12, "I", 16), (COR + 12, "I", 95), (COR + 12, "I", 0xFFFFFFFF),
            (ROOT, "4s", b"junk"), (ROOT + 8, "I", 1), (ROOT + 12, "I", 0),
            (ROOT + 12, "I", 11), (ROOT + 12, "I", 0xFFFFFFFC),
            (ROOT + 27, "B", 1), (ROOT + 30, "H", 0), (ROOT + 30, "H", 65535),
            (ROOT + 32, "I", 60), (ROOT + 44, "I", 84), (ROOT + 48, "I", 9),
            (ROOT + 52, "4s", b"#~"), (ROOT + 52, "32s", b"A" * 32),
        ):
            with self.subTest(pos=pos, value=value):
                data = cli_image()
                struct.pack_into("<" + fmt, data, pos, value)
                # A reused output dictionary must not keep stale evidence.
                facts = {"cli_metadata": True}
                result = describe(bytes(data), layout_only=True, identity=facts)
                self.assertEqual(result, describe(bytes(data)))
                self.assertEqual(facts, dict(kind="dll", bits=32,
                                             subsystem="Windows GUI", subsystem_id=2))


if __name__ == "__main__":
    unittest.main()

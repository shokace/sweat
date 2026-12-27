"""Read shipped Windows fixtures and inert, in-memory PE metadata only."""

import struct
import unittest
import zipfile
from pathlib import Path

from sweatkit.recover_pe import describe


SUPPORT = Path(__file__).resolve().parents[1] / "support"
PE = 0x80
OPT = PE + 24
SECTIONS = OPT + 224  # PE32 with 16 directory slots
EXPORT = 0x400


def image(plus=False):
    """Zero-filled payloads with distinct file offsets and virtual addresses."""
    data = bytearray(0x600)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, PE)
    cpu, magic, fixed = (0x8664, 0x20B, 112) if plus else (0x14C, 0x10B, 96)
    size = fixed + 16 * 8
    struct.pack_into("<4sHHIIIHH", data, PE, b"PE\0\0", cpu, 3, 0, 0, 0, size, 0x2002)
    struct.pack_into("<H14xI", data, OPT, magic, 0x1010)
    struct.pack_into("<II", data, OPT + 32, 0x1000, 0x200)
    struct.pack_into("<II", data, OPT + 56, 0x4000, 0x200)
    struct.pack_into("<I", data, OPT + fixed - 4, 16)
    sections = (
        (b".text", 0x80, 0x1000, 0x200, 0x200, 0x60000020),
        (b".bss", 0x300, 0x2000, 0, 0, 0xC0000080),
        (b".edata", 0x300, 0x3000, 0x200, EXPORT, 0x40000040),
    )
    for i, section in enumerate(sections):
        struct.pack_into("<8sIIII12xI", data, OPT + size + i * 40, *section)
    return data


def exports(plus=False):
    data = image(plus)
    struct.pack_into("<II", data, OPT + (112 if plus else 96), 0x3000, 0xE0)
    struct.pack_into("<16x6I", data, EXPORT, 23, 6, 6, 0x3028, 0x3040, 0x3058)
    struct.pack_into("<6I", data, EXPORT + 40, 0x30E0, 0x3070, 0, 0x1020, 0x3200, 0)
    struct.pack_into("<6H", data, EXPORT + 88, 0, 3, 1, 2, 6, 4)
    struct.pack_into("<16s", data, EXPORT + 112, b"other.Library")
    names = (b"Blob", b"Call@4", b"Forward", b"Hole", b"Invalid", b"Zero")
    for i, name in enumerate(names):
        struct.pack_into("<I", data, EXPORT + 64 + i * 4, 0x3080 + i * 16)
        struct.pack_into("<16s", data, EXPORT + 128 + i * 16, name)
    return data


def coff():
    data = image()
    records = (
        (b"Report", 0x38, 1, 0x20, 2, 1),
        (struct.pack("<II", 0, 12), 0, 0, 0, 0, 0),  # function auxiliary record
        (struct.pack("<II", 0, 4), 0x100, 3, 0, 2, 0),
        (b"LastByte", 0x7F, 1, 0x20, 3, 0),
        (b".text", 0, 1, 0, 3, 1),
        (b"Aux", 0, 1, 0, 2, 0),  # not an independent symbol
        (b"ZeroFill", 0, 2, 0, 2, 0),
        (b"Padding", 0x80, 1, 0, 2, 0),
        (b"External", 0, 0, 0, 2, 0),
        (b"Absolute", 0, -1, 0, 2, 0),
        (b"Debug", 0, 1, 0, 103, 0),
    )
    struct.pack_into("<II", data, PE + 12, len(data), len(records))
    for record in records:
        data.extend(struct.pack("<8sIhHBB", *record))
    string = b"global_variable\0"
    data.extend(struct.pack("<I", len(string) + 4) + string)
    return data


def rows(data):
    return {row["name"]: row for row in describe(bytes(data))["ranges"]}


class RecoverPE(unittest.TestCase):
    def test_shipped_probes_and_hosts_without_their_maps(self):
        with zipfile.ZipFile(SUPPORT / "probes-v1.zip") as probes, zipfile.ZipFile(
            SUPPORT / "hosts-v1.zip"
        ) as hosts:
            for arch in ("arm64", "x86_64"):
                target = "windows-" + arch
                fixtures = [(probes, target + "/Probe.exe", 0x1000)]
                fixtures.extend(
                    (hosts, name, 0x400)
                    for name in hosts.namelist() if name.startswith(target + "-")
                )
                for archive, name, entry in fixtures:
                    with self.subTest(name=name):
                        data = archive.read(name)
                        result = describe(data)
                        self.assertEqual(result["format"], "PE")
                        self.assertEqual(result["architecture"], arch)
                        self.assertEqual(result["entry"], entry)
                        found = {row["name"]: row for row in result["ranges"]}
                        self.assertEqual(found[".text"]["offset"], entry)
                        self.assertEqual(".data" in found, name.endswith("-canvas"))
                        self.assertNotIn("math.combine", found)
                        for row in result["ranges"]:
                            self.assertEqual(row["kind"], "data")
                            self.assertGreater(row["size"], 0)
                            self.assertLessEqual(row["offset"] + row["size"], len(data))

    def test_raw_sections_and_entry_use_file_coordinates(self):
        data = image()
        result = describe(bytes(data))
        self.assertEqual(result["architecture"], "x86")
        self.assertEqual(result["entry"], 0x210)
        self.assertEqual(
            [(r["name"], r["offset"], r["size"]) for r in result["ranges"]],
            [("headers", 0, 0x200), (".text", 0x200, 0x200), (".edata", 0x400, 0x200)],
        )
        self.assertIn("PE32 headers", rows(data)["headers"]["note"])
        self.assertIn("0x60000020", rows(data)[".text"]["note"])
        for rva in (0, 0x1080, 0x2000, 0x3200, 0xFFFFFFFF):
            with self.subTest(rva=rva):
                struct.pack_into("<I", data, OPT + 16, rva)
                self.assertIsNone(describe(bytes(data))["entry"])

    def test_minimum_optional_header_and_unnamed_section(self):
        for plus, fixed in ((False, 96), (True, 112)):
            with self.subTest(plus=plus):
                data = image(plus)
                table = OPT + fixed
                struct.pack_into("<H", data, PE + 20, fixed)
                struct.pack_into("<I", data, table - 4, 0)
                data[table:table + 120] = data[table + 128:table + 248]
                data[table:table + 8] = bytes(8)
                found = rows(data)
                self.assertEqual(found["section_1"]["offset"], 0x200)
                self.assertIn("no printable name", found["section_1"]["note"])
                self.assertEqual(found[".edata"]["offset"], 0x400)
                struct.pack_into("<H", data, PE + 20, fixed - 1)
                self.assertIsNone(describe(bytes(data)))

    def test_reject_bad_headers_truncation_and_ambiguous_sections(self):
        data = bytes(image())
        for stop in range(len(data)):
            self.assertIsNone(describe(data[:stop]), stop)
        for pos, fmt, value in (
            (0, "H", 0), (60, "I", 63), (60, "I", 0xFFFFFFFF),
            (PE, "I", 0), (PE + 4, "H", 0x8664), (PE + 6, "H", 0),
            (PE + 6, "H", 97), (PE + 20, "H", 95), (PE + 20, "H", 0xFFFF),
            (PE + 22, "H", 0), (OPT, "H", 0x107), (OPT + 56, "I", 0x3000),
            (OPT + 32, "I", 0), (OPT + 36, "I", 0), (OPT + 36, "I", 3),
            (OPT + 60, "I", 0x100), (OPT + 60, "I", 0x700), (OPT + 92, "I", 17),
            (SECTIONS + 12, "I", 0xFFFFFFF0), (SECTIONS + 16, "I", 0xFFFFFFFF),
            (SECTIONS + 12, "I", 0x1001), (SECTIONS + 20, "I", 0x201),
            (SECTIONS + 20, "I", 0), (SECTIONS + 20, "I", 0xFFFFFFF0),
            (SECTIONS + 40 + 12, "I", 0x1000), (SECTIONS + 80 + 20, "I", 0x200),
        ):
            with self.subTest(pos=pos, value=value):
                bad = bytearray(data)
                struct.pack_into("<" + fmt, bad, pos, value)
                self.assertIsNone(describe(bytes(bad)))

    def test_named_exports_use_ordinal_indices_and_only_backed_targets(self):
        for plus in (False, True):
            with self.subTest(plus=plus):
                found = rows(exports(plus))
                self.assertEqual(
                    set(found), {"headers", ".text", ".edata", "Call@4", "Blob"}
                )
                self.assertEqual(found["Call@4"]["kind"], "function")
                self.assertEqual(found["Call@4"]["offset"], 0x220)
                self.assertIn("ordinal 26", found["Call@4"]["note"])
                self.assertEqual(found["Blob"]["kind"], "data")
                self.assertEqual(found["Blob"]["offset"], 0x4E0)
                for name in ("Call@4", "Blob"):
                    self.assertEqual(found[name]["size"], 1)
                    self.assertIn("address only", found[name]["note"])

    def test_thumb_mode_bit_only_applies_to_code_pointers(self):
        data = exports()
        struct.pack_into("<H", data, PE + 4, 0x1C4)
        struct.pack_into("<I", data, OPT + 16, 0x1011)
        struct.pack_into("<I", data, EXPORT + 40, 0x30E1)
        struct.pack_into("<I", data, EXPORT + 52, 0x1021)
        self.assertEqual(describe(bytes(data))["entry"], 0x210)
        self.assertEqual(rows(data)["Call@4"]["offset"], 0x220)
        self.assertEqual(rows(data)["Blob"]["offset"], 0x4E1)

    def test_bad_export_tables_cannot_escape_their_backing(self):
        for pos, value in (
            (OPT + 92, 0), (OPT + 96, 0x31F0), (OPT + 100, 39), (OPT + 100, 0xFFFFFFFF),
            (EXPORT + 20, 0xFFFFFFFF), (EXPORT + 24, 0xFFFFFFFF),
            (EXPORT + 28, 0x31FC), (EXPORT + 32, 0x31FC), (EXPORT + 36, 0x31FE),
        ):
            with self.subTest(pos=pos, value=value):
                data = exports()
                struct.pack_into("<I", data, pos, value)
                self.assertEqual(set(rows(data)), {"headers", ".text", ".edata"})
        data = exports()
        struct.pack_into("<I", data, EXPORT + 64, 0x31FF)
        data[-1] = 65
        data.extend(b"overlay\0")
        self.assertEqual(set(rows(data)), {"headers", ".text", ".edata", "Call@4"})

    def test_symbol_names_and_number_of_results_are_bounded(self):
        for name in (b"A" * 257, b"\xffhidden", b"invalid\n", b" "):
            with self.subTest(name=name):
                data = exports()
                struct.pack_into("<I", data, EXPORT + 64, 0x30E0)
                data[0x4E0:0x4E0 + len(name)] = name
                self.assertEqual(
                    set(rows(data)), {"headers", ".text", ".edata", "Call@4"}
                )
        data = image()
        struct.pack_into("<II", data, PE + 12, len(data), 5000)
        data.extend(struct.pack("<8sIhHBB", b"Label", 0, 3, 0, 2, 0) * 5000)
        self.assertEqual(len(describe(bytes(data))["ranges"]), 3 + 4096)

    def test_coff_definitions_string_table_and_auxiliary_records(self):
        found = rows(coff())
        self.assertEqual(
            set(found),
            {"headers", ".text", ".edata", "Report", "LastByte", "global_variable"},
        )
        for name, kind, offset, size in (
            ("Report", "function", 0x238, 12),
            ("LastByte", "function", 0x27F, 1),
            ("global_variable", "data", 0x500, 1),
        ):
            self.assertEqual(found[name]["kind"], kind)
            self.assertEqual(found[name]["offset"], offset)
            self.assertEqual(found[name]["size"], size)
            self.assertIn("COFF", found[name]["note"])

    def test_damaged_coff_metadata_does_not_invent_extents_or_names(self):
        data = coff()
        struct.pack_into("<I", data, 0x600 + 18 + 4, 0xFFFFFFFF)
        self.assertEqual(rows(data)["Report"]["size"], 1)
        self.assertNotIn("global_variable", rows(data[:-1]))
        for pos, fmt, value in (
            (PE + 12, "I", 0x200), (PE + 12, "I", 0xFFFFFFFF),
            (PE + 16, "I", 0xFFFFFFFF), (0x600 + 17, "B", 255),
        ):
            with self.subTest(pos=pos):
                bad = coff()
                struct.pack_into("<" + fmt, bad, pos, value)
                self.assertEqual(set(rows(bad)), {"headers", ".text", ".edata"})


if __name__ == "__main__":
    unittest.main()

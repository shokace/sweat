"""Read shipped fixtures and inert, in-memory ELF metadata only."""

import struct
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tearskit import recover_elf


SUPPORT = Path(__file__).resolve().parents[1] / "support"
NAMES = b"\0.text\0.data\0.bss\0.symtab\0.dynsym\0.strtab\0known_func\0known_data\0"


def metadata(bits=64, order="<", machine=62, linked=False, symbols=None,
             names=NAMES, two_tables=False):
    """Section and symbol records with empty padding in place of any payload."""
    wide = bits == 64
    ident = b"\x7fELF" + bytes([2 if wide else 1, 1 if order == "<" else 2, 1])
    header = struct.Struct(order + ("16sHHIQQQIHHHHHH" if wide else "16sHHIIIIIHHHHHH"))
    section = struct.Struct(order + ("IIQQQQIIQQ" if wide else "IIIIIIIIII"))
    symbol = struct.Struct(order + ("IBBHQQ" if wide else "IIIBBH"))
    if symbols is None:
        symbols = [
            (b"known_func", 0x12, 1, 0x4004 if linked else 4, 8),
            (b"known_data", 0x11, 2, 0x7001 if linked else 1, 3),
        ]
    records = bytearray(symbol.size)
    for name, info, target, value, size in symbols:
        index = names.index(name) if isinstance(name, bytes) else name
        if wide:
            records.extend(symbol.pack(index, info, 0, target, value, size))
        else:
            records.extend(symbol.pack(index, value, size, info, 0, target))

    start = (544 + len(names) + 7) & ~7
    data = bytearray(start + len(records))
    header.pack_into(
        data, 0, ident, 3 if linked else 1, machine, 1, 0, 0, 64, 0,
        header.size, 0, 0, section.size, 7 if two_tables else 6, 5,
    )
    tables = [
        (b".text", 1, 6, 0x4000, 512, 16, 0, 0, 4, 0),
        (b".data", 1, 3, 0x7000, 528, 8, 0, 0, 1, 0),
        (b".bss", 8, 3, 0x8000, 8192, 4096, 0, 0, 1, 0),
        (b".dynsym" if linked else b".symtab", 11 if linked else 2, 0, 0,
         start, len(records), 5, 1, 8, symbol.size),
        (b".strtab", 3, 0, 0, 544, len(names), 0, 0, 1, 0),
    ]
    if two_tables:
        tables.append((b".dynsym", 11, 0, 0, len(data), len(records), 5, 1, 8, symbol.size))
    for i, (name, *fields) in enumerate(tables, 1):
        section.pack_into(data, 64 + i * section.size, names.index(name), *fields)
    data[544:544 + len(names)] = names
    data[start:] = records
    if two_tables:
        data.extend(records)
    return bytes(data)


def program_headers(entry=0x2044, flags=5, length=16, memory=32, address=0x2040,
                    offset=64, align=16, second=False, machine=3):
    """Big-endian ELF32 with only header bytes available for file mappings."""
    header = struct.pack(
        ">16sHHIIIIIHHHHHH", b"\x7fELF\x01\x02\x01", 3, machine, 1,
        entry, 64, 0, 0, 52, 32, 2, 0, 0, 0,
    )
    first = struct.pack(">8I", 1, offset, address, 0, length, memory, flags, align)
    other = struct.pack(">8I", 1, 96, address, 0, 16, 32, flags, 16) if second else bytes(32)
    return header.ljust(64, b"\0") + first + other


class RecoverELF(unittest.TestCase):
    def read(self, data, architecture, entry):
        result = recover_elf.describe(data)
        self.assertIsNotNone(result)
        self.assertEqual(set(result), {"format", "architecture", "entry", "ranges"})
        self.assertEqual(result["format"], "ELF")
        self.assertEqual(result["architecture"], architecture)
        self.assertEqual(result["entry"], entry)
        for row in result["ranges"]:
            self.assertEqual(set(row), {"name", "kind", "offset", "size", "note"})
            self.assertIn(row["kind"], ("data", "function"))
            self.assertTrue(row["name"] and row["name"].isprintable())
            self.assertTrue(row["note"].isprintable())
            self.assertTrue(0 <= row["offset"] < row["offset"] + row["size"] <= len(data))
        return {r["name"]: r for r in result["ranges"]}

    def test_sectionless_shipped_probes(self):
        with zipfile.ZipFile(SUPPORT / "probes-v1.zip") as bank:
            for arch in ("x86_64", "arm64"):
                data = bank.read(f"linux-{arch}/Probe")
                rows = self.read(data, arch, 256)
                self.assertEqual(rows["elf.header"]["size"], 64)
                self.assertEqual(rows["elf.program_headers"]["size"], 112)
                self.assertEqual(rows["elf.segment.0"]["size"], len(data))
                self.assertTrue(all(r["kind"] == "data" for r in rows.values()))

    def test_shipped_hosts_use_separate_load_addresses_and_omit_zero_fill(self):
        with zipfile.ZipFile(SUPPORT / "hosts-v1.zip") as bank:
            for arch in ("x86_64", "arm64"):
                for suffix, entry in (("", 576), ("-canvas", 1824)):
                    data = bank.read(f"linux-{arch}-0{suffix}")
                    rows = self.read(data, arch, entry)
                    self.assertEqual(rows[".text"]["offset"], entry)
                    self.assertIn(".rodata", rows)
                    self.assertNotIn(".bss", rows)
                    self.assertTrue(all(r["kind"] == "data" for r in rows.values()))

    def test_explicit_symbol_extents_in_both_classes_and_byte_orders(self):
        for bits, machine, arch in ((32, 3, "x86"), (64, 183, "arm64")):
            for order in ("<", ">"):
                for linked in (False, True):
                    with self.subTest(bits=bits, order=order, linked=linked):
                        rows = self.read(metadata(bits, order, machine, linked), arch, None)
                        self.assertEqual(rows[".text"]["kind"], "data")
                        self.assertNotIn(".bss", rows)
                        func, obj = rows["known_func"], rows["known_data"]
                        self.assertEqual((func["kind"], func["offset"], func["size"]),
                                         ("function", 516, 8))
                        self.assertEqual((obj["kind"], obj["offset"], obj["size"]),
                                         ("data", 529, 3))
                        self.assertIn("STT_FUNC", func["note"])
                        self.assertIn("STT_OBJECT", obj["note"])
                        self.assertIn("SHT_DYNSYM" if linked else "SHT_SYMTAB", func["note"])
                        self.assertIn("known_func", func["note"])

    def test_only_unambiguous_file_backed_executable_entries(self):
        rows = self.read(program_headers(), "x86", 68)
        self.assertEqual(rows["elf.segment.0"]["size"], 16)
        for fields in (dict(entry=0), dict(entry=0x2050), dict(entry=1),
                       dict(flags=4), dict(length=0), dict(second=True)):
            with self.subTest(fields=fields):
                self.read(program_headers(**fields), "x86", None)

    def test_arm_thumb_marker_is_not_a_byte_displacement(self):
        self.read(program_headers(machine=40, entry=0x2045), "arm", 68)
        data = metadata(32, machine=40, symbols=[
            (b"known_func", 2, 1, 5, 8), (b"known_data", 1, 2, 1, 3)
        ])
        rows = self.read(data, "arm", None)
        self.assertEqual(rows["known_func"]["offset"], 516)
        self.assertEqual(rows["known_data"]["offset"], 529)

    def test_unnamed_sections_and_machine_number_preserve_structural_evidence(self):
        data = bytearray(metadata(machine=0xFFFF))
        struct.pack_into("<H", data, 62, 0)
        for i in range(1, 6):
            struct.pack_into("<I", data, 64 + i * 64, 0)
        rows = self.read(bytes(data), "elf-machine-65535", None)
        self.assertEqual(rows["elf.section.1"]["offset"], 512)
        self.assertIn("known_func", rows)  # The symbol table has its own string link.
        self.read(metadata(32, machine=243), "riscv32", None)
        self.read(metadata(64, machine=243), "riscv64", None)

    def test_skip_untrustworthy_symbols_without_guessing_sizes_or_names(self):
        names = NAMES + b"\xff\0bad\nname\0" + b"z" * 192 + b"\0"
        bad = [
            (0, 2, 1, 0, 4), (len(names), 2, 1, 0, 4),
            (b"\xff", 2, 1, 0, 4), (b"bad\n", 2, 1, 0, 4), (b"zz", 2, 1, 0, 4),
            (b"known_func", 2, 1, 0, 0), (b"known_func", 2, 1, 15, 2),
            (b"known_func", 2, 2, 0, 1), (b"known_func", 1, 3, 0, 1),
            (b"known_func", 1, 4, 0, 1), (b"known_func", 1, 5, 0, 1),
            (b"known_func", 0, 1, 0, 1), (b"known_func", 6, 1, 0, 1),
            *[(b"known_func", 2, i, 0, 1) for i in (0, 6, 0xFFF1, 0xFFF2, 0xFFFF)],
        ]
        data = metadata(symbols=bad + [(b"known_data", 1, 2, 4, 4)], names=names)
        rows = self.read(data, "x86_64", None)
        self.assertEqual([r["name"] for r in rows.values() if "STT_" in r["note"]],
                         ["known_data"])
        linked = metadata(linked=True, symbols=[(b"known_func", 2, 1, 0x3FFF, 1)])
        self.assertNotIn("known_func", self.read(linked, "x86_64", None))

    def test_no_direct_symbol_mapping_for_compressed_or_tls_contents(self):
        for section, flags, expected in [
            (2, 0x403, ["known_func"]), (2, 0x800, ["known_func"]),
            (4, 0x800, []), (5, 0x800, []),
        ]:
            with self.subTest(section=section, flags=flags):
                data = bytearray(metadata())
                struct.pack_into("<Q", data, 64 + section * 64 + 8, flags)
                rows = self.read(bytes(data), "x86_64", None)
                self.assertEqual([n for n in rows if n.startswith("known_")], expected)

    def test_malformed_header_or_truncated_table(self):
        data = metadata()
        for end in range(len(data)):
            self.assertIsNone(recover_elf.describe(data[:end]))
        for pos, fmt, value in [
            (0, "B", 0), (4, "B", 3), (5, "B", 0), (6, "B", 0),
            (16, "H", 0), (20, "I", 0), (32, "Q", 64), (40, "Q", 2**64 - 1),
            (52, "H", 63), (56, "H", 65535), (58, "H", 8), (60, "H", 0),
            (60, "H", 65535), (62, "H", 6), (62, "H", 2),
        ]:
            with self.subTest(pos=pos, value=value):
                bad = bytearray(data)
                struct.pack_into("<" + fmt, bad, pos, value)
                self.assertIsNone(recover_elf.describe(bytes(bad)))

    def test_invalid_section_extents_alignment_links_and_string_bounds(self):
        for section, field, fmt, value in [
            (0, 4, "I", 1), (1, 0, "I", len(NAMES)),
            (1, 24, "Q", 64), (1, 24, "Q", 2**64 - 1),
            (1, 32, "Q", 17), (1, 48, "Q", 3), (4, 32, "Q", 23),
            (4, 40, "I", 0), (4, 40, "I", 6), (4, 56, "Q", 1),
            (5, 32, "Q", len(NAMES) - 1),
        ]:
            with self.subTest(section=section, field=field, value=value):
                bad = bytearray(metadata())
                struct.pack_into("<" + fmt, bad, 64 + section * 64 + field, value)
                self.assertIsNone(recover_elf.describe(bytes(bad)))

    def test_invalid_load_bounds_overflow_or_alignment(self):
        for fields in (dict(offset=128), dict(memory=15), dict(address=0xFFFFFFF0),
                       dict(align=3), dict(offset=65)):
            with self.subTest(fields=fields):
                self.assertIsNone(recover_elf.describe(program_headers(**fields)))

    def test_reject_oversized_or_overlapping_control_tables(self):
        with patch.object(recover_elf, "_MAX_PROGRAMS", 1):
            self.assertIsNone(recover_elf.describe(program_headers()))
        with patch.object(recover_elf, "_MAX_SECTIONS", 5):
            self.assertIsNone(recover_elf.describe(metadata()))
        data = bytearray(metadata())
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HH", data, 54, 56, 1)
        self.assertIsNone(recover_elf.describe(bytes(data)))

    def test_symbol_scan_and_output_budgets_apply_across_tables(self):
        data = metadata(two_tables=True)

        def labels():
            rows = recover_elf.describe(data)["ranges"]
            return [r["name"] for r in rows if "STT_" in r["note"]]

        self.assertEqual(labels(), ["known_func", "known_data"] * 2)
        with patch.object(recover_elf, "_MAX_SYMBOLS", 3):
            self.assertEqual(labels(), ["known_func", "known_data"])
        with patch.object(recover_elf, "_MAX_LABELS", 3):
            self.assertEqual(labels(), ["known_func", "known_data", "known_func"])

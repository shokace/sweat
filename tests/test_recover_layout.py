"""Compare ELF layout reads with full observations using inert metadata."""

import struct
import unittest
import zipfile
from unittest.mock import patch

from tearskit import recover_elf

if __package__:
    from .test_recover_elf import NAMES, SUPPORT, metadata, program_headers
else:
    from test_recover_elf import NAMES, SUPPORT, metadata, program_headers


def mapped(machine=62):
    """Give the linked symbol fixture separate executable and read-only mappings."""
    data = bytearray(metadata(machine=machine, linked=True, names=NAMES + b".rodata\0"))
    struct.pack_into("<IIQ", data, 64 + 2 * 64, len(NAMES), 1, 2)  # .data becomes .rodata
    struct.pack_into("<QQ", data, 24, 0x4004, len(data))
    struct.pack_into("<HH", data, 54, 56, 2)
    data.extend(struct.pack("<II6Q", 1, 5, 512, 0x4000, 0, 16, 16, 1))
    data.extend(struct.pack("<II6Q", 1, 4, 528, 0x7000, 0, 8, 8, 1))
    return bytes(data)


class RecoverLayout(unittest.TestCase):
    def compare(self, data):
        expected = []
        full = recover_elf.describe(data, readonly=expected)
        self.assertEqual(full, recover_elf.describe(data))
        actual = []
        with patch.object(recover_elf, "_symbols", side_effect=AssertionError("scanned symbols")):
            layout = recover_elf.describe(data, readonly=actual, layout_only=True)
        self.assertEqual(actual, expected)
        if full is None:
            self.assertIsNone(layout)
            self.assertEqual(actual, [])
        else:
            rows = [r for r in full["ranges"] if not r["note"].startswith("ELF SHT_")]
            self.assertEqual(layout, dict(full, ranges=rows))
        return layout, actual

    def test_only_explicit_layout_reads_skip_symbol_observations(self):
        for machine in (62, 183):
            data = mapped(machine)
            rows = recover_elf.describe(data)["ranges"]
            self.assertEqual([r["name"] for r in rows[-2:]], ["known_func", "known_data"])
            layout, regions = self.compare(data)
            self.assertEqual(layout["entry"], 516)
            self.assertEqual(regions, [(528, 536)])

    def test_bundled_elf_images(self):
        for archive in ("hosts-v1.zip", "probes-v1.zip"):
            with zipfile.ZipFile(SUPPORT / archive) as bank:
                for name in bank.namelist():
                    if name.startswith("linux-") and not name.endswith(".swt"):
                        with self.subTest(name=name):
                            layout, regions = self.compare(bank.read(name))
                            self.assertIsNotNone(layout)
                            self.assertEqual(regions, [])

    def test_classes_byte_orders_symbol_tables_and_entry_ambiguity(self):
        for bits in (32, 64):
            for order in ("<", ">"):
                for linked in (False, True):
                    with self.subTest(bits=bits, order=order, linked=linked):
                        self.compare(metadata(bits, order, linked=linked, two_tables=True))
        for fields in (dict(second=True), dict(entry=0), dict(flags=4), dict(length=0)):
            layout, regions = self.compare(program_headers(**fields))
            self.assertIsNone(layout["entry"])
            self.assertEqual(regions, [])

    def test_readonly_requires_plain_section_and_unique_matching_load(self):
        data = mapped()
        section = 64 + 2 * 64
        program = len(data) - 56
        for offset, fmt, value in (
            (7, "B", 9), (section, "I", NAMES.index(b".data")),
            (section + 4, "I", 8), (section + 8, "Q", 3), (section + 8, "Q", 6),
            (section + 8, "Q", 0x802), (section + 16, "Q", 0x7001),
            (program, "I", 4), (program + 4, "I", 5), (program + 4, "I", 6),
            (program + 32, "Q", 7),
        ):
            with self.subTest(offset=offset, value=value):
                changed = bytearray(data)
                struct.pack_into("<" + fmt, changed, offset, value)
                layout, regions = self.compare(bytes(changed))
                self.assertIsNotNone(layout)
                self.assertEqual(regions, [])
        overlap = bytearray(data)
        struct.pack_into("<QQ", overlap, program - 56 + 32, 17, 17)
        layout, regions = self.compare(bytes(overlap))
        self.assertIsNotNone(layout)
        self.assertEqual(regions, [])

    def test_keep_both_regions_so_relabel_can_reject_ambiguous_sections(self):
        data = bytearray(mapped())
        data[7] = 3  # Linux ABI
        # Replace .bss with a second .rodata in the same read-only load.
        struct.pack_into("<II4Q", data, 64 + 3 * 64, len(NAMES), 1, 2, 0x7008, 536, 8)
        struct.pack_into("<QQ", data, len(data) - 24, 16, 16)
        layout, regions = self.compare(bytes(data))
        self.assertEqual(layout["entry"], 516)
        self.assertEqual(regions, [(528, 536), (536, 544)])

    def test_invalid_tables_and_loads_rejected_before_collecting_regions(self):
        data = mapped()
        symtab = 64 + 4 * 64
        for offset, fmt, value in (
            (symtab + 24, "Q", 528), (symtab + 32, "Q", 23),
            (symtab + 40, "I", 2), (symtab + 44, "I", 4), (symtab + 56, "Q", 1),
            (len(data) - 16, "Q", 7), (len(data) - 8, "Q", 3),
        ):
            with self.subTest(offset=offset, value=value):
                changed = bytearray(data)
                struct.pack_into("<" + fmt, changed, offset, value)
                self.assertEqual(self.compare(bytes(changed)), (None, []))
        self.assertEqual(self.compare(data[:-1]), (None, []))

"""Read the pinned macOS fixtures and inert object headers entirely in memory."""

import struct
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from sweatkit import pair_host, pair_image, recover_macho
from sweatkit.pair_format import SLOTS
from sweatkit.recover_macho import describe


ARM64 = 0x0100000C
PPC = 18
DATA = 512
VA = 0x2000


def object_data(order="<", cpu=ARM64, zero=1, symbols=None, strings=b"\0_value\0", extra=()):
    """MH_OBJECT with a virtual section and eight bytes of read-only, zeroed data."""
    wide = cpu == ARM64
    word, fixed, stride = ("Q", 72, 80) if wide else ("I", 56, 68)

    def pack(fmt, *values):
        return struct.pack(order + fmt, *values)

    def section(name, addr, size, offset, flags):
        return pack(
            "16s16s" + 2 * word + "5I", name, b"__DATA", addr, size, offset, 0, 0, 0, flags
        ).ljust(stride, b"\0")

    segment = pack(
        "II16s" + 4 * word + "4I", 0x19 if wide else 1, fixed + 2 * stride,
        b"", VA, 48, DATA, 16, 1, 1, 2, 0,
    )
    segment += section(b"__bss", VA + 16, 32, 0, zero)
    segment += section(b"__value", VA + 4, 8, DATA + 4, 0)
    if symbols is None:
        symbols = [(1, 0x0F, 2, VA + 6)]
    table = b"".join(
        pack("IBBH" + word, index, typ, ordinal, 0, addr)
        for index, typ, ordinal, addr in symbols
    )
    symtab = pack("6I", 2, 24, DATA + 16, len(symbols), DATA + 16 + len(table), len(strings))
    commands = segment + symtab + b"".join(extra)
    header = pack(
        "7I", 0xFEEDFACF if wide else 0xFEEDFACE, cpu, 0, 1, 2 + len(extra), len(commands), 0
    )
    if wide:
        header += bytes(4)
    return (header + commands).ljust(DATA + 16, b"\0") + table + strings


def universal(order=">", wide=False, arm=None):
    """Two non-executable objects, with the architecture table in reverse file order."""
    if arm is None:
        arm = object_data()
    ppc = object_data(">", PPC)
    header = struct.pack(order + "II", 0xCAFEBABF if wide else 0xCAFEBABE, 2)
    for cpu, off, data in ((PPC, 2048, ppc), (ARM64, 1024, arm)):
        header += struct.pack(order + ("IIQQI4x" if wide else "5I"), cpu, 0, off, len(data), 10)
    return (header.ljust(1024, b"\0") + arm).ljust(2048, b"\0") + ppc


def changed(data, pos, fmt, value):
    """Replace a field in a synthetic header only."""
    result = bytearray(data)
    struct.pack_into(fmt, result, pos, value)
    return bytes(result)


class MachORecovery(unittest.TestCase):
    def read(self, data, architecture, fmt="Mach-O"):
        result = describe(data)
        self.assertIsNotNone(result)
        self.assertEqual(set(result), {"format", "architecture", "entry", "ranges"})
        self.assertEqual((result["format"], result["architecture"]), (fmt, architecture))
        for row in result["ranges"]:
            self.assertEqual(set(row), {"name", "kind", "offset", "size", "note"})
            self.assertIn(row["kind"], ("data", "function"))
            self.assertTrue(row["name"].isprintable() and row["note"].isprintable())
            a, n = row["offset"], row["size"]
            self.assertTrue(0 <= a < a + n <= len(data), row)
        return result["entry"], {r["name"]: r for r in result["ranges"]}

    def test_shipped_probes_have_distinct_header_section_and_signature_ranges(self):
        with ZipFile(pair_image.BANK) as bank:
            for arch, length in (("arm64", 16), ("x86_64", 13)):
                with self.subTest(arch=arch):
                    data = bank.read("macos-" + arch + "/Probe")
                    entry, rows = self.read(data, arch)
                    self.assertEqual(entry, 4096)
                    self.assertEqual(rows["entry"]["offset"], entry)
                    self.assertEqual(rows["entry"]["kind"], "function")
                    self.assertNotIn("__PAGEZERO", rows)
                    for name, off, size in (
                        ("os.header", 0, 656), ("__TEXT", 0, 16384),
                        ("__TEXT.__text", entry, length), ("os.strtab", 16384, 16),
                        ("os.signature", 16400, len(data) - 16400),
                    ):
                        row = rows[name]
                        self.assertEqual((row["offset"], row["size"]), (off, size))
            for target in ("linux-arm64/Probe", "windows-x86_64/Probe.exe"):
                self.assertIsNone(describe(bank.read(target)))

    def test_shipped_host_symbols_match_independent_locations(self):
        for arch in ("x86_64", "arm64"):
            for kind in ("console", "canvas"):
                for capacity in SLOTS:
                    with self.subTest(arch=arch, kind=kind, capacity=capacity):
                        data, slot, descriptor, _, sig = pair_host.template(
                            "macos-" + arch, kind, capacity
                        )
                        entry, rows = self.read(data, arch)
                        self.assertEqual(rows["_main"]["offset"], entry)
                        self.assertEqual(rows["_swt_entry"]["offset"], slot)
                        self.assertEqual(rows["_swt_entry"]["kind"], "function")
                        self.assertEqual(rows["_directory"]["offset"], descriptor)
                        self.assertEqual(rows["_directory"]["kind"], "data")
                        self.assertEqual(rows["os.signature"]["offset"], sig)
                        self.assertEqual(rows["os.function_starts"]["kind"], "data")
                        self.assertNotIn("os.data_in_code", rows)  # Zero-length table.
                        self.assertNotIn("__DATA.__bss", rows)

    def test_sections_and_symbol_ordinals_include_virtual_sections(self):
        for cpu, arch in ((PPC, "ppc"), (ARM64, "arm64")):
            for order in ("<", ">"):
                for zero in (1, 0x0C, 0x12):
                    with self.subTest(cpu=cpu, order=order, zero=zero):
                        entry, rows = self.read(object_data(order, cpu, zero), arch)
                        self.assertIsNone(entry)
                        self.assertNotIn("__DATA.__bss", rows)
                        self.assertEqual(rows["__DATA.__value"]["offset"], DATA + 4)
                        self.assertEqual(rows["__DATA.__value"]["size"], 8)
                        self.assertEqual(rows["_value"]["offset"], DATA + 6)
                        self.assertEqual(rows["_value"]["size"], 1)

    def test_ambiguous_debug_imported_virtual_and_invalid_symbols_are_omitted(self):
        strings = b"\0good\0conflict\0excluded\0unterminated"
        records = [
            (1, 0x0E, 2, VA + 4), (1, 0x0F, 2, VA + 4),
            (6, 0x0E, 2, VA + 6), (6, 0x0F, 2, VA + 7),
            (15, 0xEE, 2, VA + 6), (15, 0x01, 2, VA + 6),
            (15, 0x0E, 0, VA + 6), (15, 0x0E, 1, VA + 16),
            (15, 0x0E, 3, VA + 6), (15, 0x0E, 2, VA + 12),
            (15, 0x0E, 2, VA + 3), (24, 0x0E, 2, VA + 8),
            (0xFFFFFFFF, 0x0E, 2, VA + 6),
        ]
        _, rows = self.read(object_data(symbols=records, strings=strings), "arm64")
        self.assertEqual(rows["good"]["offset"], DATA + 4)
        for name in ("conflict", "excluded", "unterminated"):
            self.assertNotIn(name, rows)
        for name in (b"a" * 192, b"line\nbreak", b"bad\xff"):
            _, rows = self.read(object_data(strings=b"\0" + name + b"\0"), "arm64")
            self.assertFalse(any(r["size"] == 1 for r in rows.values()))

    def test_conflicting_segment_mapping_keeps_only_the_declared_section(self):
        data = changed(object_data(), 184 + 32, "<Q", VA + 5)
        _, rows = self.read(data, "arm64")
        self.assertEqual(rows["__DATA.__value"]["offset"], DATA + 4)
        self.assertNotIn("_value", rows)

    def test_command_locations_stay_within_their_slice(self):
        # Inert metadata only. The object contains no executable segment or payload.
        main = struct.pack("<IIQQ", 0x80000028, 24, DATA + 4, 0)
        unknown = struct.pack("<II", 0x7FFF, 8)
        data = object_data(extra=(unknown, main))
        entry, rows = self.read(universal(arm=data), "universal", "Universal Mach-O")
        self.assertIsNone(entry)
        self.assertEqual(rows["arm64.entry"]["offset"], 1024 + DATA + 4)
        self.assertIsNone(describe(object_data(extra=(main, main))))
        for off in (0, DATA - 1, DATA + 16, len(data), 2**64 - 1):
            bad_main = changed(main, 8, "<Q", off)
            self.assertIsNone(describe(universal(arm=object_data(extra=(bad_main,)))))

    def test_metadata_cannot_reuse_headers_other_tables_or_neighboring_slices(self):
        def signature(off, size):
            return struct.pack("<4I", 0x1D, 16, off, size)

        valid = signature(400, 16)
        data = universal(arm=object_data(extra=(valid,)))
        _, rows = self.read(data, "universal", "Universal Mach-O")
        self.assertEqual(rows["arm64.os.signature"]["offset"], 1024 + 400)
        for extra in (
            (valid, valid), (signature(0, 16),), (signature(DATA + 4, 4),),
            (signature(DATA + 16, 16),),
            (signature(400, 200),), (struct.pack("<II", 0x1D, 8),),
        ):
            self.assertIsNone(describe(universal(arm=object_data(extra=extra))))

    def test_universal_32_and_64_bit_tables_preserve_file_coordinates(self):
        for order in ("<", ">"):
            for wide in (False, True):
                with self.subTest(order=order, wide=wide):
                    data = universal(order, wide)
                    entry, rows = self.read(data, "universal", "Universal Mach-O")
                    self.assertIsNone(entry)
                    self.assertEqual(rows["fat.header"]["size"], 72 if wide else 48)
                    for arch, base in (("arm64.", 1024), ("ppc.", 2048)):
                        self.assertEqual(rows[arch + "os.header"]["offset"], base)
                        section = rows[arch + "__DATA.__value"]
                        self.assertEqual(section["offset"], base + DATA + 4)
                        self.assertEqual(rows[arch + "_value"]["offset"], base + DATA + 6)

    def test_symbol_work_budget_is_shared_by_all_slices(self):
        with patch.object(recover_macho, "_MAX_SYMBOLS", 1):
            _, rows = self.read(universal(), "universal", "Universal Mach-O")
            self.assertIn("arm64._value", rows)
            self.assertIn("ppc.os.symtab", rows)
            self.assertNotIn("ppc._value", rows)
            conflict = [(1, 0x0E, 2, VA + 5), (1, 0x0E, 2, VA + 7)]
            _, rows = self.read(object_data(symbols=conflict), "arm64")
            self.assertNotIn("_value", rows)

    def test_range_limit_preserves_structural_metadata_and_checks_late_conflicts(self):
        names = b"\0first\0second\0"
        symbols = [(1, 0x0E, 2, VA + 4), (7, 0x0E, 2, VA + 5)]
        data = object_data(symbols=symbols, strings=names)
        # One free row after the header, segment, section and two table extents.
        with patch.object(recover_macho, "_MAX_RANGES", 6):
            _, rows = self.read(data, "arm64")
            self.assertEqual(len(rows), 6)
            self.assertIn("first", rows)
            self.assertNotIn("second", rows)
            symbols.append((1, 0x0E, 2, VA + 6))
            _, rows = self.read(object_data(symbols=symbols, strings=names), "arm64")
            self.assertNotIn("first", rows)
        with patch.object(recover_macho, "_MAX_RANGES", 4):
            self.assertIsNone(describe(data))

    def test_truncated_or_invalid_commands_and_extents(self):
        data = object_data()
        for n in range(len(data)):
            self.assertIsNone(describe(data[:n]), n)
        seg, section, symtab = 32, 184, 264
        for pos, code, value in (
            (0, "I", 0), (4, "I", PPC), (12, "I", 0),
            (16, "I", 0xFFFFFFFF), (16, "I", 1), (20, "I", 257),
            (seg, "I", 1), (seg + 4, "I", 0), (seg + 4, "I", 71),
            (seg + 24, "Q", 2**64 - 1), (seg + 32, "Q", 1),
            (seg + 40, "Q", len(data)), (seg + 64, "I", 0xFFFFFFFF),
            (section + 32, "Q", VA - 1), (section + 40, "Q", 2**64 - 1),
            (section + 48, "I", DATA + 9), (symtab + 8, "I", len(data)),
            (symtab + 12, "I", 0xFFFFFFFF), (symtab + 16, "I", len(data)),
            (symtab + 20, "I", 0xFFFFFFFF),
        ):
            with self.subTest(pos=pos, value=value):
                self.assertIsNone(describe(changed(data, pos, "<" + code, value)))

    def test_bad_fat_tables_and_slice_local_bounds(self):
        data = universal()
        for pos, value in (
            (4, 0), (4, 0xFFFFFFFF), (8, ARM64), (16, 1024), (20, 0xFFFFFFFF),
            (24, 0xFFFFFFFF), (24, 12), (36, 0), (40, len(object_data()) - 1),
            (1024, 0xCAFEBABE),
        ):
            with self.subTest(pos=pos, value=value):
                self.assertIsNone(describe(changed(data, pos, ">I", value)))
        self.assertIsNone(describe(data[:-1]))
        self.assertIsNone(describe(changed(universal(wide=True), 16, ">Q", 2**64 - 1)))
        self.assertIsNone(describe(b"\xca\xfe\xba\xbe\0\0\0=" + bytes(128)))


if __name__ == "__main__":
    unittest.main()

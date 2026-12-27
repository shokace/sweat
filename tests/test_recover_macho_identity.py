"""Read pinned Mach-O files and inert in-memory headers without loading an image."""

import struct
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from sweatkit import pair_host, pair_image, recover_macho
from sweatkit.recover_file import ScanLimit, Window
from sweatkit.recover_macho import describe

if __package__:
    from . import test_recover_macho as fixtures
else:
    import test_recover_macho as fixtures


def window(data, blocked=()):
    """Use a nonzero base and optionally prohibit reading symbol or string records."""
    base = 173

    def read(start, size):
        off = start - base
        if not 0 <= off <= off + size <= len(data):
            raise AssertionError("read outside the metadata window")
        if any(off < end and begin < off + size for begin, end in blocked):
            raise ScanLimit
        return data[off:off + size]

    return Window(read, len(data), base)


class MachOIdentity(unittest.TestCase):
    def check_modes(self, data, expected):
        full = describe(data)
        self.assertIsNotNone(full)
        self.assertEqual(tuple(full), ("format", "architecture", "entry", "ranges"))
        rows = full["ranges"]
        layout = [r for r in rows if not r["note"].startswith("Mach-O symbol in ")]
        self.assertEqual(rows[:len(layout)], layout)
        tables = [
            (r["offset"], r["offset"] + r["size"]) for r in layout
            if r["name"].endswith(("os.symtab", "os.strtab"))
        ]
        for source in (data, window(data)):
            identity = {}
            self.assertEqual(describe(source, identity=identity), full)
            self.assertEqual(identity, expected)
        with patch.object(recover_macho._Slice, "symbols", side_effect=AssertionError):
            self.assertEqual(describe(data, layout_only=True), dict(full, ranges=layout))
            for source in (data, window(data, tables)):
                identity = {}
                result = describe(source, layout_only=True, identity=identity)
                self.assertEqual(result, dict(full, ranges=layout))
                self.assertEqual(identity, expected)
        return full

    def test_shipped_probes_and_hosts_preserve_structural_rows_in_order(self):
        with ZipFile(pair_image.BANK) as probes, ZipFile(pair_host.BANK) as hosts:
            for arch in ("arm64", "x86_64"):
                expected = dict(kind="executable", bits=64, architectures=[arch])
                self.check_modes(probes.read(f"macos-{arch}/Probe"), expected)
                for name in hosts.namelist():
                    if name.startswith(f"macos-{arch}-"):
                        with self.subTest(host=name):
                            full = self.check_modes(hosts.read(name), expected)
                            self.assertIn("_main", [r["name"] for r in full["ranges"]])

    def test_filetype_is_independent_of_entry_and_architecture(self):
        kinds = (
            "object", "executable", "fvmlib", "core", "preload", "dylib",
            "dylinker", "bundle", "dylib-stub", "dsym", "kext-bundle", "fileset",
        )
        main = struct.pack("<IIQQ", 0x80000028, 24, fixtures.DATA + 4, 0)
        for value, kind in enumerate(kinds, 1):
            with self.subTest(kind=kind):
                data = fixtures.changed(fixtures.object_data(extra=(main,)), 12, "<I", value)
                full = self.check_modes(data, dict(kind=kind, bits=64, architectures=["arm64"]))
                self.assertEqual(full["entry"], fixtures.DATA + 4)
        ppc = fixtures.changed(fixtures.object_data(">", fixtures.PPC), 12, ">I", 6)
        self.check_modes(ppc, dict(kind="dylib", bits=32, architectures=["ppc"]))

    def test_supported_cpu_widths_and_executable_headers_without_an_entry(self):
        for cpu, arch, bits in (
            (7, "i386", 32), (12, "arm", 32), (18, "ppc", 32), (0x0200000C, "arm64_32", 32),
            (0x01000007, "x86_64", 64), (0x0100000C, "arm64", 64), (0x01000012, "ppc64", 64),
        ):
            with self.subTest(arch=arch):
                data = fixtures.object_data(cpu=fixtures.ARM64 if bits == 64 else fixtures.PPC)
                data = fixtures.changed(data, 4, "<I", cpu)
                data = fixtures.changed(data, 12, "<I", 2)
                expected = dict(kind="executable", bits=bits, architectures=[arch])
                full = self.check_modes(data, expected)
                self.assertEqual(full["architecture"], arch)
                self.assertIsNone(full["entry"])

    def test_universal_uses_each_slice_in_file_order_and_no_single_entry(self):
        for order in ("<", ">"):
            for wide in (False, True):
                with self.subTest(order=order, wide=wide):
                    data = fixtures.universal(order, wide)
                    expected = dict(
                        kind="object", bits=None, architectures=["arm64", "ppc"],
                        slices=[
                            dict(architecture="arm64", subtype=0, kind="object", bits=64),
                            dict(architecture="ppc", subtype=0, kind="object", bits=32),
                        ],
                    )
                    full = self.check_modes(data, expected)
                    self.assertEqual(full["architecture"], "universal")
                    self.assertIsNone(full["entry"])
                    self.assertEqual(
                        [row["name"] for row in full["ranges"][-2:]], ["arm64._value", "ppc._value"]
                    )
                    expected["kind"] = "mixed"
                    expected["slices"][1]["kind"] = "dylib"
                    self.check_modes(fixtures.changed(data, 2048 + 12, ">I", 6), expected)

    def test_identity_is_bounded_and_preserves_distinct_cpu_subtypes(self):
        def universal(subtypes):
            header = struct.pack(">II", 0xCAFEBABE, len(subtypes))
            images = []
            for i, subtype in enumerate(subtypes):
                image = fixtures.changed(fixtures.object_data(), 8, "<I", subtype)
                header += struct.pack(
                    ">5I", fixtures.ARM64, subtype, (i + 1) * 1024, len(image), 10
                )
                images.append(image.ljust(1024, b"\0"))
            return header.ljust(1024, b"\0") + b"".join(images)

        count = recover_macho._MAX_SLICES
        identity = {}
        self.assertIsNotNone(describe(universal(range(count)), layout_only=True, identity=identity))
        self.assertEqual(identity["architectures"], ["arm64"])
        self.assertEqual(identity["bits"], 64)
        self.assertEqual([s["subtype"] for s in identity["slices"]], list(range(count)))
        self.check_invalid(universal(range(count + 1)))
        self.check_invalid(universal([0, 0]))

    def test_reusing_output_for_thin_file_drops_previous_slice_list(self):
        identity = {"existing": "unchanged"}
        self.assertIsNotNone(describe(fixtures.universal(), identity=identity))
        self.assertEqual(len(identity["slices"]), 2)
        self.assertIsNotNone(describe(fixtures.object_data(), layout_only=True, identity=identity))
        self.assertEqual(identity, dict(
            existing="unchanged", kind="object", bits=64, architectures=["arm64"],
        ))

    def check_invalid(self, data):
        for layout_only in (False, True):
            for source in (data, window(data)):
                identity = {"existing": "unchanged"}
                self.assertIsNone(describe(source, layout_only=layout_only, identity=identity))
                self.assertEqual(identity, {"existing": "unchanged"})

    def test_late_failures_and_ambiguous_metadata_never_publish_partial_identity(self):
        data = fixtures.universal()
        symtab = 2048 + 28 + 56 + 2 * 68  # PPC header, segment and two sections.
        for pos, value in (
            (12, 1),                  # Table subtype disagrees with the slice.
            (2048 + 12, 13),          # Bad file type in the last slice.
            (2048 + 16, 3),           # Missing load command.
            (symtab + 8, fixtures.DATA + 4),  # Symbol table overlaps a section.
            (symtab + 16, 0xFFFFFFFF),        # String table outside the slice.
        ):
            with self.subTest(pos=pos):
                self.check_invalid(fixtures.changed(data, pos, ">I", value))
        self.check_invalid(data[:-1])
        with patch.object(recover_macho, "_MAX_RANGES", 8):
            self.check_invalid(data)

    def test_symbol_read_failure_leaves_identity_untouched(self):
        data = fixtures.object_data()
        source = window(data, [(fixtures.DATA + 16, len(data))])
        identity = {}
        with self.assertRaises(ScanLimit):
            describe(source, identity=identity)
        self.assertEqual(identity, {})
        self.assertIsNotNone(describe(source, layout_only=True, identity=identity))
        self.assertEqual(identity["kind"], "object")


if __name__ == "__main__":
    unittest.main()

"""Read-only host recovery tests using the shipped blank templates and Probes."""

import struct
import unittest
from unittest.mock import patch

from sweatkit import pair
from sweatkit import pair_format as fmt
from sweatkit import pair_host as host
from sweatkit.recover_host import recognize


CANVAS = {"span": 1024, "width": 17, "height": 9, "title": "Grid · 星"}


def fixture(target="linux-x86_64", kind="console", capacity=4096, length=17, **fields):
    """Use the template's inert slot marker and zeros as the entire payload.

    Supply only descriptor metadata and clear unused marker padding in memory.
    No application is placed, signed, saved or launched.
    """
    blank, start, table, address, sig = host.template(target, kind, capacity)
    spec = dict(target=target, kind=kind, span=37, width=0, height=0, title="")
    if kind == "canvas":
        spec.update(CANVAS)
    spec.update(fields)
    data = bytearray(blank)
    data[table : table + 160] = host._header(spec, length)
    if length < len(host.TEXT):
        data[start + length : start + len(host.TEXT)] = bytes(len(host.TEXT) - length)
    return bytes(data), start, table, address, sig


def flipped(data, position):
    return data[:position] + bytes([data[position] ^ 1]) + data[position + 1 :]


class RecoverHost(unittest.TestCase):
    def setUp(self):
        for name in ("place", "seal", "_codesign"):
            guard = patch.object(host, name, side_effect=AssertionError)
            guard.start()
            self.addCleanup(guard.stop)

    def test_all_templates_at_both_ends_of_each_length_interval(self):
        for target in fmt.TARGETS:
            for kind in ("console", "canvas"):
                previous = 0
                for capacity in fmt.SLOTS:
                    for length in (previous + 1, capacity):
                        with self.subTest(target=target, kind=kind, length=length):
                            self.check_host(target, kind, capacity, length)
                    previous = capacity

    def check_host(self, target, kind, capacity, length):
        binary, start, _, address, _ = fixture(target, kind, capacity, length)
        spec, offset, size = recognize(binary)
        expected = {
            "target": target,
            "kind": kind,
            "span": 37,
            "ranges": [
                {"name": "application", "kind": "code", "offset": 0, "size": length}
            ],
        }
        if kind == "canvas":
            expected.update(CANVAS)
        self.assertEqual((spec, offset, size), (expected, start, length))
        normalized = fmt.normalize(spec, size)
        sidecar = fmt.encode(
            normalized, len(binary), offset, size, address, fmt.sha(binary)
        )
        recovered = pair.parse(binary, sidecar)
        self.assertIs(recovered.binary, binary)
        self.assertEqual(recovered.code, binary[start : start + length])

    def test_trailing_zeros_are_counted_only_as_declared(self):
        for length in (1, 15, 16, 17, 1000, 4096):
            with self.subTest(length=length):
                binary, start, _, _, _ = fixture(length=length, span=0)
                spec, offset, size = recognize(binary)
                self.assertEqual((offset, size, spec["span"]), (start, length, 0))
                if length < 4096:
                    self.assertIsNone(recognize(flipped(binary, start + length)))

    def test_descriptor_is_read_at_the_pinned_position_even_with_other_markers(self):
        for title in ("", "é" * 39 + "x", host.ABI.decode()):
            with self.subTest(title=title):
                binary, start, table, _, _ = fixture(
                    "windows-arm64", "canvas", length=160, title=title
                )
                # A copy of the descriptor in the slot precedes the real one.
                decoy = binary[table : table + 160]
                data = binary[:start] + decoy + binary[start + 160 :]
                spec, offset, size = recognize(data)
                self.assertEqual((spec["title"], offset, size), (title, start, 160))
                self.assertIsNone(recognize(flipped(data, table)))

    def test_unrelated_files_blank_hosts_and_incomplete_inputs(self):
        binary = fixture()[0]
        invalid = (None, b"", bytearray(binary), host.ABI, binary[:-1], binary + b"\0")
        for data in invalid:
            self.assertIsNone(recognize(data))
        for target in fmt.TARGETS:
            with self.subTest(target=target):
                self.assertIsNone(recognize(pair.example(target).binary))
                for kind in ("console", "canvas"):
                    for capacity in fmt.SLOTS:
                        blank = host.template(target, kind, capacity)[0]
                        self.assertIsNone(recognize(blank))

    def test_wrong_slot_and_invalid_application_length(self):
        # The two smallest macOS ARM64 console hosts even share a file size.
        for capacity, previous in zip(fmt.SLOTS, (0,) + fmt.SLOTS):
            for length in (previous, capacity + 1, 0xFFFFFFFF):
                with self.subTest(capacity=capacity, length=length):
                    binary = fixture("macos-arm64", "console", capacity, length)[0]
                    self.assertIsNone(recognize(binary))

    def test_envelope_padding_and_reserved_fields_are_pinned(self):
        for target in fmt.TARGETS:
            binary, start, table, _, sig = fixture(target)
            positions = [0, start - 1, start + 4095, sig - 1]
            positions.extend(table + off for off in (0, 24, 32, 63, 68, 71))
            for pos in positions:
                with self.subTest(target=target, position=pos):
                    self.assertIsNone(recognize(flipped(binary, pos)))

    def test_wrong_target_mode_and_console_fields(self):
        binary, _, table, _, _ = fixture("windows-arm64")
        other = fmt.TARGETS.index("windows-x86_64") + 1
        for field, value in (
            (16, 0), (16, other), (16, 99), (28, 96), (28, 0),
            (64, fmt.MAX_CODE + 1), (72, 65), (152, 1), (156, 1),
        ):
            with self.subTest(field=field, value=value):
                bad = bytearray(binary)
                struct.pack_into("<I", bad, table + field, value)
                self.assertIsNone(recognize(bytes(bad)))

    def test_noncanonical_or_unrepresentable_canvas_metadata(self):
        for fields in (
            {"width": 0}, {"height": 0}, {"width": 4097, "span": fmt.MAX_CODE},
            {"span": 4 * 17 * 9 - 1}, {"title": "a\0b"}, {"title": "a\nb"},
            {"title": "a" * 80}, {"title": "a" * 79 + "é"},  # truncated UTF-8
        ):
            with self.subTest(fields=fields):
                binary = fixture(kind="canvas", **fields)[0]
                self.assertIsNone(recognize(binary))

    def test_signature_region_is_opaque_as_in_the_host_parser(self):
        for target in ("macos-arm64", "macos-x86_64"):
            binary, _, _, _, sig = fixture(target, "canvas")
            expected = recognize(binary)
            self.assertIsNotNone(expected)
            self.assertEqual(recognize(flipped(binary, sig)), expected)
            self.assertIsNone(recognize(flipped(binary, sig - 1)))


if __name__ == "__main__":
    unittest.main()

"""Bounded, non-executing inspection of inert installer metadata."""

import struct
import unittest
import zlib
from unittest.mock import patch

from tearskit import recover_nsis as nsis


def block(data, deflate):
    if deflate:
        z = zlib.compressobj(wbits=-15)
        data = z.compress(data) + z.flush()
    return struct.pack("<I", len(data) | (int(deflate) << 31)) + data


def overlay(text="Label.txt", compressed=False, wide=False, members=1):
    string = ("\0" + text + "\0").encode("utf-16le" if wide else "latin1")
    header = bytearray(72) + string
    struct.pack_into("<5I", header, 20, 44, 1, 72, 0, len(header))
    struct.pack_into("<4I", header, 44, 20, 0, 1, 0)
    data = block(header, compressed) + members * block(b"opaque", True)
    return struct.pack("<I16sII", 4, nsis.MAGIC, len(header), 28 + len(data)) + data


class OverlayTests(unittest.TestCase):
    def test_only_manifest_expanded(self):
        for wide in (False, True):
            for compressed in (False, True):
                data = b"prefix" + overlay("Résumé.txt", compressed, wide)
                with patch.object(nsis, "_inflate", wraps=nsis._inflate) as inflate:
                    rows = nsis.describe(data, 6)
                    self.assertEqual(inflate.call_count, 1)
                self.assertEqual([r["name"] for r in rows],
                                 ["nsis.package", "nsis.manifest", "nsis.member.Résumé.txt"])
                self.assertEqual(rows[2]["offset"] + rows[2]["size"], len(data))
                self.assertNotIn("opaque", rows[2]["note"])

    def test_unknown_truncated_and_invalid_manifest(self):
        data = overlay()
        for i in range(len(data)):
            self.assertEqual(nsis.describe(data[:i], 0), [])
        self.assertEqual(nsis.describe(bytes(len(data)), 0), [])
        for offset, value in ((20, nsis.MAX_HEADER + 1), (28, len(data)), (28, 0x80000005)):
            broken = bytearray(data)
            struct.pack_into("<I", broken, offset, value)
            self.assertEqual(len(nsis.describe(broken, 0)), 1)

    def test_unsafe_labels_are_opaque_and_row_count_is_bounded(self):
        for text in ("../relative", "C:\\windows", "one/two", "\x01variable"):
            self.assertEqual(nsis.describe(overlay(text), 0)[-1]["name"], "nsis.block.0")
        self.assertEqual(len(nsis.describe(overlay(members=nsis.MAX_MEMBERS + 1), 0)),
                         nsis.MAX_MEMBERS + 2)

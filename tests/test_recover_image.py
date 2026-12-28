"""Recover bundled whole images in memory. No execution, signing or publication."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import pair, pair_format, pair_host, pair_image, pair_mcp
from tearskit.recover_image import recognize


class RecoverImage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probes = {target: pair.example(target) for target in pair.TARGETS}

    def setUp(self):
        signing = patch.object(pair_host, "_codesign", side_effect=AssertionError)
        signing.start()
        self.addCleanup(signing.stop)

    def preview(self, api, *ops, file="Probe.swt", **options):
        names = {op[0] for op in ops}
        catalog = api.call("search", {"query": " ".join(sorted(names))})
        self.assertLessEqual(names, {row["name"] for row in catalog["matches"]})
        request = dict(file=file, ops=list(ops), **options)
        response = api.call("execute", request)
        self.assertEqual(response["status"], "preview")
        return response

    def test_exact_probes_restore_the_original_artifact(self):
        self.assertEqual(len(self.probes), 6)
        for target, p in self.probes.items():
            with self.subTest(target=target):
                spec, start, length = recognize(p.binary)
                self.assertEqual((start, length), (0, len(p.binary)))
                self.assertEqual(spec, p.spec)
                restored = pair.create(p.binary, spec)
                self.assertEqual(restored.binary, p.binary)
                self.assertEqual(restored.sidecar, p.sidecar)
                self.assertEqual(restored.artifact, p.artifact)

    def check_minimal(self, p, binary):
        spec, start, length = recognize(binary)
        self.assertEqual((start, length), (0, len(binary)))
        self.assertNotIn("project", spec)
        recovered = pair.create(binary, spec)
        self.assertEqual(recovered.binary, binary)
        self.assertEqual(recovered.spec["target"], p.spec["target"])
        self.assertEqual(recovered.spec["kind"], "image")
        self.assertEqual(recovered.spec["origin"], "")
        self.assertEqual(recovered.spec["checks"], [])
        self.assertEqual(recovered.spec["dependencies"], [])
        self.assertEqual(recovered.spec["requires"], {})
        _, entry, signature = pair_image.layout(p.spec, binary)
        rows = recovered.spec["ranges"]
        self.assertEqual(rows[0]["name"], "os.header")
        self.assertEqual(rows[0]["size"], entry)
        self.assertEqual(rows[1]["name"], "entry")
        self.assertEqual(rows[1]["size"], 1)
        if signature < length:
            self.assertEqual(rows[-1]["name"], "os.signature")
            self.assertEqual(rows[-1]["offset"], signature)
        cursor = 0
        for row in rows:
            self.assertEqual(row["offset"], cursor)
            self.assertEqual(row["kind"], "function" if cursor == entry else "data")
            self.assertFalse(row["links"])
            cursor += row["size"]
        self.assertEqual(cursor, length)
        return spec

    def test_only_header_metadata_when_no_bundled_image_matches(self):
        # Keep both signed Mac files intact. Supply a different bundled example
        # as the comparison candidate to exercise recovery without a match.
        for target, p in self.probes.items():
            other = next(q for q in self.probes.values() if q is not p)
            with self.subTest(target=target), patch.object(
                pair_image, "example", return_value=other
            ):
                self.check_minimal(p, p.binary)

    def test_last_padding_byte_prevents_inheriting_probe_metadata(self):
        target = "windows-x86_64"
        p = self.probes[target]
        with tempfile.TemporaryDirectory() as root, pair_mcp.API(root) as api:
            first = self.preview(
                api,
                ["example", target],
                ["patch", 8191, "00", "01"],
                ["read", 0, 4096],
                stage=True,
            )
            last = self.preview(api, ["read", 4096, 4096], draft=first["draft"])
            binary = bytes.fromhex(first["result"]["hex"] + last["result"]["hex"])
            self.assertEqual(binary[:-1], p.binary[:-1])
            self.assertNotEqual(binary[-1], p.binary[-1])
            spec = self.check_minimal(p, binary)
            edited = self.preview(
                api,
                ["new", binary.hex(), spec],
                ["map", [dict(spec["ranges"][1], note="Reviewed entry offset")]],
                ["get", "entry"],
                file="Recovered.swt",
            )
            self.assertEqual(edited["result"]["note"], "Reviewed entry offset")
            self.assertFalse(list(Path(root).iterdir()))

    def test_entry_at_end_does_not_create_an_empty_tail(self):
        # Move the ELF entry to the final file byte in a layout-only preview.
        entry = dict(name="entry", kind="function", offset=274, size=1)
        with tempfile.TemporaryDirectory() as root, pair_mcp.API(root) as api:
            preview = self.preview(
                api,
                ["example", "linux-x86_64"],
                ["patch", 24, "00", "12"],
                ["map", [entry]],
                ["read", 0, 4096],
            )
            binary = bytes.fromhex(preview["result"]["hex"])
            spec, start, length = recognize(binary)
            self.assertEqual((start, length), (0, 275))
            recovered = pair.create(binary, spec)
            self.assertEqual(recovered.info()["entry_file_offset"], 274)
            self.assertEqual(len(recovered.spec["ranges"]), 2)

    def test_reject_other_layouts_and_incomplete_marked_images(self):
        with tempfile.TemporaryDirectory() as root, pair_mcp.API(root) as api:
            for target, p in self.probes.items():
                with self.subTest(target=target):
                    self.assertIsNone(recognize(p.sidecar))
                    host = pair_host.template(target, "console", pair.SLOTS[0])[0]
                    self.assertIsNone(recognize(host))
                    prefix = self.preview(
                        api, ["example", target], ["read", 0, min(4096, p.length - 1)]
                    )
                    data = bytes.fromhex(prefix["result"]["hex"])
                    self.assertIn(pair_image.MARKER, data)
                    self.assertIsNone(recognize(data))
                    with patch.object(pair_format, "MAX_CODE", p.length - 1):
                        self.assertIsNone(recognize(p.binary))

    def test_layout_rejection_precedes_example_lookup(self):
        with patch.object(pair_image, "layout", side_effect=ValueError), patch.object(
            pair_image, "example", side_effect=AssertionError
        ):
            self.assertIsNone(recognize(self.probes["linux-arm64"].binary))

    def test_corrupt_bank_cannot_supply_descriptions(self):
        with patch.object(pair_image, "PROBES_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "bank"):
                recognize(self.probes["linux-arm64"].binary)


if __name__ == "__main__":
    unittest.main()

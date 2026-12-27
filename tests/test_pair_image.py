"""Whole-file SWT6 fixtures. Only the pinned Probe for this host is executed."""

import hashlib
import io
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from sweatkit import pair, pair_checks, pair_host, pair_image, pair_live
from sweatkit import pair_format as fmt


def row(p, name):
    return next(r for r in p.spec["ranges"] if r["name"] == name)


def describe(p, name, **updates):
    return dict(p.spec, ranges=[
        dict(r, **updates) if r["name"] == name else r for r in p.spec["ranges"]
    ])


def invalid_field(p, offset, fmt_code, value):
    """Corrupt one scalar in memory for a rejection test. Never save or run it."""
    data = bytearray(p.binary)
    struct.pack_into("<" + fmt_code, data, offset, value)
    return bytes(data)


class Images(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.examples = {target: pair.example(target) for target in pair.TARGETS}

    def test_examples_are_complete_existing_pairs_without_a_startup_pack(self):
        archive = pair_image.BANK.read_bytes()
        self.assertEqual(hashlib.sha256(archive).hexdigest(), pair_image.PROBES_SHA256)
        self.assertEqual(len(self.examples), 6)
        self.assertEqual(len({p.spec["project"] for p in self.examples.values()}), 1)
        with zipfile.ZipFile(io.BytesIO(archive)) as bank, patch.object(
            pair_host, "template", side_effect=AssertionError
        ):
            for target, p in self.examples.items():
                with self.subTest(target=target):
                    prefix = target + "/Probe"
                    ext = ".exe" if target.startswith("windows-") else ""
                    self.assertEqual(p.binary, bank.read(prefix + ext))
                    self.assertEqual(p.sidecar, bank.read(prefix + ".swt"))
                    self.assertEqual(pair.create(p.binary, p.spec), p)
                    self.assertEqual(pair.parse(p.binary, p.sidecar), p)
                    self.assertEqual(p.code, p.binary)
                    self.assertEqual((p.start, p.length), (0, len(p.binary)))
                    self.assertEqual(p.binary.count(pair_image.MARKER), 1)
                    self.assertNotIn(fmt.MAGIC, p.binary)
                    self.assertNotIn(b"math.combine", p.binary)
                    info = p.info()
                    self.assertEqual(info["kind"], "image")
                    self.assertTrue(info["whole_file"])
                    self.assertFalse(info["startup_added"] or info["compiler"])
                    self.assertEqual(info["binary_sha256"], fmt.sha(p.binary))
                    plan = pair.plan(p, target)
                    self.assertEqual(plan["action"], "matching-target")
                    self.assertEqual(plan["abi"]["limit"], pair.MAX_CODE)
                    self.assertNotIn("inputs", plan["abi"])
                    self.assertFalse(plan["execution_verified"])

    def test_named_offsets_are_whole_file_relative_and_cover_every_byte(self):
        layouts = {
            "macos": (0x100000000, 4096, b"\xcf\xfa\xed\xfe"),
            "linux": (0x400000, 256, b"\x7fELF"),
            "windows": (0x140000000, 4096, b"MZ"),
        }
        for target, p in self.examples.items():
            with self.subTest(target=target):
                base, entry, magic = layouts[target.split("-")[0]]
                actual, start, end = pair_image.layout(p.spec, p.binary)
                self.assertEqual((actual, start), (base, entry))
                self.assertEqual(p.info()["entry_file_offset"], entry)
                self.assertEqual(p.address, base)
                self.assertTrue(p.binary.startswith(magic))
                if target.startswith("macos-"):
                    signature = row(p, "os.signature")
                    self.assertEqual(signature["offset"], end)
                    self.assertEqual(signature["size"], p.length - end)
                else:
                    self.assertEqual(end, p.length)
                covered = bytearray(p.length)
                for r in p.spec["ranges"]:
                    if r["kind"] in ("feature", "memory"):
                        continue
                    a, n = r["offset"], r["size"]
                    self.assertTrue(0 <= a < a + n <= p.length)
                    covered[a:a + n] = bytes([1]) * n
                    item = pair.context(p, r["name"])["ranges"][0]
                    self.assertEqual(item["file_offset"], a)
                    self.assertEqual(item["address"], base + a)
                    self.assertEqual(bytes.fromhex(item["hex"]), p.binary[a:a + min(n, 64)])
                self.assertTrue(all(covered))
                function = row(p, "entry")
                body = p.binary[entry:entry + function["size"]]
                self.assertNotIn(body, p.sidecar)
                self.assertEqual(function["offset"], entry)
                self.assertIn("math.combine", row(p, "result")["links"])
                self.assertEqual(p.spec["checks"][0]["exit"], 42)
                self.assertEqual(p.spec["checks"][0]["stdout_sha256"], fmt.sha(b""))
                self.assertRaises(ValueError, pair.context, p, offset=p.length)

    def test_cross_target_lineage_preserves_supplied_bytes(self):
        source = self.examples["windows-x86_64"]
        for target, dest in self.examples.items():
            if target == "windows-x86_64":
                continue
            with self.subTest(target=target):
                self.assertEqual(pair.port(source, dest.binary, dest.spec), dest)
                self.assertEqual(dest.spec["origin"], source.artifact)
                self.assertRaises(ValueError, pair.parse, source.binary, dest.sidecar)
                self.assertRaises(ValueError, pair.create, source.binary, dest.spec)
                self.assertRaises(ValueError, pair.port, source, source.binary, dest.spec)
                self.assertTrue(pair.plan(source, target)["requires_new_application_bytes"])

    def test_incomplete_files_bad_markers_and_mismatched_map_coordinates(self):
        for target, p in self.examples.items():
            with self.subTest(target=target):
                marker = pair_image.MARKER
                data = p.binary.replace(marker, bytes(len(marker)))
                bad = [data, p.binary + marker, data + marker, p.binary + b"\0"]
                for n in (0, 4, 63, 64, row(p, "entry")["offset"], p.length - 1):
                    bad.append(p.binary[:n])
                for blob in bad:
                    self.assertRaises(ValueError, pair_image.layout, p.spec, blob)
                for start, n, base in [(1, p.length - 1, p.address), (0, p.length, p.address + 1)]:
                    rebound = fmt.encode(p.spec, p.length, start, n, base, fmt.sha(p.binary))
                    self.assertRaises(ValueError, pair.parse, p.binary, rebound)
                self.assertRaises(ValueError, pair.create, p.binary, {"target": target, "kind": "image"})
                for spec in [
                    describe(p, "os.header", kind="code"), describe(p, "entry", kind="code"),
                    describe(p, "entry", offset=row(p, "entry")["offset"] + 1, size=1),
                    describe(p, "entry", size=p.length + 1),
                ]:
                    self.assertRaises(ValueError, pair.create, p.binary, spec)

    def test_elf_header_and_load_segment_bounds(self):
        p = self.examples["linux-x86_64"]
        self.bad_fields(p, [
            (0, "I", 0), (4, "B", 1), (5, "B", 2), (16, "H", 1), (18, "H", 183),
            (20, "I", 0), (24, "Q", p.address - 1), (32, "Q", (1 << 64) - 1),
            (52, "H", 63), (54, "H", 8), (56, "H", 257), (64, "I", 0),
            (68, "I", 7), (68, "I", 4), (72, "Q", 1), (80, "Q", p.address + 1),
            (96, "Q", p.length - 1), (104, "Q", 1), (112, "Q", 3),
        ])

    def test_pe32_plus_sections_alignment_and_access(self):
        p = self.examples["windows-arm64"]
        self.bad_fields(p, [
            (0, "H", 0), (60, "I", 0xffffffff), (128, "I", 0), (132, "H", 0x8664),
            (134, "H", 0), (134, "H", 97), (148, "H", 96), (150, "H", 0x2022),
            (152, "H", 0x10b), (168, "I", 0), (176, "Q", p.address + 1),
            (184, "I", 512), (188, "I", 1536), (208, "I", 4096), (212, "I", 400),
            (400, "I", 4097), (404, "I", 0), (408, "I", 100), (412, "I", 0),
            (428, "I", 0xe0000020), (428, "I", 0x40000020),
        ])

    def test_signing_uses_the_page_size_of_each_shipped_mach_o(self):
        for target in ("macos-arm64", "macos-x86_64"):
            p = self.examples[target]
            images = [(p.binary, row(p, "os.signature")["offset"])]
            for kind in ("console", "canvas"):
                for capacity in fmt.SLOTS:
                    data, _, _, _, sig = pair_host.template(target, kind, capacity)
                    images.append((data, sig))
            for data, sig in images:
                with self.subTest(target=target, size=len(data)):
                    # Read the primary CodeDirectory of the pinned Mach-O.
                    slot, offset = struct.unpack_from(">II", data, sig + 12)
                    self.assertEqual(slot, 0)
                    directory = sig + offset
                    self.assertEqual(data[directory:directory + 4], b"\xfa\xde\x0c\x02")
                    page_size = 1 << data[directory + 39]
                    with patch.object(pair_host, "_codesign", return_value=data) as sign:
                        self.assertEqual(pair_host.seal(p.spec, data, sig), data)
                        sign.assert_called_once_with(data, signing_page_size=page_size)

    def test_signing_must_preserve_size_and_all_bytes_before_signature(self):
        p = self.examples["macos-arm64"]
        sig = row(p, "os.signature")["offset"]
        for invalid in (p.binary + b"\0", p.binary[:-1], b"\0" + p.binary[1:]):
            with patch.object(pair_host, "_codesign", return_value=invalid):
                with self.assertRaisesRegex(ValueError, "outside the signature"):
                    pair_host.seal(p.spec, p.binary, sig)

    def test_codesign_strictly_verifies_output_before_returning_it(self):
        p = self.examples["macos-arm64"]
        with patch.object(pair_host, "sys", platform="darwin"), patch.object(
            pair_host.subprocess, "run"
        ) as run:
            run.side_effect = [Mock(returncode=0), Mock(returncode=1)]
            with self.assertRaisesRegex(ValueError, "signature check failed"):
                pair_host._codesign(p.binary, signing_page_size=16384)
            sign, verify = [call.args[0] for call in run.call_args_list]
            self.assertEqual(sign[-3:-1], ["--pagesize", "16384"])
            self.assertEqual(verify, ["/usr/bin/codesign", "--verify", "--strict", sign[-1]])
            self.assertFalse(Path(sign[-1]).exists())

            run.reset_mock()
            run.side_effect = [Mock(returncode=0)]
            self.assertEqual(pair_host._codesign(p.binary), p.binary)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][:-1], verify[:-1])

    def test_macho_commands_segments_entry_and_signature_extent(self):
        p = self.examples["macos-arm64"]
        sig = row(p, "os.signature")["offset"]
        self.bad_fields(p, [
            (0, "I", 0), (4, "I", 0x1000007), (12, "I", 1), (16, "I", 513),
            (20, "I", p.length), (36, "I", 7), (36, "I", 77), (136, "Q", 1),
            (144, "Q", 1), (164, "I", 7), (164, "I", 1), (168, "I", 2),
            (560, "I", 0), (568, "Q", sig), (640, "I", 0), (648, "I", sig - 1),
            (652, "I", 1), (sig, "I", 0),
        ])
        self.assertRaises(ValueError, pair.create, p.binary, describe(p, "os.signature", kind="code"))
        field = p.length - 1
        with patch.object(pair_host, "seal", side_effect=AssertionError):
            self.assertRaises(ValueError, pair.edit, p, [{
                "offset": field, "expect": p.binary[-1:].hex(), "hex": bytes([p.binary[-1] ^ 1]).hex()
            }])

    def bad_fields(self, p, changes):
        # Even an internally consistent digest cannot make an invalid OS image valid.
        for offset, code, replacement in changes:
            with self.subTest(target=p.spec["target"], offset=offset, value=replacement):
                bad = invalid_field(p, offset, code, replacement)
                rebound = fmt.encode(p.spec, p.length, 0, p.length, p.address, fmt.sha(bad))
                self.assertRaises(ValueError, pair.parse, bad, rebound)

    def test_unaligned_arm_entry_rejected_even_with_matching_map(self):
        for target, field, code in [
            ("macos-arm64", 568, "Q"), ("linux-arm64", 24, "Q"), ("windows-arm64", 168, "I")
        ]:
            p = self.examples[target]
            entry = row(p, "entry")
            offset = entry["offset"] + 1
            base = p.address if target.startswith("linux") else 0
            data = invalid_field(p, field, code, base + offset)
            spec = describe(p, "entry", offset=offset, size=entry["size"] - 1)
            with self.assertRaisesRegex(ValueError, "entry"):
                pair.create(data, spec)

    def test_flat_mapping_rejects_gaps_overlap_overflow_and_shifted_addresses(self):
        data = bytes(8)
        head = (0, 4, 16, False)
        self.assertEqual(pair_image._flat(data, [head, (4, 4, 20, True)]), 16)
        for spans in [
            [], [head], [(1, 7, 16, True)], [(0, 8, (1 << 64) - 7, True)],
            [head, (5, 3, 21, True)], [head, (3, 5, 19, True)],
            [head, (4, 5, 20, True)], [head, (4, 4, 21, True)],
        ]:
            self.assertRaises(ValueError, pair_image._flat, data, spans)

    def test_bank_pin_precedes_archive_open_and_rejects_non_desktop(self):
        self.assertRaises(ValueError, pair.example, "x86_64")
        with patch.object(Path, "read_bytes", return_value=b"unexpected"), patch.object(
            zipfile, "ZipFile", side_effect=AssertionError
        ):
            with self.assertRaisesRegex(ValueError, "bank"):
                pair.example("windows-arm64")

    def test_annotations_only_change_the_map_and_bounds_guard_edits(self):
        for p in self.examples.values():
            with patch.object(pair_host, "seal", side_effect=AssertionError):
                q = pair.edit(p, [], describe(p, "result", note="Process status"))
                self.assertEqual(p.binary, q.binary)
                self.assertNotEqual(p.sidecar, q.sidecar)
                self.assertEqual(pair.diff(p, q)["changed_file_bytes"], 0)
                bad = [
                    {"offset": p.length, "expect": "00", "hex": "01"},
                    {"offset": p.length - 1, "expect": "0000", "hex": "0100"},
                    {"offset": 0, "expect": "00", "hex": "01"},
                    {"offset": 0, "expect": p.binary[:1].hex(), "hex": "00"},
                ]
                for change in bad:
                    self.assertRaises(ValueError, pair.edit, p, [change])


class LocalProbe(unittest.TestCase):
    def test_real_native_exit_values_and_one_byte_edit_without_a_map(self):
        with patch.object(pair_host, "template", side_effect=AssertionError):
            report = pair_checks.selftest()
        self.assertEqual(report["exit_statuses"], [42, 28])
        self.assertEqual(report["kind"], "image")
        self.assertTrue(report["whole_file"] and report["standalone"] and report["verified"])
        self.assertFalse(report["startup_added"])
        self.assertEqual(report["changed_application_bytes"], 1)
        signatures = report["changed_signature_bytes"]
        self.assertEqual(report["changed_file_bytes"], 1 + signatures)
        if sys.platform == "darwin":
            self.assertGreater(signatures, 0)
        else:
            self.assertEqual(signatures, 0)

    def test_reviewed_probe_check_and_restricted_session_contract(self):
        target = pair.probe()["target"]
        original = pair.example(target)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            executable, path = pair.paths(work / "Probe.swt", target, "image")
            pair.publish(path, original, "new")
            self.assertEqual(executable.read_bytes(), original.binary)
            self.assertEqual(path.read_bytes(), original.sidecar)
            self.assertRaises(ValueError, pair_checks.test, path, "0" * 64)
            self.assertRaises(ValueError, pair_checks._args, original, ["--session"])
            with self.assertRaisesRegex(ValueError, "no live session"):
                with pair_live.launch(path, original.artifact):
                    self.fail("a whole image has no built-in live session")
            result = pair_checks.test(path, original.artifact, "check.result")
            self.assertTrue(result["passed"])
            self.assertEqual(result["cases"][0]["exit"], 42)
            self.assertEqual(result["cases"][0]["stdout_sha256"], fmt.sha(b""))
            executable.unlink()
            with self.assertRaisesRegex(ValueError, "missing companion"):
                pair.load(path)


if __name__ == "__main__":
    unittest.main()

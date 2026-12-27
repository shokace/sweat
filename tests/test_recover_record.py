"""SWTR1 records and file-relative reads on disposable, inert data."""

import hashlib
import json
import os
import struct
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sweatkit import pair, pair_format, pair_io, recover_file, recover_record


def envelope(payload):
    # Make checksummed fixtures independently of the validating writer.
    return b"SWTR:SIDECAR:v1!" + hashlib.sha256(payload).digest() + payload


def encode(values):
    return envelope(json.dumps(
        values, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode())


class TemporaryFileCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "Sample.Bin"
        self.side = self.root / "Sample.swt"

    def source(self, data):
        self.path.write_bytes(data)
        return recover_file.Source(self.path)

    def record(self, data=b"plain data"):
        return recover_record.create(self.source(data), ".Bin")


class RecoveryRecords(TemporaryFileCase):
    def test_opaque_record_has_separate_file_payload_and_artifact_digests(self):
        data = b"unrecognized\0" * 20
        record = self.record(data)
        digest = hashlib.sha256(data).digest()
        self.assertEqual(record.sidecar, encode(record.values))
        self.assertEqual(record.values["sha256"], digest.hex())
        self.assertEqual(record.artifact, hashlib.sha256(record.sidecar).hexdigest())
        self.assertEqual(record.spec["project"],
                         hashlib.sha256(b"SWTR project v1\0" + digest).hexdigest()[:32])
        self.assertEqual(record.values["suffix"], ".Bin")
        self.assertEqual(record.sidecar, recover_record.create(record.binary, ".Bin").sidecar)
        self.side.write_bytes(record.sidecar)
        with self.assertRaisesRegex(ValueError, "descriptive map"):
            pair.load(self.side)
        self.assertRaises(ValueError, pair_format.decode, record.sidecar)
        loaded = pair_io.load(self.side, observations=True)
        self.assertEqual(loaded.values, record.values)
        self.assertEqual(loaded.spec, record.spec)
        report = loaded.verify()
        self.assertTrue(report["verified"])
        self.assertFalse(report["executed"])
        self.assertFalse(report["editable_bytes"])
        self.assertTrue(report["patch_copy"])
        self.assertEqual(report["signature"], "unchecked")
        self.assertIn("untrusted", report["verification"])
        self.assertEqual(report["format"], "SWTR1")
        self.assertEqual(report["scope"], "opaque")
        self.assertEqual(report["file_format"], "Unknown")
        self.assertIsNone(report["target"])
        self.assertIsNone(report["architecture"])
        self.assertIsNone(report["entry_file_offset"])
        self.assertEqual(report["binary_bytes"], len(data))
        self.assertEqual(report["map_bytes"], len(record.sidecar))
        self.assertEqual(report["binary_sha256"], digest.hex())
        self.assertEqual(report["artifact"], record.artifact)
        self.assertEqual(report["ranges"], 1)
        result = pair.context(loaded, offset=len(data) - 1)
        self.assertEqual(result["offset_scope"], "file")
        row, = result["ranges"]
        self.assertEqual((row["name"], row["source"]), ("file", "observed"))
        self.assertEqual((row["file_offset"], row["size"]), (0, len(data)))
        self.assertIsNone(row["address"])
        self.assertEqual(row["hex"], data[:64].hex())
        self.assertTrue(row["truncated"])

    def test_empty_and_incomplete_inputs_do_not_invent_ranges(self):
        empty = self.record(b"")
        self.assertEqual(empty.values["observations"], [])
        self.assertEqual(pair.context(empty)["total"], 0)
        self.assertRaises(ValueError, pair.context, empty, offset=0)
        self.assertRaises(ValueError, empty.amend,
                          [dict(name="first", kind="data", offset=0, size=1)])
        for data in (b"\0", b"MZ", b"\x7fELF", b"\0asm", b"#!", b"#!" + b"x" * 4094 + b"\n"):
            with self.subTest(prefix=data[:4]):
                values = self.record(data).values
                self.assertEqual(values["scope"], "opaque")
                row, = values["observations"]
                self.assertEqual((row["name"], row["size"]), ("file", len(data)))

    def test_interpreter_declaration_is_only_a_bounded_data_range(self):
        header = b"#!inert marker\r\n"
        record = self.record(header + b"\0\xff")
        self.assertEqual(record.values["format"], "Script")
        self.assertEqual(record.values["scope"], "structure")
        self.assertIsNone(record.values["entry"])
        _, row = record.values["observations"]
        self.assertEqual((row["name"], row["kind"]), ("script.shebang", "data"))
        self.assertEqual((row["offset"], row["size"]), (0, len(header)))
        self.assertFalse(record.verify()["executed"])

    def test_header_corruption_checksum_and_map_size(self):
        raw = self.record().sidecar
        for bad in (b"", raw[:47], raw[:48], b"?" + raw[1:], raw[:-1], raw + b" "):
            with self.subTest(header=bad[:16], length=len(bad)):
                self.assertRaises(ValueError, recover_record.decode, bad)
        for bad in (raw[:16] + bytes(32) + raw[48:], raw.replace(b"Unknown", b"Changed")):
            self.assertRaisesRegex(ValueError, "checksum", recover_record.decode, bad)
        with patch.object(pair_format, "MAX_MAP", len(raw)):
            self.assertEqual(recover_record.decode(raw), self.record().values)
            self.assertRaisesRegex(ValueError, "map too large", self.record, b"x" * 100)
        with patch.object(pair_format, "MAX_MAP", len(raw) - 1):
            self.assertRaises(ValueError, recover_record.decode, raw)

    def test_recomputed_checksum_does_not_excuse_bad_or_noncanonical_json(self):
        values = dict(self.record().values, format="Données")
        payload = encode(values)[48:]
        self.assertEqual(recover_record.decode(envelope(payload)), values)
        backwards = dict(sorted(values.items(), reverse=True))
        for bad in (
            b"\xff", b"[", b"[]", b"null", b"[" * 2000 + b"]" * 2000,
            payload + b"\n", payload.replace(b'"size":10', b'"size":10,"size":10'),
            payload.replace(b'"size":10', b'"size":NaN'),
            payload.replace("é".encode(), b"\\u00e9"),
            payload.replace("é".encode(), b"\\ud800"),
            json.dumps(backwards, ensure_ascii=False, separators=(",", ":")).encode(),
        ):
            with self.subTest(payload=bad[:80]):
                self.assertRaises(ValueError, recover_record.decode, envelope(bad))

    def test_checksummed_fields_and_coverage_are_validated_before_file_access(self):
        values = self.record().values
        first, = values["observations"]
        tag = dict(name="tag", kind="data", offset=0, size=1, note="", links=[])
        malformed = [
            {k: v for k, v in values.items() if k != "entry"},
            dict(values, path="Elsewhere"), dict(values, suffix="../Other"),
            dict(values, sha256="A" * 64), dict(values, sha256="0" * 63),
            dict(values, size=True), dict(values, size=-1), dict(values, size=1 << 63),
            dict(values, format=""), dict(values, architecture="é" * 33),
            dict(values, entry=values["size"]), dict(values, entry=False),
            dict(values, scope="complete"), dict(values, annotations={}),
            dict(values, observations=[]),
            dict(values, observations=[dict(first, links=["tag"])], annotations=[tag]),
            dict(values, annotations=[dict(tag, source="annotation")]),
            dict(values, annotations=[dict(tag, links=["missing"])]),
            dict(values, annotations=[{k: v for k, v in tag.items() if k != "note"}]),
        ]
        for change in (
            dict(name="other"), dict(size=9), dict(offset=1, size=9),
            dict(kind="code"), dict(kind="memory"),
            dict(note="line\nbreak"), dict(source="observed"),
        ):
            malformed.append(dict(values, observations=[dict(first, **change)]))
        with patch.object(recover_record, "Source", side_effect=AssertionError):
            for item in malformed:
                with self.subTest(values=item):
                    raw = encode(item)
                    self.assertRaises(ValueError, recover_record.decode, raw)
                    self.assertRaises(ValueError, recover_record.load, self.side, raw, None)

    def test_verification_does_not_authenticate_labels(self):
        record = self.record()
        tag = dict(name="tag", kind="data", offset=1, size=2, links=[], note="Unverified claim")
        raw = encode(dict(record.values, annotations=[tag]))
        result = recover_record.load(self.side, raw, None).verify()
        self.assertTrue(result["verified"])
        self.assertEqual(result["binary_sha256"], record.binary.digest)
        self.assertNotEqual(result["artifact"], record.artifact)
        self.assertEqual(result["signature"], "unchecked")
        self.assertIn("untrusted", result["verification"])

    def test_load_requires_both_matching_length_and_matching_file_digest(self):
        record = self.record()
        self.path.write_bytes(b"PLAIN DATA")
        self.assertRaisesRegex(ValueError, "differs", recover_record.load,
                               self.side, record.sidecar, None)
        self.path.write_bytes(b"plain data!")
        changed = dict(record.values, sha256=hashlib.sha256(b"plain data!").hexdigest())
        self.assertRaisesRegex(ValueError, "differs", recover_record.load,
                               self.side, encode(changed), None)


class RecoveryAnnotations(TemporaryFileCase):
    def test_observed_names_are_unique_printable_and_bounded_by_utf8_bytes(self):
        labels = ["file.1", "file", "file.entry", "", "2 dots", "café", "caf!",
                  "a\x00b\u202ec", "é" * 119 + "界", "Z" * 200]
        rows = [dict(name=name, kind="data", offset=0, size=1, note="界" * 200)
                for name in labels]
        details = dict(format="Sample", architecture="test", entry=0, ranges=rows)
        with patch.object(recover_record, "_describe", return_value=(details, "structure")):
            record = self.record()
        observed = recover_record.decode(record.sidecar)["observations"]
        names = [r["name"] for r in observed]
        self.assertEqual(names[:9], [
            "file", "file.entry", "file.1", "file.1_", "file.entry.2", "label.",
            "label.2_dots", "caf_", "caf_.6",
        ])
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(len(names[-1]), 160)
        self.assertEqual((observed[1]["offset"], observed[1]["size"]), (0, 1))
        self.assertTrue(observed[7]["note"].startswith("café "))
        self.assertTrue(observed[9]["note"].startswith("a b c "))
        self.assertEqual(observed[10]["note"], "é" * 119 + " " + "界" * 80)
        for row in observed:
            self.assertRegex(row["name"], r"^[A-Za-z_][A-Za-z0-9_.:-]{0,190}$")
            self.assertTrue(row["note"].isprintable())
            self.assertLessEqual(len(row["note"].encode()), 480)
            self.assertEqual(row["links"], [])

    def test_annotation_round_trip_preserves_observations_and_project(self):
        original = self.record()
        observed = original.spec["ranges"]
        rows = [
            dict(name="group", kind="feature", links=["end", "file"], note="Résumé 東京"),
            dict(name="end", kind="function", offset=9, size=1),
            dict(name="overlap", kind="code", offset=8, size=2, source="annotation"),
        ]
        amended = original.amend(observed + rows)
        self.assertEqual(amended.info()["annotations"], 3)
        self.assertEqual(amended.info()["project"], original.info()["project"])
        self.assertNotEqual(amended.artifact, original.artifact)
        self.assertIn("Résumé 東京".encode(), amended.sidecar)
        saved = recover_record.load(self.side, amended.sidecar, None)
        self.assertEqual(saved.spec, amended.spec)
        self.assertEqual(saved.values["observations"], original.values["observations"])
        self.assertEqual(saved.values["annotations"][1], dict(rows[1], links=[], note=""))
        for row in saved.values["annotations"]:
            self.assertNotIn("source", row)
        group, end, whole = pair.context(saved, search="résumé", depth=1)["ranges"]
        self.assertNotIn("hex", group)
        self.assertEqual((end["source"], end["hex"]), ("annotation", b"a".hex()))
        self.assertEqual(whole["used_by"], ["group"])
        self.assertEqual(saved.amend(saved.spec["ranges"]).sidecar, saved.sidecar)
        self.assertEqual(saved.amend(observed).sidecar, original.sidecar)
        self.assertEqual(original.values["annotations"], [])
        self.assertEqual(self.path.read_bytes(), b"plain data")

    def test_observed_rows_cannot_be_changed_removed_reordered_or_forged(self):
        record = self.record(b"#!inert\n")
        first, second = record.spec["ranges"]
        for rows in ([], [first], [second, first], [first, dict(second, note="edited")],
                     [first, second, dict(second, name="extra")]):
            with self.subTest(rows=rows):
                self.assertRaises(ValueError, record.amend, rows)

    def test_amend_detaches_caller_links_from_the_validated_record(self):
        record = self.record()
        group = dict(name="group", kind="feature", links=["file"])
        amended = record.amend(record.spec["ranges"] + [group])
        group["links"].append("missing")
        saved = recover_record.decode(amended.sidecar)["annotations"][0]
        self.assertEqual(saved["links"], ["file"])
        self.assertEqual(amended.values["annotations"][0]["links"], saved["links"])
        self.assertEqual(amended.spec["ranges"][-1]["links"], saved["links"])

    def test_feature_cycles_need_a_path_to_file_bytes(self):
        record = self.record()
        observed = record.spec["ranges"]
        first = dict(name="first", kind="feature", links=["second"])
        second = dict(name="second", kind="feature", links=["first"])
        self.assertRaises(ValueError, record.amend, observed + [first, second])
        second["links"].append("file")
        linked = record.amend(observed + [first, second])
        self.assertEqual(recover_record.decode(linked.sidecar), linked.values)
        self.assertEqual(pair.context(linked, "first", depth=2)["total"], 3)

    def test_annotation_names_notes_links_and_spans(self):
        record = self.record()
        observed = record.spec["ranges"]
        row = dict(name="tag", kind="data", offset=0, size=1)
        feature = dict(name="group", kind="feature", links=["file"])
        for change in (
            dict(name="file"), dict(name="café"), dict(name="a" * 192),
            dict(kind="memory"), dict(kind="feature", links=["file"]),
            dict(offset=-1), dict(offset=True), dict(offset=10), dict(size=0),
            dict(size=False), dict(size=1.0), dict(offset=9, size=2), dict(size=None),
            dict(note="é" * 513), dict(note="a\0b"), dict(extra=True),
            dict(links=["tag"]), dict(links=["missing"]), dict(links=["file", "file"]),
            dict(links="file"), dict(source="observed"),
        ):
            with self.subTest(change=change):
                self.assertRaises(ValueError, record.amend, observed + [dict(row, **change)])
        for bad in ([row, row], [dict(feature, links=[])], [dict(feature, offset=0)],
                    [dict(feature, size=1)], [dict(name="tag", kind="data")]):
            self.assertRaises(ValueError, record.amend, observed + bad)
        with patch.object(recover_record, "MAX_ANNOTATIONS", 1):
            record.amend(observed + [dict(row, note="é" * 512)])
            self.assertRaises(ValueError, record.amend, observed + [row, feature])

    def test_link_limit_counts_distinct_forward_references(self):
        record = self.record()
        tags = [dict(name=f"tag{i}", kind="data", offset=0, size=1) for i in range(257)]
        links = [row["name"] for row in tags]
        group = dict(name="group", kind="feature", links=links[:256])
        rows = record.spec["ranges"] + [group] + tags
        saved = recover_record.decode(record.amend(rows).sidecar)
        self.assertEqual(saved["annotations"][0]["links"], links[:256])
        group["links"] = links
        self.assertRaises(ValueError, record.amend, rows)

    def test_observation_limit_retains_coverage_and_entry(self):
        details = dict(format="Sample", architecture=None, entry=9, ranges=[
            dict(name="label", kind="data", offset=1, size=2),
        ])
        with patch.object(recover_record, "_describe", return_value=(details, "structure")):
            with patch.object(recover_record, "MAX_OBSERVED", 3):
                self.assertEqual(self.record().values["scope"], "structure")
            with patch.object(recover_record, "MAX_OBSERVED", 2):
                values = self.record().values
                self.assertEqual(values["scope"], "limited")
                names = [r["name"] for r in values["observations"]]
                self.assertEqual(names, ["file", "file.entry"])


class RecoveryWindows(TemporaryFileCase):
    def test_companion_round_trip_uses_only_plain_sibling_names(self):
        for name, stem, suffix in (("Data", "Data", ""), ("Data.old", "Data.old", ""),
                                   ("Data.Bin", "Data", ".Bin"), ("Data.EXE", "Data", ".EXE")):
            path = self.root / name
            side = self.root / (stem + ".swt")
            self.assertEqual(recover_file.sibling(path), (side, suffix))
            self.assertEqual(recover_file.companion(side, suffix), path)
        for suffix in ("../Data", ".swt", ".exe/other", ".dat", None):
            self.assertRaises(ValueError, recover_file.companion, self.side, suffix)
        for name in ("CON.bin", "a..b", "Sample.swt", "é.bin", ".bin"):
            self.assertRaises(ValueError, recover_file.sibling, self.root / name)
        self.assertRaises(ValueError, recover_file.sibling, self.path, ".exe")

    def test_named_and_opened_file_metadata_have_separate_stable_revisions(self):
        self.path.write_bytes(b"unchanged")
        real = os.fstat
        def handle(fd, **changes):
            st = real(fd)
            fields = {key: getattr(st, key) for key in (
                "st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink"
            )}
            fields["st_mode"] ^= 0o111
            fields["st_ctime_ns"] += 100
            fields.update(changes)
            return SimpleNamespace(**fields)

        with patch.object(recover_file, "WINDOWS", True), patch.object(os, "fstat", side_effect=handle):
            src = recover_file.Source(self.path)
            src.recheck()
        for field in ("st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_mode"):
            st = self.path.lstat()
            changed = getattr(st, field) ^ 1
            with self.subTest(field=field), patch.object(
                    os, "fstat", side_effect=lambda fd: handle(fd, **{field: changed})):
                self.assertRaisesRegex(ValueError, "binary changed", src.recheck)

    def test_resident_and_paged_reads_have_the_same_window_bounds(self):
        data = bytes(range(256)) * 17
        for limit in (len(data), len(data) - 1):
            with self.subTest(limit=limit), patch.object(recover_file, "MAX_CODE", limit):
                source = self.source(data)
                self.assertEqual(source.data, data if limit == len(data) else None)
                self.assertEqual(source[3:4099], data[3:4099])
                self.assertEqual(source[-7:], data[-7:])
                self.assertEqual(source[len(data):], b"")
                for key in (0, slice(0, 4097), slice(3, 2), slice(None, None, 2)):
                    self.assertRaises(ValueError, source.__getitem__, key)

    def test_large_file_hash_paging_partial_tail_and_scan_limit(self):
        page = recover_file.PAGE
        block = bytes(range(256)) * (page // 256)
        tail = b"last page"
        digest = hashlib.sha256()
        with self.path.open("wb") as stream:
            for _ in range(pair_format.MAX_CODE // page):
                stream.write(block)
                digest.update(block)
            stream.write(tail)
            digest.update(tail)
        source = recover_file.Source(self.path)
        self.assertIsNone(source.data)
        self.assertEqual(source.digest, digest.hexdigest())
        self.assertEqual(source[-11:], block[-2:] + tail)
        with patch.object(recover_file, "MAX_SCAN", 2 * page), source.metadata() as data:
            self.assertEqual(len(data), len(source))
            self.assertEqual(data[page - 2:page + 2], b"\xfe\xff\0\x01")
            self.assertEqual(recover_file.unpack_fields(struct.Struct("<I"), data, page - 2),
                             (0x0100fffe,))
            self.assertEqual(data.find(b"\xff\0", page - 5, page + 2), page - 1)
            self.assertEqual(data.find(b"missing", 0, page), -1)
            self.assertTrue(data.startswith(b"\0\x01"))
            self.assertEqual(data[page], 0)
            self.assertRaises(recover_file.ScanLimit, data.__getitem__, 2 * page)
            self.assertRaises(IndexError, data.__getitem__, len(source))
            self.assertRaises(IndexError, data.__getitem__, -1)
            self.assertRaises(ValueError, data.__getitem__, slice(0, 4, 2))
        with source.metadata() as data:
            self.assertEqual(data[-11:], block[-2:] + tail)
            self.assertRaises(recover_file.ScanLimit, data.__getitem__, slice(0, (2 << 20) + 1))
        with patch.object(recover_file, "MAX_SCAN", 0):
            record = recover_record.create(source, ".Bin")
        self.assertEqual(record.values["scope"], "limited")
        self.assertEqual(record.values["sha256"], digest.hexdigest())
        self.assertEqual(record.values["observations"][0]["size"], len(source))
        self.assertEqual(record.code[-4:], b"page")

    def test_only_cache_misses_spend_scan_budget_and_eviction_uses_recency(self):
        with patch.multiple(recover_file, MAX_CODE=0, PAGE=4, MAX_SCAN=17 * 4):
            source = self.source(bytes(range(68)))
            with source.metadata() as data:
                self.assertEqual(data[:64], bytes(range(64)))
                self.assertEqual(data[0], 0)  # Refresh page zero in the 16-page cache.
                self.assertEqual(data[64], 64)
                self.assertEqual(data[0], 0)
                self.assertRaises(recover_file.ScanLimit, data.__getitem__, 4)
            with source.metadata() as data:
                self.assertEqual(data[4], 4)

    def test_file_offsets_above_four_gib_survive_paging_map_and_context(self):
        # Only the first and last pages exist in memory. Never hash the virtual gap.
        page = recover_file.PAGE
        base = (1 << 32) + 2 * page
        tail = b"end:DATA"

        class Pages(BytesIO):
            def seek(self, offset):
                return super().seek(page + offset - base if offset >= base else offset)

        source = self.source(b"placeholder")
        source.size = base + len(tail)
        source.data = None
        with patch.object(source, "_open", side_effect=lambda: Pages(bytes(page) + tail)):
            with source.metadata() as data:
                view = recover_file.Window(data.read, len(tail), base)
                self.assertEqual(view.find(b"DATA", 1, len(view)), 4)
                self.assertEqual(recover_file.unpack_fields(">4s", view, 4), (b"DATA",))
            record = recover_record.create(source, ".Bin")
            tag = dict(name="tail", kind="data", offset=base + 4, size=4)
            amended = record.amend(record.spec["ranges"] + [tag])
            values = recover_record.decode(amended.sidecar)
            self.assertEqual(values["size"], base + 8)
            self.assertEqual(values["annotations"][0]["offset"], base + 4)
            _, row = pair.context(amended, offset=base + 7)["ranges"]
            self.assertEqual((row["file_offset"], row["hex"]), (base + 4, b"DATA".hex()))
            self.assertRaises(ValueError, record.amend, record.spec["ranges"] + [dict(tag, size=5)])

    def test_stale_source_and_rehash_with_unchanged_metadata(self):
        with patch.object(recover_file, "MAX_CODE", 0):
            source = self.source(b"before")
        with patch.object(pair_io, "_revision", return_value=source.revision):
            self.path.write_bytes(b"change")
            self.assertRaisesRegex(ValueError, "content changed", source.recheck)
        self.path.write_bytes(b"longer content")
        self.assertRaisesRegex(ValueError, "changed", source.__getitem__, slice(0, 2))
        self.assertRaisesRegex(ValueError, "changed", recover_record.create, source, ".Bin")

    def test_cancellation_during_a_page_read_is_not_a_partial_success(self):
        with patch.object(recover_file, "MAX_CODE", 0):
            source = self.source(b"unrecognized data")
        with source.metadata() as data:
            with patch.object(source, "guard", side_effect=ValueError("cancelled")):
                self.assertRaisesRegex(ValueError, "cancelled", data.__getitem__, 0)
            self.assertEqual(data[:4], b"unre")

    def test_short_or_growing_stream_is_never_accepted(self):
        with patch.object(recover_file, "MAX_CODE", 0):
            source = self.source(b"data")
        for content, message in ((b"dat", "shortened"), (b"data!", "grew")):
            with patch.object(source, "_open", return_value=BytesIO(content)):
                self.assertRaisesRegex(ValueError, message, source.recheck)
        with patch.object(source, "_open", return_value=BytesIO(b"dat")):
            self.assertRaisesRegex(ValueError, "short file window", source.__getitem__, slice(0, 4))
        with patch.object(source, "_open", return_value=BytesIO(b"dat")), source.metadata() as data:
            self.assertRaisesRegex(ValueError, "short metadata window", data.__getitem__, 0)

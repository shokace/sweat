"""Per-session SWTR1 reuse on inert, disposable data."""

import gc
import hashlib
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import Mock, patch

from sweatkit import mcp_stdio, pair_format, pair_io, recover_file, recover_record


DATA = b"#!inert\n\0"


class RecoveryCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "Data.Bin"
        self.path.write_bytes(DATA)
        self.side = self.path.with_suffix(".swt")
        self.cache = recover_record.Cache()

    def record(self, cache=None):
        return recover_record.create(recover_file.Source(self.path), ".Bin", cache=cache)

    def annotated(self):
        record = self.record()
        group = dict(name="group", kind="feature", links=["file"], note="Café")
        return record.amend(record.spec["ranges"] + [group])

    def test_same_content_new_source_and_exact_suffix(self):
        expected = self.record()
        other = self.path.with_name("Other.Bin")
        other.write_bytes(DATA)
        with patch.object(recover_record, "_describe", wraps=recover_record._describe) as scan:
            first = self.record(self.cache)
            first.values["observations"][0]["links"].append("bad")
            first.values["annotations"].append({})
            first.spec["ranges"].clear()
            source = recover_file.Source(other)
            hit = recover_record.create(source, ".Bin", self.cache)
            self.assertIs(hit.binary, source)
            self.assertEqual(hit.sidecar, expected.sidecar)
            self.assertEqual(hit.values, expected.values)
            self.assertEqual(hit.spec, expected.spec)
            hit.values["observations"][1]["note"] = "changed"
            hit.spec["ranges"][0]["links"].append("bad")
            self.assertEqual(self.record(self.cache).values, expected.values)
            self.assertEqual(self.record(self.cache).spec, expected.spec)
            self.assertEqual(scan.call_count, 1)
            with patch.object(pair_format, "MAX_MAP", len(expected.sidecar) - 1):
                self.assertRaisesRegex(ValueError, "map too large", self.record, self.cache)
            renamed = recover_record.create(source, ".bin", self.cache)
            self.assertEqual(renamed.values["suffix"], ".bin")
            self.assertNotEqual(renamed.sidecar, expected.sidecar)
            self.assertEqual(scan.call_count, 2)
            for suffix in ([], "../Data", ".map"):
                self.assertRaises(ValueError, recover_record.create, source, suffix, self.cache)

    def test_decode_and_load_copy_nested_rows_links_and_mutable_input(self):
        expected = self.annotated()
        raw = bytearray(expected.sidecar)
        other = self.path.with_name("Other.Bin")
        other.write_bytes(DATA)
        guard = Mock()
        with patch.object(mcp_stdio, "parse_json", wraps=mcp_stdio.parse_json) as parse:
            first = recover_record.decode(raw, cache=self.cache)
            first["format"] = "edited"
            first["observations"][0]["name"] = "edited"
            first["annotations"][0]["links"].clear()
            loaded = recover_record.load(self.side, raw, None, self.cache)
            raw.clear()
            self.assertEqual(loaded.sidecar, expected.sidecar)
            self.assertEqual(loaded.values, expected.values)
            loaded.values["annotations"][0]["links"].append("bad")
            loaded.spec["ranges"][-1]["links"].clear()
            again = recover_record.load(other.with_suffix(".swt"), expected.sidecar,
                                        guard, cache=self.cache)
            self.assertIsNot(again.binary, loaded.binary)
            self.assertEqual(again.binary.path, other)
            self.assertIs(again.binary.guard, guard)
            guard.assert_called()
            self.assertEqual(again.values, expected.values)
            self.assertEqual(again.spec, expected.spec)
            self.assertEqual(parse.call_count, 1)

    def test_valid_counterfeit_observations_cannot_seed_or_replace_analysis(self):
        genuine = self.record()
        file, marker = genuine.values["observations"]
        for note in ("first claim", "second claim"):
            claims = dict(genuine.values, observations=[file, dict(marker, note=note)])
            raw = recover_record._encode(claims)
            supplied = recover_record.load(self.side, raw, None, self.cache)
            self.assertEqual(supplied.values, claims)
            observed = recover_record.create(supplied.binary, ".Bin", self.cache)
            self.assertEqual(observed.sidecar, genuine.sidecar)
            self.assertNotEqual(observed.values, supplied.values)
            self.assertEqual(recover_record.decode(raw, self.cache), claims)

    def test_warm_map_still_checks_checksum_size_and_changed_payload_before_io(self):
        raw = self.record().sidecar
        recover_record.decode(raw, self.cache)
        payload = raw[len(recover_record.MAGIC) + 32:]
        with patch.object(hashlib, "sha256", wraps=hashlib.sha256) as digest:
            recover_record.decode(raw, self.cache)
            digest.assert_called_once_with(payload)
        bad = [b"?" + raw[1:], raw.replace(b"Script", b"Edited")]
        for data in (payload + b" ", payload.replace(b'"data"', b'"code"', 1),
                     payload.replace(b'"entry":null', b'"entry":null,"entry":null')):
            bad.append(recover_record.MAGIC + hashlib.sha256(data).digest() + data)
        with patch.object(recover_record, "Source", side_effect=AssertionError):
            for item in bad:
                with self.subTest(item=item):
                    self.assertRaises(ValueError, recover_record.load, self.side,
                                      item, None, self.cache)
            with patch.object(pair_format, "MAX_MAP", len(raw) - 1):
                self.assertRaises(ValueError, recover_record.decode, raw, self.cache)

    def test_unchanged_metadata_never_replaces_content_verification(self):
        for limit in (0, len(DATA)):
            with self.subTest(limit=limit), patch.object(recover_file, "MAX_CODE", limit):
                self.path.write_bytes(DATA)
                # On Windows an open handle and lstat can report different
                # revisions. Hold both constant from the first read so that
                # only the changed bytes can trigger the expected rejection.
                revision = pair_io._revision(self.path.lstat())
                with patch.object(pair_io, "_revision", return_value=revision):
                    original = self.record(self.cache)
                    recover_record.load(self.side, original.sidecar, None, self.cache)
                    self.path.write_bytes(b"?" * len(DATA))
                    self.assertRaisesRegex(ValueError, "content changed", recover_record.create,
                                           original.binary, ".Bin", self.cache)
                    self.assertRaisesRegex(ValueError, "differs", recover_record.load,
                                           self.side, original.sidecar, None, self.cache)
                    changed = self.record(self.cache)
                    self.assertEqual(changed.values["format"], "Unknown")
                    self.assertNotEqual(changed.artifact, original.artifact)

    def test_replaced_snapshot_or_digest_cannot_poison_analysis(self):
        expected = self.record()
        other = b"?" * len(DATA)
        for field, value in (("data", other), ("digest", hashlib.sha256(other).hexdigest())):
            with self.subTest(field=field):
                self.cache.clear()
                source = recover_file.Source(self.path)
                setattr(source, field, value)
                self.assertRaisesRegex(ValueError, "content changed", recover_record.create,
                                       source, ".Bin", self.cache)
                self.assertEqual(self.record(self.cache).values, expected.values)
                self.assertRaisesRegex(ValueError, "content changed", recover_record.create,
                                       source, ".Bin", self.cache)

    def test_warm_create_and_load_honor_current_cancellation(self):
        original = self.record(self.cache)
        recover_record.decode(original.sidecar, self.cache)
        guard = Mock()
        source = recover_file.Source(self.path, guard)
        guard.side_effect = ValueError("cancelled")
        self.assertRaisesRegex(ValueError, "cancelled", recover_record.create,
                               source, ".Bin", self.cache)
        self.assertRaisesRegex(ValueError, "cancelled", recover_record.load,
                               self.side, original.sidecar, guard, self.cache)

    def test_cache_is_opt_in_session_local_and_clear_resets_both_kinds(self):
        other = recover_record.Cache()
        with patch.object(recover_record, "_describe", wraps=recover_record._describe) as scan, \
                patch.object(mcp_stdio, "parse_json", wraps=mcp_stdio.parse_json) as parse:
            for cache in (None, None, self.cache, self.cache, other):
                record = self.record(cache)
                self.assertEqual(recover_record.decode(record.sidecar, cache), record.values)
            self.assertEqual((scan.call_count, parse.call_count), (4, 4))
            self.cache.clear()
            for cache in (other, self.cache):
                record = self.record(cache)
                recover_record.decode(record.sidecar, cache)
            self.assertEqual((scan.call_count, parse.call_count), (5, 5))

    def test_least_recent_entry_evicted_across_both_kinds(self):
        raw = self.record().sidecar
        other = self.annotated().sidecar
        with patch.object(recover_record, "_CACHE_ENTRIES", 2), \
                patch.object(mcp_stdio, "parse_json", wraps=mcp_stdio.parse_json) as parse, \
                patch.object(recover_record, "_describe", wraps=recover_record._describe) as scan:
            self.record(self.cache)
            recover_record.decode(raw, self.cache)
            self.record(self.cache)  # Keep the analysis, evict the decoded map.
            recover_record.decode(other, self.cache)
            self.record(self.cache)
            recover_record.decode(raw, self.cache)
            self.assertEqual((scan.call_count, parse.call_count), (1, 3))

    def test_byte_budget_skips_oversize_and_evicts_to_fit(self):
        record = self.record()
        raw = record.sidecar
        other = recover_record._encode(dict(record.values, format="Sample"))
        large = self.annotated().sidecar
        with patch.object(recover_record, "_CACHE_BYTES", len(raw)), \
                patch.object(mcp_stdio, "parse_json", wraps=mcp_stdio.parse_json) as parse:
            for data in (raw, large, large, raw, other, raw):
                recover_record.decode(data, self.cache)
            self.assertEqual(parse.call_count, 5)

    def test_cache_does_not_keep_request_objects_alive(self):
        class TrackedPath(type(self.path)):
            pass

        class Buffer(bytearray):
            pass

        def request():
            path = TrackedPath(self.path)
            guard = Mock()
            record = recover_record.create(recover_file.Source(path, guard), ".Bin", self.cache)
            raw = Buffer(record.sidecar)
            loaded = recover_record.load(self.side, raw, guard, self.cache)
            return [weakref.ref(obj) for obj in (path, guard, record, record.binary,
                                                raw, loaded, loaded.binary)]

        refs = request()
        gc.collect()
        for ref in refs:
            self.assertIsNone(ref())

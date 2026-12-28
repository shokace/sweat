"""Reviewed SWTR1 copies of inert data in disposable workspaces."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import pair_cli, pair_io, pair_mcp, recover_file, recover_record


def digest(data):
    return hashlib.sha256(data).hexdigest()


FIRST = dict(name="label", offset=0, expect="6162", hex="6364")


class PatchCopy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)
        self.meta = self.root / "Source.swt"
        self.fresh = self.root / "Fresh.swt"

    def mapped(self, data=b"abcdefgh", suffix=".bin"):
        self.source = self.meta.with_suffix(suffix)
        self.output = self.fresh.with_suffix(suffix)
        self.source.write_bytes(data)
        record = recover_record.create(recover_file.Source(self.source), suffix)
        self.meta.write_bytes(record.sidecar)
        self.base = digest(record.sidecar)
        self.before = self.originals()

    def originals(self):
        return [(pair_io._revision(p.stat()), digest(p.read_bytes()))
                for p in (self.source, self.meta)]

    def assert_files(self, *extra):
        self.assertEqual(set(self.root.iterdir()), {self.source, self.meta, *extra})
        self.assertEqual(self.originals(), self.before)

    def request(self, changes):
        return dict(file=self.fresh.name, ops=[["patch_copy", self.meta.name, self.base, changes]])

    def execute(self, args, **options):
        return self.api.call("execute", {**args, **options})

    def test_review_save_and_read_binary_data_with_original_suffix(self):
        self.mapped(b"ab\0\xff-note!", ".ExE")
        args = self.request([FIRST, dict(name="tag", offset=2, expect="00FF", hex="0080"),
                             dict(name="tail", offset=9, expect="21", hex="00")])
        expected = b"cd\0\x80-note\0"
        with pair_mcp.API(self.root) as reader:
            preview = reader.call("execute", args)
            self.assertEqual(preview, self.execute(args))
            self.assertEqual(preview["status"], "preview")
            self.assertEqual(preview["binary_sha256"], digest(expected))
            self.assertEqual(preview["result"]["source_artifact"], self.base)
            self.assertEqual(preview["result"]["source_sha256"], digest(self.source.read_bytes()))
            self.assertEqual(preview["result"]["binary"], self.output.name)
            self.assertEqual(preview["result"]["changed_bytes"], 4)
            self.assertIs(preview["result"]["executed"], False)
            reviewed = preview["preview"]
            self.assertRaises(ValueError, reader.call, "execute", dict(args, commit=reviewed))
        self.assert_files()
        saved = self.execute(args, commit=reviewed)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(saved["artifact"], reviewed)
        self.assertEqual(saved["binary_sha256"], digest(expected))
        self.assertIs(saved["result"]["executed"], False)
        self.assertEqual(self.output.read_bytes(), expected)
        self.assertEqual(digest(self.fresh.read_bytes()), reviewed)
        values = recover_record.decode(self.fresh.read_bytes())
        self.assertEqual(values["suffix"], ".ExE")
        self.assertEqual(values["annotations"], preview["result"]["labels"])
        self.assertEqual(values["annotations"], saved["result"]["labels"])
        self.assertEqual([(r["name"], r["offset"], r["size"]) for r in values["annotations"]],
                         [("label", 0, 2), ("tag", 2, 2), ("tail", 9, 1)])
        verified = self.execute(dict(file=self.fresh.name, ops=[["verify"]]))["result"]
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["binary_sha256"], digest(expected))
        self.assertEqual(verified["artifact"], reviewed)
        command = pair_cli.parser().parse_args(
            ["read", str(self.fresh), "--file-offset", "1", "--size", "4"])
        window = pair_cli.execute(command)
        self.assertEqual(window["artifact"], reviewed)
        self.assertEqual(window["file_offset"], 1)
        self.assertEqual(window["hex"], expected[1:5].hex())
        self.assert_files(self.output, self.fresh)

    def test_review_binds_names_and_segmentation_even_with_identical_output(self):
        self.mapped()
        combined = self.execute(self.request([FIRST]))
        renamed = self.request([dict(FIRST, name="different")])
        split = self.request([dict(name="left", offset=0, expect="61", hex="63"),
                              dict(name="right", offset=1, expect="62", hex="64")])
        for args in (renamed, split):
            other = self.execute(args)
            self.assertEqual(other["binary_sha256"], combined["binary_sha256"])
            self.assertNotEqual(other["preview"], combined["preview"])
            self.assertRaises(ValueError, self.execute, args, commit=combined["preview"])
        changed = self.request([dict(FIRST, hex="6566")])
        self.assertRaises(ValueError, self.execute, changed, commit=combined["preview"])
        self.assert_files()

    def test_new_observations_are_derived_from_the_changed_file(self):
        # A NUL in this marker rules out an actual interpreter path.
        self.mapped(b"#!\0\nnotes", "")
        self.assertEqual(recover_record.decode(self.meta.read_bytes())["format"], "Script")
        args = self.request([dict(name="prefix", offset=0, expect="2321", hex="0000")])
        self.execute(args, commit=self.execute(args)["preview"])
        self.assertEqual(self.output.read_bytes(), b"\0\0\0\nnotes")
        values = recover_record.decode(self.fresh.read_bytes())
        self.assertEqual(values["format"], "Unknown")
        self.assertEqual(values["scope"], "opaque")
        self.assertEqual([row["name"] for row in values["observations"]], ["file"])
        self.assertEqual([row["name"] for row in values["annotations"]], ["prefix"])
        self.assert_files(self.output, self.fresh)

    def test_map_only_amendment_invalidates_both_reviews(self):
        self.mapped()
        old = self.request([FIRST])
        review = self.execute(old)
        note = dict(name="unaffected", kind="data", offset=5, size=2, note="Original note")
        amended = self.execute(dict(file=self.meta.name, ops=[["map", [note]]]), commit=self.base)
        self.assertEqual(self.originals()[0], self.before[0])
        self.assertNotEqual(amended["artifact"], self.base)
        self.before = self.originals()
        self.assertRaises(ValueError, self.execute, old)
        self.assertRaises(ValueError, self.execute, old, commit=review["preview"])
        self.base = amended["artifact"]
        updated = self.request([FIRST])
        fresh = self.execute(updated)
        self.assertEqual(fresh["binary_sha256"], review["binary_sha256"])
        self.assertNotEqual(fresh["preview"], review["preview"])
        self.assertRaises(ValueError, self.execute, updated, commit=review["preview"])
        self.assert_files()
        self.execute(updated, commit=fresh["preview"])
        labels = recover_record.decode(self.fresh.read_bytes())["annotations"]
        self.assertEqual(labels, fresh["result"]["labels"])
        self.assertEqual([row["name"] for row in labels], ["label"])
        self.assertIn(self.base, labels[0]["note"])
        self.assert_files(self.output, self.fresh)

    def test_stale_companion_outside_expected_range_blocks_preview_and_save(self):
        self.mapped()
        args = self.request([FIRST])
        reviewed = self.execute(args)["preview"]
        self.source.write_bytes(b"abcdefg!")
        self.before = self.originals()
        self.assertRaises(ValueError, self.execute, args)
        self.assertRaises(ValueError, self.execute, args, commit=reviewed)
        self.assert_files()

    def test_only_one_operation_and_no_draft_or_unreviewed_write(self):
        self.mapped()
        args = self.request([FIRST])
        step, = args["ops"]
        preview = self.execute(args)
        self.assertRaises(ValueError, self.execute, dict(ops=[step]))
        for options in (
            dict(file="Source.swt"), dict(file="../Fresh.swt"), dict(stage=True),
            dict(ops=[step, ["files"]]), dict(ops=[["files"], step]),
            dict(ops=[["patch_copy", "../Source.swt", self.base, [FIRST]]]),
            dict(ops=[["patch_copy", self.meta.name, "0" * 64, [FIRST]]]),
            dict(commit="new"), dict(commit=self.base), dict(commit=preview["binary_sha256"]),
            dict(commit=preview["preview"], ops=[dict(call="patch_copy", args=step[1:],
                                                     pick=["missing"])]),
        ):
            with self.subTest(options=options):
                self.assertRaises(ValueError, self.execute, args, **options)
        with patch.object(pair_mcp, "MAX_RESULT", 32):
            self.assertRaises(ValueError, self.execute, args, commit=preview["preview"])
        # Use a real, empty draft for the same destination so the transaction
        # cannot reject the request just because the token is unknown.
        begin = dict(file=self.fresh.name, ops=[["begin", dict(target="linux-x86_64")]])
        token = self.execute(begin, stage=True)["draft"]
        self.assertRaises(ValueError, self.execute, args, draft=token)
        self.assertRaises(ValueError, self.execute, args, draft=token, commit=preview["preview"])
        self.execute(dict(file=self.fresh.name, ops=[["discard"]], draft=token))
        self.assertFalse(self.api.drafts)
        self.assert_files()

    def test_existing_companion_or_map_wins_even_after_preview(self):
        self.mapped()
        args = self.request([FIRST])
        reviewed = self.execute(args)["preview"]
        for path in (self.output, self.fresh):
            with self.subTest(path=path.name):
                path.write_bytes(b"already here")
                before = pair_io._revision(path.stat())
                self.assertRaises(ValueError, self.execute, args)
                self.assertRaises(ValueError, self.execute, args, commit=reviewed)
                self.assertEqual(path.read_bytes(), b"already here")
                self.assertEqual(pair_io._revision(path.stat()), before)
                self.assert_files(path)
                path.unlink()

    def test_failure_installing_map_rolls_back_installed_companion(self):
        self.mapped()
        args = self.request([FIRST])
        reviewed = self.execute(args)["preview"]
        install = pair_io._Publication.install
        attempts = []

        def compete_for_map(tx, dest, original):
            attempts.append(dest)
            if dest == self.fresh:
                self.assertEqual(self.output.read_bytes(), b"cdcdefgh")
                # Let the real second install encounter a concurrent creation.
                dest.write_bytes(b"other writer")
            return install(tx, dest, original)

        with patch.object(pair_io._Publication, "install", compete_for_map):
            self.assertRaises(ValueError, self.execute, args, commit=reviewed)
        self.assertEqual(attempts, [self.output, self.fresh])
        self.assertEqual(self.fresh.read_bytes(), b"other writer")
        self.assert_files(self.fresh)
        self.fresh.unlink()
        self.assert_files()
        self.assertEqual(self.execute(args, commit=reviewed)["artifact"], reviewed)
        self.assert_files(self.output, self.fresh)

    def test_source_map_change_after_both_installs_rolls_back_only_the_copy(self):
        self.mapped()
        args = self.request([FIRST])
        reviewed = self.execute(args)["preview"]
        original = pair_io.load(self.meta, observations=True)
        note = dict(name="added", kind="data", offset=4, size=1)
        revised = original.amend(original.spec["ranges"] + [note]).sidecar
        install = pair_io._Publication.install

        def amend_after_install(tx, dest, previous):
            install(tx, dest, previous)
            if dest == self.fresh:
                self.meta.write_bytes(revised)

        with patch.object(pair_io._Publication, "install", amend_after_install):
            self.assertRaises(ValueError, self.execute, args, commit=reviewed)
        self.assertEqual(self.meta.read_bytes(), revised)
        self.assertEqual(self.originals()[0], self.before[0])
        self.assertEqual(set(self.root.iterdir()), {self.source, self.meta})

    def test_paged_source_straddles_one_mib_and_reaches_last_byte(self):
        block = 1 << 20
        data = b"??\0\n4567" + b"01234567" * (block - 1) + b"tail!"
        self.mapped(data)
        self.assertIsNone(recover_file.Source(self.source).data)
        expected = b"#!" + data[2:block - 2] + b"6\0\xff1" + data[block + 2:-1] + b"?"
        args = self.request([
            dict(name="marker", offset=0, expect="3f3f", hex="2321"),
            dict(name="across", offset=block - 2, expect="36373031", hex="3600ff31"),
            dict(name="last", offset=len(data) - 1, expect="21", hex="3f"),
        ])
        preview = self.execute(args)
        self.assertEqual(preview["binary_sha256"], digest(expected))
        self.assertEqual(preview["result"]["changed_bytes"], 5)
        self.assert_files()
        self.execute(args, commit=preview["preview"])
        self.assertEqual(digest(self.output.read_bytes()), digest(expected))
        self.assertEqual(self.output.stat().st_size, len(data))
        values = recover_record.decode(self.fresh.read_bytes())
        self.assertEqual(values["format"], "Script")
        self.assertEqual([row["name"] for row in values["observations"]],
                         ["file", "script.shebang"])
        self.assert_files(self.output, self.fresh)

    def test_limits_count_guarded_width_even_when_only_one_byte_changes(self):
        self.mapped(b"a" * 32769)

        def span(offset, width):
            return dict(name=f"part{offset}", offset=offset, expect="61" * width,
                        hex="62" + "61" * (width - 1))

        full = [span(i * 4096, 4096) for i in range(8)]
        sixteen = [span(i * 2048, 2048) for i in range(16)]
        for changes in (full, sixteen):
            preview = self.execute(self.request(changes))
            self.assertEqual(preview["result"]["changed_bytes"], len(changes))
        for changes in ([span(0, 4097)], full + [span(32768, 1)], [span(i, 1) for i in range(17)]):
            with self.subTest(count=len(changes)):
                self.assertRaises(ValueError, self.execute, self.request(changes))
        self.assert_files()

    def test_invalid_literal_guards_shapes_names_and_order(self):
        self.mapped()
        later = dict(name="later", offset=2, expect="6364", hex="0001")
        overlap = dict(name="overlap", offset=1, expect="6263", hex="0001")
        for changes in (
            None, [], FIRST, [None], [dict(FIRST, extra=1)], [dict(FIRST, name="file")],
            [dict(FIRST, name="bad name")], [FIRST, dict(later, name=FIRST["name"])],
            [later, FIRST], [FIRST, overlap], [FIRST, dict(later, expect="6365")],
            [dict(FIRST, offset=False)],
            [dict(FIRST, offset=0.0)], [dict(FIRST, offset=-1)],
            [dict(FIRST, offset=7, expect="6800")], [dict(FIRST, expect="6163")],
            [dict(FIRST, expect="", hex="")], [dict(FIRST, hex="63")],
            [dict(FIRST, hex="6162")], [FIRST, dict(later, hex=later["expect"])],
        ):
            with self.subTest(changes=changes):
                self.assertRaises(ValueError, self.execute, self.request(changes))
        for key in FIRST:
            missing = {k: v for k, v in FIRST.items() if k != key}
            with self.subTest(missing=key):
                self.assertRaises(ValueError, self.execute, self.request([missing]))
        for key in ("expect", "hex"):
            raw = FIRST[key]
            for invalid in (None, int(raw), {"$": ["read", "hex"]}, raw[:2] + " " + raw[2:],
                            raw[:-1], "6g62", "0x" + raw):
                with self.subTest(field=key, invalid=invalid):
                    change = dict(FIRST, **{key: invalid})
                    self.assertRaises(ValueError, self.execute, self.request([change]))
        self.assert_files()

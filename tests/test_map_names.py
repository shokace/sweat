"""Map names are a filesystem convention. Changing them must not change artifacts."""

import concurrent.futures
import os
import tempfile
import threading
import unittest
from pathlib import Path

from tearskit import pair, pair_cli, pair_io, pair_mcp, pair_recover, pair_workspace
from tearskit import recover_file


class MapNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.parser = pair_cli.parser()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)

    def cli(self, *args):
        return pair_cli.execute(self.parser.parse_args(list(map(str, args))))

    def execute(self, file, ops, **kw):
        return self.api.call("execute", dict(file=file, ops=ops, **kw))

    def test_cli_and_workspace_share_one_name_grammar(self):
        for ext in (".trs", ".swt"):
            for stem in ("A", "_v2", "Data.2025 12", "x" * 124):
                name = stem + ext
                self.assertEqual(pair_workspace.leaf(name), name)
                self.assertEqual(pair_io._leaf(self.root / name).name, name)
            for stem in ("", "Nul", "CoM3 .file", "a ", "a.", "x..y", "-z", "x" * 125,
                         "Sample.Trs", "Sample.SWT", "Sample.swt", "Sample.trs"):
                name = stem + ext
                with self.subTest(name=name):
                    self.assertRaises(ValueError, pair_workspace.leaf, name)
                    self.assertRaises(ValueError, pair_io._leaf, self.root / name)
            for text in ("A" + ext, "A" + ext.upper()):
                self.assertRaises(ValueError, self.cli, "identify", self.root / text)
                self.assertRaises(ValueError, self.cli, "recover", self.root / text)
                self.assertRaises(ValueError, self.api.call, "search", {"binary": text})
        for invalid in ("x", "x.TRS", "x.SWT", "x.trs.exe", "../A.trs", "sub/A.swt", None, 1):
            self.assertRaises(ValueError, pair_workspace.leaf, invalid)

    def test_rename_preserves_exact_maps_for_every_bundled_architecture(self):
        for target in pair.TARGETS:
            with self.subTest(target=target):
                p = pair.example(target)
                path = self.root / (target + ".trs")
                old = path.with_suffix(".swt")
                pair.publish(path, p, "new")
                app, _ = pair.paths(path, target, "image")
                initial = pair_io._revision(app.stat())
                for source, dest in ((path, old), (old, path)):
                    source.rename(dest)
                    self.assertEqual(pair.load(dest), p)
                    self.assertEqual(dest.read_bytes(), p.sidecar)
                    self.assertEqual(self.cli("inspect", dest)["artifact"], p.artifact)
                    self.assertEqual(self.execute(dest.name, [["info"]])["artifact"], p.artifact)
                    self.assertEqual(pair_io._revision(app.stat()), initial)

    def test_recovery_defaults_to_trs_and_legacy_option_preserves_both_digests(self):
        for i, suffix in enumerate(("", ".exe", ".bin", ".EXE", ".dat")):
            name = "File " + str(i)
            binary = self.root / (name + suffix)
            stem = name if suffix != ".dat" else name + suffix
            binary.write_bytes(b"unrecognized input")
            before = pair_io._revision(binary.stat())
            result = self.cli("recover", binary)
            self.assertEqual(result["map"], stem + ".trs")
            old = self.cli("recover", binary, "--legacy-swt")
            self.assertEqual(old["map"], stem + ".swt")
            self.assertEqual(old["preview"], result["preview"])
            self.assertEqual(old["binary_sha256"], result["binary_sha256"])
            for preview, flags in ((old, ["--legacy-swt"]), (result, [])):
                saved = self.cli("recover", binary, *flags, "--expect", preview["binary_sha256"],
                                 "--save", preview["preview"])
                self.assertEqual(saved["map"], preview["map"])
                path = self.root / saved["map"]
                self.assertEqual(self.cli("verify", path)["artifact"], result["preview"])
                self.assertRaisesRegex(ValueError, "exists", self.cli, "recover", binary)
                self.assertRaisesRegex(ValueError, "exists", self.cli, "recover", binary, "--legacy-swt")
                self.assertEqual(pair_io._revision(binary.stat()), before)
                path.unlink()

    def test_restore_backup_across_extensions_with_no_implicit_rename(self):
        for mode in ("native", "opaque"):
            app = self.root / mode
            app.write_bytes(pair.example("linux-x86_64").binary if mode == "native" else b"data")
            result = self.cli("recover", app, "--legacy-swt")
            self.cli("recover", app, "--legacy-swt", "--expect", result["binary_sha256"],
                     "--save", result["preview"])
            backup = self.root / ("Copy " + mode + ".swt")
            app.with_suffix(".swt").rename(backup)
            self.cli("recover", app, "--from-map", backup, "--expect", result["binary_sha256"],
                     "--save", result["preview"])
            self.assertEqual(backup.read_bytes(), app.with_suffix(".trs").read_bytes())
            self.assertFalse(app.with_suffix(".swt").exists())

    def test_workspace_lists_both_and_keeps_explicit_edit_destination(self):
        for name in ("New.trs", "Old.swt"):
            p = pair.example("linux-x86_64")
            pair.publish(self.root / name, p, "new")
            hit = self.api.call("search", {"file": name, "query": "combine"})
            self.assertEqual(hit["result"]["ranges"][0]["name"], "math.combine")
            staged = self.execute(name, [["patch", 266, "01", "29"]], stage=True)
            other = pair_io.other_map(self.root / name)
            self.assertRaises(ValueError, self.execute, other.name, [["info"]], draft=staged["draft"])
            saved = self.execute(name, [["verify"]], draft=staged["draft"], commit=p.artifact)
            self.assertEqual(saved["artifact"], staged["preview"])
            self.assertEqual(pair.load(self.root / name).binary[266], 0x29)
            self.assertFalse(other.exists())
        files = self.api.call("execute", {"ops": [["files"]]})["result"]
        self.assertEqual(files, ["New.trs", "Old.swt"])

    def test_mixed_copy_and_recovery_refuse_a_competing_map(self):
        app = self.root / "Example"
        app.write_bytes(b"abc")
        old = "Example.swt"
        before = self.execute(old, [["recover", app.name]])
        self.execute(old, [["recover", app.name, before["binary_sha256"]]], commit=before["preview"])
        request = [["patch_copy", old, before["preview"],
                    [dict(name="label", offset=1, expect="62", hex="65")]]]
        result = self.execute("Change.trs", request)
        alias = self.root / "Change.swt"
        alias.write_bytes(b"reserved")
        self.assertRaisesRegex(ValueError, "exists", self.execute,
                               "Change.trs", request, commit=result["preview"])
        self.assertFalse((self.root / "Change").exists())
        self.assertEqual(alias.read_bytes(), b"reserved")
        alias.unlink()
        saved = self.execute("Change.trs", request, commit=result["preview"])
        self.assertEqual(saved["result"]["map"], "Change.trs")
        self.assertEqual((self.root / "Change").read_bytes(), b"aec")
        self.assertEqual(app.read_bytes(), b"abc")
        self.assertFalse(alias.exists())

    def test_dual_maps_are_readable_but_writes_are_ambiguous(self):
        p = pair.example("linux-x86_64")
        path = self.root / "Sample.trs"
        other = path.with_suffix(".swt")
        pair.publish(path, p, "new")
        other.write_bytes(p.sidecar)
        q = pair.edit(p, [dict(offset=266, expect="01", hex="29")])
        for each in (path, other):
            self.assertEqual(pair.load(each), p)
            self.assertRaisesRegex(ValueError, "already exists", pair.publish, each, q, p.artifact)
            self.assertEqual(pair.load(each), p)

    def test_late_alias_during_publication_rolls_back_only_owned_files(self):
        p = pair.example("linux-x86_64")
        path = self.root / "Sample.trs"
        other = path.with_suffix(".swt")
        def guard():
            if path.exists():
                other.write_bytes(b"concurrent file")
        with self.assertRaisesRegex(ValueError, "already exists"):
            pair.publish(path, p, "new", guard)
        self.assertEqual(list(self.root.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b"concurrent file")

    def test_extensions_compete_for_the_original_lock(self):
        binary = self.root / "Sample"
        binary.write_bytes(b"an ordinary file")
        lock = self.root / ".Sample.swt.sweat-lock"
        proposals = [pair_recover.preview(binary, extension=ext) for ext in (".trs", ".swt")]
        lock.mkdir()
        for p in proposals:
            self.assertRaisesRegex(ValueError, "locked", p.save, p.binary_sha256, p.artifact)
        lock.rmdir()
        barrier = threading.Barrier(2)
        def save(p):
            barrier.wait(timeout=15)
            try:
                p.save(p.binary_sha256, p.artifact)
                return True
            except ValueError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(save, proposals)), 1)
        self.assertEqual(sum(p.path.exists() for p in proposals), 1)
        self.assertFalse(lock.exists())
        self.assertEqual(binary.read_bytes(), b"an ordinary file")

    @unittest.skipUnless(os.name == "posix", "POSIX symlink check")
    def test_dangling_link_on_other_suffix_is_an_occupied_slot(self):
        (self.root / "Data.swt").symlink_to(self.root / "missing")
        (self.root / "Data").write_bytes(b"file")
        self.assertRaisesRegex(ValueError, "already exists", self.cli, "recover", self.root / "Data")
        self.assertFalse((self.root / "Data.trs").exists())
        self.assertRaises(ValueError, recover_file.sibling, self.root / "Data", extension=".txt")

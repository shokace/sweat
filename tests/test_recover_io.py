"""Map-only recovery transactions on disposable, inert byte strings."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sweatkit import pair_io as io

OLD = b"reviewed description"
NEW = b"amended description"


class RecoveryPublication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "Notes.swt"
        self.lock = self.root / ".Notes.swt.sweat-lock"
        self.staged = self.lock / "map.next"
        self.backup = self.lock / "map.old"

    def test_create_guards_surround_staging_install_and_final_read(self):
        sibling = self.root / "Notes"
        sibling.write_bytes(b"unrelated")
        before = io._revision(sibling.stat())
        events = []
        read = io.read

        def observe(path, maximum):
            self.assertNotEqual(path, sibling)
            result = read(path, maximum)
            if path == self.path:
                events.append("reread")
            return result

        def guard():
            if not self.lock.exists():
                events.append("start")
            elif self.staged.exists():
                self.assertEqual(self.staged.read_bytes(), NEW)
                self.assertFalse(self.path.exists())
                events.append("staged")
            else:
                self.assertEqual(self.path.read_bytes(), NEW)
                events.append("installed")

        with patch.object(io, "read", observe):
            self.assertIsNone(io.publish_map(self.path, NEW, guard))
        self.assertEqual(events, ["start", "staged", "reread", "installed"])
        self.assertEqual(io._revision(sibling.stat()), before)
        self.assertEqual(sibling.read_bytes(), b"unrelated")
        self.assertEqual(set(self.root.iterdir()), {self.path, sibling})

    def test_plain_name_bounded_bytes_and_guard_are_required(self):
        with patch.object(io, "MAX_MAP", len(NEW)):
            for invalid in (b"", bytearray(NEW), NEW + b"!"):
                with self.assertRaises(ValueError):
                    io.publish_map(self.path, invalid, Mock())
                with self.assertRaises(ValueError):
                    io.publish_map(self.path, NEW, Mock(), previous=invalid)
            with self.assertRaises(ValueError):
                io.publish_map(self.path, NEW, None)
            with self.assertRaises(ValueError):
                io.publish_map(self.root / "a.bin", NEW, Mock())
            self.assertEqual(list(self.root.iterdir()), [])
            io.publish_map(self.path, NEW, Mock())
            self.assertEqual(self.path.read_bytes(), NEW)

    def test_existing_file_directory_and_pair_lock_are_never_replaced(self):
        self.path.write_bytes(NEW)
        with self.assertRaisesRegex(ValueError, "exists"):
            io.publish_map(self.path, NEW, Mock())
        self.assertEqual(self.path.read_bytes(), NEW)
        self.path.unlink()
        self.path.mkdir()
        with self.assertRaisesRegex(ValueError, "exists"):
            io.publish_map(self.path, NEW, Mock())
        self.path.rmdir()
        self.lock.mkdir()
        self.backup.write_bytes(OLD)
        with self.assertRaisesRegex(ValueError, "locked"):
            io.publish_map(self.path, NEW, Mock())
        self.assertEqual(self.backup.read_bytes(), OLD)
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.name == "posix", "symlinks without special permissions")
    def test_dangling_destination_and_indirect_update_are_refused(self):
        other = self.root / "other"
        self.path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "exists"):
            io.publish_map(self.path, NEW, Mock())
        self.assertTrue(self.path.is_symlink())
        self.assertFalse(other.exists())
        other.write_bytes(OLD)
        with self.assertRaisesRegex(ValueError, "single-link"):
            io.publish_map(self.path, NEW, Mock(), previous=OLD)
        self.assertEqual(other.read_bytes(), OLD)
        self.assertTrue(self.path.is_symlink())

    def test_matching_bytes_do_not_authorize_a_hard_link_to_the_sibling(self):
        sibling = self.root / "Notes"
        sibling.write_bytes(OLD)
        os.link(sibling, self.path)
        before = io._revision(sibling.stat())
        with self.assertRaisesRegex(ValueError, "single-link"):
            io.publish_map(self.path, NEW, Mock(), previous=OLD)
        self.assertEqual(io._revision(sibling.stat()), before)
        self.assertEqual(self.path.read_bytes(), OLD)
        self.assertFalse(self.lock.exists())

    def test_concurrent_creation_at_install_wins(self):
        operation = "rename" if os.name == "nt" else "link"
        install = getattr(os, operation)

        def compete(src, dest):
            dest.write_bytes(b"theirs")
            install(src, dest)

        with patch.object(os, operation, compete), self.assertRaises(FileExistsError):
            io.publish_map(self.path, NEW, Mock())
        self.assertEqual(self.path.read_bytes(), b"theirs")
        self.assertFalse(self.lock.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX non-replacing publication")
    def test_failure_detaching_the_staged_link_removes_both_names(self):
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path == self.staged and self.path.exists():
                raise OSError("detach interrupted")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupt):
            with self.assertRaisesRegex(OSError, "detach interrupted"):
                io.publish_map(self.path, NEW, Mock())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failure_during_staging_leaves_no_partial_files(self):
        for previous in (None, OLD):
            with self.subTest(previous=previous):
                if previous:
                    self.path.write_bytes(previous)
                    before = io._revision(self.path.stat())
                failures = ([None] if previous else []) + [OSError("disk full")]
                with patch.object(os, "fsync", side_effect=failures):
                    with self.assertRaisesRegex(OSError, "disk full"):
                        io.publish_map(self.path, NEW, Mock(), previous=previous)
                self.assertFalse(self.lock.exists())
                if previous:
                    self.assertEqual(io._revision(self.path.stat()), before)
                    self.assertEqual(self.path.read_bytes(), previous)
                else:
                    self.assertFalse(self.path.exists())

    def test_cancellation_at_each_gate_restores_create_and_amendment(self):
        for previous in (None, OLD):
            if previous:
                self.path.write_bytes(previous)
            for gate in (1, 2, 3):
                with self.subTest(previous=previous, gate=gate):
                    effects = [None] * (gate - 1) + [ValueError("cancel")]
                    with self.assertRaisesRegex(ValueError, "cancel"):
                        io.publish_map(
                            self.path, NEW, Mock(side_effect=effects), previous=previous
                        )
                    self.assertFalse(self.lock.exists())
                    if previous:
                        self.assertEqual(self.path.read_bytes(), previous)
                    else:
                        self.assertFalse(self.path.exists())

    def test_failed_final_reread_rolls_back_before_the_last_guard(self):
        self.path.write_bytes(OLD)
        read = io.read
        guard = Mock()
        failed = False

        def fail_once(path, maximum):
            nonlocal failed
            data = read(path, maximum)
            if path == self.path and data == NEW and not failed:
                failed = True
                raise OSError("reread failed")
            return data

        with patch.object(io, "read", fail_once):
            with self.assertRaisesRegex(OSError, "reread failed"):
                io.publish_map(self.path, NEW, guard, previous=OLD)
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(self.path.read_bytes(), OLD)
        self.assertFalse(self.lock.exists())

    def test_origin_is_copied_to_both_the_update_and_the_rollback(self):
        self.path.write_bytes(OLD)
        marked = {}

        def mark(source, *copies):
            self.assertEqual(source, self.path)
            self.assertEqual(source.read_bytes(), OLD)
            for copy in copies:
                marked[copy] = copy.stat()

        with patch.object(io, "_keep_origin", mark):
            with self.assertRaisesRegex(ValueError, "cancel"):
                guard = Mock(side_effect=[None, None, ValueError("cancel")])
                io.publish_map(self.path, NEW, guard, previous=OLD)
            self.assertTrue(os.path.samestat(self.path.stat(), marked[self.backup]))
            self.assertEqual(self.path.read_bytes(), OLD)
            marked.clear()
            self.assertIsNone(io.publish_map(self.path, NEW, Mock(), previous=OLD))
            self.assertTrue(os.path.samestat(self.path.stat(), marked[self.staged]))
            self.assertEqual(self.path.read_bytes(), NEW)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_stale_bytes_and_same_byte_replacement_at_either_gate_are_refused(self):
        self.path.write_bytes(OLD)
        with self.assertRaisesRegex(ValueError, "changed"):
            io.publish_map(self.path, NEW, Mock(), previous=b"stale")
        for during_staging in (False, True):
            replacement = self.root / "replacement"
            replacement.write_bytes(OLD)
            identity = replacement.stat()

            def guard():
                if self.staged.exists() == during_staging:
                    os.replace(replacement, self.path)

            with self.assertRaisesRegex(ValueError, "metadata changed"):
                io.publish_map(self.path, NEW, guard, previous=OLD)
            self.assertTrue(os.path.samestat(identity, self.path.stat()))
            self.assertFalse(self.lock.exists())

    def test_late_replacement_is_neither_accepted_nor_rolled_back(self):
        self.path.write_bytes(OLD)
        replacement = self.root / "replacement"
        replacement.write_bytes(NEW)
        identity = replacement.stat()

        def guard():
            if self.path.read_bytes() == NEW:
                os.replace(replacement, self.path)

        with self.assertRaisesRegex(ValueError, "another writer"):
            io.publish_map(self.path, NEW, guard, previous=OLD)
        self.assertTrue(os.path.samestat(identity, self.path.stat()))
        self.assertEqual(self.backup.read_bytes(), OLD)

    def test_changed_revision_during_cancellation_keeps_the_conflict(self):
        self.path.write_bytes(OLD)

        def guard():
            if self.path.read_bytes() == NEW:
                os.utime(self.path, (100, 100))
                raise ValueError("cancel")

        with self.assertRaisesRegex(ValueError, "another writer"):
            io.publish_map(self.path, NEW, guard, previous=OLD)
        self.assertEqual(self.path.read_bytes(), NEW)
        self.assertEqual(self.backup.read_bytes(), OLD)

    def test_replaced_staging_or_backup_is_never_installed_or_cleaned(self):
        for name in ("map.next", "map.old"):
            folder = self.root / name
            folder.mkdir()
            path = folder / self.path.name
            path.write_bytes(OLD)
            target = folder / self.lock.name / name
            other = folder / "other"
            other.write_bytes(b"theirs")

            def guard():
                if target.exists():
                    os.replace(other, target)

            with self.assertRaisesRegex(ValueError, "another writer"):
                io.publish_map(path, NEW, guard, previous=OLD)
            self.assertEqual(path.read_bytes(), OLD)
            self.assertEqual(target.read_bytes(), b"theirs")

    def test_replaced_workspace_is_never_used_or_cleaned(self):
        folder = self.root / "workspace"
        folder.mkdir()
        moved = self.root / "moved"
        path = folder / self.path.name

        def guard():
            if (folder / self.lock.name).exists():
                folder.rename(moved)
                folder.mkdir()
                path.write_bytes(b"theirs")

        with self.assertRaisesRegex(ValueError, "workspace changed"):
            io.publish_map(path, NEW, guard)
        self.assertEqual(path.read_bytes(), b"theirs")
        self.assertEqual((moved / self.lock.name / "map.next").read_bytes(), NEW)

    def test_replaced_lock_is_never_used_or_cleaned(self):
        moved = self.root / "moved"

        def guard():
            if self.staged.exists():
                self.lock.rename(moved)
                self.lock.mkdir()
                self.staged.write_bytes(b"theirs")

        with self.assertRaisesRegex(ValueError, "directory replaced"):
            io.publish_map(self.path, NEW, guard)
        self.assertEqual(self.staged.read_bytes(), b"theirs")
        self.assertEqual((moved / "map.next").read_bytes(), NEW)
        self.assertFalse(self.path.exists())

    def test_ordinary_map_edit_excludes_recovery_and_still_rolls_back(self):
        # Bypass format handling so both publishers see only inert text fixtures.
        sibling = self.root / "Notes.bin"
        sibling.write_bytes(b"unrelated")
        before = io._revision(sibling.stat())
        self.path.write_bytes(OLD)
        spec = dict(target="rv32im", kind="bare", project="notes", origin="")
        common = dict(spec=spec, binary=b"unrelated")
        old = SimpleNamespace(**common, sidecar=OLD, artifact="a" * 64)
        new = SimpleNamespace(**common, sidecar=NEW, artifact="b" * 64)
        attempts = []

        def guard():
            if self.staged.exists():
                with self.assertRaisesRegex(ValueError, "locked"):
                    io.publish_map(self.path, NEW, Mock(), previous=OLD)
                attempts.append("locked")
            elif self.path.read_bytes() == NEW:
                raise ValueError("cancel")

        with patch("sweatkit.pair.parse", return_value=new):
            with patch.object(io, "load", side_effect=[old, old, new]):
                with self.assertRaisesRegex(ValueError, "cancel"):
                    io.publish(self.path, new, old.artifact, guard)
        self.assertEqual(attempts, ["locked"])
        self.assertEqual(io._revision(sibling.stat()), before)
        self.assertEqual(self.path.read_bytes(), OLD)
        self.assertFalse(self.lock.exists())

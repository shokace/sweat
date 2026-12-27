"""Publication rollback and native runner lifetimes, using literal byte fixtures."""

import ctypes
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sweatkit import pair
from sweatkit import pair_checks as checks
from sweatkit import pair_image
from sweatkit import pair_live as live

TARGET = pair.probe()["target"]
X64 = bytes.fromhex("b82a000000c3")
ARM64 = bytes.fromhex("40058052c0035fd6")


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "Meter.swt"


class Publication(Fixture):
    def setUp(self):
        super().setUp()
        self.app = self.root / "Meter"
        self.p = pair.create(X64, {"target": "linux-x86_64"})
        self.q = pair.edit(self.p, [{"offset": 1, "expect": "2a", "hex": "2b"}])

    def cancel_after_install(self, value, commit):
        def guard():
            if self.path.exists() and pair.load(self.path).artifact == value.artifact:
                raise ValueError("late cancellation")

        with self.assertRaisesRegex(ValueError, "late cancellation"):
            pair.publish(self.path, value, commit, guard)

    def test_late_cancellation_restores_creation_edit_and_map_only(self):
        self.cancel_after_install(self.p, "new")
        self.assertEqual(list(self.root.iterdir()), [])
        pair.publish(self.path, self.p, "new")
        new_map = pair.edit(self.p, [], dict(self.p.spec, dependencies=["new"]))
        for value in (self.q, new_map):
            with self.subTest(value=value.artifact):
                self.cancel_after_install(value, self.p.artifact)
                self.assertEqual(pair.load(self.path), self.p)
                self.assertEqual(set(self.root.iterdir()), {self.path, self.app})

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_preserve_disabled_execution_on_edit_and_rollback(self):
        pair.publish(self.path, self.p, "new")
        self.app.chmod(0o600)
        self.cancel_after_install(self.q, self.p.artifact)
        self.assertFalse(self.app.stat().st_mode & stat.S_IXUSR)
        pair.publish(self.path, self.q, self.p.artifact)
        self.assertFalse(self.app.stat().st_mode & stat.S_IXUSR)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_execution_revoked_while_staging_stops_publication(self):
        pair.publish(self.path, self.p, "new")

        def revoke():
            if (self.root / ".Meter.swt.sweat-lock" / "app.next").exists():
                self.app.chmod(0o600)

        with self.assertRaisesRegex(ValueError, "metadata changed"):
            pair.publish(self.path, self.q, self.p.artifact, revoke)
        self.assertEqual(pair.load(self.path), self.p)
        self.assertFalse(self.app.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(set(self.root.iterdir()), {self.path, self.app})

    def test_map_replaced_after_staging_keeps_replacement_and_original_app(self):
        pair.publish(self.path, self.p, "new")
        installed = []

        def replace_map():
            if (self.root / ".Meter.swt.sweat-lock" / "map.next").exists():
                replacement = self.root / "Replacement"
                replacement.write_bytes(self.p.sidecar)
                installed.append(replacement.stat())
                os.replace(replacement, self.path)

        with self.assertRaisesRegex(ValueError, "metadata changed"):
            pair.publish(self.path, self.q, self.p.artifact, replace_map)
        self.assertTrue(os.path.samestat(self.path.stat(), installed[0]))
        self.assertEqual(pair.load(self.path), self.p)
        self.assertEqual(set(self.root.iterdir()), {self.path, self.app})

    @unittest.skipUnless(os.name == "posix", "POSIX non-replacing publication")
    def test_failure_removing_each_new_link_rolls_back_both(self):
        unlink = Path.unlink
        for name in ("app.next", "map.next"):
            failed = False

            def detach(path, *args, **kwargs):
                nonlocal failed
                if path.name == name and not failed:
                    failed = True
                    raise OSError("detach interrupted")
                return unlink(path, *args, **kwargs)

            with (
                self.subTest(name=name),
                patch.object(Path, "unlink", detach),
                self.assertRaisesRegex(OSError, "detach interrupted"),
            ):
                pair.publish(self.path, self.p, "new")
            self.assertEqual(list(self.root.iterdir()), [])

    def test_rollback_leaves_another_writers_byte_identical_file_in_place(self):
        def change():
            if self.path.exists():
                other = self.root / "Replacement"
                other.write_bytes(self.p.binary)
                os.replace(other, self.app)
                raise ValueError("changed")

        with self.assertRaisesRegex(ValueError, "another writer"):
            pair.publish(self.path, self.p, "new", change)
        self.assertEqual(self.app.read_bytes(), self.p.binary)
        self.assertTrue((self.root / ".Meter.swt.sweat-lock").is_dir())

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_conflicting_revocation_during_rollback_requires_recovery(self):
        pair.publish(self.path, self.p, "new")

        def revoke():
            if pair.load(self.path).artifact == self.q.artifact:
                self.app.chmod(0o600)
                raise ValueError("revoked")

        with self.assertRaisesRegex(ValueError, "another writer"):
            pair.publish(self.path, self.q, self.p.artifact, revoke)
        self.assertFalse(self.app.stat().st_mode & stat.S_IXUSR)
        lock = self.root / ".Meter.swt.sweat-lock"
        self.assertEqual((lock / "app.old").read_bytes(), self.p.binary)


class Contracts(unittest.TestCase):
    def test_canvas_bounds_and_image_arguments(self):
        canvas = SimpleNamespace(spec={"kind": "canvas"})
        for n in ("1", "100000"):
            args = ["--frame", n]
            self.assertEqual(checks._args(canvas, args), args)
        for n in ("0", "100001", "-1", "abc"):
            self.assertRaises(ValueError, checks._args, canvas, ["--frame", n])
        image = SimpleNamespace(spec={"kind": "image"})
        self.assertEqual(checks._args(image, []), [])
        for args in (["1"], ["--frame", "1"]):
            self.assertRaises(ValueError, checks._args, image, args)

    def test_windows_job_handle_lifetime(self):
        for accepted in (False, True):
            win = Mock()
            win.CreateJobObjectW.return_value = 17
            win.AssignProcessToJobObject.return_value = accepted
            proc = Mock(_handle=23)
            proc.poll.return_value = proc.returncode = 0
            with (
                self.subTest(accepted=accepted),
                patch.object(ctypes, "WinDLL", return_value=win, create=True),
            ):
                job = live._windows_job(proc)
                self.assertEqual(job is not None, accepted)
                live._stop(proc, job)
                self.assertEqual(win.TerminateJobObject.call_count, int(accepted))
                win.CloseHandle.assert_called_once()
                proc.wait.assert_called_once_with(timeout=2)


@unittest.skipUnless(TARGET in pair.TARGETS, "requires a supported desktop")
class WholeImage(Fixture):
    def test_explicit_native_checks_only_and_no_session(self):
        image = pair_image.example(TARGET)
        pair.publish(self.path, image, "new")
        report = checks.test(self.path, image.artifact)
        self.assertTrue(report["passed"], report)
        with (
            patch.object(live, "_snapshot") as copy,
            self.assertRaisesRegex(ValueError, "no live"),
        ):
            live.run(self.path, image.artifact, frames=1, headless=True)
        copy.assert_not_called()
        cases = image.spec["checks"]
        invalid = dict(cases[0], args=["1"], name="invalid")
        edited = pair.edit(image, [], dict(image.spec, checks=[*cases, invalid]))
        pair.publish(self.path, edited, image.artifact)
        with (
            patch.object(checks, "_capture") as capture,
            self.assertRaisesRegex(ValueError, "no arguments"),
        ):
            checks.test(self.path, edited.artifact)
        capture.assert_not_called()


@unittest.skipUnless(TARGET in pair.TARGETS, "requires a supported desktop")
class Native(Fixture):
    def setUp(self):
        super().setUp()
        code = ARM64 if TARGET.endswith("arm64") else X64
        cases = [
            {"name": name, "stdout_sha256": pair.sha(b"42\n")}
            for name in ("first", "second")
        ]
        self.p = pair.create(code, {"target": TARGET, "checks": cases})
        pair.publish(self.path, self.p, "new")

    def test_each_check_uses_a_fresh_copy(self):
        capture = checks._capture
        snapshots = []

        def inspect(app, *args):
            self.assertEqual(app.read_bytes(), self.p.binary)
            self.assertTrue(all(not path.exists() for path in snapshots))
            self.assertNotIn(app, snapshots)
            snapshots.append(app)
            return capture(app, *args)

        with patch.object(checks, "_capture", inspect):
            result = checks.test(self.path, self.p.artifact)
        self.assertTrue(result["passed"], result)
        self.assertEqual(len(snapshots), 2)
        self.assertTrue(all(not path.exists() for path in snapshots))

    def test_output_is_bounded_before_hashing(self):
        with (
            live.launch(self.path, self.p.artifact) as (_, app),
            self.assertRaisesRegex(ValueError, "exceeds"),
        ):
            checks._capture(app, [], 2)

    def test_retained_pipe_does_not_block_deadline_or_child_reaping(self):
        # Model a helper holding stdout open after the direct native child exits.
        create = subprocess.Popen
        for interactive in (False, True):
            entered = threading.Event()
            release = threading.Event()
            expired = threading.Event()
            closed = threading.Event()
            children = []

            def retained(*args, **kwargs):
                self.assertEqual(kwargs["start_new_session"], os.name == "posix")
                proc = create(*args, **kwargs)
                children.append(proc)
                pipe = proc.stdout

                class Held:
                    def read(self, size):
                        entered.set()
                        if not release.wait(4):
                            expired.set()
                        return b""

                    def close(self):
                        pipe.close()
                        closed.set()

                proc.stdout = Held()
                return proc

            with (
                self.subTest(interactive=interactive),
                live.launch(self.path, self.p.artifact) as (_, app),
                patch.object(live.subprocess, "Popen", retained),
                patch.object(live, "CALL_TIMEOUT", 0.3),
            ):
                try:
                    if interactive:
                        with (
                            self.assertRaisesRegex(ValueError, "responding"),
                            live._session(app) as exchange,
                        ):
                            exchange(1, 0, b"")
                    else:
                        with self.assertRaisesRegex(ValueError, "timed out"):
                            checks._capture(app, [], 1024, timeout=0.3)
                    self.assertTrue(entered.is_set())
                    self.assertFalse(expired.is_set())
                    self.assertIsNotNone(children[0].poll())
                finally:
                    release.set()
                self.assertTrue(closed.wait(2))

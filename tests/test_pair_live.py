"""Trusted native live sessions. The fixture consists of literal CPU bytes and a map."""

import contextlib
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import DEFAULT, patch

from tearskit import pair
from tearskit import pair_live as live

TARGET = pair.probe()["target"]

# One RGBA pixel. The red channel is the frame number, green is the button
# mask, and blue is a counter retained just after the pixel. Change one byte
# to increment the counter by two instead of one.
IMAGES = {
    "arm64": (
        "44104039 84040011 44100039 40000039 41040039 44080039 e003042a c0035fd6",
        5,
        "04",
        "08",
    ),
    "win64": ("4180400401 418808 41885001 410fb64004 41884002 c3", 4, "01", "02"),
    "sysv": ("80420401 40883a 40887201 0fb64204 884202 c3", 3, "01", "02"),
}
ABI = "arm64" if TARGET.endswith("arm64") else "win64" if os.name == "nt" else "sysv"
HEX, POS, OLD, NEW = IMAGES[ABI]
CODE = bytes.fromhex(HEX)
EDIT = {"offset": POS, "expect": OLD, "hex": NEW}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def windows_error(code):
    error = PermissionError("snapshot locked")
    error.winerror = code
    return error


def fixture():
    return pair.create(
        CODE,
        {
            "target": TARGET,
            "kind": "canvas",
            "width": 1,
            "height": 1,
            "span": 8,
            "title": "Live",
            "ranges": [
                {"name": "pixel", "kind": "function", "offset": 0, "size": len(CODE)},
                {"name": "pixel.counter", "kind": "memory", "offset": 4, "size": 1},
            ],
        },
    )


class Approvals(unittest.TestCase):
    def test_partial_input_multiple_lines_and_oversized_approvals(self):
        channel = live._Approvals()
        channel.fd = 42
        trusted = "c" * 64
        parts = [
            b"c" * 13,
            None,
            b"c" * 51 + b"\r\nquit\n",
            b"a" * 256,
            b"a" * 256,
            b"b\n",
            b"d" * 64,
            b"",
        ]
        with patch.object(live, "_read_ready", side_effect=parts):
            self.assertIsNone(channel.poll())
            self.assertIsNone(channel.poll())
            self.assertEqual(channel.poll(), trusted)
            self.assertEqual(channel.poll(), "quit")
            self.assertIsNone(channel.poll())
            self.assertIsNone(channel.poll())
            self.assertLessEqual(len(channel.pending), 66)
            self.assertGreater(len(channel.poll()), 64)
            self.assertIsNone(channel.poll())
            self.assertIsNone(channel.poll())
            self.assertIsNone(channel.poll())

    def test_reader_does_not_wait_for_input(self):
        r, w = os.pipe()
        try:
            self.assertIsNone(live._read_ready(r))
            os.write(w, b"quit\n")
            self.assertEqual(live._read_ready(r), b"quit\n")
        finally:
            os.close(w)
            os.close(r)

    def test_limits_before_launch(self):
        for opts in ({"frames": -1}, {"frames": True}, {"fps": 0}, {"fps": 241}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                live.run("unopened.swt", "f" * 64, **opts)

    def test_deadline_reaps_an_unresponsive_child(self):
        create = subprocess.Popen
        children = []

        def delayed(*args, **kwargs):
            child = create(
                [sys.executable, "-I", "-c", "import time; time.sleep(20)"], **kwargs
            )
            children.append(child)
            return child

        with (
            patch.object(live, "CALL_TIMEOUT", 0.3),
            patch.object(live.subprocess, "Popen", delayed),
            self.assertRaisesRegex(ValueError, "responding"),
            live._session(Path(sys.executable)) as exchange,
        ):
            exchange(1, 0, bytes(8))
        self.assertIsNotNone(children[0].poll())


@unittest.skipUnless(TARGET in pair.TARGETS, "requires a supported desktop")
class NativePreview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / "Live view.swt"
        self.p = fixture()
        pair.publish(self.path, self.p, "new")
        self.app, _ = pair.paths(self.path, TARGET, "canvas")
        self.updated = pair.edit(self.p, [EDIT])

    def preview(self):
        player = live.Preview(self.path, self.p.artifact)
        self.addCleanup(player.close)
        return player

    def test_wrong_trust_no_launch_or_copy(self):
        for invalid in ("", "new", self.p.info()["binary_sha256"], "0" * 64):
            with (
                self.subTest(invalid=invalid),
                self.assertRaisesRegex(ValueError, "reviewed|trusted"),
                live.launch(self.path, invalid),
            ):
                self.fail("untrusted launch")
        self.assertEqual(pair.load(self.path), self.p)

    def test_verify_must_attest_to_exact_trusted_bytes(self):
        for report in (
            {"verified": False, "artifact": self.p.artifact},
            {"verified": True, "artifact": self.updated.artifact},
        ):
            with (
                self.subTest(report=report),
                patch.object(pair, "verify", return_value=report),
                self.assertRaisesRegex(ValueError, "verification"),
            ):
                live.reviewed(self.path, self.p.artifact)

    def test_replacement_during_review_fails_closed(self):
        verify = pair.verify

        def replace(p):
            report = verify(p)
            pair.publish(self.path, self.updated, self.p.artifact)
            return report

        with (
            patch.object(pair, "verify", replace),
            self.assertRaisesRegex(ValueError, "changed during review"),
            live.launch(self.path, self.p.artifact),
        ):
            self.fail("program was replaced before launch")
        self.assertEqual(pair.load(self.path), self.updated)

    def test_nonlocal_and_bare_rejected(self):
        with (
            patch.object(pair, "probe", return_value={"target": "other"}),
            self.assertRaisesRegex(ValueError, "this machine"),
        ):
            live.reviewed(self.path, self.p.artifact)
        dest = self.path.with_name("device.swt")
        bare = pair.create(CODE, {"target": "aarch64", "kind": "bare"})
        pair.publish(dest, bare, "new")
        with self.assertRaisesRegex(ValueError, "desktop"):
            live.reviewed(dest, bare.artifact)

    def test_marked_download_refused_before_execution(self):
        with (
            patch.object(live, "_origin", side_effect=ValueError("marked input")),
            self.assertRaisesRegex(ValueError, "marked input"),
        ):
            live.run(self.path, self.p.artifact, frames=1, headless=True)

    @unittest.skipUnless(
        sys.platform == "darwin" or os.name == "nt", "OS download metadata"
    )
    def test_actual_download_marker(self):
        if sys.platform == "darwin":
            import ctypes as c

            put = c.CDLL(None, use_errno=True).setxattr
            value = b"0081;00000000;test;"
            self.assertEqual(
                put(
                    os.fsencode(self.app),
                    b"com.apple.quarantine",
                    value,
                    len(value),
                    0,
                    1,
                ),
                0,
            )
        else:
            Path(str(self.app) + ":Zone.Identifier").write_bytes(
                b"[ZoneTransfer]\r\nZoneId=3\r\n"
            )
        with self.assertRaisesRegex(ValueError, "quarantined|download marker"):
            live.reviewed(self.path, self.p.artifact)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_non_executable_refused(self):
        self.app.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "execute permission"):
            live.reviewed(self.path, self.p.artifact)

    def test_private_snapshot_stays_exact_during_replacement(self):
        with live.launch(self.path, self.p.artifact) as (p, snapshot):
            self.assertNotEqual(snapshot.parent, self.path.parent)
            self.assertEqual(list(snapshot.parent.iterdir()), [snapshot])
            pair.publish(self.path, self.updated, self.p.artifact)
            self.assertEqual(snapshot.read_bytes(), p.binary)
            self.assertEqual(self.app.read_bytes(), self.updated.binary)
            self.assertEqual(
                subprocess.check_output([snapshot, "--frame", "2"], timeout=10),
                b"P6\n1 1\n255\n\x02\x00\x02",
            )
        self.assertFalse(snapshot.exists())

    def test_close_retries_only_snapshot_removal_after_session_exit(self):
        with (
            patch.object(tempfile, "tempdir", str(self.path.parent)),
            patch.object(live, "_session") as session,
        ):
            player = self.preview()
        snapshot = session.call_args.args[0]
        remove = shutil.rmtree
        errors = (windows_error(code) for code in (5, 32, 33))

        def locked(directory, **kwargs):
            session.return_value.__exit__.assert_called_once()
            self.assertEqual(Path(directory).resolve(), snapshot.parent)
            error = next(errors, None)
            if error:
                raise error
            remove(directory, **kwargs)

        with (
            patch.object(shutil, "rmtree", locked),
            patch.object(live.time, "sleep") as sleep,
        ):
            player.close()
        self.assertEqual(sleep.call_count, 3)
        self.assertFalse(snapshot.parent.exists())
        self.assertEqual(pair.load(self.path), self.p)

    def test_cleanup_reports_permanent_locks_and_unrelated_errors(self):
        for error, retries in (
            (windows_error(5), 6),
            (windows_error(87), 0),
            (PermissionError("denied"), 0),
        ):
            with self.subTest(error=error, retries=retries):
                # Keep the deliberately locked snapshot under the test's own root.
                with (
                    patch.object(tempfile, "tempdir", str(self.path.parent)),
                    patch.object(shutil, "rmtree", side_effect=error) as remove,
                    patch.object(live.time, "sleep") as sleep,
                    self.assertRaises(PermissionError) as caught,
                    live._snapshot(self.p, self.app, self.path),
                ):
                    pass
                self.assertIs(caught.exception, error)
                self.assertEqual(remove.call_count, retries + 1)
                self.assertEqual(sleep.call_count, retries)
                self.assertLessEqual(sum(c.args[0] for c in sleep.call_args_list), 1)

    def test_snapshot_keeps_body_exception_after_cleanup_retry(self):
        failure = windows_error(5)
        with (
            patch.object(tempfile, "tempdir", str(self.path.parent)),
            patch.object(
                shutil,
                "rmtree",
                wraps=shutil.rmtree,
                side_effect=[windows_error(32), DEFAULT],
            ),
            patch.object(live.time, "sleep") as sleep,
            self.assertRaises(PermissionError) as caught,
            live._snapshot(self.p, self.app, self.path) as app,
        ):
            raise failure
        self.assertIs(caught.exception, failure)
        sleep.assert_called_once()
        self.assertFalse(app.parent.exists())

    def test_approval_is_per_revision_and_state_continues(self):
        player = self.preview()
        player.tick(7)
        self.assertEqual(player.state, bytes([1, 7, 1, 0, 1, 0, 0, 0]))
        pair.publish(self.path, self.updated, self.p.artifact)
        player.tick(8)
        self.assertEqual(player.value, 2)
        self.assertEqual(player.active, self.p)
        with contextlib.redirect_stderr(io.StringIO()):
            player.tick(9, self.p.artifact)
            self.assertEqual(player.value, 3)
            self.assertEqual(player.rejected, 1)
            player.tick(10, self.updated.artifact)
        self.assertEqual(player.state, bytes([4, 10, 5, 0, 5, 0, 0, 0]))
        self.assertEqual(player.value, 5)
        self.assertEqual(player.active, self.updated)
        self.assertEqual(player.swaps, 1)
        self.assertEqual(player.result()["rgb_sha256"], digest(bytes([4, 10, 5])))
        self.assertEqual(pair.load(self.path), self.updated)

    def test_invalid_reload_leaves_previous_process_in_place(self):
        player = self.preview()
        previous = player._call
        incompatible = deepcopy(self.updated.spec)
        incompatible["ranges"][1]["offset"] = 5
        pending = pair.edit(self.updated, [], spec=incompatible)
        pair.publish(self.path, pending, self.p.artifact)
        with contextlib.redirect_stderr(io.StringIO()):
            player.tick(approval=pending.artifact)
            self.path.write_bytes(b"partial")
            player.tick(approval=pending.artifact)
            player.tick(approval="not an artifact")
        self.assertIs(previous, player._call)
        self.assertEqual(player.active, self.p)
        self.assertEqual((player.swaps, player.rejected, player.value), (0, 3, 3))

    def test_failed_first_reply_preserves_old_buffer(self):
        player = self.preview()
        player.tick()
        pair.publish(self.path, self.updated, self.p.artifact)

        @contextlib.contextmanager
        def failed_candidate(app):
            def fail(*args):
                raise ValueError("invalid native reply")

            yield fail

        with (
            patch.object(live, "_session", failed_candidate),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            player.tick(approval=self.updated.artifact)
        self.assertEqual(player.active, self.p)
        self.assertEqual((player.swaps, player.rejected, player.value), (0, 1, 2))

    def test_description_change_does_not_restart_the_processor(self):
        player = self.preview()
        previous = player._call
        spec = deepcopy(self.p.spec)
        spec["ranges"][0]["note"] = "One pixel."
        update = pair.edit(self.p, [], spec=spec)
        pair.publish(self.path, update, self.p.artifact)
        with contextlib.redirect_stderr(io.StringIO()):
            player.tick(approval=update.artifact)
        self.assertIs(previous, player._call)
        self.assertEqual(player.active, update)
        self.assertEqual((player.value, player.swaps), (1, 0))

    def test_deterministic_headless_frame(self):
        with patch.object(live._Approvals, "poll", return_value=None):
            result = live.run(
                self.path, self.p.artifact, frames=3, fps=240, headless=True
            )
        self.assertEqual(result["artifact"], self.p.artifact)
        self.assertEqual((result["frames"], result["value"]), (3, 3))
        self.assertEqual(result["rgb_sha256"], digest(bytes([3, 0, 3])))
        self.assertEqual(
            result["state_sha256"], digest(bytes([3, 0, 3, 0, 3, 0, 0, 0]))
        )

    def test_console_target_and_explicit_quit(self):
        path = self.path.with_name("Counter.swt")
        p = pair.create(CODE, {"target": TARGET, "span": 8})
        pair.publish(path, p, "new")
        with patch.object(live._Approvals, "poll", side_effect=[None, "quit"]):
            result = live.run(path, p.artifact, fps=240)
        self.assertEqual((result["frames"], result["value"]), (1, 1))
        self.assertNotIn("rgb_sha256", result)

    @unittest.skipUnless(
        os.environ.get("TEARS_WINDOW_TEST") == "1", "requires a Tk desktop"
    )
    def test_window_closes_after_last_frame(self):
        result = live.run(self.path, self.p.artifact, frames=3, fps=60)
        self.assertEqual((result["frames"], result["value"]), (3, 3))


if __name__ == "__main__":
    unittest.main()

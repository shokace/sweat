"""Offline release lifecycle. Real desktop smoke checks run on the kit archive."""

import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import web_release
from tearskit import updates as up


def fixture(version, extra=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("tears", version)
        archive.writestr("skills/tears/SKILL.md", b"skill")
        archive.writestr("LICENSE", b"license")
        archive.writestr("NOTICE", b"notice")
        if extra is not None:
            archive.writestr(extra, b"extra")
    data = stream.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    return {
        "schema": up.SCHEMA,
        "version": version,
        "size": len(data),
        "sha256": digest,
        "archive": "tears-" + digest[:16] + ".zip",
    }, data


class TestPackaging(unittest.TestCase):
    def test_kit_contains_exact_unmodified_editor_files(self):
        data = web_release.files()
        self.assertEqual(up.BASE, "https://tears-lang.org/downloads/")
        self.assertEqual(up.SCHEMA, "tears.release.v1")
        self.assertIn("tears", data)
        self.assertIn("tearskit/updates.py", data)
        self.assertIn("skills/tears/SKILL.md", data)
        self.assertIn("packs/hosts-v1.zip", data)
        for file in web_release.PYTHON:
            self.assertEqual(data[file], web_release.relative(file).read_bytes())
        self.assertFalse(any(f.endswith((".pyc", ".trs", ".swt", ".exe")) for f in data))
        self.assertFalse(any(f.startswith(("cp3", "compat/")) for f in data))


class TestUpdates(unittest.TestCase):
    def setUp(self):
        suite = tempfile.TemporaryDirectory()
        self.addCleanup(suite.cleanup)
        self.work = Path(suite.name).resolve()
        self.prefix = self.work / "private kit"
        self.root = self.prefix / "share" / "tears"
        self.cli = up.launcher(self.prefix)
        self.v1, self.z1 = fixture("0.9.9")
        self.v2, self.z2 = fixture("0.10.0")
        self.archive = self.work / "offline.zip"
        self.archive.write_bytes(self.z1)
        self.downloads = {"latest.json": json.dumps(self.v2).encode(), self.v2["archive"]: self.z2}
        fetch = patch.object(up, "fetch", side_effect=lambda name, _: self.downloads[name])
        test = patch.object(up, "test", side_effect=self.self_test)
        self.fetch = fetch.start()
        self.test = test.start()
        self.addCleanup(fetch.stop)
        self.addCleanup(test.stop)

    def self_test(self, folder, version):
        self.assertEqual((folder / "tears").read_bytes(), version.encode())
        self.assertFalse((folder / "not-installed").exists())

    def current(self):
        return self.root / up.state(self.root)["current"]["folder"]

    def first(self):
        self.assertEqual(up.install(self.prefix, self.v1, self.archive)["status"], "installed")
        self.fetch.assert_not_called()
        return self.current()

    def upgrade(self):
        first = self.first()
        up.update(first, "0.9.9")
        return first, self.current()

    def test_explicit_update_stable_config_and_offline_rollback(self):
        first = self.first()
        pointer = self.root / "current.json"
        previous = pointer.read_bytes()
        launcher = self.cli.read_bytes()
        entry = str(self.root / "launch.py")
        self.assertEqual(up.stable_entry(first / "tears"), entry)
        self.assertEqual(up.update(first, "0.9.9", check=True)["status"], "available")
        self.fetch.assert_called_once_with("latest.json", 4096)
        self.assertEqual(pointer.read_bytes(), previous)
        updated = up.update(first, "0.9.9", expect=self.v2["sha256"])
        second = self.current()
        self.assertEqual(updated["status"], "updated")
        self.assertNotEqual(first, second)
        self.assertEqual(up.stable_entry(second / "tears"), entry)
        self.assertEqual(self.cli.read_bytes(), launcher)
        self.assertEqual(up.update(second, "0.10.0")["status"], "current")
        self.assertEqual(self.current(), second)
        self.fetch.reset_mock()
        result = up.update(second, "0.10.0", rollback=True)
        self.assertEqual(result["status"], "rolled-back")
        self.assertEqual(first, self.current())
        self.fetch.assert_not_called()

    def test_reinstall_same_release_preserves_previous(self):
        first, second = self.upgrade()
        self.archive.write_bytes(self.z2)
        self.assertEqual(up.install(self.prefix, self.v2, self.archive)["status"], "current")
        self.assertEqual(self.current(), second)
        self.assertEqual(up.state(self.root)["previous"]["folder"], first.name)
        self.assertEqual(len(list(self.root.glob("kit-*"))), 2)

    def test_tampered_download_and_failed_native_check_leave_current(self):
        first = self.first()
        original = up.state(self.root)
        self.downloads[self.v2["archive"]] = bytes(len(self.z2))
        with self.assertRaisesRegex(ValueError, "integrity"):
            up.update(first, "0.9.9")
        self.assertEqual(self.test.call_count, 1)
        self.downloads[self.v2["archive"]] = self.z2
        self.test.side_effect = subprocess.CalledProcessError(1, ["test"])
        with self.assertRaises(subprocess.CalledProcessError):
            up.update(first, "0.9.9")
        self.assertEqual(up.state(self.root), original)
        self.assertEqual(list(self.root.glob("kit-*")), [first])

    def test_bad_path_or_symbolic_link_never_reaches_native_test(self):
        link = zipfile.ZipInfo("skills/out")
        link.external_attr = 0o120777 << 16
        for path in ["tearskit/../out", "tearskit/tool.pyc", "cp39/tears.pyc", "packs/../out", "skills/C:\\data", link]:
            release, data = fixture("1.0.0", path)
            self.archive.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "bundle path"):
                up.install(self.prefix, release, self.archive)
            self.assertFalse(self.cli.exists())
            self.assertFalse((self.root / "out").exists())
            self.test.assert_not_called()

    def test_fail_closed_on_unrelated_launcher_or_stale_session(self):
        first, second = self.upgrade()
        with self.assertRaisesRegex(ValueError, "active managed"):
            up.update(first, "0.9.9")
        self.cli.write_bytes(b"other command")
        with self.assertRaisesRegex(ValueError, "active managed"):
            up.update(second, "0.10.0", rollback=True)
        with self.assertRaisesRegex(ValueError, "different command"):
            up.install(self.prefix, self.v1, self.archive)
        self.assertEqual(self.cli.read_bytes(), b"other command")

    def test_rollback_rejects_modified_kit(self):
        first, second = self.upgrade()
        (first / "tears").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            up.update(second, "0.10.0", rollback=True)
        self.assertEqual(self.current(), second)

    def test_check_pins_and_version_reuse(self):
        first = self.first()
        with self.assertRaisesRegex(ValueError, "release changed"):
            up.update(first, "0.9.9", expect=self.v1["sha256"])
        self.downloads["latest.json"] = json.dumps({**self.v2, "version": "0.9.9"}).encode()
        with self.assertRaisesRegex(ValueError, "without a new version"):
            up.update(first, "0.9.9")
        self.assertEqual(first, self.current())
        self.assertEqual(self.test.call_count, 1)

    def test_no_automatic_downgrade_or_replacing_source_install(self):
        with self.assertRaisesRegex(ValueError, "Source installations"):
            up.update(self.work, "0.9.9")
        self.assertFalse(up.update(self.work, "0.9.9", check=True)["managed"])
        self.fetch.reset_mock()
        _, second = self.upgrade()
        with self.assertRaisesRegex(ValueError, "downgrade"):
            up.install(self.prefix, self.v1, self.archive)
        self.assertEqual(second, self.current())

    def test_rejects_invalid_manifest_fields(self):
        for bad in [
            {"schema": "future"},
            {"schema": "sweat.release.v1"},
            {"archive": "sweat-" + self.v1["sha256"][:16] + ".zip"},
            {"size": True},
            {"size": up.MAX_BYTES + 1},
            {"size": 0},
            {"version": "01.02.03"},
            {"version": "0.7"},
            {"version": "rc.0.0"},
            {"sha256": "a" * 64},
            {"archive": "../out"},
            {"url": "https://example.invalid/"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                up.manifest({**self.v1, **bad})

    def test_concurrent_switch_and_launcher_failure_preserve_state(self):
        first = self.first()
        lock = self.root / ".switch"
        lock.mkdir()
        with self.assertRaises(FileExistsError):
            up.update(first, "0.9.9")
        self.assertEqual(self.current(), first)
        lock.rmdir()
        self.cli.unlink()
        original = up.atomic

        def fail(path, *args):
            if path == self.cli:
                raise PermissionError("locked launcher")
            original(path, *args)

        with patch.object(up, "atomic", side_effect=fail), self.assertRaises(PermissionError):
            up.install(self.prefix, self.v2)
        self.assertEqual(self.current(), first)
        self.assertEqual(list(self.root.glob("kit-*")), [first])

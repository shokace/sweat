"""Use real isolated interpreters in temporary, local directories only."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import mcp_stdio
from sweatkit import pair_env as env


class Environment(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()
        self.root = self.work / "private tools"
        self.apps = self.work / "apps"
        self.apps.mkdir()
        self.home = self.work / "home"
        self.home.mkdir()
        self.settings = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_setup_is_explicit_and_reusable(self):
        self.assertEqual(env.select(), sys.executable)
        self.assertEqual(list(self.home.iterdir()), [])
        with self.assertRaises(ValueError):
            env.select(self.root)
        self.assertFalse(self.root.exists())
        first = env.setup()
        location = Path(first["environment"])
        self.assertEqual(location.parent, self.home / ".local/share/sweat/mcp")
        self.assertEqual(location.name, "pairs-py%d.%d" % sys.version_info[:2])
        self.assertTrue(first["created"] and first["isolated"])
        self.assertFalse(first["sandbox"] or first["packages"])
        self.assertEqual(env.select(), first["python"])
        self.assertEqual(env.select(direct=True), sys.executable)
        with patch.object(env._Builder, "create", side_effect=AssertionError):
            self.assertEqual(env.setup(), dict(first, created=False))
        with self.assertRaises(ValueError):
            env.select(location, True)

    def test_interpreter_has_a_private_prefix_and_no_external_packages(self):
        exe = env.setup(self.root)["python"]
        self.assertEqual(env.select(), sys.executable)
        self.assertEqual(env.select(self.root), exe)
        code = (
            "import importlib.util,json,site,sys;"
            "print(json.dumps([sys.prefix,sys.base_prefix,sys.dont_write_bytecode,"
            "site.ENABLE_USER_SITE,importlib.util.find_spec('pip') is None,sys.path]))"
        )
        output = subprocess.check_output(
            [exe, "-EB", "-s", "-c", code],
            cwd=self.apps,
            env=dict(self.settings, PYTHONPATH=str(self.home), PYTHONHOME=str(self.home)),
            timeout=30,
        )
        prefix, base, no_cache, user_site, no_pip, search = json.loads(output)
        self.assertEqual(Path(prefix), self.root)
        self.assertNotEqual(base, prefix)
        self.assertTrue(no_cache and no_pip)
        self.assertFalse(user_site)
        self.assertNotIn(str(self.home), search)
        self.assertFalse(any("site-packages" in p for p in search))
        self.assertFalse(list(self.root.rglob("*.pyc")))
        self.assertFalse(list(self.root.rglob("*ctivate*")))
        self.assertFalse((self.root / ".gitignore").exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)

    def test_unmanaged_and_empty_directories_are_left_untouched(self):
        self.root.mkdir(mode=0o700)
        for existing in [None, self.root / "pyvenv.cfg"]:
            if existing:
                existing.write_bytes(b"belongs to someone else")
            for operation in (env.setup, env.select):
                with self.assertRaises(ValueError):
                    operation(self.root)
            self.assertEqual(list(self.root.iterdir()), [existing] if existing else [])
            if existing:
                self.assertEqual(existing.read_bytes(), b"belongs to someone else")

    def test_rejects_modified_marker_configuration_or_interpreter(self):
        exe = Path(env.setup(self.root)["python"])
        for path in [self.root / env.MARK, self.root / "pyvenv.cfg", exe]:
            with self.subTest(path=path.name):
                old = path.read_bytes()
                path.write_bytes(old[:-1] + bytes([old[-1] ^ 1]))
                with self.assertRaises(ValueError):
                    env.select(self.root)
                with self.assertRaises(ValueError):
                    env.setup(self.root)
                path.write_bytes(old)
        self.assertEqual(env.select(self.root), str(exe))

    def test_rejects_unexpected_packages_or_adjacent_startup_files(self):
        exe = Path(env.setup(self.root)["python"])
        for unknown in [self.root / "lib", exe.parent / "python._pth", exe.parent / "extra.dll"]:
            unknown.touch()
            with self.assertRaises(ValueError):
                env.select(self.root)
            unknown.unlink()
        moved = self.root.with_name("another")
        self.root.rename(moved)
        with self.assertRaises(ValueError):
            env.select(moved)

    def test_cannot_follow_links_or_unexpected_files(self):
        self.root.touch()
        with self.assertRaises(ValueError):
            env.setup(self.root)
        self.root.unlink()
        with self.assertRaises(ValueError):
            env.setup(self.apps / ".." / self.root.name)
        try:
            self.root.symlink_to(self.apps, target_is_directory=True)
        except OSError as exc:
            self.skipTest("symlinks unavailable on this system: " + str(exc))
        for path in [self.root, self.root / "nested"]:
            with self.assertRaises(ValueError):
                env.setup(path)
        self.assertEqual(list(self.apps.iterdir()), [])
        self.root.unlink()
        exe = Path(env.setup(self.root)["python"])
        exe.unlink()
        exe.symlink_to(sys.executable)
        with self.assertRaises(ValueError):
            env.select(self.root)

    def test_hardlink_and_windows_redirect_checks(self):
        exe = Path(env.setup(self.root)["python"])
        os.link(exe, self.work / "other")
        with self.assertRaises(ValueError):
            env.select(self.root)
        fake = type("Junction", (), dict(
            st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
        ))
        self.assertFalse(env._plain(fake))

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_unsafe_permissions_require_an_explicit_bypass(self):
        location = Path(env.setup()["environment"])
        location.chmod(0o755)
        with self.assertRaises(ValueError):
            env.select()
        self.assertEqual(env.select(direct=True), sys.executable)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_permissive_parent_umask_still_publishes_private_files(self):
        subprocess.check_output(
            [sys.executable, "-EB", "-s", str(env.ENTRY), "mcp", "--setup", "--env", self.root],
            env=self.settings,
            cwd=self.work,
            umask=0,
            timeout=30,
        )
        self.assertEqual(env.select(self.root), str(self.root / env.PYTHON))
        for path in [self.root / env.MARK, self.root / "pyvenv.cfg"]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_failed_creation_leaves_no_managed_or_partial_target(self):
        with patch.object(env._Builder, "create", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                env.setup(self.root)
        self.assertFalse(self.root.exists())
        self.assertEqual(set(self.work.iterdir()), {self.home, self.apps})

    def test_dispatch_only_calls_this_kit_once(self):
        exe = env.setup(self.root)["python"]
        args = ["sweat.cmd", "mcp", "--root", str(self.apps), "--env", str(self.root)]
        with patch.object(subprocess, "call", return_value=7) as run:
            self.assertIsNone(env.dispatch(sys.executable, args))
            with patch.object(sys, "prefix", str(self.root)):
                self.assertIsNone(env.dispatch(exe, args))
            with patch.dict(sys._xoptions, {env.CHILD: True}):
                with self.assertRaises(ValueError):
                    env.dispatch(exe, args)
            with self.assertRaises(ValueError):
                env.dispatch(exe, ["sweat", "update"])
            with self.assertRaises(ValueError):
                env.dispatch(str(self.root / "unrelated.cmd"), args)
            run.assert_not_called()
            self.assertEqual(env.dispatch(exe, args), 7)
            run.assert_called_once_with(
                [exe, "-EB", "-s", "-X", env.CHILD, str(env.ENTRY), *args[1:]]
            )
            (self.root / env.MARK).unlink()
            with self.assertRaises(ValueError):
                env.dispatch(exe, args)
            self.assertEqual(run.call_count, 1)

    def cli(self, *args, data=b""):
        return subprocess.check_output(
            [sys.executable, "-EB", "-s", str(env.ENTRY), "mcp", *args],
            input=data,
            cwd=self.work,
            env=self.settings,
            timeout=30,
        )

    def test_real_configuration_and_stdio_match_direct_data_operations(self):
        options = ["--root", str(self.apps), "--write"]
        selected = ["--env", str(self.root)]
        receipt = json.loads(self.cli("--setup", *selected))
        self.assertEqual(receipt["python"], env.select(self.root))
        config = json.loads(self.cli(*selected, *options, "--config"))["mcpServers"]["sweat"]
        self.assertIn("--env", config["args"])
        self.assertIn(str(self.root), config["args"])
        self.assertIn("--write", config["args"])
        meta = {mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
                mcp_stdio.PREFIX + "clientCapabilities": {}}
        request = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "execute", "arguments": {"ops": [["files"]]}, "_meta": meta},
        }
        data = json.dumps(request).encode() + b"\n"
        direct = self.cli("--direct", *options, data=data)
        reply = json.loads(direct)["result"]["content"][0]["text"]
        self.assertEqual(json.loads(reply)["result"], [])
        response = subprocess.check_output(
            [config["command"], *config["args"]],
            cwd=self.work,
            input=data,
            env=self.settings,
            timeout=30,
        )
        self.assertEqual(response, direct)
        self.assertTrue(json.loads(self.cli("--setup"))["created"])
        self.assertEqual(self.cli(*options, data=data), direct)
        self.assertFalse(list(self.work.rglob("*.pyc")))


if __name__ == "__main__":
    unittest.main()

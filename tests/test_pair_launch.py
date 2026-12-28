"""CLI launch checks on inert identification bytes with execution always stubbed."""

import hashlib
import io
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from tearskit import pair_cli, pair_launch, pair_mcp, recover_record
from tearskit.recover_file import Source


# Only e_ident. There is no ELF header body, loadable segment or program.
IDENT = b"\x7fELF\x02\x01\x01" + bytes(9)
BAD = "0" * 64


class LaunchFixture(unittest.TestCase):
    def stub(self, module, name, **options):
        change = patch.object(module, name, **options)
        mock = change.start()
        self.addCleanup(change.stop)
        return mock

    def setUp(self):
        self.execute = self.stub(pair_launch, "_execute",
                                 side_effect=AssertionError("unexpected launch"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.binary = self.root / "Sample File"
        self.side = self.root / "Sample File.trs"
        self.parser = pair_cli.parser()

    def cli(self, *args):
        return pair_cli.execute(self.parser.parse_args(list(map(str, args))))


class LaunchCLI(LaunchFixture):
    def test_path_and_both_digests_are_required(self):
        for args in (["--trust", BAD, "--expect", BAD], ["Sample", "--trust", BAD],
                     ["Sample", "--expect", BAD]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    self.parser.parse_args(["launch", *args])
                self.assertEqual(error.exception.code, 2)

    def test_recovery_inspection_and_mcp_never_launch(self):
        launch = self.stub(pair_launch, "launch", side_effect=AssertionError("implicit launch"))
        self.binary.write_bytes(IDENT)
        preview = self.cli("recover", self.binary)
        artifact, digest = preview["preview"], preview["binary_sha256"]
        self.assertFalse(preview["executed"])
        saved = self.cli("recover", self.binary, "--expect", digest, "--save", artifact)
        self.assertFalse(saved["executed"])
        self.assertEqual(self.cli("inspect", self.side)["artifact"], artifact)
        self.assertFalse(self.cli("verify", self.side, "--expect", artifact)["executed"])
        self.assertEqual(self.cli("read", self.side, "--offset", 0)["hex"], IDENT.hex())
        with pair_mcp.API(self.root, write=True) as api:
            hits = api.call("search", dict(query="launch"))["matches"]
            self.assertNotIn("launch", [row["name"] for row in hits])
            result = api.call("execute", dict(file=self.side.name, ops=[["verify"]]))
            self.assertFalse(result["result"]["executed"])
            with self.assertRaisesRegex(ValueError, "unknown method"):
                api.call("execute", dict(file=self.side.name,
                                         ops=[["launch", self.binary.name, artifact, digest]]))
        launch.assert_not_called()
        self.execute.assert_not_called()

    def test_unsupported_platform_stops_before_opening_files(self):
        with patch.object(sys, "platform", "darwin"):
            with self.assertRaisesRegex(ValueError, "requires Linux"):
                self.cli("launch", self.binary, "--trust", BAD, "--expect", BAD)


@unittest.skipUnless(sys.platform == "linux" and os.execve in os.supports_fd
                     and hasattr(os, "listxattr"),
                     "requires Linux descriptor execution support")
class LinuxLaunch(LaunchFixture):
    def setUp(self):
        super().setUp()
        self.machine = self.stub(pair_launch.platform, "machine", return_value="x86_64")
        # Simulate only parser findings and permission checks. All files remain
        # non-executable. The map codec, hashing and descriptor checks are real.
        self.describe = self.stub(pair_launch.recover_elf, "describe", return_value=dict(
            format="ELF", architecture="x86_64", entry=8, ranges=[]))
        self.access = self.stub(os, "access", return_value=True)
        self.attrs = self.stub(os, "listxattr", return_value=[])
        self.review()

    def review(self, data=IDENT, **changes):
        self.binary.write_bytes(data)
        self.binary.chmod(0o600)
        record = recover_record.create(Source(self.binary), "")
        raw = recover_record._encode(dict(record.values, **changes)) if changes else record.sidecar
        self.side.write_bytes(raw)
        self.artifact = hashlib.sha256(raw).hexdigest()
        self.digest = hashlib.sha256(data).hexdigest()

    def launch(self, *args, binary=None, artifact=None, digest=None):
        return self.cli("launch", self.binary if binary is None else binary,
                        "--trust", self.artifact if artifact is None else artifact,
                        "--expect", self.digest if digest is None else digest, *args)

    def test_no_fallback_for_missing_descriptor_support_or_unknown_cpu(self):
        with patch.object(os, "supports_fd", set()):
            with self.assertRaisesRegex(ValueError, "file descriptor"):
                self.launch()
        self.machine.return_value = "riscv64"
        with self.assertRaisesRegex(ValueError, "x86-64 or ARM64"):
            self.launch()

    def test_only_the_explicit_native_sibling_is_accepted(self):
        for path in (self.side, self.binary.with_suffix(".bin"), self.binary.with_suffix(".exe")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.launch(binary=path)
        self.review(suffix=".exe")
        with self.assertRaises(ValueError):
            self.launch()
        self.review()
        other = self.root / "Other"
        other.write_bytes(IDENT)
        with patch.object(recover_record, "companion", return_value=other):
            with self.assertRaisesRegex(ValueError, "binary path"):
                self.launch()
        self.binary.unlink()
        self.binary.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "single-link"):
            self.launch()

    def test_launch_does_not_recover_a_missing_map(self):
        self.side.unlink()
        with self.assertRaises((FileNotFoundError, ValueError)):
            self.launch()
        self.assertFalse(self.side.exists())

    def test_reviewed_digests_and_current_bytes_must_all_match(self):
        for value in (BAD, ""):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "map artifact"):
                    self.launch(artifact=value)
                with self.assertRaisesRegex(ValueError, "binary SHA-256"):
                    self.launch(digest=value)
        self.binary.write_bytes(IDENT[:-1] + b"\x01")
        with self.assertRaisesRegex(ValueError, "differs from recovery map"):
            self.launch()

    def test_only_descriptive_maps_with_matching_native_entries(self):
        self.side.write_bytes(b"unrecognized map")
        with self.assertRaisesRegex(ValueError, "SWTR1"):
            self.launch(artifact=hashlib.sha256(self.side.read_bytes()).hexdigest())
        for changes in (dict(format="PE"), dict(architecture="arm64"), dict(entry=4),
                        dict(entry=None)):
            with self.subTest(changes=changes):
                self.review(**changes)  # Trust the new digest to exercise the content checks.
                with self.assertRaisesRegex(ValueError, "ELF entry"):
                    self.launch()

    def test_native_entry_must_be_recomputed_from_the_file(self):
        native = self.describe.return_value
        for finding in (None, dict(native, architecture="arm64"), dict(native, entry=None)):
            with self.subTest(finding=finding):
                self.describe.return_value = finding
                with self.assertRaisesRegex(ValueError, "native Linux ELF"):
                    self.launch()
        self.describe.side_effect = pair_launch.ScanLimit
        with self.assertRaisesRegex(ValueError, "inspection limits"):
            self.launch()

    def test_non_native_identification_cannot_be_overridden_by_the_map(self):
        for offset, byte in ((0, 0), (4, 1), (5, 2), (7, 9)):
            with self.subTest(offset=offset):
                self.review(IDENT[:offset] + bytes([byte]) + IDENT[offset + 1:])
                with self.assertRaisesRegex(ValueError, "native Linux ELF"):
                    self.launch()

    def test_permission_and_privilege_checks(self):
        self.access.return_value = False
        with self.assertRaisesRegex(ValueError, "permission"):
            self.launch()
        self.access.assert_called_once_with(self.binary, os.X_OK)
        self.access.return_value = True
        self.attrs.return_value = ["security.capability"]
        with self.assertRaisesRegex(ValueError, "privileged"):
            self.launch()
        self.attrs.return_value = []
        for bit in (stat.S_ISUID, stat.S_ISGID):
            with self.subTest(bit=bit):
                self.binary.chmod(0o600 | bit)
                if not self.binary.stat().st_mode & bit:
                    self.skipTest("filesystem drops special permission bits")
                with self.assertRaisesRegex(ValueError, "privileged"):
                    self.launch()

    def test_map_and_binary_metadata_rechecked_after_open(self):
        def change_map(fd):
            self.side.write_bytes(b"changed")
            return []

        def change_mode(fd):
            self.binary.chmod(0o400)
            return []

        self.attrs.side_effect = change_map
        with self.assertRaisesRegex(ValueError, "map changed"):
            self.launch()
        self.review()
        self.attrs.side_effect = change_mode
        with self.assertRaisesRegex(ValueError, "binary changed"):
            self.launch()
        self.execute.assert_not_called()

    def test_same_byte_replacement_after_open_is_rejected(self):
        other = self.root / "Replacement"
        other.write_bytes(IDENT)
        other.chmod(0o600)

        def replace(fd):
            other.replace(self.binary)
            return []

        self.attrs.side_effect = replace
        with self.assertRaisesRegex(ValueError, "binary changed"):
            self.launch()
        self.execute.assert_not_called()

    def test_launch_accepts_one_legacy_map_and_rejects_ambiguous_siblings(self):
        self.execute.side_effect = None
        legacy = self.side.with_suffix(".swt")
        self.side.rename(legacy)
        self.launch()
        self.execute.assert_called_once()
        self.side.write_bytes(legacy.read_bytes())
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.launch()
        self.execute.assert_called_once()

    def test_launch_rechecks_the_other_map_name_before_exec(self):
        def add_other(fd):
            self.side.with_suffix(".swt").write_bytes(self.side.read_bytes())
            return []

        self.attrs.side_effect = add_other
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.launch()
        self.execute.assert_not_called()

    def test_arm64_linux_relative_path_and_no_arguments(self):
        self.machine.return_value = "aarch64"
        self.describe.return_value["architecture"] = "arm64"
        self.review(IDENT[:7] + b"\x03" + IDENT[8:])  # Linux OS ABI
        self.execute.side_effect = None
        self.launch(binary=Path(os.path.relpath(self.binary)))
        self.execute.assert_called_once()
        fd, argv = self.execute.call_args.args
        self.attrs.assert_called_once_with(fd)
        self.assertEqual(len(argv), 1)
        self.assertTrue(Path(argv[0]).is_absolute())
        self.assertTrue(self.binary.samefile(argv[0]))

    def test_literal_arguments_reach_the_checked_descriptor(self):
        args = ["--trust=other", "two words", "", "$HOME; * | 'quoted'", "line\nbreak", "雪"]
        self.review(annotations=[dict(name="label", kind="data", offset=0, size=1,
                                      note="--arg=from-map", links=[])])

        def capture(fd, argv):
            self.assertTrue(os.path.samestat(os.fstat(fd), self.binary.stat()))
            self.assertEqual(os.read(fd, len(IDENT)), IDENT)
            self.assertEqual(argv, [str(self.binary), *args])
            self.attrs.assert_called_once_with(fd)

        self.execute.side_effect = capture
        self.launch(*("--arg=" + value for value in args))
        self.execute.assert_called_once()
        with self.assertRaises(OSError):
            os.fstat(self.execute.call_args.args[0])

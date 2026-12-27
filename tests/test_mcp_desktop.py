"""Fresh desktop images through MCP. No generated program is launched."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import code_mode as cm
from sweatkit import mcp_catalog, mcp_env, modules, native, starters


class DesktopTargets(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.hw = {"target": "macos-arm64", "ram_budget_bytes": 64 << 20}
        for context in (
            patch.dict(os.environ, SWEAT_HISTORY="off"),
            patch.object(cm.hardware, "probe", return_value=self.hw),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.api = cm.API(self.root, write=True, direct_only=True)
        self.addCleanup(self.api.close)

    def execute(self, file, ops, **options):
        return self.api.call("execute", dict(file=file, ops=ops, **options))

    def packs(self, *names):
        for name in names:
            if not (native.NATIVE_PACKS / name).is_file():
                self.skipTest(f"requires installed {name} pack")

    def test_search_describes_all_registered_outputs(self):
        for method in ("new", "adapt"):
            result = mcp_catalog.search(method)["matches"][0]
            self.assertEqual(result["name"], "sw." + method)
            for name in ("local", "portable", *modules.PLATFORMS):
                self.assertIn(name, result["description"])
            self.assertIn(".swt.exe", result["description"])

    def test_preview_each_installed_desktop_pack(self):
        for target in modules.TARGETS:
            with self.subTest(target=target):
                self.packs(target + "-0")
                ops = [["new", "sensor", 32, target], ["info"]]
                result = self.execute("preview.swt", ops)
                self.assertEqual(result["status"], "preview")
                self.assertEqual(result["result"]["target"], target)
        self.assertFalse((self.root / "preview.swt").exists())

    def test_canvas_mac_to_windows_and_linux(self):
        self.packs("macos-arm64-0-canvas", "windows-x86_64-0-canvas", "linux-x86_64-0-canvas")
        rows = [
            ["draw", "module"],
            ["draw.screen", "canvas", 1, 1, "Pixel"],
            ["draw.tint", "const", 0xFF020103],
            ["draw.frame", "fn"],
            ["draw.frame.x", "lit", "r2", 0],
            ["draw.frame.value", "lit", "r3", "draw.tint"],
            ["draw.frame.store", "put32", "r2", "r3"],
            ["draw.frame.end", "ret", "r0"],
            ["draw.check", "case", 1, 0, "00000000", 1, "030102ff"],
        ]
        program = modules.Program.new(32, "draw.frame", rows)
        # A foreign input supplies portable records. It never needs a local signature.
        original, _ = native.assemble(modules.Index(program), "macos-arm64")
        source = self.root / "pixel.swt"
        source.write_bytes(original)
        for target, name, magic in (
            ("windows-x86_64", "win.swt.exe", b"MZ"),
            ("linux-x86_64", "unix.swt", b"\x7fELF"),
        ):
            with self.subTest(target=target):
                dest = self.root / name
                ops = [["adapt", source.name, target], ["info"]]
                preview = self.execute(name, ops)
                self.assertEqual(preview["status"], "preview")
                self.assertEqual(preview["result"]["target"], target)
                self.assertFalse(dest.exists())
                saved = self.execute(name, ops + [["test"]], commit="new")
                self.assertEqual(saved["result"], {"passed": 1, "scope": "simulator"})
                raw = dest.read_bytes()
                self.assertTrue(raw.startswith(magic))
                local = native.extract(raw)
                self.assertEqual(local.target, target)
                self.assertEqual(local.p, program)
                self.assertEqual(saved["revision"], program.revision())
                self.assertEqual(native.verified(local)["artifact"], saved["artifact"])
                with self.assertRaisesRegex(ValueError, "stale artifact"):
                    self.execute(name, ops, commit="new")
                with self.assertRaisesRegex(ValueError, "foreign executable"):
                    self.execute(name, [["put", "draw.flag", "const", 1]], commit=saved["artifact"])
                self.assertEqual(dest.read_bytes(), raw)
        failed = [["adapt", source.name, "linux-x86_64"], ["set", "draw.tint", 0]]
        with self.assertRaisesRegex(ValueError, "memory mismatch"):
            self.execute("bad.swt", failed, commit="new")
        self.assertFalse((self.root / "bad.swt").exists())
        self.assertEqual(source.read_bytes(), original)

    def test_new_and_default_windows_suffixes(self):
        self.packs("windows-x86_64-0", "linux-x86_64-0")
        for i, target in enumerate(("windows-x86_64", "linux-x86_64")):
            name = f"copy{i}.swt"
            self.execute(name, [["new", "sensor", 32, target]], commit="new")
            self.assertEqual(native.extract((self.root / name).read_bytes()).target, target)
        self.hw["target"] = "windows-x86_64"
        for name in ("tool.swt", "tool.swt.exe"):
            self.execute(name, [["new", "sensor"]], commit="new")
            image = native.extract((self.root / name).read_bytes())
            self.assertEqual(image.target, "windows-x86_64")
        with self.assertRaisesRegex(ValueError, "Windows"):
            self.execute("bad.swt.exe", [["new", "sensor", 32, "linux-x86_64"]], commit="new")
        self.assertFalse((self.root / "bad.swt.exe").exists())

    def test_unavailable_or_untrusted_pack_never_publishes(self):
        target = self.root / "new.swt"
        ops = [["new", "sensor", 32, "linux-x86_64"]]
        with patch.object(native, "NATIVE_PACKS", self.root):
            with self.assertRaisesRegex(ValueError, "install the native packs"):
                self.execute(target.name, ops, commit="new")
            (self.root / "manifest.json").write_text('{"linux-x86_64-0":"bad"}')
            (self.root / "linux-x86_64-0").write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "untrusted native pack"):
                self.execute(target.name, ops, commit="new")
        self.assertFalse(target.exists())

    def test_device_grant_does_not_authorize_opaque_desktop_edits(self):
        with cm.API(self.root, write=True, direct_only=True, device="x86_64") as api:
            ops = [
                ["new", "blank", 32, "windows-x86_64"],
                ["put", "app.main.return", "native", "x86_64", "c3"],
            ]
            with self.assertRaisesRegex(ValueError, "opaque instructions"):
                api.call("execute", {"file": "bad.swt.exe", "ops": ops, "commit": "new"})
        self.assertFalse((self.root / "bad.swt.exe").exists())

    def test_mac_publication_requires_signing(self):
        self.packs("macos-arm64-0")
        self.hw["target"] = "linux-x86_64"
        ops = [["new", "sensor", 32, "macos-arm64"], ["info"]]
        with patch.object(native.sys, "platform", "linux"):
            self.assertEqual(self.execute("mac.swt", ops)["status"], "preview")
            with self.assertRaisesRegex(ValueError, "Mac to sign"):
                self.execute("mac.swt", ops, commit="new")
        self.assertFalse((self.root / "mac.swt").exists())

    def test_reject_unsupported_names(self):
        for target in ("android-arm64", "linux-x64", "windows", "../pack"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.execute("no.swt", [["new", "sensor", 32, target]], commit="new")
        self.assertFalse((self.root / "no.swt").exists())

    @unittest.skipUnless(mcp_env.ready(), "optional Monty environment")
    def test_code_mode_uses_the_same_destination_rules(self):
        self.packs("linux-x86_64-0")
        source = starters.starter("sensor")
        (self.root / "sensor.swt").write_bytes(source.portable())
        with cm.API(self.root, write=True) as api:
            response = api.call(
                "execute",
                {
                    "file": "out.swt",
                    "code": "sw.adapt('sensor.swt', target='linux-x86_64')\nsw.test()",
                    "commit": "new",
                },
            )
        self.assertEqual(response["result"]["passed"], 2)
        self.assertEqual(response["revision"], source.revision())

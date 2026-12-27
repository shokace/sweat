"""Registry and CLI checks require no device, native host pack or SDK."""

import argparse
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import images, modules, native, platforms, portable_abi, starters


def cli(*args):
    parser = argparse.ArgumentParser()
    platforms.options(parser.add_subparsers(dest="cmd", required=True))
    return platforms.execute(parser.parse_args(list(map(str, args))))


def profile(base="rv32im"):
    data = platforms.describe(base)
    return {
        "id": "custom-board",
        "base": base,
        "arch": data["arch"],
        "abi": data["abi"],
        "format": data["format"],
    }


def stream(bits=32):
    return modules.Index(
        modules.Program.new(
            bits,
            "m.run",
            [
                ["m", "module"],
                ["m.run", "fn"],
                ["m.run.done", "ret", "r0"],
                ["m.lcd", "bus", "i2c", 0x27, 100000, 0],
                ["m.make", "invoke", "m.lcd", "m.run"],
                ["m.send", "send", "m.lcd", "80"],
            ],
        )
    )


class PlatformCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.index = modules.Index(starters.starter("sensor"))
        self.file = self.directory / "meter.swt"
        self.file.write_bytes(self.index.p.portable())

    def test_complete_paged_registry(self):
        found = []
        pos = 0
        while pos is not None:
            page = cli("platforms", "--start", pos, "--limit", 7)
            found += page["platforms"]
            pos = page["next"]
        names = [row["name"] for row in found]
        self.assertEqual(names, sorted(set(names)))
        self.assertEqual(page["total"], len(names))
        self.assertTrue(set(modules.PLATFORMS) | set(portable_abi.PROFILES) <= set(names))
        self.assertEqual(sum(r["handoff"] for r in found), 45)
        for name in names:
            record = platforms.describe(name)
            self.assertTrue(record["source"].startswith("https://"))
            self.assertTrue(record["needs"])
            self.assertEqual(record["blockers"], [])
        self.assertEqual(cli("platforms", "ARM64 UEFI")["platforms"][0]["name"], "uefi-arm64")
        self.assertTrue(cli("platforms", "Raspberry Pi")["total"] >= 4)
        self.assertEqual(cli("platforms", "none-such")["platforms"], [])
        for params in (
            ("", -1, 12),
            ("", 0, 0),
            ("", 0, 65),
            ([], 0, 1),
            ("x" * 129, 0, 1),
            ("", False, 1),
        ):
            with self.assertRaises(ValueError):
                platforms.catalog(*params)

    def test_pure_fit_and_zero_install_claims(self):
        with (
            patch("builtins.open", side_effect=AssertionError),
            patch.object(Path, "open", side_effect=AssertionError),
            patch.object(native, "template", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch("subprocess.run", side_effect=AssertionError),
        ):
            for name in ("macos-arm64", "linux-arm64", "windows-x86_64", "ios-arm64", "rv32im"):
                report = platforms.fit(self.index, name)
                self.assertEqual(report["status"], "object")
                self.assertTrue(report["fits"])
                self.assertNotIn("installed", report)
                self.assertNotIn("executable", report)
                self.assertEqual(report, json.loads(json.dumps(report)))

    def test_all_object_routes_have_matching_files_and_offsets(self):
        for row in platforms.catalog(limit=64)["platforms"]:
            if not row["handoff"]:
                continue
            name = row["name"]
            with self.subTest(name=name):
                out = self.directory / name
                summary = cli("platform", name, "--file", self.file)["fit"]
                status = cli("handoff", self.file, "--platform", name, "--out", out)
                manifest = json.loads((out / "manifest.json").read_bytes())
                self.assertEqual(manifest, summary)
                self.assertEqual(manifest["revision"], self.index.p.revision())
                self.assertEqual(manifest["files"], status["files"])
                self.assertEqual(
                    {f.name for f in out.iterdir()}, set(manifest["files"]) | {"manifest.json"}
                )
                for filename, meta in manifest["files"].items():
                    contents = (out / filename).read_bytes()
                    self.assertEqual(images.digest(contents), meta["sha256"])
                    self.assertEqual(len(contents), meta["bytes"])
                portable = (out / "program.swt").read_bytes()
                self.assertEqual(portable, self.file.read_bytes())
                data = (out / manifest["object"]).read_bytes()
                mapping = json.loads((out / "map.json").read_bytes())
                text = mapping["text_offset"]
                size = mapping["text"]["bytes"]
                self.assertEqual(images.digest(data[text : text + size]), mapping["text"]["sha256"])
                self.assertEqual(mapping["functions"][self.index.p.entry][0], "sweat_entry")
                self.assertEqual(set(mapping["records"]), set(self.index.by))
                covered = list(mapping["padding"])
                for key, (offset, width, *code) in mapping["records"].items():
                    record = modules.Item.decode(portable[offset : offset + width])
                    self.assertEqual(self.index.by[key], record)
                    if code:
                        pc, count, fileoff = code
                        self.assertEqual(fileoff, text + pc if count else None)
                        if count:
                            covered.append([pc, count])
                cursor = 0
                for pc, count in sorted(covered):
                    self.assertEqual(pc, cursor)
                    cursor += count
                self.assertEqual(size, cursor)
                header = (out / "sweat.h").read_text()
                self.assertIn("uint32_t sweat_entry(", header)
                if name == "xtensa":
                    self.assertIn("__XTENSA_CALL0_ABI__", header)
                    self.assertIn("CALL0", " ".join(manifest["notes"]))
                if name == "uefi-x86_64":
                    self.assertIn("__attribute__((ms_abi))", header)

    def test_alias_is_data_only_and_inherits_exact_contract(self):
        statement = profile("ios-simulator-arm64")
        declared = platforms.describe(statement)
        self.assertTrue(declared["declared"])
        self.assertEqual(declared["platform"], 7)
        declared["words"].clear()
        base = platforms.describe(statement["base"])
        self.assertEqual(base["words"], [32, 64])
        expected = platforms.fit(self.index, statement["base"])
        self.assertEqual(platforms.fit(self.index, statement)["files"], expected["files"])
        output = self.directory / "alias"
        report = cli(
            "handoff",
            self.file,
            "--platform",
            json.dumps(statement),
            "--out",
            output,
            "--prefix",
            "meter",
        )
        self.assertTrue(report["platform"]["declared"])
        self.assertFalse(platforms.describe(statement["id"])["handoff"])
        self.assertIn(b"_meter\0", (output / "sweat.o").read_bytes())
        self.assertIn("uint32_t meter(", (output / "sweat.h").read_text())
        for patch_data in (
            {"target": "windows-x86_64"},
            {"unknown": "foo"},
            {"arch": "arm64_32"},
            {"base": "linux-i2c"},
            {"format": "elf"},
            {"abi": "cdecl"},
            {"id": "../x"},
            {"base": "unknown"},
            {"id": "ios-arm64"},
            {"id": "esp-idf-xtensa"},
            {"needs": "two\nlines"},
            {"source": "file:///tmp/other"},
            {"command": "any"},
            {"needs": "x" * 201},
            {"base": []},
        ):
            with self.subTest(change=patch_data), self.assertRaises(ValueError):
                platforms.describe(dict(statement, **patch_data))
        with self.assertRaises(ValueError):
            cli("platform", '{"id":"one","id":"two"}')

    def test_blockers_and_adapters(self):
        for name in (
            "nonexistent",
            "raspberry-pi-pico",
            "esp-idf-xtensa",
            "linux-kernel",
            "watchos-arm64_32",
        ):
            self.assertTrue(platforms.describe(name)["blockers"])
            self.assertFalse(platforms.fit(self.index, name)["fits"])
        for name in ("esp32", "esp32s3", "esp32c3"):
            candidate = platforms.fit(self.index, name)
            self.assertEqual(candidate["status"], "ram-candidate")
            self.assertIn("sweat ram", candidate["command"])
            self.assertGreater(candidate["code"]["bytes"], 0)
            result = platforms.fit(stream(), name)
            self.assertIsNone(result["fits"])
            self.assertEqual(result["status"], "needs-binding")
            self.assertEqual(result["bus"]["config"]["address"], 0x27)
            self.assertGreater(result["compute_bytes"], 0)
            self.assertFalse(platforms.fit(stream(64), name)["fits"])
        self.assertEqual(platforms.fit(stream(), "linux-i2c")["status"], "needs-binding")
        self.assertFalse(platforms.fit(stream(), "linux-spi")["fits"])
        self.assertFalse(platforms.fit(modules.Index(starters.starter("tool")), "thumbv7m")["fits"])
        self.assertIn("transport", " ".join(platforms.fit(stream(), "linux-arm64")["notes"]))

    def test_untrusted_raw_body_never_copied(self):
        raw, _ = native.assemble(self.index, "aarch64")
        self.file.write_bytes(raw[:-1] + bytes([raw[-1] ^ 255]))
        out = self.directory / "handoff"
        report = cli("handoff", self.file, "--platform", "aarch64", "--out", out)
        self.assertEqual(report["files"], platforms.fit(self.index, "aarch64")["files"])
        self.assertEqual((out / "program.swt").read_bytes(), self.index.p.portable())
        self.assertNotEqual(self.file.read_bytes(), raw)

    def test_no_overwrites_and_no_partial_package(self):
        output = self.directory / "out"
        for name, prefix in (("x86_64", "../prefix"), ("unknown", "entry"), ("esp32", "entry")):
            with self.assertRaises(ValueError):
                cli("handoff", self.file, "--platform", name, "--prefix", prefix, "--out", output)
            self.assertFalse(output.exists())
        original = Path.open

        def fail(path, *args, **kwargs):
            if path.name == "map.json":
                raise OSError("test interruption")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail), self.assertRaises(OSError):
            cli("handoff", self.file, "--platform", "macos-arm64", "--out", output)
        self.assertFalse(output.exists())
        output.mkdir()
        (output / "original").write_text("unchanged")
        with self.assertRaises(ValueError):
            cli("handoff", self.file, "--platform", "macos-arm64", "--out", output)
        self.assertEqual((output / "original").read_text(), "unchanged")

    @unittest.skipUnless(shutil.which("riscv32-esp-elf-gcc"), "optional Espressif GCC")
    def test_esp32c3_links_with_vendor_toolchain(self):
        output = self.directory / "c3"
        cli("handoff", self.file, "--platform", "esp-idf-rv32im", "--out", output)
        (output / "caller.c").write_text(
            '#include "sweat.h"\nuint32_t start(uint32_t a, uint32_t b, volatile uint8_t *mem, '
            "uint32_t n) { return sweat_entry(0, 0, mem, n); }\n"
        )
        subprocess.run(
            [
                "riscv32-esp-elf-gcc",
                "-nostdlib",
                "-ffreestanding",
                "-O2",
                "-march=rv32imc_zicsr_zifencei",
                "-mabi=ilp32",
                "-Wl,-Ttext=0x40380000,-e,start",
                "-o",
                "caller.elf",
                "caller.c",
                "sweat.o",
            ],
            check=True,
            cwd=output,
            timeout=30,
        )
        mapping = json.loads((output / "map.json").read_bytes())
        offset = mapping["text_offset"]
        length = mapping["text"]["bytes"]
        self.assertIn(
            (output / "sweat.o").read_bytes()[offset : offset + length],
            (output / "caller.elf").read_bytes(),
        )

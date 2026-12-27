"""Exercise the same pinned, read-only SVD adapter used by CLI and Code Mode."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import register_maps, svd
from sweatkit.code_mode import MAX_RETURN, clean


def source(*, unit=8, vendor="Lab", extra="", effect="", bits=32):
    return f"""<device>
      <vendor>{vendor}</vendor><name>Demo</name><version>1.3</version>
      <cpu><name>CM3</name><endian>little</endian></cpu>
      <addressUnitBits>{unit}</addressUnitBits><width>{bits}</width>
      <size>{bits}</size><access>read-write</access>
      <peripherals><peripheral><name>P</name><baseAddress>0</baseAddress>
      <registers>
        <register><name>CTRL</name><addressOffset>0</addressOffset>
        <fields>
          <field><name>MODE</name><bitOffset>4</bitOffset><bitWidth>2</bitWidth>
            <enumeratedValues>
              <enumeratedValue><name>idle</name><value>0</value></enumeratedValue>
              <enumeratedValue><name>start</name><value>1</value></enumeratedValue>
            </enumeratedValues></field>
          <field><name>DONE</name><bitOffset>9</bitOffset><bitWidth>1</bitWidth>
            <modifiedWriteValues>oneToClear</modifiedWriteValues>{effect}</field>
        </fields></register>
        {extra}
      </registers></peripheral></peripherals>
      </device>""".encode()


class RegisterMapsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "test.svd"
        self.data = source()
        self.file.write_bytes(self.data)
        self.parser = argparse.ArgumentParser()
        register_maps.options(self.parser.add_subparsers(dest="cmd"))

    def command(self, *args):
        ns = self.parser.parse_args(["svd", str(self.file), *args])
        self.assertEqual(ns.cmd, "svd")
        return register_maps.execute(ns)

    def test_one_snapshot_no_reopen_no_mutable_metadata(self):
        digest = hashlib.sha256(self.data).hexdigest()
        pinned = register_maps.Map(self.file)
        self.file.write_bytes(source(unit=32))
        self.assertNotEqual(register_maps.Map(str(self.file)).info()["sha256"], digest)
        self.file.unlink()
        with (
            patch("os.open", side_effect=AssertionError),
            patch("builtins.open", side_effect=AssertionError),
        ):
            result = pinned.svd(address=0)
            self.assertEqual(result["map"]["sha256"], digest)
            self.assertNotIn(str(self.file), json.dumps(result))
            result["map"]["sha256"] = None
            result["records"][0]["warnings"].clear()
            detail = pinned.svd(path="P.CTRL")
            self.assertEqual(detail["map"]["sha256"], digest)
            self.assertIn("modified_write", detail["warnings"])
            self.assertTrue(detail["map"]["byte_addressable"])
            self.assertEqual(pinned.register_plan("P.CTRL")["source_sha256"], digest)

    def test_partial_and_exact_lookups_and_zero(self):
        self.assertEqual(self.command()["total"], 1)
        self.assertEqual(self.command("--address", "0")["records"][0]["path"], "P.CTRL")
        self.assertEqual(self.command("--address", "0x03")["total"], 1)
        self.assertEqual(self.command("--address", "4")["total"], 0)
        self.assertEqual(self.command("--query", "bit:4")["records"][0]["path"], "P.CTRL.MODE")
        detail = self.command("--path", "P.CTRL", "--start", "0", "--limit", "1")
        self.assertEqual((detail["fields"], detail["next"]), (["P.CTRL.MODE"], 1))
        choice = self.command("--path", "P.CTRL.MODE", "--start", "1")
        self.assertEqual(choice["enumerations"][0]["name"], "start")
        self.assertIsNone(choice["next"])
        word = self.command("--path", "P.CTRL", "--value", "0x210", "--limit", "1")
        self.assertEqual(word["fields"][0]["value"], 1)
        self.assertEqual(word["next"], 1)
        self.assertTrue(word["write_side_effect"])
        zero = self.command("--path", "P.CTRL.MODE", "--value", "0")
        self.assertEqual(zero["matches"][0]["name"], "idle")
        self.assertEqual(zero, register_maps.Map(self.file).svd(path="P.CTRL.MODE", value=0))

    def test_binding_whole_register_and_blocking_sibling(self):
        plan = self.command(
            "--path",
            "P.CTRL.MODE",
            "--plan",
            "--offset",
            "0x10",
            "--name",
            "io.test",
            "--target",
            "thumbv7m",
        )
        self.assertTrue(plan["ready"], plan)
        self.assertEqual(plan["register"], "P.CTRL")
        self.assertEqual(plan["rows"][0], ["io.test_shadow", "field", 16, "u32"])
        self.assertEqual(
            [r[1] for r in plan["rows"]], ["field", "register", "bitfield", "bitfield"]
        )
        self.assertEqual(plan["rows"][-1][7], "oneToClear")
        default = self.command("--path", "P.CTRL", "--plan")
        self.assertEqual((default["name"], default["offset"]), ("module.register", 0))
        self.assertEqual(default, register_maps.Map(self.file).register_plan("P.CTRL"))
        wrong = self.command("--path", "P.CTRL", "--plan", "--target", "rv32im")
        self.assertEqual(wrong["blockers"], ["unverified_cpu_target"])
        self.assertEqual(wrong["rows"], [])
        self.file.write_bytes(source(effect="<readAction>modify</readAction>"))
        blocked = self.command("--path", "P.CTRL.MODE", "--plan")
        self.assertFalse(blocked["ready"])
        self.assertEqual(blocked["blocked_at"]["unsupported_read_action"], "P.CTRL.DONE")
        self.assertEqual(blocked["rows"], [])
        self.assertIsNone(blocked["module_row"])

    def test_non_byte_address_does_not_infer_unit_scaling(self):
        raw = "<register><name>OUT</name><addressOffset>4</addressOffset></register>"
        for unit in (16, 32, 64):
            self.file.write_bytes(source(unit=unit, extra=raw))
            pinned = register_maps.Map(self.file)
            self.assertEqual(pinned.svd(address=4)["records"][0]["path"], "P.OUT")
            self.assertEqual(pinned.svd(address=5)["records"], [])
            self.assertEqual(pinned.svd(address=4 * unit // 8)["records"], [])
            decoded = self.command("--path", "P.OUT", "--value", "0")
            self.assertEqual(decoded["map"]["address_unit_bits"], unit)
            self.assertFalse(decoded["map"]["byte_addressable"])
            self.assertIn("non_byte_addressing", decoded["warnings"])
            plan = self.command("--plan", "--path", "P.OUT")
            self.assertIn("non_byte_addressing", plan["blockers"])
            self.assertFalse(plan["ready"])
            self.assertEqual(plan["rows"], [])

    def test_complete_rows_fit_mcp_reply_and_resume(self):
        regs = (
            """<register><name>CH%s</name><addressOffset>8</addressOffset>
          <dim>64</dim><dimIncrement>8</dimIncrement>
          <description>"""
            + "🐈" * 192
            + """</description></register>"""
        )
        self.file.write_bytes(source(extra=regs, vendor="🦦" * 512, bits=64))
        pinned = register_maps.Map(self.file)
        self.assertEqual(pinned.info()["truncated"], ["vendor"])
        self.assertEqual(len(pinned.info()["vendor"]), 96)
        decoded = pinned.svd(path="P.CTRL", value="0xffffffffffffffff")
        self.assertEqual(decoded["word"], (1 << 64) - 1)
        self.assertRaises(ValueError, pinned.svd, path="P.CTRL", value=1 << 64)
        cursor = 0
        names = []
        while cursor is not None:
            page = pinned.svd("CH", start=cursor, limit=64)
            clean(page, MAX_RETURN, final=True)
            self.assertEqual(page["total"], 64)
            self.assertEqual(page["start"], cursor)
            self.assertLess(len(page["records"]), 64)
            self.assertTrue(page["records"])
            for row in page["records"]:
                self.assertEqual(row["description"], "🐈" * 192)
                self.assertEqual(row["mask"], (1 << 64) - 1)
                names.append(row["path"])
            cursor = page["next"]
            if cursor is not None:
                self.assertEqual(cursor, len(names))
        self.assertEqual(names, [f"P.CH{i}" for i in range(64)])

    def test_reject_ambiguous_malformed_or_wrong_typed_guests(self):
        pinned = register_maps.Map(self.file)
        for kw in (
            {"query": None},
            {"query": True},
            {"query": "x", "address": 0},
            {"query": "x", "path": "P.CTRL"},
            {"path": "P.CTRL", "address": 0},
            {"address": 0, "value": 0},
            {"value": 0},
            {"value": False},
            {"address": False},
            {"address": -1},
            {"address": 1 << 64},
            {"address": "0x40/2"},
            {"path": "p.CTRL"},
            {"path": []},
            {"path": "P.CTRL", "value": False},
            {"path": "P.CTRL", "value": 1 << 32},
            {"limit": 0},
            {"limit": True},
            {"limit": 65},
            {"start": False},
            {"start": -1},
            {"start": 65537},
            {"query": "x" * 129},
            {"query": "bit:4 bit:5"},
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                pinned.svd(**kw)
        for kw in (
            {"name": ""},
            {"name": "root.mod.reg"},
            {"offset": False},
            {"offset": -1},
            {"target": 7},
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                pinned.register_plan("P.CTRL", **kw)
        with self.assertRaises(TypeError):
            pinned.svd(file=str(self.file))

    def test_cli_rejects_stray_options_abbreviations_and_repeats(self):
        for args in (
            ["--address", "0", "--query", "P"],
            ["--address", "0", "--path", "P.CTRL"],
            ["--query", "P", "--path", "P.CTRL"],
            ["--plan", "--value", "0"],
            ["--addr", "0"],
            ["--path", "P.CTRL", "--plan", "--plan"],
            ["--query", "", "--query", "X"],
            ["--start", "0", "--start", "1"],
            ["--limit", "x"],
            ["--path", "P.CTRL", "--offset", "0", "--offset", "4"],
        ):
            with (
                self.subTest(args=args),
                self.assertRaises(SystemExit),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.command(*args)
        for args in (
            ["--plan"],
            ["--address", "0", "--plan"],
            ["--value", "0"],
            ["--query", "P", "--value", "1"],
            ["--path", "P.CTRL", "--name", "io.test"],
            ["--path", "P.CTRL", "--offset", "0"],
            ["--target", "rv32im"],
            ["--path", "P.CTRL", "--plan", "--start", "0"],
            ["--path", "P.CTRL", "--plan", "--limit", "1"],
            ["--limit", "0"],
            ["--start", "-1"],
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.command(*args)

    def test_special_files_refused_before_open(self):
        bad = [self.file.parent, "https://example.invalid/map.svd", "//host.invalid/share/map"]
        empty = self.file.with_name("empty.svd")
        empty.touch()
        bad.append(empty)
        large = self.file.with_name("large.svd")
        with large.open("wb") as stream:
            stream.truncate(svd.MAX_BYTES + 1)
        bad.append(large)
        if hasattr(os, "mkfifo"):
            fifo = self.file.with_name("fifo.svd")
            os.mkfifo(fifo)
            bad.append(fifo)
        if os.name == "posix":
            link = self.file.with_name("link.svd")
            link.symlink_to(self.file)
            bad.append(link)
        with patch("os.open", side_effect=AssertionError):
            for file in bad:
                with self.subTest(file=file), self.assertRaises(ValueError):
                    register_maps.Map(file)

    def test_replacement_during_open_fails_closed(self):
        other = self.file.with_name("other.svd")
        other.write_bytes(self.data)
        original_open = os.open

        def swap(*args, **kwargs):
            other.replace(self.file)
            return original_open(*args, **kwargs)

        with patch("os.open", side_effect=swap), self.assertRaisesRegex(ValueError, "changed"):
            register_maps.Map(self.file)

    def test_untrusted_xml_and_oversized_expansion_are_rejected(self):
        for data in (
            b'<!DOCTYPE device [<!ENTITY x SYSTEM "file:///test">]>' + self.data,
            b'<?xml-stylesheet href="file:///test"?>' + self.data,
            self.data.replace(b"<name>P</name>", b"<name>P</name><name>Q</name>"),
            self.data.replace(b"<bitWidth>2", b"<bitWidth>88"),
            self.data.replace(
                b"<name>CTRL", b"<dim>999999</dim><dimIncrement>1</dimIncrement><name>X%s"
            ),
            self.data[:100],
        ):
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):
                self.command("--query", "CTRL")

"""Data-only binary batches, with no simulator package or network dependency."""

import json
import os
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import code_mode as cm
from sweatkit import direct, images, model, modules, native, starters, wire


class DataOnly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, SWEAT_HISTORY="off")
        env.start()
        self.addCleanup(env.stop)
        self.api = cm.API(self.root, True, direct_only=True)
        self.addCleanup(self.api.close)
        self.filename = "meter.swt"
        self.path = self.root / self.filename
        self.original = starters.starter("sensor").portable()
        self.path.write_bytes(self.original)
        self.sha = images.digest(self.original)

    def query(self, ops, **kw):
        return self.api.call("execute", dict(ops=ops, file=self.filename, **kw))

    def test_stdio_without_site_packages(self):
        # Even a machine with no third-party imports can use typed operations.
        script = images.HOME / "sweat"
        args = [
            sys.executable,
            "-E",
            "-S",
            str(script),
            "direct",
            "--root",
            str(self.root),
            "--file",
            self.filename,
        ]
        result = sp.check_output(args, input=b'[["test"]]', cwd=self.root)
        self.assertEqual(json.loads(result)["result"]["passed"], 2)
        config = json.loads(
            sp.check_output(
                [
                    sys.executable,
                    str(script),
                    "mcp",
                    "--config",
                    "--direct",
                    "--root",
                    str(self.root),
                ]
            )
        )
        self.assertIn("--direct", config["mcpServers"]["sweat"]["args"])
        tools = self.api.tools()
        self.assertEqual([x["name"] for x in tools], ["search", "execute"])
        self.assertFalse(any("code" in x["inputSchema"]["properties"] for x in tools))
        for tool in ("search", "execute"):
            with self.assertRaisesRegex(ValueError, "data-only"):
                self.api.call(tool, {"code": "42"})
        self.assertIsNone(self.api.pool)

    def test_empty_to_actual_cpu_bytes_from_opcodes(self):
        args = [["new", "blank", 32, "thumbv7m"]]
        rows = [
            ["x", 0],
            ["x.run", 1],
            ["x.run.add", modules.OPS.index("addi"), "r0", "r0", 7],
            ["x.run.out", modules.OPS.index("ret"), "r0"],
            ["x.assertion", modules.OPS.index("case"), 3, 0, "", 10, ""],
        ]
        payload = "".join(wire.pack(r) for r in rows)
        args.extend(
            [
                ["ingest", payload, {"entry": "x.run", "replace": True}],
                {"call": "sim", "args": [3], "as": "answer", "pick": ["value"]},
                {"call": "test", "as": "cases"},
            ]
        )
        res = self.api.call("execute", dict(file="add.swt", ops=args, commit="new"))
        self.assertEqual((res["status"], res["result"]["answer"]), ("saved", 10))
        c = native.extract((self.root / "add.swt").read_bytes())
        self.assertTrue(native.verified(c))
        self.assertEqual(c.target, "thumbv7m")
        self.assertEqual(len(c.p.items), 5)

    def test_selection_references_and_failure_rollback(self):
        ops = [
            {"call": "record", "args": ["scale.gain"], "as": "wire", "pick": ["hex"]},
            {"call": "unpack", "args": [{"$": ["wire"]}], "as": "row"},
            {"call": "get", "args": [{"$": ["row", 0]}], "pick": ["args", "word"], "as": "gain"},
        ]
        out = self.query(ops)
        self.assertEqual(out["result"]["gain"], 2)
        for bad in (
            [["publish"]],
            [["__class__"]],
            [["verify"]],
            [["new"]],
            [{"call": "get", "args": [{"$": ["missing"]}]}],
            [{"call": "info", "as": "aa"}, {"call": "test", "as": "aa"}],
            [{"call": "info", "pick": [-1]}],
            [{"call": "info", "path": "not allowed"}],
            [["info"]] * 512,
            [["info", "x" * direct.MAX_BATCH]],
        ):
            with self.subTest(op=repr(bad)[:40]), self.assertRaises(ValueError):
                self.query([["set", "scale.gain", 3]] + bad, commit=self.sha)
            self.assertEqual(self.path.read_bytes(), self.original)
        with self.assertRaisesRegex(ValueError, "meter.reading"):
            self.query([["set", "scale.gain", 3]], commit=self.sha)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_both_formats_and_exact_patch(self):
        at = self.query([["layout", "scale.gain"]])["result"]["regions"]
        pos = next(v["offset"] for v in at if v["kind"] == "operand")
        self.assertEqual(
            self.query([{"call": "at", "args": [pos], "kw": {"bit": 1}}])["result"]["bit_value"], 1
        )
        batch = [
            ["patch", pos, "02", "ff", "01"],
            ["put", "meter.reading", "case", 0, 0, "012c", 900, "012c"],
            {"call": "delta", "args": ["document"], "as": "d"},
            {"call": "test", "as": "check"},
        ]
        self.assertEqual(self.query(batch)["status"], "preview")
        changed = self.query(batch, commit=self.sha)
        self.assertGreaterEqual(changed["result"]["d"]["changed_bytes"], 2)
        with self.assertRaisesRegex(ValueError, "stale artifact"):
            self.query(batch, commit=self.sha)
        self.assertEqual(self.query([["sim", 0, 0, "012c"]])["result"]["value"], 900)
        self.assertEqual(
            self.query([["explain", "scale.gain"]])["result"]["binding"]["consumer_count"], 1
        )
        new = self.api.call(
            "execute",
            dict(
                file="canvas.swt",
                ops=[["init", "sky", 10, 10], ["set", "sky", 0x999999]],
                commit="new",
            ),
        )
        self.filename = "canvas.swt"
        r = self.query([["get", "sky"]])["result"]
        pos = r["immediate_offset"]
        color = self.query(
            [["patch", pos, "999999", "ffeedd"], ["explain", 1]], commit=new["artifact"]
        )
        self.assertEqual(color["result"]["binding"]["op"], "constant")
        self.assertEqual(self.query([["get", 1]])["result"]["value"], 0xDDEEFF)
        blob = wire.pack(dict(id=3, op=model.OPS["clear"], inputs=[1]), "SWT4")
        self.assertEqual(wire.unpack(blob, "SWT4")["op"], "clear")
        self.assertEqual(
            self.query([["ingest", blob, {"output": 3}], ["test"]])["result"]["records"], 2
        )

    def test_no_host_or_header_write_no_cross_boundary(self):
        for ops in (
            [["patch", 0, "53", "55"]],
            [["patch", 32, self.original[32:33].hex(), "00"]],
            [["patch", 152, "ffff", "0000"]],
            [["patch", 0, None, "00"]],
            [["unpack", "00"]],
            [["pack", ["A", True]]],
            [["at", -1]],
            [{"call": "at", "kw": {"address": "0xff"}}],
        ):
            with self.assertRaises(ValueError):
                self.query(ops, commit=self.sha)
        self.assertEqual(self.path.read_bytes(), self.original)
        for raw in (b'[{"call":"a","call":"b"}]', b"[NaN]", b"[Infinity]", b"{bad}", b"[" * 2000):
            with self.assertRaises(ValueError):
                direct.parse(raw)

    def test_freestanding_opaque_only_under_explicit_target(self):
        calls = [
            ["new", "blank", 32, "thumbv7m"],
            ["put", "app.main.return", "native", "thumbv7m", "7047"],
            ["test"],
        ]
        for target in (None, "x86_64", "thumbv7m"):
            with cm.API(self.root, True, direct_only=True, device=target) as api:
                opts = dict(file="raw.swt", ops=calls, commit="new")
                if target == "thumbv7m":
                    out = api.call("execute", opts)
                    self.assertEqual(out["result"]["passed"], 0)
                    self.assertIn("opaque", out["result"]["scope"])
                else:
                    with self.assertRaisesRegex(ValueError, "device"):
                        api.call("execute", opts)
        self.filename = "raw.swt"
        probe = self.query([{"call": "at", "kw": {"pc": 0}}])["result"]
        self.assertEqual(probe["edit"], "inspect only")
        with self.assertRaisesRegex(ValueError, "device"):
            self.query([["patch", probe["position"], "70", "71"]])
        with self.assertRaisesRegex(ValueError, "opaque"):
            self.query([["sim"]])


if __name__ == "__main__":
    unittest.main()

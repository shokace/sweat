"""SWT5 end-to-end checks. All artifacts live in an isolated temporary directory."""

import json
import os
import struct
import subprocess as sp
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch as environment

from sweatkit import author, native, objects, runtime
from sweatkit.hardware import probe
from sweatkit.machine import Image
from sweatkit.modules import DEVICES, MAX_SPAN, TARGETS, Index, Item, Program
from sweatkit.network import exchange
from sweatkit.sim import simulate
from sweatkit.starters import TEMPLATES, starter

ROOT = Path(__file__).resolve().parents[1]
HW = probe()
HERE = HW["target"]
EXE = ".swt.exe" if os.name == "nt" else ".swt"


def cli(*args, data=None, fail=False):
    r = sp.run(
        [sys.executable, ROOT / "sweat", *map(str, args)],
        input=data,
        capture_output=True,
        timeout=60,
    )
    if fail:
        assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
        return json.loads(r.stderr)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return json.loads(r.stdout)


class DataTests(unittest.TestCase):
    def test_round_trip(self):
        for kind in TEMPLATES:
            p = starter(kind)
            self.assertEqual(p, Program.decode(p.encode()))
            c = native.extract(p.portable())
            self.assertEqual(c.p, p)
            for target in TARGETS + DEVICES:
                if target in ("thumbv7m", "rv32im", "xtensa") and p.bits == 64:
                    continue
                with self.subTest(kind=kind, target=target):
                    image = Image(c.index, target)
                    self.assertTrue(image.data)
                    self.assertEqual(image.starts[p.entry], 0)
                    self.assertEqual(image.ends[list(image.ends)[-1]], len(image.data))
                    self.assertTrue(objects.obj(image, "check_kernel"))
            for case in c.index.cases:
                a, b, data, value, after = case.args
                result = simulate(c.index, a, b, data)
                self.assertEqual(int(result["result"]), value)
                self.assertEqual(result["memory"], after)

    def test_corrupt_portable(self):
        p = starter("panel")
        for i in [0, 15, 16, 19, 23, 29, 33, 66, 100, len(p.portable()) - 1]:
            raw = bytearray(p.portable())
            raw[i] ^= 1
            with self.assertRaises(ValueError):
                native.extract(bytes(raw))
        for raw in [b"", p.portable()[:-1], p.portable() + b"x"]:
            with self.assertRaises(ValueError):
                native.extract(raw)

    def test_reject_bad_control_flow_and_schema(self):
        p = starter()
        for change in [
            {"put": [["app.main.return", "ret", "r3"]]},
            {"put": [["app.main.return", "lit", "r0", 1]]},
            {"put": [["app.main.return", "jump", "bad.path"]]},
            {"put": [["app.main.return", "ret", "sp"]]},
            {"put": [["app.main.return", "ret", "n", 0]]},
            {"put": [["app.main.return", "ret", "r1", {"note": "\n"}]]},
            {"put": [["app.main.return", "ret", "r0", {"note": 7}]]},
            {"put": [["app.main.return", "write", "app.main", "r0"]]},
            {"put": [["app.main.bad", "ret", "r0"]]},
            {
                "put": [["app.main.x", "call", "app.main"]],
                "before": {"app.main.x": "app.main.return"},
            },
            {
                "put": [["app.main.x", "extract", "r0", "r0", 60, 9]],
                "before": {"app.main.x": "app.main.return"},
            },
            {"put": [["app.field", "field", 2, "u32"]]},
            {"put": [["app.field", "field", MAX_SPAN, "u8"]]},
            {"put": [["app.a", "const", "18446744073709551616"]]},
            {"put": [["app.a", "const", True]]},
            {"put": [["app.a", "const", ["invalid"]]]},
            {"put": [["escape", "module"], ["escape", "module"]]},
            {"put": [["app.hello", "asset", "/../file", "text/plain", "00"]]},
            {"drop": ["app.main"]},
            {"rename": {"app.main": "app"}},
            {"bits": 0},
            {"entry": "app"},
            {"put": 1},
            {"drop": [{}]},
            {"delete_all": True},
            {},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                Index(author.patch(p, change))
        loop = author.patch(p, {"put": [["app.main.return", "jump", "app.main.return"]]})
        with self.assertRaisesRegex(ValueError, "exceeded"):
            simulate(Index(loop), limit=12)
        joined = Program.new(
            64,
            "m.run",
            [
                ["m", "module"],
                ["m.run", "fn"],
                ["m.run.branch", "jz", "r0", "m.run.return"],
                ["m.run.set", "lit", "r2", 10],
                ["m.run.return", "ret", "r2"],
            ],
        )
        with self.assertRaisesRegex(ValueError, "unassigned"):
            Index(joined)

    def test_custom_path_and_link(self):
        p = author.link(starter(bits=32), starter("sensor"), "scale", "metric")
        p = author.patch(
            p,
            {
                "put": [["app.main.go", "call", "metric.convert"]],
                "before": {"app.main.go": "app.main.return"},
            },
        )
        self.assertEqual(int(simulate(Index(p), 201)["result"]), 402)
        changed = author.patch(
            p, {"rename": {"metric": "quantity", "quantity.convert": "quantity.adjust"}}
        )
        self.assertEqual(int(simulate(Index(changed), 201)["result"]), 402)
        c = native.extract(changed.portable())
        view = author.context(c, "quantity.adjust")
        self.assertEqual(view["records"][0]["used_by"], ["app.main.go"])
        self.assertTrue(any(v["path"] == "quantity.adjust.apply" for v in view["records"]))
        with self.assertRaises(ValueError):
            author.link(p, starter("sensor"), "scale", "metric")
        with self.assertRaises(ValueError):
            author.link(starter(), starter("sensor"), "scale")

    def test_disassembly_and_map(self):
        p = starter("sensor")
        for t in DEVICES:
            raw, im = native.assemble(Index(p), t)
            c = native.extract(raw)
            for v in p.items:
                row = author.context(c, v.name, depth=0)["records"][0]
                self.assertEqual(
                    raw[row["offset"] : row["offset"] + row["record_bytes"]], v.encode()
                )
                if row.get("code_bytes"):
                    off = row["native_offset"]
                    self.assertEqual(author.context(c, offset=off)["selected"], v.name)
                    self.assertEqual(bytes.fromhex(row["hex"]), raw[off : off + row["code_bytes"]])
            row = author.context(c, "scale.convert.apply")
            self.assertEqual(row["register_inputs"]["r2"]["definitions"], ["scale.convert.factor"])
            row = author.context(c, "scale.gain")["records"][0]
            self.assertEqual(struct.unpack_from("<Q", raw, row["operands"]["word"]["offset"])[0], 2)

    def test_context_scaling(self):
        p = starter()
        items = [
            Item(f"app.main.really_long_step{i}", "addi", ("r0", "r0", 1)) for i in range(12000)
        ]
        p = replace(p, items=p.items[:-1] + tuple(items) + p.items[-1:])
        c = native.extract(p.portable())
        self.assertEqual(native.slot_for(Image(c.index, "aarch64"))[1], 2)
        r = author.context(c, "app.main", limit=4, start=5000)
        self.assertEqual((r["total"], r["next"], len(r["records"])), (12002, 5004, 4))
        self.assertLess(len(json.dumps(r)), 4096)
        self.assertEqual(simulate(c.index)["result"], "12000")
        self.assertEqual(author.context(c, search="really_long_step11999")["total"], 1)

    def test_opaque_is_freestanding(self):
        p = author.patch(
            starter(),
            {
                "put": [
                    ["app.main.return", "native", "aarch64", "c0035fd6", {"note": "return via LR"}]
                ]
            },
        )
        c = native.extract(p.portable())
        self.assertTrue(c.index.opaque)
        for t in TARGETS + ("x86_64",):
            with self.assertRaises(ValueError):
                Image(c.index, t)
        self.assertEqual(Image(c.index, "aarch64").data.hex(), "c0035fd6")
        with self.assertRaises(ValueError):
            simulate(c.index)
        new = author.modify(p, "app.main.return", 1, bit=0)
        self.assertEqual(Image(Index(new), "aarch64").data.hex(), "c1035fd6")

    def test_hex_segmentation(self):
        data = bytes(range(256)) * 257
        out = objects.ihex(data, 65530).decode().splitlines()
        result = bytearray()
        upper = 0
        for line in out:
            record = bytes.fromhex(line[1:])
            self.assertEqual(sum(record) % 256, 0)
            n, off, kind = struct.unpack_from(">BHB", record)
            if kind == 4:
                upper = int.from_bytes(record[4:6], "big") << 16
            elif kind == 0:
                self.assertEqual(upper + off, 65530 + len(result))
                result.extend(record[4 : 4 + n])
        self.assertEqual(result, data)
        self.assertEqual(out[-1], ":00000001FF")

    def test_merge_conflicts(self):
        base = starter("tool")
        a = author.modify(base, "app.factor", 5)
        b = author.patch(base, {"put": [["app.scale.product", "add", "r0", "r0", "r2"]]})
        self.assertEqual(simulate(Index(author.merge(base, a, b)), 8)["result"], "13")
        with self.assertRaises(ValueError):
            author.merge(base, a, author.modify(base, "app.factor", 13))


@unittest.skipUnless((native.NATIVE_PACKS / (HERE + "-0")).exists(), "requires build_native.py")
class HostTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.root = Path(self.home.name)
        env = environment.dict(
            os.environ, {"SWEAT_HISTORY_DIR": str(self.root / "history"), "SWEAT_HISTORY": "on"}
        )
        env.start()
        self.addCleanup(env.stop)
        self.path = self.root / ("native" + EXE)

    def write(self, kind):
        native.publish(self.path, starter(kind), HERE, HW)
        return native.extract(self.path.read_bytes())

    def test_all_vectors(self):
        for kind in TEMPLATES:
            idx = Index(starter(kind))
            if idx.cases:
                with self.subTest(kind=kind):
                    result = runtime.cases(idx, HW)
                    self.assertEqual(result["passed"], len(idx.cases))

    def test_direct_io_boundaries(self):
        c = self.write("sum")
        native.verified(c)
        for n in (0, 1, 16, 31, 32, 63, 64, 65, 1024, 1025, 32773, MAX_SPAN):
            raw = b"\xff" * n
            result = sp.check_output([self.path, "--stdin"], input=raw, timeout=15)
            self.assertEqual(int(result), n * 255)
        self.assertEqual(
            sp.run([self.path, "--stdin"], input=bytes(MAX_SPAN + 1), timeout=10).returncode, 3
        )

    def test_through_cli(self):
        program = cli("new", self.path, "--template", "sensor")
        self.assertEqual(cli("test", self.path)["passed"], 2)
        self.assertEqual(cli("simulate", self.path, "--hex", "012c")["result"], "600")
        self.assertEqual(cli("layout", self.path, "--set", "meter.sample=11265")["hex"], "012c")
        rev = program["revision"]
        cli("bits", self.path, "scale.gain", 0, 1, "--base", rev, "--test", fail=True)
        self.assertEqual(cli("inspect", self.path)["revision"], rev)
        result = cli("bits", self.path, "scale.gain", 0, 1, "--base", rev)
        self.assertEqual(int(sp.check_output([self.path, "--stdin"], input=b"\x01\x2c")), 900)
        cli("set", self.path, "scale.gain", 9, "--base", rev, fail=True)
        cli(
            "set",
            self.path,
            "scale.gain",
            9,
            "--base",
            result["revision"],
            "--artifact",
            program["artifact"],
            fail=True,
        )
        self.assertEqual(cli("verify", self.path)["revision"], result["revision"])
        old = cli("restore", self.path, rev, "--base", result["revision"])
        self.assertEqual(old["artifact"], program["artifact"])
        self.assertEqual(len(cli("history", self.path)["revisions"]), 3)
        dest = self.root / "device.swt"
        cli("adapt", self.path, dest, "--target", "rv32im")
        self.assertTrue(cli("diff", self.path, dest)["same_revision"])
        cli("export", dest, self.root / "sensor.o", "--format", "obj")
        self.assertEqual((self.root / "sensor.o").read_bytes()[:4], b"\x7fELF")
        cli("export", dest, self.root / "sensor.o", "--format", "obj", fail=True)

    def test_raw_transaction(self):
        c = self.write("blank")
        raw = sp.check_output([sys.executable, ROOT / "sweat", "records", self.path])
        data = (
            raw[: -len(c.p.items[-1].encode())]
            + Item("app.main.add", "addi", ("r0", "r0", 7)).encode()
            + c.p.items[-1].encode()
        )
        cli("edit", self.path, "--binary", "--base", c.revision, data=data)
        self.assertEqual(sp.check_output([self.path, "35"]), b"42\n")

    def test_corrupt_host(self):
        c = self.write("tool")
        data = bytearray(c.raw)
        data[c.text_offset()] ^= 1
        self.path.write_bytes(data)
        cli("verify", self.path, fail=True)
        cli("set", self.path, "app.factor", 3, "--base", c.revision, fail=True)
        dest = self.root / ("new" + EXE)
        cli("adapt", self.path, dest)
        self.assertEqual(dest.read_bytes(), c.raw)
        self.assertEqual(self.path.read_bytes(), data)
        data[c.doc + 4] ^= 1
        self.path.write_bytes(data)
        cli("adapt", self.path, self.root / ("broken" + EXE), fail=True)

    def test_native_swaps(self):
        c = self.write("counter")
        with runtime.Live(self.path, HW) as session:
            self.assertEqual(session.send(0, 0)[0], 1)
            p = author.modify(c.p, "app.tick.step", 4)
            native.publish(self.path, p, HERE, HW, old=c)
            self.assertEqual(session.send(0, 0)[0], 5)
            self.assertEqual(session.swaps, 1)
            c = native.extract(self.path.read_bytes())
            new = author.patch(
                c.p, {"put": [["app.count", "field", 4, "u32"]], "drop": ["app.step"]}
            )
            native.publish(self.path, new, HERE, HW, old=c)
            with redirect_stderr(StringIO()) as err:
                self.assertEqual(session.send(0, 0)[0], 9)
            self.assertIn("incompatible", err.getvalue())
            self.assertEqual(session.swaps, 1)

    def test_network(self):
        self.write("sensor")
        for protocol in ("udp", "tcp", "http", "ws"):
            with self.subTest(protocol=protocol):
                p = sp.Popen(
                    [
                        sys.executable,
                        ROOT / "sweat",
                        "serve",
                        self.path,
                        "--protocol",
                        protocol,
                        "--limit",
                        "2",
                    ],
                    stdout=sp.PIPE,
                )
                try:
                    info = json.loads(p.stdout.readline())
                    self.assertEqual(info["host"], "127.0.0.1")
                    self.assertEqual(exchange(protocol, info["port"], b"\x01\x2c"), b"600")
                    self.assertEqual(exchange(protocol, info["port"], b"\0\xff"), b"510")
                    self.assertEqual(json.loads(p.communicate(timeout=10)[0])["messages"], 2)
                    self.assertEqual(p.returncode, 0)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait()
                    p.stdout.close()


if __name__ == "__main__":
    unittest.main()

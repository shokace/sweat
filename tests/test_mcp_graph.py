"""SWT4 host callbacks operate on records without running guest programs."""

import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sweatkit import history, images, model
from sweatkit.mcp_graph import GraphSession, catalog

TARGET = "linux-x86_64"
HW = {"target": TARGET, "ram_budget_bytes": 32 << 20, "gpu_budget_bytes": 0}
GRAPH = model.Graph(
    {
        1: model.Node(1, "constant", value=0x112233, label="blue"),
        2: model.Node(2, "constant", value=4, label="radius"),
        3: model.Node(3, "state", (4,), label="position"),
        4: model.Node(4, "add", (2, 3), label="move"),
        5: model.Node(5, "circle", (2, 3, 2, 1), label="ball"),
    },
    5,
    320,
    200,
)


def ready():
    pass


class GraphTools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, SWEAT_HISTORY="on", SWEAT_HISTORY_DIR=str(self.root / "vault"))
        env.start()
        self.addCleanup(env.stop)
        self.path = self.root / "demo.swt"
        self.chain = model.create(GRAPH)
        self.raw = model.page(self.chain, TARGET, 2, False)
        self.path.write_bytes(self.raw)
        self.s = GraphSession(self.raw)

    def test_selective_catalog_and_cycle_safe_trace(self):
        rows = catalog()
        self.assertTrue(set(model.OPS) <= {r["name"] for r in rows})
        self.assertTrue(all(r["kind"] == "SWT4" for r in rows))
        self.assertIn("sw.edit", {r["name"] for r in rows})
        self.assertEqual(self.s.find(op="circle"), ["5"])
        self.assertEqual(self.s.find("RaDIus"), ["2"])
        self.assertEqual(self.s.find(op="constant", limit=1, start=1), ["2"])
        ball = self.s.get("ball")
        self.assertEqual(ball["inputs"], {"x": 2, "y": 3, "radius": 2, "rgb": 1})
        self.assertEqual(ball["args"], ball["inputs"])
        self.assertEqual(ball["note"], "ball")
        self.assertEqual(self.s.info()["artifact"], images.digest(self.raw))
        self.assertEqual(self.s.get("2")["used_by"], ["4", "5"])
        addr = self.s.get("blue")["immediate_offset"]
        self.assertEqual(int.from_bytes(self.raw[addr : addr + 8], "little"), 0x112233)
        self.assertEqual(self.s.context(offset=addr + 7)["selected"], "1")
        self.assertEqual(self.s.context(search="ball")["total"], 1)
        ctx = self.s.context("position", depth=8, limit=2)
        self.assertEqual((ctx["total"], ctx["next"]), (5, 2))
        tail = self.s.context("position", depth=8, start=2)
        self.assertEqual({r["id"] for r in ctx["records"] + tail["records"]}, set(GRAPH.nodes))
        json.dumps(ctx)

    def test_page_updates_match_existing_binary_encoder(self):
        with patch.object(images, "stage", side_effect=AssertionError("unexpected host staging")):
            self.s.bits("blue", 8, 8, "0xff")
            self.s.set("radius", 7)
            self.s.set("ball", 1, "radius")
            self.s.bits("ball", 0, 2, 2, "rgb")
            self.assertEqual(self.s.diff()["records"], ["1", "2", "5"])
            self.assertNotIn("artifact", self.s.info())
            self.assertEqual(self.s.context("ball")["scope"], "draft")
            self.assertEqual(self.path.read_bytes(), self.raw)
            self.assertTrue(self.s.test()["valid"])
            proof = self.s.publish(self.path, HW, ready)
        expected = dict(GRAPH.nodes)
        expected[1] = replace(expected[1], value=0x11FF33)
        expected[2] = replace(expected[2], value=7)
        expected[5] = replace(expected[5], inputs=(2, 3, 1, 2))
        head = replace(self.chain[0], graph=replace(GRAPH, nodes=expected))
        data = self.path.read_bytes()
        self.assertEqual(data, model.page([head], TARGET, 2, False))
        self.assertEqual(proof["revision"], head.id)
        self.assertEqual(proof["artifact"], images.digest(data))
        self.assertEqual(proof["bytes"], model.CAPACITY)
        self.assertEqual(data[80:144], bytes(64))
        self.assertEqual(
            [r.id for r in history.load(self.path, [head])], [head.id, self.chain[0].id]
        )

    def test_create_page_and_partial_edit(self):
        new = GraphSession(None)
        self.assertFalse(new.changed())
        with self.assertRaises(ValueError):
            new.find()
        new.init("ground", 256, 200, target="macos-arm64")
        new.edit(
            {
                "put": [
                    {"id": 1, "value": "0xffffffffffffffff"},
                    {"id": 2, "op": "clear", "inputs": [1]},
                ],
                "output": 2,
            }
        )
        self.assertEqual(new.get("ground")["value"], 2**64 - 1)
        with self.assertRaises(ValueError):
            new.init("reset")
        new.edit(
            {"put": [{"id": 1, "op": "input"}], "remove": [2], "output": 1, "width": 0, "height": 0}
        )
        self.assertEqual(new.get("ground")["op"], "input")
        dest = self.root / "new.swt"
        proof = new.publish(dest, HW, ready)
        self.assertEqual(dest.stat().st_size, model.CAPACITY)
        self.assertEqual(GraphSession(dest.read_bytes()).info()["revision"], proof["revision"])
        self.assertEqual(proof["target"], "macos-arm64")
        with self.assertRaises(ValueError):
            new.publish(dest, HW, ready)

    def test_atomic_rejection_and_bounds(self):
        for tx in [
            {"put": [{"id": 1, "value": 2}, {"id": 2, "value": -1}]},
            {"put": [{"id": 1, "label": "💧" * 7}]},
            {"put": [{"id": 1, "value": True}]},
            {"put": [{"id": 1, "value": "0x10000000000000000"}]},
            {"put": [{"id": True, "op": "input"}]},
            {"put": [{"id": 1, "op": []}]},
            {"put": [{"id": 1, "inputs": None}]},
            {"put": [{"id": 1, "label": 0}]},
            {"put": [{"id": 5, "inputs": [1, 2, 3, 5]}]},
            {"put": [{"id": 5, "inputs": [1, 2, 3, 2**32]}]},
            {"put": [{"id": 5, "op": "stdout_byte", "inputs": [1]}]},
            {"put": [{"id": 1}, {"id": "1"}]},
            {"remove": [1]},
            {"drop": [1], "remove": []},
            {"drop": [1], "put": [{"id": 1}]},
            {"put": [None] * 257},
            {"file": "other.swt"},
            {"output": 99},
            {"width": True},
            {"height": 4097},
        ]:
            with self.subTest(tx=tx), self.assertRaises(ValueError):
                self.s.edit(tx)
        for args in [(0, 0, 1), (-1, 1, 1), (64, 1, 1), (63, 2, 1), (1, 2, 4), (True, 1, 1)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.s.bits(1, *args)
        for kwargs in [
            {"limit": 257},
            {"start": -1},
            {"offset": 159},
            {"depth": 9},
            {"name": 1, "search": "x"},
            {"name": True},
            {"search": "a" * 129},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.s.context(**kwargs)
        with self.assertRaises(ValueError):
            self.s.set(5, 4)
        with self.assertRaises(ValueError):
            self.s.set(5, 999, "rgb")
        self.assertFalse(self.s.changed())
        with self.assertRaises(ValueError):
            self.s.publish(self.path, HW, ready)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_ambiguous_names_and_large_unsigned_fields(self):
        self.s.edit({"put": [{"id": 2, "label": "blue"}]})
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.s.get("blue")
        self.s.bits(2, 0, 64, 2**64 - 1)
        self.assertEqual(self.s.get(2)["value"], 2**64 - 1)
        self.s.bits(2, 0, 64, 4)
        self.s.edit({"put": [{"id": 2, "label": "radius"}]})
        self.assertFalse(self.s.changed())

    def test_guard_after_staging_prevents_publication_and_history(self):
        def cancel():
            self.assertTrue((self.root / "demo.swt.swt-lock").is_dir())
            self.assertTrue(any(self.root.glob("*/program.swt")))
            raise RuntimeError("cancelled")

        self.s.set(1, 99)
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.s.publish(self.path, HW, cancel)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.path.write_bytes(self.raw + b"stale")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.s.publish(self.path, HW, ready)
        self.path.write_bytes(self.raw)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.s.publish(self.path, HW, lambda: self.path.write_bytes(b"concurrent write"))
        self.assertEqual(self.path.read_bytes(), b"concurrent write")
        self.assertFalse((self.root / "vault").exists())

    def test_journal_preserved_outside_page(self):
        previous = model.evolve(self.chain, replace(GRAPH, output=2))
        raw = model.page(previous, TARGET, 0, False, legacy=True)
        self.path.write_bytes(raw)
        s = GraphSession(raw)
        s.set(1, 8)
        with (
            patch.dict(os.environ, SWEAT_HISTORY="off"),
            self.assertRaisesRegex(ValueError, "journal"),
        ):
            s.publish(self.path, HW, ready)
        self.assertEqual(self.path.read_bytes(), raw)
        s.publish(self.path, HW, ready)
        current = model.extract(self.path.read_bytes())[0]
        self.assertFalse(history.is_legacy(current))
        self.assertEqual(
            [r.graph for r in history.load(self.path, current)],
            [s.graph, previous[0].graph, previous[1].graph],
        )

    def test_host_verified_before_first_edit_and_preserved(self):
        target = next(
            (
                t
                for t in model.TARGETS
                if (images.PACKS / t).is_file()
                and (not t.startswith("macos-") or sys.platform == "darwin")
            ),
            None,
        )
        if target is None:
            self.skipTest("build one local SWT4 pack to verify host reconstruction")
        raw = images.stage(self.path, self.chain, target, 1, False)
        incoming = GraphSession(bytes([raw[0] ^ 1]) + raw[1:])
        self.assertEqual(incoming.get("blue")["id"], 1)
        with self.assertRaisesRegex(ValueError, "host differs"):
            incoming.set("blue", 24)
        self.assertFalse(incoming.changed())
        s = GraphSession(raw)
        self.assertEqual(s.info()["representation"], "executable")
        with patch.object(images, "calibrate", side_effect=AssertionError("unexpected execution")):
            s.set("blue", 32)
            proof = s.publish(self.path, HW, ready)
        actual, t, kernel, gpu, off = images.verified(self.path.read_bytes())
        self.assertEqual((t, kernel, gpu), (target, 1, 0))
        self.assertEqual(actual[0].id, proof["revision"])
        self.assertEqual(actual[0].graph.nodes[1].value, 32)
        self.assertEqual(s.get("blue")["immediate_offset"], off + 192)

    def test_reject_corrupt_or_wrapped_page(self):
        with self.assertRaises(ValueError):
            GraphSession(self.raw[:-1] + b"X")
        with self.assertRaises(ValueError):
            GraphSession(self.raw[:192] + b"X" + self.raw[193:])
        with patch.object(images, "verified", side_effect=ValueError("not a host")):
            for data in [b"x" + self.raw, self.raw + b"x"]:
                with self.assertRaisesRegex(ValueError, "not a host"):
                    GraphSession(data).edit({"output": 1})


if __name__ == "__main__":
    unittest.main()

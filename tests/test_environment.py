"""Tests construct temporary binary records only. No deployed application fixtures."""

import json
import os
import struct
import subprocess as sp
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from sweatkit.cli import trace
from sweatkit.hardware import probe
from sweatkit.images import PACKS, digest, plan, publish, stage, verified
from sweatkit.model import (
    MAGIC,
    OPS,
    TARGETS,
    Graph,
    Node,
    create,
    evolve,
    merge,
    pack,
    unpack,
)
from sweatkit.session import Preview

ROOT = Path(__file__).resolve().parents[1]
HW = probe()
LOCAL = HW["target"]
FIXTURE = Graph(
    {
        1: Node(1, "input"),
        2: Node(2, "constant", value=13, label="parameter"),
        3: Node(3, "add", (1, 2), label="result"),
    },
    3,
)


def update(graph, id, **edits):
    return replace(graph, nodes={**graph.nodes, id: replace(graph.nodes[id], **edits)})


def call(*args, data=None, fail=False):
    r = sp.run(
        [sys.executable, ROOT / "sweat", *map(str, args)],
        input=data,
        capture_output=True,
        timeout=45,
    )
    if fail:
        assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
        return json.loads(r.stderr)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return json.loads(r.stdout)


class Portable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        from unittest.mock import patch

        env = patch.dict(os.environ, SWEAT_HISTORY="on", SWEAT_HISTORY_DIR=str(self.d / "vault"))
        env.start()
        self.addCleanup(env.stop)
        self.f = self.d / ("test.swt.exe" if os.name == "nt" else "test.swt")
        self.start = create(FIXTURE)

    def deploy(self, chain=None):
        chain = chain or self.start
        return publish(self.f, chain, plan(HW, chain[0].graph, LOCAL, tune=False))

    def test_clean_binary_and_local_restore(self):
        first = call("init", self.f, "--op", "constant", "--label", "private old label")
        second = call("node", self.f, 1, "constant", "--value", "5", "--base", first["revision"])
        data = self.f.read_bytes()
        page = data[data.index(MAGIC) :][:32768]
        self.assertEqual(page[80:144], bytes(64))
        self.assertEqual(page[224:], bytes(32768 - 224))
        self.assertNotIn(b"private old label", data)
        self.assertNotIn(bytes.fromhex(first["revision"]), data)
        self.assertEqual(call("inspect", self.f)["previous_revisions"], 0)
        self.assertEqual(call("history", self.f)["revisions"][1]["revision"], first["revision"])
        from unittest.mock import patch

        with patch.dict(os.environ, SWEAT_HISTORY_DIR=str(self.d / "elsewhere")):
            self.assertEqual(len(call("history", self.f)["revisions"]), 1)
            call("restore", self.f, first["revision"], "--base", second["revision"], fail=True)
            self.assertEqual(self.f.read_bytes(), data)
            self.assertEqual(call("verify", self.f)["revision"], second["revision"])
        restored = call("restore", self.f, first["revision"], "--base", second["revision"])
        self.assertEqual(first["revision"], restored["revision"])
        events = call("history", self.f)["revisions"]
        self.assertEqual(len(events), 3)
        self.assertNotEqual(events[0]["event"], events[2]["event"])

    def test_legacy_history_migration(self):
        chain = evolve(self.start, update(FIXTURE, 2, value=77))
        original = stage(self.f, chain, LOCAL, 0, False, legacy=True)
        self.assertEqual(call("verify", self.f)["revision"], chain[0].id)
        out = self.d / ("clean.swt.exe" if os.name == "nt" else "clean.swt")
        result = call("adapt", self.f, out)
        self.assertEqual(original, self.f.read_bytes())
        self.assertEqual(call("inspect", out)["previous_revisions"], 0)
        events = call("history", out)["revisions"]
        self.assertEqual([e["legacy_revision"] for e in events], [r.id for r in chain])
        call("restore", out, chain[-1].id, "--base", result["revision"])
        self.assertEqual(sp.check_output([out, "2"]).strip(), b"15")
        call("set", self.f, 2, 80, "--base", chain[0].id)
        self.assertEqual(len(call("history", self.f)["revisions"]), 3)
        self.assertEqual(call("inspect", self.f)["previous_revisions"], 0)

    def test_recording_disabled(self):
        from unittest.mock import patch

        with patch.dict(os.environ, SWEAT_HISTORY="off"):
            first = call("init", self.f, "--op", "constant")
            second = call("set", self.f, 1, 21, "--base", first["revision"])
            self.assertEqual(second["history"], "off")
            self.assertEqual(call("verify", self.f)["revision"], second["revision"])
            self.assertEqual(len(call("history", self.f)["revisions"]), 1)
            old = self.d / ("old" + "".join(self.f.suffixes))
            chain = evolve(self.start, update(FIXTURE, 2, value=45))
            original = stage(old, chain, LOCAL, 0, False, legacy=True)
            call("set", old, 2, 8, "--base", chain[0].id, fail=True)
            self.assertEqual(old.read_bytes(), original)
            out = self.d / ("out" + "".join(self.f.suffixes))
            call("adapt", old, out)
            self.assertEqual(call("inspect", out)["previous_revisions"], 0)
            self.assertFalse((self.d / "vault").exists())

    def test_unavailable_store_keeps_original(self):
        head = self.deploy()
        f = self.d / "not-a-directory"
        f.write_bytes(b"not a database")
        old = self.f.read_bytes()
        from unittest.mock import patch

        with patch.dict(os.environ, SWEAT_HISTORY_DIR=str(f)):
            call("set", self.f, 2, 37, "--base", head["revision"], fail=True)
        self.assertEqual(self.f.read_bytes(), old)

    def test_protocol(self):
        self.assertEqual(len(call("api")["opcodes"]), len(OPS))
        self.assertEqual(call("hardware")["target"], LOCAL)
        self.assertTrue(0 < HW["ram_budget_bytes"] <= HW["ram_bytes"] // 4)
        self.assertLessEqual(HW["gpu_budget_bytes"], HW["ram_budget_bytes"])
        with self.assertRaises(ValueError):
            plan(dict(HW, ram_budget_bytes=1024), FIXTURE, LOCAL)

    def test_validation(self):
        for v in [
            Node(2, "missing"),
            Node(2, "constant", (), 2**64),
            Node(2, "add", (3, 1)),
            Node(2, "state", (90,)),
            Node(2, "constant", label="a" * 25),
            Node(2, "input", (1,)),
            Node(2, "add", (1, 2)),
        ]:
            with self.assertRaises(ValueError):
                replace(FIXTURE, nodes={1: FIXTURE.nodes[1], 2: v}).encode()
        with self.assertRaises(ValueError):
            replace(FIXTURE, width=4096, height=4096).encode()
        with self.assertRaises(ValueError):
            Node.decode(bytes(64))

    def test_revision_and_corruption(self):
        chain = self.start
        for val in range(50):
            chain = evolve(chain, update(FIXTURE, 2, value=val))
        self.assertEqual(unpack(pack(chain)), chain)
        bad = bytearray(pack(chain))
        bad[-24] ^= 1
        with self.assertRaises(ValueError):
            unpack(bad)
        for n in (0, 159, 160, len(bad) - 1):
            with self.assertRaises(ValueError):
                unpack(pack(chain)[:n])
        for val in range(50, 245):
            chain = evolve(chain, update(FIXTURE, 2, value=val))
        with self.assertRaises(ValueError):
            pack(chain)

    def test_merge(self):
        left = evolve(self.start, update(FIXTURE, 1, label="first"))
        right = evolve(self.start, update(FIXTURE, 2, value=27))
        result = merge(left, right)
        self.assertEqual(result[0].graph.nodes[2].value, 27)
        self.assertEqual(result[0].graph.nodes[1].label, "first")
        self.assertEqual(result[0].merged, right[0].digest)
        self.assertEqual(unpack(pack(result)), result)
        self.assertEqual(merge(self.start, right), right)
        with self.assertRaises(ValueError):
            merge(right, evolve(self.start, update(FIXTURE, 2, value=30)))
        with self.assertRaises(ValueError):
            merge(right, create(FIXTURE))

    def test_cross_target(self):
        chain = evolve(self.start, update(FIXTURE, 2, value=25))
        signatures = set()
        for target in TARGETS:
            if not (PACKS / target).is_file():
                continue
            if target.startswith("macos") and sys.platform != "darwin":
                continue
            p = self.d / (target + (".swt.exe" if target.startswith("windows") else ".swt"))
            result = publish(p, chain, plan(HW, chain[0].graph, target, tune=False))
            blob = p.read_bytes()
            check = verified(blob)
            self.assertEqual(check[:2], ([replace(chain[0], parent=bytes(32))], target))
            self.assertEqual(result["revision"], check[0][0].id)
            self.assertNotIn(result["artifact"], signatures)
            signatures.add(result["artifact"])
            arm = target.endswith("arm64")
            if target.startswith("macos"):
                self.assertEqual(
                    struct.unpack_from("<II", blob), (0xFEEDFACF, 0x100000C if arm else 0x1000007)
                )
                sp.run(["codesign", "--verify", "--strict", p], check=True)
            elif target.startswith("linux"):
                self.assertEqual(blob[:4], b"\x7fELF")
                self.assertEqual(struct.unpack_from("<H", blob, 18)[0], 183 if arm else 62)
            else:
                self.assertEqual(blob[:2], b"MZ")
                self.assertEqual(
                    struct.unpack_from("<H", blob, struct.unpack_from("<I", blob, 60)[0] + 4)[0],
                    0xAA64 if arm else 0x8664,
                )
            if target == LOCAL or (
                target == "macos-x86_64" and LOCAL == "macos-arm64" and os.getenv("SWEAT_ROSETTA")
            ):
                self.assertEqual(sp.check_output([p, "17"]).strip(), b"42")
        self.assertTrue(signatures)

    def test_untrusted_transport(self):
        self.deploy()
        original = self.f.read_bytes()
        changed = bytearray(original)
        changed[0] ^= 1
        self.f.write_bytes(changed)
        call("verify", self.f, fail=True)
        # Rehousing data must discard all original host bytes, including corrupted ones.
        outcome = self.d / ("safe.swt.exe" if os.name == "nt" else "safe.swt")
        call("adapt", self.f, outcome)
        self.assertEqual(outcome.read_bytes(), original)
        self.assertEqual(self.f.read_bytes(), changed)
        changed[changed.index(MAGIC) + 170] ^= 1
        self.f.write_bytes(changed)
        call("adapt", self.f, self.d / "bad.swt", fail=True)
        self.assertFalse((self.d / "bad.swt").exists())

    def test_cli(self):
        a = call("init", self.f)
        b = call("node", self.f, 2, "constant", "--value", 13, "--base", a["revision"])
        c = call("node", self.f, 3, "add", "--inputs", 1, 2, "--output", "--base", b["revision"])
        self.assertEqual(sp.check_output([self.f, "2"]).strip(), b"15")
        call("set", self.f, 2, 20, "--base", a["revision"], fail=True)
        call("set", self.f, 2, 20, "--base", c["revision"], "--artifact", "stale", fail=True)
        call("drop", self.f, 2, "--base", c["revision"], fail=True)
        self.assertEqual(digest(self.f.read_bytes()), c["artifact"])
        d = call("set", self.f, 2, 21, "--base", c["revision"])
        self.assertEqual(sp.check_output([self.f, "2"]).strip(), b"23")
        call("restore", self.f, c["revision"], "--base", d["revision"])
        self.assertEqual(sp.check_output([self.f, "2"]).strip(), b"15")
        self.assertEqual(len(call("history", self.f)["revisions"]), 5)
        self.assertEqual(call("trace", self.f, 2)["affected"][0]["id"], 3)
        call("adapt", self.f, self.f, fail=True)

    def test_streams(self):
        inp = bytes(range(256)) * 32 + b"abc"
        for k in range(3):
            g = create(Graph({1: Node(1, "sum8")}, 1))
            stage(self.f, g, LOCAL, k, False)
            for n in (0, 1, 7, 8, 9, 1023, 1024, 1025, 8195):
                self.assertEqual(
                    int(sp.check_output([self.f, "--stdin"], input=inp[:n])), sum(inp[:n])
                )
        for op, order in [("le32", "little"), ("be32", "big")]:
            g = create(Graph({1: Node(1, "input"), 2: Node(2, op, (1,))}, 2))
            stage(self.f, g, LOCAL, 0, False)
            self.assertEqual(
                int(sp.check_output([self.f, "--stdin", "1"], input=inp)),
                int.from_bytes(inp[1:5], order),
            )
            self.assertEqual(sp.run([self.f, "--stdin"], input=b"abc").returncode, 3)

    def test_canvas(self):
        nodes = {
            1: Node(1, "constant", value=0x123456),
            2: Node(2, "clear", (1,)),
            3: Node(3, "constant", value=8),
            4: Node(4, "constant", value=3),
            5: Node(5, "constant", value=0xFF00),
            6: Node(6, "circle", (3, 3, 4, 5), label="test"),
        }
        g = Graph(nodes, 6, 16, 16)
        self.deploy(create(g))
        self.assertEqual(call("pick", self.f, 8, 8)["selected"]["id"], 6)
        self.assertEqual(call("pick", self.f, 0, 0)["selected"]["id"], 2)
        header = b"P6\n16 16\n255\n"
        frame = sp.check_output([self.f, "--frame", "1"])
        self.assertEqual(frame[: len(header)], header)
        self.assertEqual(frame[len(header) : len(header) + 3], bytes.fromhex("123456"))
        i = len(header) + 3 * (8 * 16 + 8)
        self.assertEqual(frame[i : i + 3], bytes.fromhex("00ff00"))
        self.assertEqual(
            [n["id"] for n in trace(self.f.read_bytes(), 6)["dependencies"]], [3, 4, 5]
        )

    def test_state_preserved(self):
        g = Graph(
            {
                1: Node(1, "state", (3,), 0, "counter"),
                2: Node(2, "constant", value=1),
                3: Node(3, "add", (1, 2)),
            },
            1,
        )
        chain = create(g)
        rec = self.deploy(chain)
        session = Preview(self.f, HW, self.d)
        self.addCleanup(session.close)
        self.assertEqual([session.tick() for _ in range(3)], [0, 1, 2])
        newer = evolve(chain, update(g, 2, value=5))
        next_rec = publish(self.f, newer, plan(HW, g, LOCAL), rec["artifact"])
        self.assertEqual([session.tick(), session.tick()], [3, 8])
        bad = evolve(newer, update(g, 1, label="changed"))
        publish(self.f, bad, plan(HW, g, LOCAL), next_rec["artifact"])
        self.assertEqual(session.tick(), 13)
        self.assertEqual(session.swaps, 1)
        self.assertIsNone(session.p.poll())

    def test_zero_constant_and_capacity(self):
        empty = Graph({1: Node(1, "constant")}, 1)
        start = create(empty)
        changed = evolve(start, update(empty, 1, value=5))
        self.assertEqual(unpack(pack(changed)), changed)
        many = Graph({i: Node(i, "constant") for i in range(1, 257)}, 256)
        all_nodes = evolve(start, many)
        self.assertEqual(unpack(pack(all_nodes)), all_nodes)
        self.assertEqual(unpack(pack(all_nodes[:1])), all_nodes[:1])
        with self.assertRaises(ValueError):
            unpack(pack(all_nodes[:1])[:-1])

    def test_branch_and_retarget(self):
        local = self.deploy()
        target = next(
            (
                t
                for t in TARGETS
                if t != LOCAL
                and (PACKS / t).is_file()
                and (not t.startswith("macos") or sys.platform == "darwin")
                and t.startswith("linux")
            ),
            LOCAL,
        )
        other = self.d / "copy.swt"
        b = call("adapt", self.f, other, "--target", target)
        self.assertEqual(b["revision"], local["revision"])
        if target != LOCAL:
            self.assertNotEqual(b["artifact"], local["artifact"])
        self.assertTrue(call("diff", self.f, other)["same_revision"])
        left = call("node", self.f, 1, "input", "--label", "number", "--base", local["revision"])
        right = call("set", other, 2, 17, "--base", b["revision"])
        merged = call("merge", self.f, other, "--base", left["revision"])
        self.assertEqual(sp.check_output([self.f, "4"]).strip(), b"21")
        self.assertEqual(call("history", self.f)["revisions"][0]["merged"], right["revision"])
        call("set", other, 2, 19, "--base", right["revision"])
        again = call("merge", self.f, other, "--base", merged["revision"])
        self.assertEqual(sp.check_output([self.f, "4"]).strip(), b"23")
        point = self.d / "point.swt"
        cut = call("checkpoint", self.f, point)
        self.assertEqual(cut["revision"], again["revision"])
        self.assertTrue(call("history", point)["checkpoint"])
        self.assertFalse(call("history", self.f)["checkpoint"])
        self.assertEqual(len(call("history", point)["revisions"]), 1)
        nxt = call("set", point, 2, 25, "--base", cut["revision"])
        new = call("merge", self.f, point, "--base", again["revision"])
        self.assertEqual(nxt["revision"], new["revision"])
        self.assertFalse(call("history", self.f)["checkpoint"])

    def test_binary_interface(self):
        a = call("init", self.f)
        records = b"".join(v.encode() for v in FIXTURE.nodes.values())
        b = call("batch", self.f, "--replace", "--base", a["revision"], "--output", 3, data=records)
        self.assertEqual(
            sp.check_output([sys.executable, ROOT / "sweat", "records", self.f]), records
        )
        self.assertEqual(
            sp.check_output([sys.executable, ROOT / "sweat", "run", self.f, "4"]).strip(), b"17"
        )
        call("batch", self.f, "--base", b["revision"], data=records[:-1], fail=True)
        self.assertEqual(digest(self.f.read_bytes()), b["artifact"])

    def test_calibration(self):
        from unittest.mock import patch

        from sweatkit.images import calibrate, profile

        with patch("sweatkit.images.CACHE", self.d):
            result = calibrate(HW, 3)
            self.assertEqual(result["checksum"], 133693440)
            self.assertEqual(profile(HW), result)
            self.assertIsNone(profile(dict(HW, os_version="different")))
            graph = Graph({1: Node(1, "sum8")}, 1)
            self.assertEqual(plan(HW, graph, LOCAL)["kernel"], result["kernel"])
            other = next(t for t in TARGETS if t != LOCAL)
            self.assertEqual(plan(HW, graph, other)["tuning"], "baseline")

    def test_canvas_live(self):
        graph = Graph({1: Node(1, "constant", value=0x339933), 2: Node(2, "clear", (1,))}, 2, 8, 8)
        chain = create(graph)
        before = self.deploy(chain)
        session = Preview(self.f, HW, self.d)
        self.addCleanup(session.close)
        self.assertTrue(session.tick().endswith(bytes.fromhex("339933") * 64))
        newer = evolve(chain, update(graph, 1, value=0xEEEE00))
        publish(self.f, newer, plan(HW, graph, LOCAL), before["artifact"])
        self.assertTrue(session.tick().endswith(bytes.fromhex("eeee00") * 64))
        self.assertEqual(session.swaps, 1)

    def test_byte_output_and_math(self):
        nodes = {
            1: Node(1, "input"),
            2: Node(2, "constant", value=3),
            3: Node(3, "constant", value=(1 << 64) - 1),
            4: Node(4, "constant"),
            5: Node(5, "constant", value=0x3400000000000000),
        }
        expected = bytearray()
        for op, inputs, low in [
            ("length", (), 4),
            ("byte", (2,), 100),
            ("add", (1, 2), 20),
            ("sub", (1, 2), 14),
            ("mul", (1, 2), 51),
            ("div", (1, 2), 5),
            ("mod", (1, 2), 2),
            ("div", (1, 4), 0),
            ("mod", (1, 4), 17),
            ("and", (1, 2), 1),
            ("or", (1, 2), 19),
            ("xor", (1, 2), 18),
            ("shl", (1, 2), 136),
            ("shr", (1, 2), 2),
            ("equal", (2, 2), 1),
            ("less", (3, 1), 0),
            ("signed_less", (3, 1), 1),
            ("select", (4, 1, 2), 3),
            ("frame", (), 1),
            ("buttons", (), 16),
            ("min", (1, 2), 3),
            ("max", (1, 2), 17),
            ("popcount", (3,), 64),
            ("swap64", (5,), 52),
            ("add", (3, 2), 2),
        ]:
            i = len(nodes) + 1
            nodes[i] = Node(i, op, inputs)
            nodes[i + 1] = Node(i + 1, "stdout_byte", (i,))
            expected.append(low)
        self.deploy(create(Graph(nodes, 1)))
        self.assertEqual(
            sp.check_output([self.f, "17", "--stdin", "--buttons", "16"], input=b"abcd"), expected
        )

    def test_draw_order_and_clipping(self):
        nodes = {
            1: Node(1, "constant", value=2**64 - 1),
            2: Node(2, "constant", value=3),
            3: Node(3, "constant", value=0x123456),
            4: Node(4, "rect", (1, 1, 2, 2, 3)),
            5: Node(5, "constant", value=1),
            6: Node(6, "pixel", (5, 5, 3)),
        }
        self.deploy(create(Graph(nodes, 6, 4, 4)))

        def at(x, y):
            return int(sp.check_output([self.f, "--pick", str(x), str(y)]))

        self.assertEqual([at(0, 0), at(1, 1), at(2, 2)], [4, 6, 0])

    def test_no_write_on_conflict(self):
        self.deploy()
        before = self.f.read_bytes()
        from sweatkit.images import locked

        updated = evolve(self.start, update(FIXTURE, 2, value=28))
        settings = plan(HW, FIXTURE, LOCAL)
        with locked(self.f), self.assertRaises(ValueError):
            publish(self.f, updated, settings, digest(before))
        with self.assertRaises(ValueError):
            publish(self.f, updated, settings, "stale")
        self.assertEqual(before, self.f.read_bytes())


if __name__ == "__main__":
    unittest.main()

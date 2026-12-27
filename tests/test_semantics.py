"""Verify the operation dictionary against wire signatures, validation and execution."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from sweatkit import images, model
from sweatkit import modules as m
from sweatkit import semantics as s
from sweatkit.hardware import probe
from sweatkit.machine import Image
from sweatkit.sim import simulate


def program(steps, *, bits=32, extra=()):
    rows = [["m", "module"], ["m.run", "fn"], *extra]
    rows.extend(["m.run." + label, op, *args] for label, op, *args in steps)
    return m.Index(m.Program.new(bits, "m.run", rows))


def one_step(op, bits):
    args = {
        "dst": "r2",
        "lhs": "r0",
        "rhs": "r1",
        "src": "r1",
        "addend": "n",
        "index": "r0",
        "step": "m.run.done",
        "function": "m.id",
        "field": "m.word",
        "imm": 4,
        "small": 12,
        "shift": 1,
        "width": 7,
    }
    step = ["op", op, *[args[k] for k in m.SIG[op]]]
    steps = [step]
    if op != "ret":
        steps.append(["done", "ret", "r2" if "dst" in m.SIG[op] else "r0"])
    return program(
        steps,
        bits=bits,
        extra=[["m.id", "fn"], ["m.id.return", "ret", "r0"], ["m.word", "field", 0, "u8"]],
    )


class Contracts(unittest.TestCase):
    def test_complete_ordered_versioned_and_isolated(self):
        for fmt, ops in (("SWT5", m.OPS), ("SWT4", model.OPS)):
            descriptions = set()
            for opcode, op in enumerate(ops):
                with self.subTest(format=fmt, op=op):
                    row = s.describe(fmt, op)
                    self.assertEqual(row["schema"], s.SCHEMA)
                    self.assertEqual((row["format"], row["op"], row["opcode"]), (fmt, op, opcode))
                    names = m.SIG[op] if fmt == "SWT5" else model.SPEC[opcode][1].split()
                    self.assertEqual([a["name"] for a in row["operands"]], names)
                    self.assertTrue(all(a["kind"] and a["role"] for a in row["operands"]))
                    self.assertTrue(row["effects"])
                    self.assertTrue(all(isinstance(e, str) for e in row["effects"]))
                    self.assertGreater(len(row["description"]), 15)
                    self.assertNotIn(row["description"], descriptions)
                    descriptions.add(row["description"])
                    raw = json.dumps(row)
                    self.assertLess(len(raw), 2000)
                    self.assertEqual(json.loads(raw), row)
                    row["effects"].clear()
                    self.assertTrue(s.describe(fmt, op)["effects"])
        self.assertEqual(set(s._SWT5), set(m.OPS))
        self.assertEqual(set(s._SWT4), set(model.OPS))

    def test_unknown_queries_fail_closed(self):
        for args in [
            ("SWT1", "mov"),
            ("SWT4", "lit"),
            ("SWT5", "constant"),
            ("SWT4", "mul", 32),
            ("SWT5", "add", True),
            ("SWT5", "add", 32.0),
            ("SWT4", ["op"]),
        ]:
            with self.assertRaises(ValueError):
                s.describe(*args)
        with self.assertRaises(ValueError):
            s.bindings(one_step("ret", 32), "missing")
        with self.assertRaises(ValueError):
            s.graph_bindings({1: model.Node(1, "input")}, True)

    def test_every_portable_instruction_against_all_four_encoders(self):
        for op in sorted(m.CODE - m.DEVICE_CODE):
            for bits in (32, 64):
                with self.subTest(op=op, bits=bits):
                    row = s.describe("SWT5", op, bits)
                    self.assertEqual(row["available"], bits in row["supported_bits"])
                    if not row["available"]:
                        self.assertEqual(row["native_isa"], [])
                        with self.assertRaises(ValueError):
                            one_step(op, bits)
                        continue
                    idx = one_step(op, bits)
                    simulate(idx, 0, 1, b"\x07" * 8)
                    bound = s.bindings(idx, "m.run.op")
                    self.assertEqual(bound["effects"], row["effects"])
                    for isa in m.DEVICES:
                        if isa in row["native_isa"]:
                            self.assertTrue(Image(idx, isa).data)
                        else:
                            with self.assertRaises(ValueError):
                                Image(idx, isa)

    def test_floating_point_and_barriers(self):
        for bits in (32, 64):
            row = s.describe("SWT5", "fdiv", bits)
            self.assertEqual(set(row["native_isa"]), {"aarch64", "x86_64"})
            one = 0x3F800000 if bits == 32 else 0x3FF0000000000000
            inf = 0x7F800000 if bits == 32 else 0x7FF0000000000000
            self.assertEqual(int(simulate(one_step("fdiv", bits), one, 0)["result"]), inf)
        barriers = s.describe("SWT5", "fence", 32)["barriers"]
        for isa, encoding in {
            "thumbv7m": "bff35f8f",
            "xtensa": "c02000",
            "rv32im": "0f00f00f",
            "aarch64": "bf3f03d5",
            "x86_64": "0faef0",
        }.items():
            self.assertIn(isa, barriers)
            image = Image(one_step("fence", 32), isa)
            start, end = image.ranges["m.run.op"]
            self.assertEqual(image.data[start:end], bytes.fromhex(encoding))

    def test_opaque_limits_and_no_blob_expansion(self):
        raw = bytes.fromhex("7047")
        idx = program([["op", "native", "thumbv7m", raw]])
        self.assertEqual(Image(idx, "thumbv7m").data, raw)
        with self.assertRaises(ValueError):
            Image(idx, "rv32im")
        with self.assertRaises(ValueError):
            simulate(idx)
        self.assertEqual(s.describe("SWT5", "native")["alignment_bytes"]["thumbv7m"], 2)
        self.assertIn("effects.unknown", s.bindings(idx, "m.run.op")["effects"])
        idx = program(
            [["return", "ret", "r0"]],
            extra=[
                ["m.asset", "asset", "/x", "text/plain", b"x" * 100_000],
                ["m.case", "case", 0, 0, b"x" * 100_000, 0, b""],
            ],
        )
        for name, arg in [("m.asset", "bytes"), ("m.case", "input")]:
            row = s.bindings(idx, name)
            self.assertEqual(row["resolved"][arg], {"bytes": 100_000})
            self.assertLess(len(json.dumps(row)), 850)
        self.assertFalse(s.bindings(idx, "m.case")["check_memory"])

    def test_device_contracts_distinguish_edit_and_io_permissions(self):
        body = " ".join(s.describe("SWT5", "native")["constraints"])
        self.assertIn("--device", body)
        self.assertNotIn("--io-once", body)
        for op in ("bus", "pin", "send", "transfer", "invoke"):
            rule = " ".join(s.describe("SWT5", op)["constraints"])
            self.assertIn("--io-once", rule, op)
            self.assertNotIn("--device", rule)


class RegisterAndMemoryFlow(unittest.TestCase):
    def test_control_flow_diamond_and_loop(self):
        idx = program(
            [
                ["test", "jz", "r0", "m.run.right"],
                ["left", "lit", "r2", 8],
                ["skip", "jump", "m.run.merge"],
                ["right", "lit", "r2", 9],
                ["merge", "addi", "r2", "r2", "m.inc"],
                ["dec", "subi", "r1", "r1", 1],
                ["repeat", "jnz", "r1", "m.run.merge"],
                ["done", "ret", "r2"],
            ],
            extra=[["m.inc", "const", 1]],
        )
        branch = s.bindings(idx, "m.run.test")
        self.assertEqual(branch["fallthrough"], "m.run.left")
        self.assertEqual(branch["branch"]["target"], "m.run.right")
        self.assertNotIn("fallthrough", s.bindings(idx, "m.run.skip"))
        self.assertNotIn("fallthrough", s.bindings(idx, "m.run.done"))
        merged = s.bindings(idx, "m.run.merge")
        self.assertEqual(merged["dependencies"], ["m.inc"])
        self.assertEqual(merged["resolved"]["small"], 1)
        self.assertEqual(
            merged["register_inputs"]["r2"],
            {"definitions": ["m.run.left", "m.run.merge", "m.run.right"], "truncated": False},
        )
        self.assertEqual(simulate(idx, 0, 2)["result"], "11")
        self.assertEqual(simulate(idx, 1, 2)["result"], "10")

    def test_call_contract_and_register_kills(self):
        idx = one_step("call", 32)
        row = s.bindings(idx, "m.run.op")
        self.assertEqual(row["callee"], "m.id")
        self.assertEqual(row["invalidates"], ["r1", "r2", "r3", "r4", "r5"])
        self.assertEqual(row["reads"], ["r0", "r1", "n"])
        self.assertEqual(row["writes"], ["r0"])
        self.assertEqual(
            s.bindings(idx, "m.run.done")["register_inputs"]["r0"]["definitions"], ["m.run.op"]
        )
        with self.assertRaisesRegex(ValueError, "unassigned"):
            program(
                [["call", "call", "m.id"], ["invalid", "ret", "r1"]],
                extra=[["m.id", "fn"], ["m.id.done", "ret", "r1"]],
            )

    def test_static_field_and_index_units(self):
        idx = program(
            [["write", "write", "m.x", "r1"], ["read", "read", "r0", "m.x"], ["done", "ret", "r0"]],
            extra=[["m.x", "field", 2, "u16"]],
        )
        self.assertEqual(
            s.bindings(idx, "m.run.read")["memory"],
            {
                "access": "read",
                "field": "m.x",
                "bytes": 2,
                "offset": 2,
                "type": "u16",
                "endian": "little",
            },
        )
        self.assertEqual(simulate(idx, 0, 0xC0FFEE)["memory"], b"\0\0\xee\xff")
        with self.assertRaises(ValueError):
            simulate(idx, data=b"\0" * 3)
        idx = one_step("at16", 32)
        self.assertEqual(s.bindings(idx, "m.run.op")["memory"]["index_unit"], "elements")
        self.assertEqual(simulate(idx, 1, 0, b"\0\0\xee\xff")["result"], str(0xFFEE))
        self.assertEqual(simulate(idx, 1, 0, b"\0\0\xee")["result"], "0")
        self.assertEqual(simulate(one_step("put16", 32), 1, 1, b"abc")["memory"], b"abc")
        self.assertEqual(s.describe("SWT5", "put16")["memory"]["out_of_bounds"], "ignore")
        self.assertNotIn("u64", s.describe("SWT5", "field", 32)["field_bytes"])

    def test_integer_edges_and_immediate_ranges(self):
        for op, a, b, expected in [
            ("umod", 33, 0, 33),
            ("udiv", 33, 0, 0),
            ("rev16", 0, 0xFADA1234, 0x3412),
            ("s8", 0, 0x80, 0xFFFFFF80),
            ("sar", 0, 0x80000000, 0xC0000000),
            ("shr", 0, 0x80000000, 0x40000000),
        ]:
            self.assertEqual(int(simulate(one_step(op, 32), a, b)["result"]), expected)
        for op, args in [
            ("addi", [4096]),
            ("shr", [32]),
            ("extract", [31, 2]),
            ("extract", [0, 0]),
        ]:
            with self.assertRaises(ValueError):
                program([["invalid", op, "r0", "r1", *args], ["done", "ret", "r0"]])
        self.assertEqual(s.describe("SWT5", "addi", 32)["operands"][-1]["max"], 4095)
        self.assertEqual(s.describe("SWT5", "shr", 32)["operands"][-1]["max"], 31)

    def test_panel_dispatch_and_aliases(self):
        controls = [[f"m.{op}", op, "m.x", i, 0, 1, 0, op] for i, op in enumerate(m.CONTROLS, 1)]
        idx = program(
            [["done", "ret", "r0"]],
            extra=[["m.x", "field", 0, "u32"], ["m.panel", "window", "Tank"], *controls],
        )
        self.assertEqual(
            s.bindings(idx, "m.button")["dispatch"], {"function": "m.run", "r0": 1, "r1": 1}
        )
        self.assertEqual(s.bindings(idx, "m.toggle")["memory"]["access"], "read/write")
        self.assertNotIn("dispatch", s.bindings(idx, "m.progress"))
        self.assertEqual(s.bindings(idx, "m.value")["memory"]["access"], "read")
        self.assertEqual(s.bindings(idx, "m.x")["consumer_count"], 6)

    def test_fanout_and_scan_cost_are_bounded(self):
        steps = [[f"literal{i}", "lit", "r2", "m.x"] for i in range(500)]
        idx = program([*steps, ["done", "ret", "r1"]], extra=[["m.x", "const", 9]])
        row = s.bindings(idx, "m.x")
        self.assertEqual(row["consumer_count"], 500)
        self.assertLessEqual(len(row["consumers"]), 8)
        self.assertTrue(row["consumers_truncated"])
        self.assertTrue(s.bindings(idx, "m.run.done")["register_inputs"]["r1"]["truncated"])


class GraphContracts(unittest.TestCase):
    def test_constant_and_delayed_edges(self):
        n = model.Node
        nodes = {
            1: n(1, "constant", value=2**64 - 1),
            2: n(2, "state", (3,), 9),
            3: n(3, "add", (1, 2)),
            4: n(4, "state", (4,)),
        }
        model.Graph(nodes, 3).encode()
        row = s.graph_bindings(nodes, 2)
        self.assertEqual(row["reads"], [])
        self.assertEqual(row["deferred_reads"], [3])
        self.assertEqual(row["immediate"], 9)
        self.assertEqual(s.graph_bindings(nodes, 3)["resolved"]["a"]["value"], 2**64 - 1)
        self.assertNotIn("value", s.graph_bindings(nodes, 3)["resolved"]["b"])
        self.assertEqual(s.graph_bindings(nodes, 4)["deferred_reads"], [4])
        self.assertEqual(s.describe("SWT4", "state")["immediate"]["bits"], 64)
        with self.assertRaises(ValueError):
            model.Graph({1: n(1, "add", (1, 1))}, 1).encode()

    def test_graph_index_units_and_bounded_consumers(self):
        n = model.Node
        nodes = {1: n(1, "constant", value=3), **{i: n(i, "be32", (1,)) for i in range(2, 257)}}
        model.Graph(nodes, 2).encode()
        row = s.graph_bindings(nodes, 2)["memory"]
        self.assertEqual(
            (row["offset"], row["bytes"], row["endian"], row["overrun_exit"]), (3, 4, "big", 3)
        )
        self.assertEqual(s.graph_bindings(nodes, 1)["consumer_count"], 255)
        self.assertTrue(s.graph_bindings(nodes, 1)["consumers_truncated"])

    def test_actual_swt4_host(self):
        target = probe()["target"]
        if not (images.PACKS / target).is_file():
            self.skipTest("local SWT4 pack missing")
        n = model.Node
        with tempfile.TemporaryDirectory() as tmp:

            def run(graph, *options, data=b""):
                path = Path(tmp) / ("sample.swt.exe" if os.name == "nt" else "sample.swt")
                images.stage(path, model.create(graph), target, 0, False)
                return subprocess.run(
                    [path, *options], input=data, capture_output=True, timeout=10, check=False
                )

            counter = model.Graph(
                {1: n(1, "constant", value=1), 2: n(2, "state", (3,), 5), 3: n(3, "add", (1, 2))}, 2
            )
            self.assertEqual(run(counter, "--frame", "3").stdout, b"7\n")
            stream = model.Graph(
                {
                    1: n(1, "constant", value=321),
                    2: n(2, "stdout_byte", (1,)),
                    3: n(3, "stdout_byte", (2,)),
                },
                3,
            )
            self.assertEqual(run(stream).stdout, b"AA")
            load = model.Graph({1: n(1, "constant", value=1), 2: n(2, "le32", (1,))}, 2)
            self.assertEqual(run(load, "--stdin", data=b"z\x01\x02\x03\x04").stdout, b"67305985\n")
            self.assertEqual(run(load, "--stdin", data=b"z\x01\x02\x03").returncode, 3)


if __name__ == "__main__":
    unittest.main()

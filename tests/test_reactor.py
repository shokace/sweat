"""SWT5 request/response turns. All files and any live document slots are temporary."""

import argparse
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import code_mode, hardware, native, providers, reactor, runtime, sim
from sweatkit.modules import Index, Program

SEED = b"private initial bytes"
PAYLOAD = b"local data\x00\xff"
PAIR = "notes.local"
LOAD = PAIR + "/load"
SAVE = PAIR + "/save"
TARGET = hardware.probe()["target"]


def transfer(bits=32):
    # Both events reuse the same cell. One successful read triggers a create.
    return Index(
        Program.new(
            bits,
            "m.step",
            [
                ["m", "module"],
                ["m.length", "field", 0, "u32"],
                ["m.status", "field", 4, "u32"],
                ["m.body", "field", 8, "u8"],
                ["m.event", "field", 40, "u32"],
                ["m.reply", "field", 44, "u32"],
                ["m.load", "service", PAIR, "load", 7, "m.length", 32],
                ["m.save", "service", PAIR, "save", 9, "m.length", 32],
                ["m.initial", "seed", "m.body", SEED.hex()],
                ["m.step", "fn"],
                ["m.step.a", "write", "m.event", "r0"],
                ["m.step.b", "write", "m.reply", "r1"],
                ["m.step.first", "jz", "r0", "m.step.load"],
                ["m.step.status", "read", "r2", "m.status"],
                ["m.step.failed", "jnz", "r2", "m.step.stop"],
                ["m.step.seven", "lit", "r2", 7],
                ["m.step.other", "jne", "r0", "r2", "m.step.stop"],
                ["m.step.save", "lit", "r2", 9],
                ["m.step.submit", "ret", "r2"],
                ["m.step.load", "lit", "r2", 7],
                ["m.step.request", "ret", "r2"],
                ["m.step.stop", "lit", "r2", 0],
                ["m.step.done", "ret", "r2"],
            ],
        )
    )


def repeat(capacity=0, size=0, event=1, extra=()):
    return Index(
        Program.new(
            32,
            "m.step",
            [
                ["m", "module"],
                ["m.cell", "field", 4, "u32"],
                ["m.ask", "service", "agent", "ask", 1, "m.cell", capacity],
                ["m.size", "seed", "m.cell", struct.pack("<I", size).hex()],
                ["m.step", "fn"],
                *extra,
                ["m.step.ask", "lit", "r0", event],
                ["m.step.end", "ret", "r0"],
            ],
        )
    )


class OfflineTests(unittest.TestCase):
    def test_longest_declarations_fit_mcp(self):
        module = "a" * 63
        field = module + "." + "b" * 63
        interface = ".".join([module] * 3)
        entry = module + ".step"
        declarations = [
            [
                f"{module}.{'s' * 61}{i:02d}",
                "service",
                interface,
                "m" * 63,
                0xFFFFFFFF - i,
                field,
                0,
            ]
            for i in range(17)
        ]
        program = Program.new(
            32,
            entry,
            [
                [module, "module"],
                [field, "field", 0, "u32"],
                *declarations,
                [entry, "fn"],
                [entry + ".done", "ret", "r0"],
            ],
        )
        index = Index(Program.decode(program.encode()))
        page = reactor.services(index, limit=16)
        self.assertEqual(page["next_start"], 16)
        code_mode.clean(page, code_mode.MAX_RETURN, final=True)

    def test_paged_discovery(self):
        idx = transfer()
        first = reactor.services(idx, limit=1)
        self.assertEqual((first["total"], first["span"], first["seed_count"]), (2, 48, 1))
        self.assertEqual(
            first["items"][0],
            dict(
                name="m.load",
                interface=PAIR,
                method="load",
                event=7,
                field="m.length",
                offset=0,
                capacity=32,
            ),
        )
        second = reactor.services(idx, first["next_start"])
        self.assertEqual(second["items"][0]["event"], 9)
        self.assertIsNone(second["next_start"])
        self.assertNotIn(SEED.hex(), json.dumps(first))
        for start, limit in ((-1, 1), (False, 1), (0, 0), (0, 17), (0, True)):
            with self.assertRaises(ValueError):
                reactor.services(idx, start, limit)

    def test_offline_never_opens_providers_or_workers(self):
        idx = transfer()
        with (
            patch.object(providers, "Providers", side_effect=AssertionError),
            patch.object(runtime, "Worker", side_effect=AssertionError),
        ):
            plan = reactor.scenario(idx)
            self.assertEqual((plan["state"], plan["pending"]["event"]), ("waiting", 7))
            self.assertEqual(plan["pending"]["request_hex"], "")
            self.assertIn(SEED.hex(), plan["memory"])
            mock = [{"event": 7, "hex": PAYLOAD.hex()}]
            half = reactor.scenario(idx, mock)
            self.assertEqual(half["pending"]["event"], 9)
            self.assertEqual(half["pending"]["request_hex"], PAYLOAD.hex())
            self.assertEqual(
                bytes.fromhex(half["memory"]),
                struct.pack("<II32sII", len(PAYLOAD), 0, PAYLOAD, 7, len(PAYLOAD)),
            )
            turns = []

            def bounded(index, a, b, data):
                turns.append((a, b))
                return sim.simulate(index, a, b, data)

            finished = reactor.scenario(idx, mock + [{"event": 9}], simulate=bounded)
            self.assertEqual(turns, [(0, 0), (7, len(PAYLOAD)), (9, 0)])
            self.assertTrue(finished["done"])
            self.assertIsNone(finished["pending"])
            self.assertEqual(finished["calls"], 3)
            self.assertEqual(
                bytes.fromhex(finished["memory"]), bytes(40) + struct.pack("<II", 9, 0)
            )

    def test_failure_status_and_limits(self):
        idx = transfer(64)
        failed = reactor.scenario(idx, [{"event": 7, "status": providers.NOT_FOUND}])
        self.assertEqual(failed["state"], "done")
        self.assertEqual(len(failed["events"]), 1)
        self.assertEqual(
            bytes.fromhex(failed["memory"]),
            struct.pack("<II32sII", 0, providers.NOT_FOUND, b"", 7, 0),
        )
        result = reactor.scenario(repeat(), [{"event": 1}] * 64, limit=64)
        self.assertEqual(
            (result["state"], result["calls"], len(result["events"])), ("limit", 65, 64)
        )
        self.assertLess(len(json.dumps(result)), 12 << 10)
        big = reactor.scenario(repeat(65536, 65536))
        self.assertEqual(big["memory"]["bytes"], 65548)
        self.assertTrue(big["pending"]["truncated"])
        self.assertLess(len(json.dumps(big)), 4096)
        for limit in (-1, 0, True, 65):
            with self.assertRaises(ValueError):
                reactor.scenario(idx, limit=limit)

    def test_invalid_replies_or_requests_fail_closed(self):
        idx = transfer()
        for replies in (
            {},
            [{"event": 7, "extra": 1}],
            [{"event": 7, "status": False}],
            [{"event": 7, "status": 9}],
            [{"event": 7, "status": 2, "hex": "01"}],
            [{"event": 7, "hex": "a"}],
            [{"event": 7, "hex": "00 11"}],
            [{"event": 7, "hex": "00" * 33}],
            [{"event": 7, "hex": None}],
            [{"event": 9}],
            [{"event": 8}],
            [{"event": True}],
            [{"event": 7, "status": 1}, {"event": 9}],
        ):
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                reactor.scenario(idx, replies)
        with self.assertRaisesRegex(ValueError, "capacity"):
            reactor.scenario(repeat(), [{"event": 1, "hex": "00"}])
        with self.assertRaisesRegex(ValueError, "capacity"):
            reactor.scenario(repeat(1, 2))
        with self.assertRaisesRegex(ValueError, "undeclared"):
            reactor.scenario(repeat(event=2))
        with patch.object(reactor, "MAX_MOCK", 1), self.assertRaisesRegex(ValueError, "budget"):
            reactor.scenario(idx, [{"event": 7, "hex": "00"}, {"event": 9, "hex": "01"}])

    def test_work_and_program_guards(self):
        with patch.object(reactor, "MAX_SCAN", 16), self.assertRaisesRegex(ValueError, "budget"):
            reactor.scenario(repeat(extra=[["m.step.sum", "sum8", "r2"]]))
        with patch.object(reactor, "MAX_STEPS", 3), self.assertRaisesRegex(ValueError, "steps"):
            reactor.scenario(repeat(), [{"event": 1}])
        with self.assertRaisesRegex(ValueError, "structured"):
            reactor.scenario(repeat(extra=[["m.step.wait", "wait_cycles", 1]]))
        opaque = Index(
            Program.new(
                32,
                "m.step",
                [
                    ["m", "module"],
                    ["m.cell", "field", 0, "u32"],
                    ["m.ask", "service", "agent", "ask", 1, "m.cell", 0],
                    ["m.step", "fn"],
                    ["m.step.raw", "native", "x86_64", "c3"],
                ],
            )
        )
        with self.assertRaisesRegex(ValueError, "structured"):
            reactor.scenario(opaque)
        plain = Index(
            Program.new(32, "m.f", [["m", "module"], ["m.f", "fn"], ["m.f.end", "ret", "r0"]])
        )
        with self.assertRaisesRegex(ValueError, "no services"):
            reactor.scenario(plain)


class InteractionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / "transfer.swt"
        self.app.write_bytes(transfer().p.portable())
        self.infile = self.root / "incoming"
        self.output = self.root / "outgoing"
        self.config = self.root / "grant.json"
        self.replies = self.root / "replies.json"
        self.table = {
            LOAD: dict(kind="document", op="read", path=str(self.infile)),
            SAVE: dict(kind="document", op="create", path=str(self.output)),
        }
        self.config.write_text(json.dumps(self.table))
        self.replies.write_text(json.dumps([{"event": 7, "hex": PAYLOAD.hex()}, {"event": 9}]))
        self.parser = argparse.ArgumentParser()
        reactor.options(self.parser.add_subparsers(dest="cmd"))

    def run_cli(self, *args):
        return reactor.execute(self.parser.parse_args(["interact", str(self.app), *map(str, args)]))

    def preview(self):
        return self.run_cli("--grants", self.config)

    def assert_private(self, report):
        text = json.dumps(report)
        for secret in (str(self.root), SEED.hex(), PAYLOAD.hex(), "request_hex", '"memory"'):
            self.assertNotIn(secret, text)

    def test_mock_and_review_are_offline(self):
        with (
            patch.object(providers.Providers, "__enter__", side_effect=AssertionError),
            patch.object(runtime, "Worker", side_effect=AssertionError),
        ):
            result = self.run_cli("--replies", self.replies)
            self.assertTrue(result["done"])
            self.assertEqual(result["mode"], "simulation")
            preview = self.preview()
        self.assertEqual(preview["mode"], "preview")
        self.assertEqual(preview["simulation"]["state"], "waiting")
        self.assert_private(preview)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.infile.exists())

    def test_mcp_can_only_supply_mocks(self):
        with (
            code_mode.API(self.root, direct_only=True) as api,
            patch.object(providers, "Providers", side_effect=AssertionError),
            patch.object(runtime, "Worker", side_effect=AssertionError),
        ):

            def invoke(op):
                return api.call("execute", {"file": self.app.name, "ops": [op]})["result"]

            self.assertEqual(invoke(["services"])["total"], 2)
            self.assertEqual(invoke(["scenario"])["pending"]["event"], 7)
            result = invoke(["scenario", json.loads(self.replies.read_text())])
            self.assertTrue(result["done"])
            for op in (
                ["interact", self.table],
                ["scenario", [{"event": 7, "grants": self.table}]],
                {"call": "scenario", "kw": {"native": True}},
                {"call": "scenario", "kw": {"simulate": "override"}},
            ):
                with self.assertRaises(ValueError):
                    invoke(op)

    def test_receipt_binds_artifact_grants_and_limit(self):
        receipt = self.preview()["receipt"]
        changed = dict(self.table, **{SAVE: dict(self.table[SAVE], path=str(self.root / "new"))})
        with (
            patch.object(runtime, "Worker", side_effect=AssertionError),
            patch.object(providers.Providers, "__enter__", side_effect=AssertionError),
        ):
            for extras in (["--limit", 5], []):
                if not extras:
                    self.config.write_text(json.dumps(changed))
                with self.assertRaisesRegex(ValueError, "receipt"):
                    self.run_cli("--grants", self.config, "--apply", receipt, *extras)
            self.config.write_text(json.dumps(self.table))
            self.app.write_bytes(transfer().p.portable())
            with self.assertRaisesRegex(ValueError, "receipt"):
                self.run_cli("--grants", self.config, "--apply", receipt)

    def test_strict_files_and_flags(self):
        for args in (
            ["--apply", "wrong"],
            ["--grants", self.config, "--replies", self.replies],
            ["--grants", self.config, "--native"],
        ):
            with self.assertRaises(ValueError):
                self.run_cli(*args)
        for value in (
            '{"k":1,"k":2}',
            '{"notes.local/load":{"kind":"clock","op":"unix_ns","op":"monotonic_ns"}}',
            json.dumps({"wrong/key": self.table[LOAD]}),
            json.dumps({LOAD: dict(self.table[LOAD], extra="x")}),
            "[]",
            "null",
            "x" * ((1 << 20) + 1),
        ):
            self.config.write_text(value)
            with self.assertRaises(ValueError):
                self.preview()
        self.config.unlink()
        with self.assertRaises(ValueError) as err:
            self.preview()
        self.assertNotIn(str(self.root), str(err.exception))

    def test_native_mismatch_stops_before_provider_call(self):
        receipt = self.preview()["receipt"]
        with (
            patch.object(runtime, "Worker") as worker,
            patch.object(providers.Providers, "call", side_effect=AssertionError) as call,
        ):
            worker.return_value.__enter__.return_value.send.return_value = (7, bytes(48))
            with self.assertRaisesRegex(ValueError, "stopped"):
                self.run_cli("--grants", self.config, "--apply", receipt)
            call.assert_not_called()

    @unittest.skipUnless((native.NATIVE_PACKS / (TARGET + "-0")).is_file(), "needs local host")
    def test_native_replay_and_document_calls(self):
        self.infile.write_bytes(PAYLOAD)
        with patch.object(providers.Providers, "__enter__", side_effect=AssertionError):
            mocked = self.run_cli("--native", "--replies", self.replies)
        self.assertEqual(mocked["mode"], "native")
        self.assertFalse(self.output.exists())
        result = self.run_cli("--grants", self.config, "--apply", self.preview()["receipt"])
        self.assert_private(result)
        self.assertTrue(result["execution"]["done"])
        self.assertEqual(result["execution"]["events"], mocked["events"])
        self.assertEqual(self.output.read_bytes(), PAYLOAD)
        self.config.write_text("{}")
        denied = self.run_cli("--grants", self.config, "--apply", self.preview()["receipt"])
        self.assertEqual([x["status"] for x in denied["execution"]["events"]], [providers.DENIED])

    @unittest.skipUnless((native.NATIVE_PACKS / (TARGET + "-0")).is_file(), "needs local host")
    def test_live_limit_stops_before_next_effect(self):
        self.infile.write_bytes(PAYLOAD)
        options = ["--grants", self.config, "--limit", 1]
        receipt = self.run_cli(*options)["receipt"]
        report = self.run_cli(*options, "--apply", receipt)
        self.assert_private(report)
        run = report["execution"]
        self.assertEqual((run["state"], run["calls"], run["pending"]["event"]), ("limit", 2, 9))
        self.assertEqual([x["event"] for x in run["events"]], [7])
        self.assertFalse(self.output.exists())

    @unittest.skipUnless((native.NATIVE_PACKS / (TARGET + "-0")).is_file(), "needs local host")
    def test_no_retry_or_private_exception_in_report(self):
        with patch.object(providers.Providers, "call", side_effect=OSError(str(self.root))) as call:
            with self.assertRaisesRegex(ValueError, "earlier actions") as err:
                self.run_cli("--grants", self.config, "--apply", self.preview()["receipt"])
            self.assertNotIn(str(self.root), str(err.exception))
            self.assertEqual(call.call_count, 1)

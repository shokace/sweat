"""Cross the dry-run, physical-authorization and offline data boundaries on fake devices."""

import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from sweatkit import bus, code_mode, device, modules, native, onboard, sim


def image(extra=None):
    rows = [
        ["m", "module"],
        ["m.run", "fn"],
        ["m.run.read", "read", "r2", "m.status"],
        ["m.run.step", "addi", "r2", "r2", 1],
        ["m.run.store", "write", "m.out", "r2"],
        ["m.run.return", "ret", "r2"],
        ["m.status", "field", 0, "u8"],
        ["m.out", "field", 1, "u8"],
        ["m.bus", "bus", "i2c", 0x27, 100000, 0],
        ["m.id", "transfer", "m.bus", "00", "m.status", 1],
        ["m.guard", "expect", "m.bus", "m.status", "20", "f0"],
        ["m.calc", "invoke", "m.bus", "m.run"],
        ["m.write", "sendmem", "m.bus", "m.out", 1],
    ]
    rows += extra or []
    return native.extract(modules.Program.new(32, "m.run", rows).portable())


class TestDevices(unittest.TestCase):
    def test_require_readback_check_before_write(self):
        c = image()
        pause = bus.run(c.index)
        self.assertEqual(pause["state"], "needs_reply")
        self.assertEqual(pause["pending"], dict(path="m.id", bytes=1, index=0))
        for bad in ({"invalid": "25"}, {"m.id": "21ff"}, {"m.id": "ff"}):
            with self.assertRaises(ValueError):
                bus.run(c.index, replies=bad)
        out = bus.run(c.index, replies={"m.id": "2f"})
        self.assertEqual(out["memory"]["hex"], "2f30")
        self.assertEqual(out["trace"][-1]["hex"], "30")
        self.assertEqual(out["completed_transfers"], 2)

    def test_caps_and_pagination(self):
        for row in (
            ["pause", "m.bus", 1000001],
            ["pin", "m.bus", "cs", 1],
            ["pin", "m.bus", "led", 2],
            ["send", "m.bus", "00" * 128],
            ["transfer", "m.bus", "01", "m.status", 127],
            ["sendmem", "m.bus", "m.out", 0],
            ["expect", "m.bus", "m.status", "00", "00"],
            ["repeat", "m.bus", 10000000, "ff"],
            ["invoke", "m.bus", "m.unknown"],
        ):
            with self.subTest(op=row[0]), self.assertRaises(ValueError):
                image([["m.ex", *row]])
        c = image([["m.rep", "repeat", "m.bus", 64, "0123"]])
        out = bus.run(c.index, replies={"m.id": "21"}, limit=2, start=3)
        self.assertEqual(out["trace"][-1]["chunks"], 2)
        self.assertEqual(out["trace"][-1]["write_bytes"], 128)
        self.assertEqual(out["next"], None)
        self.assertEqual(bus.run(c.index, limit=1, replies={"m.id": "20"})["next"], 1)

    def test_actual_adapter_requires_matching_receipt_and_is_single_use(self):
        c = image()
        options = dict(adapter="linux", device="/dev/i2c-1", lines={})
        with patch("sweatkit.linux_bus.LinuxBus") as fake:
            driver = fake.return_value.__enter__.return_value
            job = device.Binding(c, **options)
            receipt = job.preview()["receipt"]
            for variant in (dict(device="/dev/i2c-2"), dict(a=3), dict(hex="ab")):
                new = device.Binding(c, **{**options, **variant})
                with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                    new.apply(receipt)
            fake.return_value.__enter__.assert_not_called()
            driver.transfer.side_effect = [b"\x22", b""]
            result = job.apply(receipt)["execution"]
            self.assertEqual(result["memory"]["hex"], "2223")
            driver.transfer.assert_called_with(b"\x23", 0)
            with self.assertRaisesRegex(ValueError, "used"):
                job.apply(receipt)
            driver.transfer.reset_mock()
            driver.transfer.side_effect = [b"\x10"]
            with self.assertRaisesRegex(ValueError, "may have taken effect"):
                device.Binding(c, **options).apply(receipt)
            self.assertEqual(driver.transfer.call_count, 1)

    def test_operator_receipt_is_not_callable_in_a_guest_batch(self):
        with tempfile.TemporaryDirectory() as d, patch("sweatkit.linux_bus.LinuxBus") as fake:
            file = Path(d) / "screen.swt"
            initial = image().raw
            file.write_bytes(initial)
            opts = dict(adapter="linux", device="/dev/i2c-1")
            args = dict(file=file.name, ops=[["apply_io", opts]])
            with code_mode.API(d, direct_only=True) as host:
                ticket = host.call("execute", dict(file=file.name, ops=[["binding", opts]]))[
                    "result"
                ]["receipt"]
                with self.assertRaises(ValueError):
                    host.call("execute", args)
            with code_mode.API(d, direct_only=True, io_once=ticket) as host:
                self.assertTrue(host.tools()[1]["annotations"]["openWorldHint"])
                for bad in (
                    args["ops"] + [["test"]],
                    [["apply_io", dict(opts, a=1)]],
                    [{"call": "apply_io", "args": [opts]}],
                ):
                    with self.assertRaises(ValueError):
                        host.call("execute", dict(args, ops=bad))
                fake.return_value.__enter__.assert_not_called()
                fake.return_value.__enter__.return_value.transfer.side_effect = [b"\x2a", b""]
                self.assertEqual(host.call("execute", args)["status"], "applied")
                with self.assertRaises(ValueError):
                    host.call("execute", args)
                self.assertEqual(fake.return_value.__enter__.call_count, 1)
                self.assertEqual(file.read_bytes(), initial)

    def test_onboard_recovery_and_byte_ownership(self):
        c = image()
        for chip, sda, scl in (("esp32", 21, 22), ("esp32c3", 4, 5), ("esp32s3", 12, 13)):
            part = onboard.Partition(c.index, chip, dict(sda=sda, scl=scl), period=1000, hex="ab01")
            self.assertEqual(onboard.recover(part.raw).index.p, c.p)
            for path in ("m.calc", "m.run.step", "m.status"):
                for r in part.range(path):
                    for i in [0, r["size"] - 1]:
                        self.assertEqual(part.at(r["offset"] + i)["owner"], path)
            raw = part.raw.ljust(onboard.CAPACITY, b"\xff")
            self.assertEqual(onboard.recover(raw).raw, part.raw)
            self.assertEqual(onboard.recover(bytes(onboard.OFFSET) + raw).raw, part.raw)
            corrupted = bytearray(part.raw)
            pos = part.report["offsets"]["script"]
            corrupted[pos] ^= 1
            with self.assertRaisesRegex(ValueError, "CRC"):
                onboard.recover(bytes(corrupted))
            corrupted[-4:] = onboard.CRC.pack(zlib.crc32(corrupted[:-4]))
            with self.assertRaisesRegex(ValueError, "differ"):
                onboard.recover(bytes(corrupted))
            with self.assertRaises(ValueError):
                onboard.recover(raw[:-1] + b"\0")
        for pins in (dict(sda=1, scl=2), dict(sda=21), dict(sda=21, scl=21)):
            with self.assertRaises(ValueError):
                onboard.Partition(c.index, "esp32", pins)

    def test_shadow_masks_and_permissions(self):
        def make(access="read-write", read="none", write="none", extra=None):
            rows = [
                ["m", "module"],
                ["m.reg", "register", "m.shadow", 0x40000000, access, read, write],
                ["m.shadow", "field", 0, "u8"],
                ["m.run", "fn"],
                ["m.run.out", "wrio", "m.reg", "r0"],
                ["m.run.in", "rdio", "r1", "m.reg"],
                ["m.run.end", "ret", "r1"],
            ]
            return modules.Index(modules.Program.new(32, "m.run", rows + (extra or [])))

        for action, want in (
            ("oneToClear", 0x05),
            ("oneToSet", 0xF5),
            ("oneToToggle", 0xA5),
            ("zeroToClear", 0x50),
            ("zeroToSet", 0x5F),
            ("zeroToToggle", 0x5A),
        ):
            r = sim.simulate(make(write=action), 0xF0, data=b"\x55", trace=3)
            # Update expected bytes independently using known source 0x55 and write 0xf0.
            self.assertEqual(r["memory"][0], want)
            self.assertEqual(r["trace"][0]["address"], 0x40000000)
        snap = sim.simulate(make(read="clear"), 7)
        self.assertEqual((snap["result"], snap["memory"]), ("7", b"\0"))
        field = ["m.ready", "bitfield", "m.reg", 0, 1, "read-only", "none", "none"]
        self.assertEqual(sim.simulate(make(extra=[field]), 0, data=b"\xff")["result"], "1")
        for bad in (
            dict(access="read-only"),
            dict(access="write-only"),
            dict(read="bad"),
            dict(extra=[field, ["m.bad", "bitfield", *field[2:]]]),
        ):
            with self.assertRaises(ValueError):
                make(**bad)

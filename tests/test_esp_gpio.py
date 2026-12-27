"""Trace MMIO pin ownership, admission, timer delays and serial detach with no hardware."""

import contextlib
import struct
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from sweatkit import esp_gpio, esp_map, esp_probe, esp_ram, machine, modules, native, semantics, sim


def pulse():
    # Synthetic test only. The driver declares the register policy and owns
    # every address, cycle and readback operation.
    rows = [["x", "module"], ["x.sample", "field", 0, "u8"], ["x.run", "fn"]]
    records = [
        ("disable", 0x3FF44028),
        ("enable", 0x3FF44024),
        ("mux", 0x3FF49040),
        ("mode", 0x3FF44090),
        ("route", 0x3FF44538),
        ("set", 0x3FF44008),
        ("lower", 0x3FF4400C),
        ("samplePad", 0x3FF4403C),
    ]
    for i, (name, addr) in enumerate(records):
        field = f"x.field{i}"
        rows.extend(
            [
                [field, "field", 4 + 4 * i, "u32"],
                [
                    "x." + name,
                    "register",
                    field,
                    addr,
                    "read-only" if name == "samplePad" else "write-only",
                    "none",
                    "none",
                ],
            ]
        )

    def write(label, reg, val):
        rows.extend(
            [
                ["x.run." + label + "Data", "lit", "r0", val],
                ["x.run." + label, "wrio", "x." + reg, "r0"],
            ]
        )

    for name, val in (
        ("disable", 4),
        ("lower", 4),
        ("mode", 0),
        ("route", 0x500),
        ("mux", 0x2600),
        ("enable", 4),
        ("set", 4),
    ):
        write(name, name, val)
    rows.extend(
        [
            ["x.run.hold", "wait_cycles", 1600000],
            ["x.run.input", "rdio", "r2", "x.samplePad"],
            ["x.run.bit", "extract", "r2", "r2", 2, 1],
            ["x.run.logs", "write", "x.sample", "r2"],
        ]
    )
    write("finish", "lower", 4)
    write("release", "disable", 4)
    rows.append(["x.run.return", "ret", "r2"])
    return modules.Program.new(32, "x.run", rows)


def change(name, op, *args):
    p = pulse()
    item = modules.Item.parse(["x.run." + name, op, *args])
    return modules.Index(
        replace(p, items=tuple(item if v.name == item.name else v for v in p.items))
    )


class GPIO(unittest.TestCase):
    def test_map_covers_complete_envelope_and_all_loaded_addresses(self):
        trial = esp_ram.Trial(modules.Index(pulse()), "esp32", gpio=2, repeat=True)
        cursor = 0
        for r in esp_map._spans(trial):
            self.assertEqual(r["image_offset"], cursor)
            self.assertGreater(r["size"], 0)
            for idx in {0, r["size"] - 1}:
                row = trial.locate(offset=cursor + idx)["owner"]
                self.assertEqual(r["path"], row["path"])
                if "address" in r:
                    self.assertEqual(row, trial.locate(address=r["address"] + idx)["owner"])
            cursor += r["size"]
        self.assertEqual(cursor, len(trial.raw))
        self.assertEqual(trial.locate(record="@entry.setup.stack")["owner"]["address"], trial.entry)
        self.assertEqual(
            trial.locate(record="x.sample")["owner"]["address"], trial.report["window_address"]
        )
        for kw in (dict(offset=cursor), dict(address=0), dict(offset=0, address=0)):
            with self.assertRaises(ValueError):
                trial.locate(**kw)

    def test_selective_pad_window(self):
        index = modules.Index(pulse())
        with self.assertRaises(ValueError):
            esp_ram.Trial(index, "esp32")
        t = esp_ram.Trial(index, "esp32", gpio=2)
        self.assertEqual(t.report["pad"]["samples"], [1])
        self.assertEqual(t.sample, b"\x01" + bytes(31))
        self.assertEqual(t.value, 1)
        self.assertEqual(t.report["pad"]["levels"], [[0, 1], [1600000, 0]])
        self.assertEqual(t.report["pad"]["final"], "released")
        for chip, pin in (
            ("esp32", 18),
            ("esp32", True),
            ("esp32", 6),
            ("esp32c3", 2),
            ("esp32s3", 2),
        ):
            with self.assertRaises(ValueError):
                esp_ram.Trial(index, chip, gpio=pin)
        with self.assertRaises(ValueError):
            esp_ram.Trial(index, "esp32", repeat=True)
        for edit in [
            ("setData", "lit", "r0", 5),
            ("setData", "mov", "r0", "r1"),
            ("setData", "lit", "r0", 0),
            ("bit", "extract", "r2", "r2", 1, 1),
            ("hold", "wait_cycles", esp_gpio.MAX_WAIT + 1),
            ("hold", "jump", "x.run.input"),
            ("release", "wrio", "x.lower", "r0"),
            ("finish", "wrio", "x.set", "r0"),
            ("muxData", "lit", "r0", 0x6600),
            ("routeData", "lit", "r0", 0x102),
        ]:
            with self.subTest(step=edit), self.assertRaises(ValueError):
                esp_ram.Trial(change(*edit), "esp32", gpio=2)

    def test_timer_is_architecture_specific(self):
        self.assertEqual(
            set(semantics.describe("SWT5", "wait_cycles")["native_isa"]), {"xtensa", "rv32im"}
        )
        for value in (0, 1 << 30):
            with self.assertRaises(ValueError):
                change("hold", "wait_cycles", value)
        idx = modules.Index(pulse())
        events = sim.simulate(idx, trace=80)["trace"]
        self.assertEqual(
            next(row["cycles"] for row in events if row["op"] == "wait_cycles"), 1600000
        )
        for arch in modules.PLATFORMS:
            if arch in ("xtensa", "rv32im"):
                im = machine.Image(idx, arch)
                pos, end = im.ranges["x.run.hold"]
                self.assertGreater(end - pos, 14)
            else:
                with self.assertRaises(ValueError):
                    machine.Image(idx, arch)

    def test_exact_native_section_and_mapping(self):
        raw, im = native.assemble(modules.Index(pulse()), "xtensa")
        c = native.extract(raw)
        t = esp_ram.Trial(c.index, "esp32", gpio=2, repeat=True, carrier=c)
        section = t.locate()["native"]
        self.assertEqual(section["source"], "stored native section")
        i, j = section["swt_offset"], section["image_offset"]
        self.assertEqual(t.raw[j : j + len(im.data)], raw[i:])
        self.assertTrue(t.report["repeat"])
        bad = native.extract(raw[:-1] + bytes([raw[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "stored target"):
            esp_ram.Trial(bad.index, "esp32", gpio=2, repeat=True, carrier=bad)
        self.assertNotEqual(t.raw, esp_ram.Trial(c.index, "esp32", gpio=2).raw)

    def test_detach_only_after_two_matching_cycles(self):
        trial = esp_ram.Trial(modules.Index(pulse()), "esp32", gpio=2, repeat=True)
        frame = trial.marker + struct.pack("<III", 1, 1600012, trial.fingerprint) + trial.sample
        for failure in (False, True):
            stream = Mock(in_waiting=80)
            stream.read.side_effect = [frame, frame[:-1] + b"\x55" if failure else frame]
            esp = Mock(_port=stream, CHIP_NAME="ESP32", IS_STUB=False, secure_download_mode=False)
            for name in (
                "uses_usb_jtag_serial",
                "uses_usb_otg",
                "get_secure_boot_enabled",
                "get_flash_encryption_enabled",
            ):
                getattr(esp, name).return_value = False
            reset = Mock()
            tool = SimpleNamespace(
                detect_chip=Mock(return_value=contextlib.nullcontext(esp)),
                load_ram=Mock(),
                reset=SimpleNamespace(HardReset=reset),
            )
            if failure:
                with self.assertRaises(ValueError):
                    esp_probe._session(tool, "/dev/cu.usbserial-FIXTURE", trial)
                reset.return_value.assert_called_once_with()
            else:
                r = esp_probe._session(tool, "/dev/cu.usbserial-FIXTURE", trial)
                self.assertTrue(r["second_cycle"]["verified"])
                self.assertFalse(r["reset_requested"])
                reset.assert_not_called()
            tool.load_ram.assert_called_once_with(esp, trial.raw)

    def test_mismatch_refuses_before_s3_setup(self):
        trial = esp_ram.Trial(modules.Index(pulse()), "esp32", gpio=2)
        esp = Mock(CHIP_NAME="ESP32-S3", IS_STUB=False, secure_download_mode=False)
        for name in (
            "uses_usb_jtag_serial",
            "uses_usb_otg",
            "get_secure_boot_enabled",
            "get_flash_encryption_enabled",
        ):
            getattr(esp, name).return_value = False
        tool = SimpleNamespace(
            detect_chip=Mock(return_value=contextlib.nullcontext(esp)),
            load_ram=Mock(),
            reset=SimpleNamespace(HardReset=Mock()),
        )
        with self.assertRaisesRegex(ValueError, "chip differs"):
            esp_probe._session(tool, "/dev/cu.usbserial-FIXTURE", trial)
        esp.write_reg.assert_not_called()
        tool.load_ram.assert_not_called()

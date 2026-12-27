"""Passive-inventory tests using a synthetic sysfs tree and registry fixtures."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sweatkit import peripherals as p


class InventoryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.host = SimpleNamespace(platform="linux")
        ctx = patch.multiple(
            p, _SYS=root / "sys", _PROC=root / "proc", _DEV=root / "dev", sys=self.host
        )
        ctx.start()
        self.addCleanup(ctx.stop)
        p._DEV.mkdir()
        self.nodes = []
        original = p._Scan.names

        def fake_nodes(scan, folder, devices=False):
            if devices:
                self.assertEqual(folder, p._DEV)
                return self.nodes
            return original(scan, folder)

        stub = patch.object(p._Scan, "names", fake_nodes)
        stub.start()
        self.addCleanup(stub.stop)

    def attr(self, name, value):
        f = p._SYS / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(value.encode())

    def test_linux_board_adapter_declarations_and_bindings(self):
        self.nodes = ["i2c-10", "i2c-1", "gpiochip4", "spidev0.1", "unrelated"]
        self.attr("firmware/devicetree/base/model", "Raspberry Pi 5 Model B Rev 1.0\0")
        self.attr("firmware/devicetree/base/serial-number", "SECRET")
        self.attr("bus/i2c/devices/i2c-1/name", "adapter")
        self.attr("class/i2c-dev/i2c-2/name", "adapter")
        self.attr("bus/i2c/devices/1-003c/name", "ssd1306\n")
        self.attr("bus/i2c/devices/1-ffff/name", "invalid address")
        self.attr("bus/spi/devices/spi0.1/modalias", "spi:spidev\n")
        self.attr("bus/spi/devices/spi1.0/modalias", "spi:ili9341")
        self.attr("bus/gpio/devices/gpiochip4/ngpio", "54\n")
        self.attr("class/gpio/gpiochip512/ngpio", "54\n")
        result = p.probe()
        self.assertEqual(result["board"], "Raspberry Pi 5 Model B Rev 1.0")
        self.assertTrue(result["passive"])
        self.assertFalse(result["truncated"])
        self.assertNotIn("SECRET", json.dumps(result))
        adapters = [v for v in result["devices"] if v.get("role") == "adapter"]
        self.assertEqual([v["bus"] for v in adapters], [1, 2, 10])
        self.assertIsNone(adapters[1]["device"])
        client = p.probe("i2c")["devices"][-1]
        self.assertEqual((client["name"], client["device"]), ("ssd1306", "/dev/i2c-1"))
        self.assertEqual(client["address"], 0x3C)
        self.assertFalse(client["bound"])
        spi = p.probe("spi")["devices"]
        self.assertEqual([d["device"] for d in spi], ["/dev/spidev0.1", None])
        self.assertEqual(spi[1]["name"], "ili9341")
        gpio = p.probe("gpio")["devices"]
        self.assertEqual([(v["chip"], v["lines"]) for v in gpio], [(4, 54)])
        with patch.object(p.os, "readlink", return_value="../../../drivers/ssd1307fb"):
            self.assertEqual(p._binding(p._SYS), {"bound": True, "driver": "ssd1307fb"})

    def test_usb_ids_and_serial_paths_do_not_leak_private_attributes(self):
        self.nodes = ["ttyUSB0", "ttyACM1", "ttyS0", "ttyUSB-SECRET"]
        for root in ("bus/usb/devices/1-2.1", "class/tty/ttyACM1/device"):
            self.attr(root + "/idVendor", "303A\n")
            self.attr(root + "/idProduct", "1001\n")
            for label in ("product", "manufacturer", "serial"):
                self.attr(root + "/" + label, "SECRET")
        # A colon is illegal in Windows directory names. Keep a non-device
        # entry there and exercise the real sysfs interface syntax on POSIX.
        interface = "1-2.1:1.0" if os.name != "nt" else "1-2.1-interface"
        self.attr(f"bus/usb/devices/{interface}/idVendor", "1234")
        self.attr(f"bus/usb/devices/{interface}/idProduct", "5678")
        self.attr("bus/usb/devices/2-3/idVendor", "SECRET")
        self.attr("bus/usb/devices/2-3/idProduct", "FFFF")
        serial = p.probe("serial")
        self.assertEqual(serial["total"], 2)
        self.assertEqual(serial["devices"][0]["device"], "/dev/ttyACM1")
        self.assertEqual(serial["devices"][0]["vid"], "303a")
        self.assertEqual(p.probe("usb")["devices"], [{"kind": "usb", "vid": "303a", "pid": "1001"}])
        self.assertNotIn("SECRET", json.dumps(p.probe()))

    def test_safe_metadata_reads_and_page_bounds(self):
        self.attr("firmware/devicetree/base/model", "Raspberry Pi SECRET")
        self.attr("bus/i2c/devices/5-0041/name", "x" * 140)
        self.attr("bus/i2c/devices/5-0042/name", "untrusted full text")
        for n in range(5):
            self.attr(f"class/i2c-dev/i2c-{n}/name", "ok")
        seen, cursor = [], 0
        while cursor is not None:
            page = p.probe("i2c", cursor, 2)
            self.assertIsNone(page["board"])
            seen.extend(page["devices"])
            cursor = page["next"]
        self.assertEqual(seen, p.probe("i2c")["devices"])
        self.assertEqual([v["name"] for v in seen[-2:]], [None, None])
        self.assertEqual(p.probe("spi")["devices"], [])
        outside = p._DEV / "fake-device"
        outside.write_text("SECRET")
        self.assertEqual(p._read(outside), "")
        self.assertEqual(p._read(p._SYS / "class"), "")
        with patch.object(p, "_MAX_ENTRIES", 3):
            self.assertTrue(p.probe("i2c")["truncated"])
        for args in (("bad",), ([],), ("usb", -1), ("usb", True), ("usb", 0, False), ("", 0, 65)):
            with self.assertRaises(ValueError):
                p.probe(*args)

    def test_proc_tree_fallback_and_no_real_device_opens(self):
        tree = p._PROC / "device-tree"
        tree.mkdir(parents=True)
        (tree / "model").write_bytes(b"Raspberry Pi Zero 2 W Rev 1.0\0")
        self.nodes = ["i2c-1", "spidev0.0", "gpiochip0"]
        with patch.object(os, "open", side_effect=AssertionError("device open")):
            self.assertEqual(p.probe()["board"], "Raspberry Pi Zero 2 W Rev 1.0")

    def test_macos_redacts_serial_suffixes_and_falls_back_to_metadata(self):
        self.host.platform = "darwin"
        ports = [
            ("/dev/cu.usbmodemSECRET", "303a", "1001"),
            ("/dev/cu.SLAB_USBtoUART-SECRET", None, None),
            ("/dev/cu.PrivateBluetooth-SECRET", None, None),
        ]
        with patch.object(p, "_registry", side_effect=lambda _, serial: ports if serial else []):
            result = p.probe()
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["devices"][0]["pattern"], "/dev/cu.usbmodem*")
        self.assertNotIn("SECRET", json.dumps(result))
        self.nodes = ["cu.usbserial-SECRET", "cu.Bluetooth-SECRET"]
        with patch.object(p, "_registry", side_effect=OSError("SECRET")):
            result = p.probe("serial")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["devices"], [{"kind": "serial", "pattern": "/dev/cu.usbserial*"}])
        self.assertNotIn("SECRET", json.dumps(result))

    def test_iokit_reads_only_callout_and_usb_number_keys_and_releases_objects(self):
        io, cf = MagicMock(), MagicMock()
        io.IOServiceGetMatchingServices.return_value = 0
        io.IOIteratorNext.side_effect = [42, 0]
        io.IORegistryEntrySearchCFProperty.side_effect = lambda entry, plane, key, alloc, flags: key
        cf.CFStringCreateWithCString.side_effect = lambda alloc, key, encoding: key
        cf.CFNumberGetTypeID.return_value = 1
        cf.CFStringGetTypeID.return_value = 2
        cf.CFGetTypeID.side_effect = lambda key: 2 if key == b"IOCalloutDevice" else 1

        def number(key, kind, output):
            output._obj.value = {b"idVendor": 0x303A, b"idProduct": 0x1001}[key]
            return True

        def string(key, output, size, encoding):
            output.value = b"/dev/cu.usbmodem0001"
            return True

        cf.CFNumberGetValue.side_effect = number
        cf.CFStringGetCString.side_effect = string
        with patch.object(p.C, "CDLL", side_effect=[io, cf]):
            rows = list(p._registry(p._Scan(), True))
        self.assertEqual(rows, [("/dev/cu.usbmodem0001", "303a", "1001")])
        props = io.IORegistryEntrySearchCFProperty.call_args_list
        self.assertEqual(
            [c.args[2] for c in props], [b"IOCalloutDevice", b"idVendor", b"idProduct"]
        )
        self.assertEqual([c.args[-1] for c in props], [0, 3, 3])
        self.assertEqual(cf.CFRelease.call_count, 6)
        self.assertEqual(io.IOObjectRelease.call_count, 2)

    def test_windows_only_returns_com_identifiers(self):
        self.host.platform = "win32"
        registry = MagicMock(REG_SZ=1)
        registry.QueryInfoKey.return_value = (0, 3, 0)
        registry.EnumValue.side_effect = [
            ("SECRET", "COM11", 1),
            ("x", "SECRET", 1),
            ("z", "COM2", 7),
        ]
        with patch.dict(sys.modules, {"winreg": registry}):
            result = p.probe()
        self.assertEqual(result["devices"], [{"kind": "serial", "device": "COM11"}])
        self.assertNotIn("SECRET", json.dumps(result))

    def test_unsupported_host(self):
        self.host.platform = "other"
        with patch.object(p, "_Scan", side_effect=p._Scan) as scan:
            result = p.probe()
        self.assertTrue(scan.called)
        self.assertEqual(result["devices"], [])
        self.assertIsNone(result["next"])

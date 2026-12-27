"""Volatile native tests, isolated from any real port or attached hardware."""

import contextlib
import hashlib
import importlib.util
import os
import shutil
import struct
import subprocess as sp
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sweatkit import cli, code_mode, esp_entry, esp_probe, images, modules, starters
from sweatkit.esp_ram import CHIPS, Trial

QEMU = {"xtensa": os.getenv("SWEAT_XTENSA_QEMU"), "rv32im": os.getenv("SWEAT_RV_QEMU")}
PORT = "/dev/cu.usbserial-fixture"


def fixture(kind="sensor", bits=32):
    return modules.Index(starters.starter(kind, bits))


def packet(t):
    return t.marker + struct.pack("<III", t.value, 443, t.fingerprint) + t.sample


class Dry(unittest.TestCase):
    def test_native_image_coverage(self):
        for chip in CHIPS:
            with self.subTest(chip=chip):
                t = Trial(fixture(), chip, case="meter.reading")
                self.assertEqual(t.value, 600)
                self.assertEqual(t.raw[:2], b"\xe9\x02")
                self.assertEqual(hashlib.sha256(t.raw[:-32]).digest(), t.raw[-32:])
                self.assertEqual(len(t.raw) % 16, 0)
                self.assertEqual(struct.unpack_from("<I", t.raw, 4)[0], t.entry)
                self.assertEqual(struct.unpack_from("<H", t.raw, 12)[0], CHIPS[chip][0])
                # The actual program is byte-identical to the ordinary device target.
                self.assertEqual(t.segments[1][1][256 : 256 + len(t.image.data)], t.image.data)
                self.assertEqual(t.segments[0][1][52:64], bytes(12))
                for path, (start, end) in t.image.ranges.items():
                    row = t.locate(record=path)["owner"]
                    self.assertEqual(row["size"], end - start)
                    self.assertEqual(row["address"], t.base + start)
                    self.assertEqual(
                        row["hex"],
                        t.raw[row["image_offset"] : row["image_offset"] + end - start].hex(),
                    )
                    if start != end:
                        self.assertEqual(t.locate(address=row["address"])["owner"], row)
                self.assertEqual(t.locate(address=t.entry)["owner"]["kind"], "startup")
                with self.assertRaises(ValueError):
                    t.locate(record="scale.gain")
                if chip != "esp32":
                    usb = Trial(fixture(), chip, "usb", hex="012c")
                    self.assertNotEqual(usb.raw, t.raw)
                    self.assertEqual(usb.image.data, t.image.data)
                    self.assertEqual(usb.segments[0][1][16], 1)
                    self.assertEqual(
                        usb.segments[1][1][12:16], CHIPS[chip][5].to_bytes(4, "little")
                    )

    def test_case_and_input_constraints(self):
        for kwargs in (
            dict(case="meter.reading", a=0),
            dict(case="other"),
            dict(link="usb"),
            dict(link="serial"),
            dict(hex="ab" * 8193),
            dict(a=0x100000000),
            dict(steps=1),
        ):
            with self.assertRaises(ValueError):
                Trial(fixture(), "esp32", **kwargs)
        for kind, bits in (("blank", 64), ("sensor", 64)):
            with self.assertRaises(ValueError):
                Trial(fixture(kind, bits), "esp32")
        for chip in CHIPS:
            t = Trial(fixture("blank"), chip, a="0xffffffe0", b="2")
            self.assertEqual((t.value, t.sample), (0xFFFFFFE0, b""))
            self.assertEqual(t.fingerprint, 0x811C9DC5)
        for extra, steps in (
            ([], [["m.r.raw", "native", "xtensa", "0df0"]]),
            (
                [
                    ["m.x", "field", 0, "u32"],
                    ["m.hw", "register", "m.x", 0x60000000, "read-only", "none", "none"],
                ],
                [["m.r.rd", "rdio", "r0", "m.hw"], ["m.r.exit", "ret", "r0"]],
            ),
        ):
            idx = modules.Index(
                modules.Program.new(32, "m.r", [["m", "module"], *extra, ["m.r", "fn"], *steps])
            )
            with self.assertRaisesRegex(ValueError, "structured"):
                Trial(idx, "esp32")

    def test_reply_bound_to_input_and_checked_window(self):
        for chip in CHIPS:
            t = Trial(fixture("filter"), chip, hex="aa" * 67)
            buf = packet(t)
            self.assertEqual(len(buf), 56)
            for i in range(len(buf)):
                self.assertIsNone(t.decode(buf[:i]))
            self.assertIsNone(t.decode(packet(Trial(fixture("filter"), chip, hex="ab" * 67))))
            result = t.decode(b"ROM banner\r\n" + buf + b"noise")
            self.assertEqual(result["checked_bytes"], 32)
            self.assertEqual(result["cycles"], 443)
            for i in (12, 20, 24, 55):
                bad = bytearray(buf)
                bad[i] ^= 1
                with self.assertRaises(ValueError):
                    t.decode(bad)

    def test_physical_adapter_separate_preview_and_one_port(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(esp_probe, "_physical") as physical:
            path = Path(tmp) / "m.swt"
            path.write_bytes(fixture().p.portable())
            base = ["ram", str(path), "--chip", "esp32", "--case", "meter.reading"]

            def run(*extra):
                return cli.execute(cli.parser().parse_args([*base, *extra]))

            row = run("--port", PORT)
            self.assertFalse(row["active"])
            with self.assertRaises(ValueError):
                run("--port", PORT + "2", "--apply", row["receipt"])
            with self.assertRaises(ValueError):
                run("--port", PORT, "--apply", "stale")
            with self.assertRaises(ValueError):
                run("--apply", row["receipt"])
            with self.assertRaises(ValueError):
                run("--port", "socket://example.org:5555")
            dest = path.with_suffix(".bin")
            saved = run("--out", str(dest))
            self.assertEqual(images.digest(dest.read_bytes()), saved["sha256"])
            with self.assertRaises(ValueError):
                run("--out", str(dest))
            with code_mode.API(path.parent.resolve(), direct_only=True) as api:
                req = dict(
                    file=path.name,
                    ops=[dict(call="ram", args=["esp32"], kw={"case": "meter.reading"})],
                )
                result = api.call("execute", req)["result"]
                self.assertEqual(result["sha256"], row["sha256"])
                self.assertNotIn("receipt", result)
                req["ops"][0]["kw"].update(port=PORT)
                with self.assertRaises(ValueError):
                    api.call("execute", req)
            physical.assert_not_called()
            physical.return_value = {"ok": True}
            got = run("--port", PORT, "--apply", row["receipt"])
            self.assertTrue(got["active"])
            physical.assert_called_once()
            self.assertEqual(physical.call_args.args[1].raw, dest.read_bytes())

    def test_sync_failure_restarts_without_load(self):
        reset = Mock()
        tool = SimpleNamespace(
            detect_chip=Mock(side_effect=ValueError("sync")),
            load_ram=Mock(),
            reset=SimpleNamespace(HardReset=reset),
        )
        stream = SimpleNamespace(is_open=True)
        with self.assertRaisesRegex(ValueError, "sync"):
            esp_probe._session(tool, PORT, stream=stream)
        reset.assert_called_once_with(stream, uses_usb=False, flow_control=False)
        reset.return_value.assert_called_once_with()
        tool.load_ram.assert_not_called()

    def test_recorded_result_cannot_replace_the_binary(self):
        trial = Trial(fixture(), "esp32", case="meter.reading")
        observation = trial.decode(packet(trial))
        saved = dict(
            trial.report,
            active=True,
            hardware=dict(chip="esp32", link="uart", observation=observation),
        )
        self.assertTrue(esp_probe.check_report(trial, saved)["matched"])
        for bad in (None, {}, dict(saved, active=False), dict(saved, sha256="0" * 64)):
            with self.assertRaises(ValueError):
                esp_probe.check_report(trial, bad)
        observation["result"] += 1
        with self.assertRaises(ValueError):
            esp_probe.check_report(trial, saved)

    def test_final_ack_fragmentation(self):
        t = Trial(fixture(), "esp32", case="meter.reading")
        for i in range(len(packet(t)) + 1):
            stream = Mock(in_waiting=42)
            original = stream.read
            stream.read.side_effect = [b"\xc0ACK\xc0" + packet(t)[:i], packet(t)[i:]]
            board = SimpleNamespace(_port=stream)
            tool = SimpleNamespace(load_ram=lambda board, raw: board._port.read(1024))
            self.assertTrue(esp_probe._load(tool, board, t)["verified"])
            self.assertIs(stream.read, original)

    def test_loader_never_flashes_always_requests_a_reset(self):
        t = Trial(fixture(), "esp32", case="meter.reading")
        for fault in (
            "",
            "chip",
            "link",
            "secure",
            "flash",
            "stub",
            "tamper",
            "loader",
            "identify",
        ):
            stream = Mock(in_waiting=42)
            boot = b"boot:0x13 (SPI_FAST_FLASH_BOOT)\nentry 0x40080000\n"
            stream.read.side_effect = [b"noise", packet(t)[:11], packet(t)[11:], boot]
            board = Mock(
                CHIP_NAME="ESP32-C3" if fault == "chip" else "ESP32",
                _port=stream,
                IS_STUB=fault == "stub",
                secure_download_mode=False,
            )
            board.uses_usb_jtag_serial.return_value = fault == "link"
            board.uses_usb_otg.return_value = False
            board.get_secure_boot_enabled.return_value = fault == "secure"
            board.get_flash_encryption_enabled.return_value = fault == "flash"
            board.get_chip_description.return_value = "fixture"
            reset = Mock()
            tool = SimpleNamespace(
                detect_chip=Mock(return_value=contextlib.nullcontext(board)),
                load_ram=Mock(),
                reset=SimpleNamespace(HardReset=reset),
            )
            if fault == "tamper":
                stream.read.side_effect = [packet(t)[:-1] + b"\0"]
            if fault == "loader":
                tool.load_ram.side_effect = ValueError("test")
            with self.subTest(fault=fault):
                if fault == "identify":
                    self.assertTrue(esp_probe._session(tool, PORT)["ram_available"])
                elif fault:
                    with self.assertRaises(ValueError):
                        esp_probe._session(tool, PORT, t)
                else:
                    obs = esp_probe._session(tool, PORT, t)
                    self.assertEqual(obs["restart"], "flash entry observed")
                    self.assertTrue(obs["observation"]["verified"])
                    self.assertFalse(obs["flash_written"])
                if fault in ("", "tamper", "loader"):
                    tool.load_ram.assert_called_once_with(board, t.raw)
                else:
                    tool.load_ram.assert_not_called()
                reset.return_value.assert_called_once_with()
                for attr in ("read_mac", "flash_begin", "write_flash", "erase_flash", "run_stub"):
                    getattr(board, attr).assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("esptool"), "optional Espressif parser")
    def test_vendor_image_roundtrip(self):
        from esptool.bin_image import LoadFirmwareImage

        for chip in CHIPS:
            t = Trial(fixture(), chip, case="meter.reading")
            b = LoadFirmwareImage(chip, t.raw)
            self.assertEqual(b.entrypoint, t.entry)
            self.assertEqual(b.stored_digest, b.calc_digest)
            self.assertEqual(b.checksum, b.calculate_checksum())
            self.assertEqual([(v.addr, v.data) for v in b.segments], list(t.segments))

    def test_reproduce_shims_when_sdk_is_present(self):
        count = 0
        with tempfile.TemporaryDirectory() as tmp:
            for isa, prefix, opts in (
                ("xtensa", "xtensa-esp32-elf-", ["-mabi=call0"]),
                ("rv32im", "riscv32-esp-elf-", ["-march=rv32im_zicsr", "-mabi=ilp32"]),
            ):
                if not all(shutil.which(prefix + key) for key in ("gcc", "objcopy")):
                    continue
                count += 1
                src = images.HOME / "tests" / "reference" / "esp_ram" / (isa + ".S")
                elf = Path(tmp) / "test.elf"
                raw = Path(tmp) / "test.bin"
                for flags, link in (([], "uart"), (["-DSWEAT_USB_JTAG"], "usb")):
                    sp.run(
                        [
                            prefix + "gcc",
                            *opts,
                            *flags,
                            "-nostdlib",
                            "-Wl,--no-relax,-e,ram_entry,-Ttext=0",
                            src,
                            "-o",
                            elf,
                        ],
                        check=True,
                    )
                    sp.run(
                        [prefix + "objcopy", "-j", ".text", "-O", "binary", elf, raw], check=True
                    )
                    self.assertEqual(raw.read_bytes()[32:], esp_entry.encode(isa, link))
        if not count:
            self.skipTest("place Espressif GCC and objcopy in PATH")

    @unittest.skipUnless(any(QEMU.values()), "set SWEAT_XTENSA_QEMU and/or SWEAT_RV_QEMU")
    def test_qemu_segments(self):
        for chip in CHIPS:
            if not QEMU[CHIPS[chip][1]]:
                continue
            for kind, kwargs in [
                ("sensor", dict(case="meter.reading")),
                ("filter", dict(hex="aa55" * 63)),
                ("blank", dict(a=33)),
            ]:
                with self.subTest(chip=chip, kind=kind):
                    t = Trial(fixture(kind), chip, **kwargs)
                    self.assertEqual(emulate(t)["result"], t.value)


def emulate(t):
    # QEMU -kernel expects an ELF entry. Only the envelope changes.
    xt = t.image.isa == "xtensa"
    header = struct.pack(
        "<16sHHIIIIIHHHHHH",
        b"\x7fELF\x01\x01\x01",
        2,
        94 if xt else 243,
        1,
        t.entry,
        52,
        0,
        0x300 if xt else 0,
        52,
        32,
        2,
        40,
        0,
        0,
    )
    ph = b"".join(
        struct.pack(
            "<8I",
            1,
            116 + sum(len(b) for _, b in t.segments[:i]),
            addr,
            addr,
            len(data),
            len(data),
            6 if i == 0 else 5,
            4,
        )
        for i, (addr, data) in enumerate(t.segments)
    )
    with tempfile.TemporaryDirectory() as tmp:
        elf, uart = Path(tmp) / "ram.elf", Path(tmp) / "output.bin"
        elf.write_bytes(header + ph + b"".join(data for _, data in t.segments))
        cmd = [
            QEMU[t.image.isa],
            "-M",
            t.chip,
            "-display",
            "none",
            "-nic",
            "none",
            "-monitor",
            "none",
            "-serial",
            "file:" + str(uart),
            "-kernel",
            str(elf),
        ]
        proc = sp.Popen(cmd, stdout=sp.DEVNULL, stderr=sp.PIPE)
        try:
            end = time.monotonic() + 5
            while proc.poll() is None and time.monotonic() < end:
                result = t.decode(uart.read_bytes()) if uart.exists() else None
                if result:
                    return result
                time.sleep(0.01)
            raise AssertionError("emulated ESP did not answer")
        finally:
            proc.kill()
            proc.communicate(timeout=3)

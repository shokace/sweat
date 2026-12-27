"""Optional whole-host tests on Espressif QEMU esp-develop-9.2.2-20261109.

Build the trusted blank hosts with build_devices.py. Set SWEAT_BOARD_PACKS
to their directory and SWEAT_XTENSA_QEMU and/or SWEAT_RV_QEMU to Espressif's
executables. Older emulators can fail in SDK startup due to missing quad
flash or clock behavior. All devices and serial paths here are virtual.
"""

import contextlib
import json
import os
import select
import struct
import subprocess as sp
import tempfile
import threading
import time
import unittest
from pathlib import Path

from sweatkit import esp_bus, images, modules, onboard

PACKS = os.environ.get("SWEAT_BOARD_PACKS")
XTENSA = os.environ.get("SWEAT_XTENSA_QEMU")
RISCV = os.environ.get("SWEAT_RV_QEMU")
# Virtual pin choices for QEMU, not recommended physical wiring.
CHIPS = {
    "esp32": (XTENSA, 0x3FFAE000, 0x40000000, dict(sck=18, mosi=23, cs=26, dc=27)),
    "esp32c3": (RISCV, 0x3FC80000, 0x3FCE0000, dict(sck=4, mosi=5, cs=6, dc=7)),
    "esp32s3": (XTENSA, 0x3FC88000, 0x3FD00000, dict(sck=12, mosi=11, cs=9, dc=10)),
}
MARKER = b"SWT:board:proof!"
A, B = 0x5ABC, 0x6666


def partition(chip):
    # The final invocation increments a persistent counter only after SPI
    # returns. Observing two full passes tests the real host scheduler too.
    rows = [
        ["m", "module"],
        ["m.value", "field", 0, "u32"],
        ["m.count", "field", 4, "u32"],
        ["m.bus", "bus", "spi", 0, 4000000, 0],
        ["m.calc", "fn"],
        ["m.calc.mult", "mul", "r0", "r0", "r1"],
        ["m.calc.store", "write", "m.value", "r0"],
        ["m.calc.end", "ret", "r0"],
        ["m.next", "fn"],
        ["m.next.get", "read", "r2", "m.count"],
        ["m.next.inc", "addi", "r2", "r2", 1],
        ["m.next.save", "write", "m.count", "r2"],
        ["m.next.end", "ret", "r2"],
        ["m.prepare", "invoke", "m.bus", "m.calc"],
        ["m.pin", "pin", "m.bus", "dc", 1],
        ["m.send", "sendmem", "m.bus", "m.value", 8],
        ["m.fill", "repeat", "m.bus", 2200, "fd20"],
        ["m.advance", "invoke", "m.bus", "m.next"],
    ]
    doc = modules.Index(modules.Program.new(32, "m.calc", rows))
    return onboard.Partition(
        doc, chip, CHIPS[chip][3], a=A, b=B, period=125, hex=(bytes(8) + MARKER).hex()
    )


def sensor():
    rows = [
        ["probe", "module"],
        ["probe.word", "field", 0, "u16"],
        ["probe.result", "field", 4, "u32"],
        ["probe.count", "field", 8, "u32"],
        ["probe.link", "bus", "i2c", 0x48, 100000, 0],
        ["probe.convert", "fn"],
        ["probe.convert.raw", "read", "r0", "probe.word"],
        ["probe.convert.order", "rev16", "r0", "r0"],
        ["probe.convert.signed", "s16", "r0", "r0"],
        ["probe.convert.factor", "lit", "r1", 1000],
        ["probe.convert.scale", "mul", "r0", "r0", "r1"],
        ["probe.convert.units", "sar", "r0", "r0", 8],
        ["probe.convert.save", "write", "probe.result", "r0"],
        ["probe.convert.get", "read", "r2", "probe.count"],
        ["probe.convert.inc", "addi", "r2", "r2", 1],
        ["probe.convert.set", "write", "probe.count", "r2"],
        ["probe.convert.done", "ret", "r0"],
        ["probe.read", "transfer", "probe.link", "00", "probe.word", 2],
        ["probe.every", "invoke", "probe.link", "probe.convert"],
    ]
    index = modules.Index(modules.Program.new(32, "probe.convert", rows))
    return onboard.Partition(
        index, "esp32", {"sda": 21, "scl": 22}, period=125, hex=(bytes(12) + MARKER).hex()
    )


@contextlib.contextmanager
def boot(chip, data, bridge=False):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        flash = folder / "flash.bin"
        flash.write_bytes(data)
        cmd = [
            CHIPS[chip][0],
            "-M",
            chip,
            "-display",
            "none",
            "-nic",
            "none",
            "-drive",
            "file=flash.bin,if=mtd,format=raw",
            "-snapshot",
        ]
        if bridge:
            cmd.extend(["-serial", "stdio", "-monitor", "none"])
        else:
            cmd.extend(["-serial", "file:console.log", "-qmp", "stdio"])
        with sp.Popen(cmd, cwd=folder, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE) as guest:
            timer = threading.Timer(15, guest.kill)
            timer.start()
            try:
                yield guest, folder
            finally:
                timer.cancel()
                guest.kill()


def qmp(guest, name=None, **args):
    if name:
        guest.stdin.write((json.dumps(dict(execute=name, arguments=args)) + "\n").encode())
        guest.stdin.flush()
    while True:
        line = guest.stdout.readline()
        if not line:
            raise AssertionError(guest.stderr.read()[:512])
        row = json.loads(line)
        if "error" in row:
            raise AssertionError(row)
        if "event" not in row:
            return row


class VirtualUART:
    """Deliver one request at a time through the 115200-baud 8N1 virtual link."""

    # Keep control frames in a single pipe write. With 16-byte writes QEMU can
    # clear the previous RX timeout while the final bytes arrive, leaving them
    # in the FIFO without an interrupt. Half a FIFO still paces bulk transfers.
    BURST = 64

    def __init__(self, guest):
        self.guest = guest

    def send(self, data, deadline):
        for i in range(0, len(data), self.BURST):
            chunk = data[i : i + self.BURST]
            duration = len(chunk) * 10 / 115200
            if time.monotonic() + duration > deadline:
                raise TimeoutError("emulated UART send timed out")
            self.guest.stdin.write(chunk)
            self.guest.stdin.flush()
            time.sleep(duration)

    def read(self, deadline):
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([self.guest.stdout], [], [], left)[0]:
            raise TimeoutError("emulated UART reply timed out")
        data = os.read(self.guest.stdout.fileno(), 4096)
        if not data:
            raise AssertionError("emulated UART ended")
        return data


@unittest.skipUnless(PACKS and (XTENSA or RISCV), "set SWEAT_BOARD_PACKS and Espressif QEMU")
class FlashHosts(unittest.TestCase):
    def test_device(self):
        for chip, (exe, lo, hi, _) in CHIPS.items():
            if not exe:
                continue
            with self.subTest(chip=chip):
                part = partition(chip)
                data = onboard.attach(part, Path(PACKS))
                self.assertEqual(onboard.recover(data).raw, part.raw)
                with boot(chip, data) as (guest, folder):
                    qmp(guest)
                    qmp(guest, "qmp_capabilities")
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        qmp(guest, "pmemsave", val=lo, size=hi - lo, filename="memory.bin")
                        ram = (folder / "memory.bin").read_bytes()
                        offset = ram.find(MARKER)
                        if offset >= 8:
                            value, count = struct.unpack_from("<II", ram, offset - 8)
                            if count >= 2:
                                self.assertEqual(value, A * B)
                                break
                        time.sleep(0.08)
                    else:
                        self.fail((folder / "console.log").read_bytes()[-1024:])

    @unittest.skipUnless(os.name == "posix", "requires pollable subprocess pipes")
    def test_bridge(self):
        manifest = json.loads((Path(PACKS) / "manifest.json").read_text())
        self.assertEqual(manifest["schema"], onboard.SCHEMA)
        for chip, (exe, _, _, pins) in CHIPS.items():
            if not exe:
                continue
            with self.subTest(chip=chip):
                name = chip + "-bridge.bin"
                data = images.readfile(Path(PACKS) / name)
                self.assertEqual(images.digest(data), manifest["files"][name])
                with boot(chip, data, True) as (guest, _):
                    link = esp_bus._Link(VirtualUART(guest))
                    self.assertEqual(link.hello()["chip"], chip)
                    config = dict(protocol="spi", address=0, hz=4000000, mode=0)
                    # Construct the configuration only, never enter the serial adapter.
                    binding = esp_bus.EspBus(config, "/dev/ttyACM0", pins).configuration(chip)
                    link.command(esp_bus._CONFIGURE, binding)
                    link.command(esp_bus._PIN, b"\0\1")
                    for n in (1, 3, 1024, 4096):
                        link.command(esp_bus._TRANSFER, b"\0\0" + (bytes(range(256)) * 16)[:n])
                    link.command(esp_bus._RELEASE)

    @unittest.skipUnless(XTENSA, "classic ESP32 includes an emulated TMP105")
    def test_changing_i2c_sensor(self):
        # The guest receives no test reply injection. QEMU models a sensor
        # on I²C0 at address 0x48. Change its temperature and observe the
        # same running firmware read the big-endian word and convert it.
        chip = "esp32"
        _, lo, hi, _ = CHIPS[chip]
        data = onboard.attach(sensor(), Path(PACKS))
        with boot(chip, data) as (guest, folder):
            qmp(guest)
            qmp(guest, "qmp_capabilities")
            parent = "/machine/unattached"
            devices = qmp(guest, "qom-list", path=parent)["return"]
            paths = [parent + "/" + dev["name"] for dev in devices if "tmp105" in dev["type"]]
            self.assertEqual(len(paths), 1)
            previous = 0
            for value in (25000, 33500, -1500, 12500):
                qmp(guest, "qom-set", path=paths[0], property="temperature", value=value)
                deadline = time.monotonic() + (6 if previous == 0 else 2)
                while time.monotonic() < deadline:
                    time.sleep(0.08)
                    qmp(guest, "pmemsave", val=lo, size=hi - lo, filename="memory.bin")
                    ram = (folder / "memory.bin").read_bytes()
                    offset = ram.find(MARKER)
                    if offset >= 12:
                        result, count = struct.unpack_from("<iI", ram, offset - 8)
                        if count > previous and result == value:
                            self.assertEqual(
                                struct.unpack_from(">h", ram, offset - 12)[0], value * 256 // 1000
                            )
                            previous = count
                            break
                else:
                    self.fail(f"sensor did not report {value} m°C")

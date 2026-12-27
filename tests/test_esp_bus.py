"""The bridge tests only use pipes, explicit fakes, and a private pseudo terminal."""

import os
import re
import select
import shutil
import struct
import subprocess as sp
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import esp_bus as e

PORT = "/dev/cu.fake-sweat"
I2C = {"protocol": "i2c", "address": 0x3C, "mode": 0, "hz": 100_000}
SPI = {"protocol": "spi", "address": 0, "mode": 3, "hz": 4_000_000}
I2C_LINES = {"sda": 21, "scl": 22}
SPI_LINES = {"sck": 18, "mosi": 23, "miso": 19, "cs": 4, "reset": 25, "dc": 26}


class Script:
    """Controlled fake for transport failures that cannot be produced by a correct sketch."""

    def __init__(self, fault=""):
        self.sent = []
        self.closed = False
        self.fault = fault

    def send(self, data, deadline):
        [(op, n, ticket, body)] = list(e._Frames().feed(data))
        self.sent.append(op)
        if op == e._HELLO:
            mask = sum(1 << n for n in e.PINS["esp32"])
            info = e._CAPS.pack(
                body if self.fault != "nonce" else b"00000000",
                1,
                127,
                4096,
                8,
                mask ^ (self.fault == "policy"),
            )
            self.response = e._packet(0x81, n, 0 if self.fault == "ticket" else 7, b"\0" + info)
        else:
            self.response = e._packet(op | 0x80, n, ticket, b"\0")

    def read(self, deadline):
        if (self.fault == "boot" and len(self.sent) == 1) or (
            self.fault == "lost" and self.sent[-1] == e._TRANSFER
        ):
            raise TimeoutError("dropped")
        result, self.response = self.response, b""
        if not result:
            raise TimeoutError("empty")
        return b"boot noise" + result

    def close(self):
        self.closed = True


class Host(unittest.TestCase):
    def test_packed_configuration_checks_board_offline(self):
        with patch.object(e, "_Serial", side_effect=AssertionError("unexpected serial open")):
            obj = e.EspBus(SPI, "/dev/ttyACM0", SPI_LINES)
            expected = struct.pack("<BBBI4BB2B", 2, 0, 3, 4000000, 18, 23, 4, 19, 2, 26, 25)
            self.assertEqual(obj.configuration("esp32"), expected)
            for chip in ("esp32s3", "esp32c3", "unknown", None):
                with self.assertRaises(ValueError):
                    obj.configuration(chip)

    def test_inert_validation_and_pinned_copy(self):
        config, lines = I2C.copy(), I2C_LINES.copy()
        with patch.object(e, "_Serial", side_effect=AssertionError("unexpected serial open")):
            obj = e.EspBus(config, PORT, lines)
            config["hz"] = 4
            lines["sda"] = 9
            self.assertEqual(obj._config[7:9], bytes((21, 22)))
            self.assertEqual(struct.unpack_from("<I", obj._config, 3)[0], 100_000)
            with self.assertRaises(ValueError):
                obj.pin("reset", 1)
            obj.close()
            obj.close()
            with self.assertRaises(ValueError), obj:
                pass
            for cfg, port, pins in [
                (I2C, "/dev/null", I2C_LINES),
                (SPI, "/dev/tty", SPI_LINES),
                (I2C, "/tmp/local", I2C_LINES),
                (I2C, "/dev/cu.a/../b", I2C_LINES),
                (I2C | {"address": 7}, PORT, I2C_LINES),
                (I2C | {"address": 120}, PORT, I2C_LINES),
                (I2C | {"mode": 1}, PORT, I2C_LINES),
                (I2C | {"hz": 400001}, PORT, I2C_LINES),
                (SPI | {"mode": True}, PORT, SPI_LINES),
                (SPI | {"address": 1}, PORT, SPI_LINES),
                (SPI | {"mode": 4}, PORT, SPI_LINES),
                (SPI | {"hz": 20000001}, PORT, SPI_LINES),
                (SPI, PORT, I2C_LINES),
                (I2C, PORT, SPI_LINES),
                (SPI, PORT, SPI_LINES | {"cs": 18}),
                (SPI, PORT, SPI_LINES | {"reset": "25"}),
                (SPI, PORT, SPI_LINES | {"reset": True}),
                (I2C, PORT, I2C_LINES | {"MISO": 4}),
                (SPI, PORT, SPI_LINES | {"invalid line": 2}),
                (
                    I2C,
                    PORT,
                    I2C_LINES | {f"r{i}": v for i, v in enumerate((0, 1, 3, 4, 5, 6, 7, 10, 13))},
                ),
            ]:
                with self.subTest(cfg=cfg, port=port, pins=pins), self.assertRaises(ValueError):
                    e.EspBus(cfg, port, pins)

    def test_boot_retry_but_never_retry_side_effects(self):
        fake = Script("boot")
        with patch.object(e, "_Serial", return_value=fake):
            self.assertEqual(e.identify(PORT)["chip"], "esp32")
        self.assertEqual(fake.sent, [e._HELLO, e._HELLO])
        self.assertTrue(fake.closed)
        fake = Script("lost")
        with (
            patch.object(e, "_Serial", return_value=fake),
            self.assertRaises(TimeoutError),
            e.EspBus(I2C, PORT, I2C_LINES) as obj,
        ):
            obj.transfer(b"\x81")
        self.assertEqual(fake.sent, [1, 2, 4, 5])
        self.assertTrue(fake.closed)

    def test_no_configure_after_bad_identity(self):
        for fault in ("policy", "nonce", "ticket"):
            fake = Script(fault)
            with (
                patch.object(e, "_Serial", return_value=fake),
                self.assertRaises(ValueError),
                e.EspBus(I2C, PORT, I2C_LINES),
            ):
                self.fail("unexpected configuration")
            self.assertEqual(fake.sent, [e._HELLO])
            self.assertTrue(fake.closed)

    def test_framing_is_bounded_and_resynchronizes(self):
        raw = bytes(range(256)) * 16
        frame = e._packet(4, 17, 255, raw)
        parser = e._Frames()
        bad = b"\x7e" + b"x" * (e._MAX_FRAME + 40) + b"\x7e\x7d!\x7e"
        frames = []
        for byte in bad + frame[:100] + frame[:-3] + b"XY~" + frame:
            frames.extend(parser.feed(bytes([byte])))
            self.assertLessEqual(len(parser.body), e._MAX_FRAME)
        self.assertEqual(frames, [(4, 17, 255, raw)])


class NativePort:
    """Build the real bridge with fake GPIO, SPI, Wire and serial implementations."""

    def __init__(self, path, fault=""):
        self.process = sp.Popen([path, fault], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)
        self.closed = False

    def send(self, data, deadline):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def read(self, deadline):
        stream = self.process.stdout
        if not select.select([stream], [], [], max(0, deadline - time.monotonic()))[0]:
            raise TimeoutError("fake firmware timeout")
        # A reply rarely fits in one read. Include split escape pairs in larger payloads.
        out = os.read(stream.fileno(), 29)
        if not out:
            raise OSError("fake firmware disconnected")
        return out

    def request(self, op, seq, session, data=b""):
        end = time.monotonic() + 2
        self.send(e._packet(op, seq, session, data), end)
        parser = e._Frames()
        while True:
            for cmd, s, ticket, payload in parser.feed(self.read(end)):
                if cmd != op | 0x80 or s != seq:
                    raise AssertionError("unexpected reply")
                return ticket, payload

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                _, events = self.process.communicate(timeout=3)
            except sp.TimeoutExpired:
                self.process.kill()
                self.process.communicate()
                raise
            self.events = events.decode()
            if self.process.returncode:
                raise AssertionError(self.events)


@unittest.skipUnless(
    os.name == "posix" and shutil.which("c++"), "requires POSIX and a C++ compiler"
)
class Sketch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.targets = {}
        for chip in e.PINS:
            path = Path(temp.name) / chip
            sp.run(
                [
                    "c++",
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-pedantic",
                    f"-DCONFIG_IDF_TARGET_{chip.upper()}=1",
                    Path(__file__).with_name("bridge.cpp"),
                    "-o",
                    path,
                ],
                check=True,
                timeout=60,
            )
            cls.targets[chip] = path

    def port(self, chip="esp32", fault=""):
        fake = NativePort(self.targets[chip], fault)
        self.addCleanup(fake.close)
        return fake

    def test_identification_only_and_policy_parity(self):
        for chip in self.targets:
            fake = self.port(chip)
            with patch.object(e, "_Serial", return_value=fake):
                info = e.identify(PORT)
            self.assertEqual(info["chip"], chip)
            self.assertEqual(info["pins"], list(e.PINS[chip]))
            self.assertEqual(fake.events, "")
        fake = self.port("esp32c3")
        with (
            patch.object(e, "_Serial", return_value=fake),
            self.assertRaisesRegex(ValueError, "excluded"),
            e.EspBus(I2C, PORT, {"sda": 8, "scl": 9}),
        ):
            self.fail("C3 straps must be excluded before configuration")
        self.assertEqual(fake.events, "")

    def test_i2c_repeated_start_no_probe_and_auxiliary_lifetime(self):
        fake = self.port()
        with (
            patch.object(e, "_Serial", return_value=fake),
            e.EspBus(I2C, PORT, I2C_LINES | {"power": 25, "unused": 26}) as obj,
        ):
            self.assertEqual(obj.identify()["chip"], "esp32")
            obj.pin("power", 1)
            self.assertEqual(obj.transfer(b"\x7d\x7e", 2), b"\x7d\x7e")
            self.assertEqual(obj.transfer(b"", read=3), b"\x7d\x7e\x7f")
            self.assertEqual(obj.transfer(b"x" * 127), b"")
            obj.pin("power", 0)
            for args in [(b"", 0), (b"x", 127), (b"", -1), (b"", True), (bytearray(b"x"), 0)]:
                with self.assertRaises(ValueError):
                    obj.transfer(*args)
            for args in [("sda", 1), ("power", True), ("unknown", 0), ("power", 2)]:
                with self.assertRaises(ValueError):
                    obj.pin(*args)
        self.assertIn("i2c 21 22 100000\nreset 25\nlevel 25 1\noutput 25", fake.events)
        self.assertIn(
            "address 60\ni2c.tx 2 125\nstop 0\ni2c.rx 60 2 restart\ni2c.rx 60 3 start", fake.events
        )
        self.assertIn("i2c.tx 127 120\nstop 1\nlevel 25 0\ni2c.end", fake.events)
        self.assertNotIn(" 26", fake.events)
        self.assertIn("input 25", fake.events)
        obj.close()

    def test_spi_single_cs_zero_dummy_and_largest_transfers(self):
        fake = self.port()
        with patch.object(e, "_Serial", return_value=fake), e.EspBus(SPI, PORT, SPI_LINES) as obj:
            obj.pin("dc", 0)
            self.assertEqual(obj.transfer(b"\x7e\x7d", 66), bytes(range(66)))
            obj.pin("dc", 1)
            self.assertEqual(obj.transfer(b"\x7e" * 4096), b"")
            self.assertEqual(obj.transfer(b"", 4096), bytes(range(256)) * 16)
            with self.assertRaises(ValueError):
                obj.transfer(b"x", 4096)
        self.assertIn("level 4 1\noutput 4\nspi 18 19 23", fake.events)
        self.assertIn(
            "begin 4000000 3\nlevel 4 0\nspi.tx 2 126\nspi.rx 64\nspi.rx 2\nlevel 4 1\nfinish",
            fake.events,
        )
        self.assertEqual(fake.events.count("level 4 0\n"), 3)
        self.assertEqual(fake.events.count("spi.tx 64 126"), 64)
        self.assertIn("input 26", fake.events)
        self.assertNotIn("reset 25", fake.events)

    def test_spi_write_only(self):
        fake = self.port("esp32c3")
        with (
            patch.object(e, "_Serial", return_value=fake),
            e.EspBus(SPI, PORT, {"mosi": 6, "sck": 4, "cs": 7}) as obj,
        ):
            obj.transfer(b"\x23")
            with self.assertRaisesRegex(ValueError, "miso"):
                obj.transfer(b"\x00", 1)
        self.assertIn("spi 4 -1 6", fake.events)
        self.assertNotIn("spi.rx", fake.events)

    def test_firmware_rechecks_bad_packets_replay_and_bounds(self):
        port = self.port()
        packet = e._packet(1, 0, 0, b"12345678")
        port.send(b"junk~" + b"X" * 5000 + packet[:-4] + b"000~", time.monotonic() + 2)
        ticket, hello = port.request(1, 0, 0, b"\x7d\x7e345678")
        self.assertEqual(hello[:9], b"\0\x7d\x7e345678")
        valid = e.EspBus(I2C, PORT, I2C_LINES)._config
        self.assertEqual(port.request(2, 1, ticket ^ 4, valid)[1], b"\x02")
        self.assertEqual(port.request(4, 1, ticket, b"\0\0a")[1], b"\x04")
        # Bad bus pin, repeated number, invalid frequency, invalid length.
        invalid = [
            valid[:7] + b"\x05" + valid[8:],
            valid[:7] + b"\x16" + valid[8:],
            valid[:3] + bytes(4) + valid[7:],
            valid[:-1],
        ]
        for seq, data in enumerate(invalid, 2):
            self.assertEqual(port.request(2, seq, ticket, data)[1], b"\x04")
        self.assertEqual(port.request(2, 6, ticket, valid)[1], b"\0")
        self.assertEqual(port.request(1, 0, 0, b"ABCDEFGH")[1], b"\x01")
        self.assertEqual(port.request(3, 7, ticket, b"\0\0")[1], b"\x05")
        self.assertEqual(port.request(4, 8, ticket, b"\x7f\0x")[1], b"\x06")
        self.assertEqual(port.request(4, 9, ticket, b"\0\0a")[1], b"\0")
        self.assertEqual(port.request(4, 9, ticket, b"\0\0a")[1], b"\x03")
        self.assertEqual(port.request(5, 10, ticket)[1], b"\0")
        self.assertEqual(port.request(4, 11, ticket, b"\0\0a")[1], b"\x02")
        port.close()
        self.assertEqual(port.events.count("i2c.tx"), 1)
        self.assertEqual(port.events.count("i2c 21 22"), 1)

    def test_invalid_peripheral_responses_and_idle_release(self):
        for fault in ("nack", "short", "init", "expire"):
            fake = self.port(fault=fault)
            with (
                self.subTest(fault=fault),
                patch.object(e, "_Serial", return_value=fake),
                self.assertRaises(OSError),
                e.EspBus(I2C, PORT, I2C_LINES) as obj,
            ):
                obj.transfer(b"x", 1 if fault == "short" else 0)
            self.assertEqual(fake.events.count("i2c.end"), 1)
            self.assertLessEqual(fake.events.count("i2c.tx"), 1)
            if fault == "expire":
                self.assertNotIn("i2c.tx", fake.events)

    def test_posix_serial_with_private_pty(self):
        master, slave = os.openpty()
        try:
            path = os.ttyname(slave)
            # A pseudo terminal is intentionally outside the physical port policy.
            with sp.Popen(
                [self.targets["esp32s3"]], stdin=master, stdout=master, stderr=sp.PIPE
            ) as proc:
                try:
                    with (
                        patch.object(e, "_PORT", re.compile(re.escape(path))),
                        e.EspBus(I2C, path, {"sda": 8, "scl": 9}) as obj,
                    ):
                        self.assertEqual(obj.identify()["chip"], "esp32s3")
                        self.assertEqual(obj.transfer(b"\x7d\x7e", 2), b"\x7d\x7e")
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
        finally:
            os.close(slave)
            os.close(master)


if __name__ == "__main__":
    unittest.main()

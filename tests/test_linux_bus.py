"""Fake kernel endpoints only. No test opens an actual device."""

import ctypes as C
import os
import shutil
import stat
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sweatkit import linux_bus as b

I2C = {"protocol": "i2c", "address": 0x3C, "hz": 400000, "mode": 0}
SPI = {"protocol": "spi", "address": 0, "hz": 8000000, "mode": 3}
BUS = "/dev/i2c-1"
CHIP = "/dev/spidev0.1"
LINES = {"dc": "/dev/gpiochip4:25", "reset": "/dev/gpiochip4:8"}


class Fake:
    """Inspect nested UAPI buffers synchronously, as the kernel does."""

    def __init__(self):
        self.opened, self.closed, self.calls = [], [], []
        self.mode, self.modes = 0, []
        self.messages, self.spi, self.levels = [], [], []
        self.fail = {}

    def open(self, path, kind):
        self.opened.append((path, kind))
        return 10 + len(self.opened)

    def ioctl(self, fd, op, arg):
        self.calls.append((fd, op))
        if op in self.fail:
            return self.fail[op](arg)
        if op == b._SLAVE:
            self.address = arg
        elif op == b._FUNCS:
            arg.value = 1
        elif op == b._RDWR:
            group = []
            for i in range(arg.nmsgs):
                m = arg.msgs[i]
                if m.flags == b._READ:
                    C.memset(m.buf, 0x7D, m.len)
                group.append((m.addr, m.flags, C.string_at(m.buf, m.len)))
            self.messages.append(group)
            return arg.nmsgs
        elif op == b._GET_MODE:
            arg.value = self.mode
        elif op == b._SET_MODE:
            self.mode = arg.value
            self.modes.append(self.mode)
        elif op == b._SPI_MESSAGE:
            tx = C.string_at(arg.tx_buf, arg.len)
            self.spi.append((tx, arg.speed_hz, arg.bits_per_word, arg.cs_change, bool(arg.rx_buf)))
            if arg.rx_buf:
                C.memmove(arg.rx_buf, bytes(range(arg.len)), arg.len)
            return arg.len
        elif op == b._CHIP_INFO:
            arg.lines = 32
        elif op == b._GET_LINE:
            self.request = arg
            self.levels.append(arg.config.attrs[0].values)
            arg.fd = 100 + fd
        elif op == b._SET_VALUES:
            self.values = arg
            self.levels.append(arg.bits)
        else:
            raise AssertionError(f"unexpected ioctl {op:#x}")
        return 0


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.fake = f = Fake()
        env = patch.multiple(
            b,
            _linux=lambda: True,
            _open=f.open,
            _ioctl=f.ioctl,
            os=SimpleNamespace(close=f.closed.append),
        )
        env.start()
        self.addCleanup(env.stop)

    def test_i2c_repeated_start_and_single_direction(self):
        f = self.fake
        with b.LinuxBus(I2C, BUS, {}) as dev:
            self.assertEqual(f.address, 0x3C)
            self.assertEqual(dev.transfer(b"\x01", 2), b"}}")
            self.assertEqual(dev.transfer(b"", 1), b"}")
            self.assertEqual(dev.transfer(b"A"), b"")
            dev.transfer(bytes(126), 1)
        self.assertEqual(f.closed, [11])
        self.assertEqual(f.messages[0], [(60, 0, b"\x01"), (60, 1, b"}}")])
        self.assertEqual(f.messages[1], [(60, 1, b"}")])
        self.assertEqual(f.messages[2], [(60, 0, b"A")])
        self.assertNotIn(0x0706, [op for _, op in f.calls])

    def test_spi_single_cs_read_and_mode_restore(self):
        f = self.fake
        with b.LinuxBus(SPI, CHIP, {}) as dev:
            self.assertEqual(f.mode, 3)
            self.assertEqual(dev.transfer(b"\x80\x41", 2), b"\x02\x03")
            self.assertEqual(dev.transfer(b"", 2), b"\x00\x01")
            self.assertEqual(dev.transfer(b"abc"), b"")
            dev.transfer(bytes(4096))
        self.assertEqual(f.modes, [3, 0])
        self.assertEqual(f.closed, [11])
        self.assertEqual(f.spi[0], (b"\x80A\0\0", 8000000, 8, 0, True))
        self.assertEqual(f.spi[1][0], bytes(2))
        self.assertFalse(f.spi[2][-1])

    def test_gpio_requested_only_when_first_used_and_released_on_error(self):
        f = self.fake
        with (
            self.assertRaisesRegex(RuntimeError, "test failure"),
            b.LinuxBus(SPI, CHIP, LINES) as dev,
        ):
            self.assertEqual(f.opened, [(CHIP, "spi")])
            dev.pin("dc", 1)
            self.assertEqual(f.opened[-1], ("/dev/gpiochip4", "gpio"))
            self.assertEqual(f.closed, [12])
            req = f.request
            self.assertEqual((req.offsets[0], req.num_lines, req.consumer), (25, 1, b"sweat"))
            self.assertEqual((req.config.flags, req.config.num_attrs), (8, 1))
            attr = req.config.attrs[0]
            self.assertEqual((attr.id, attr.values, attr.mask), (2, 1, 1))
            dev.pin("dc", 0)
            self.assertEqual(f.calls[-1], (112, b._SET_VALUES))
            self.assertEqual(f.values.mask, 1)
            dev.pin("reset", 1)
            raise RuntimeError("test failure")
        self.assertEqual(f.levels, [1, 0, 1])
        self.assertEqual(f.closed, [12, 13, 113, 112, 11])
        self.assertEqual(f.modes, [3, 0])
        dev.close()
        self.assertEqual(len(f.closed), 5)

    def test_refuse_reserved_or_malformed_configuration_before_open(self):
        bad = [
            ({}, BUS, {}),
            (dict(I2C, address=7), BUS, {}),
            (dict(I2C, address=120), BUS, {}),
            (dict(I2C, mode=1), BUS, {}),
            (dict(I2C, hz=9999), BUS, {}),
            (dict(I2C, hz=400001), BUS, {}),
            (dict(SPI, address=1), CHIP, {}),
            (dict(SPI, hz=20000001), CHIP, {}),
            (dict(SPI, mode=4), CHIP, {}),
            (dict(SPI, mode=True), CHIP, {}),
            (dict(SPI, protocol="other"), CHIP, {}),
            (SPI, BUS, {}),
            (SPI, "/dev/spidev1.0/../null", {}),
            (I2C, "/tmp/i2c-0", {}),
            (I2C, BUS, {"CS": "/dev/gpiochip0:2"}),
            (I2C, BUS, {"dc": "/dev/gpiochip0:-1"}),
            (I2C, BUS, {"dc": "/dev/gpiochip0:4294967296"}),
            (I2C, BUS, {**LINES, "another": LINES["dc"]}),
            (I2C, BUS, {f"r{i}": f"/dev/gpiochip0:{i}" for i in range(9)}),
        ]
        for args in bad:
            with self.subTest(args=args), self.assertRaises(ValueError):
                b.LinuxBus(*args)
        self.assertEqual(self.fake.opened, [])

    def test_transfer_limits_and_lifetime(self):
        for config, device, cap in ((I2C, BUS, 127), (SPI, CHIP, 4096)):
            dev = b.LinuxBus(config, device, LINES)
            with self.assertRaises(ValueError):
                dev.transfer(b"x")
            with dev:
                for args in ((b"", 0), (b"x", cap), (b"x", True), ("x", 1), (b"x", -1)):
                    with self.assertRaises(ValueError):
                        dev.transfer(*args)
                for args in (("bad", 1), ("dc", False), ("dc", 2)):
                    with self.assertRaises(ValueError):
                        dev.pin(*args)
            with self.assertRaises(ValueError):
                dev.pin("dc", 1)
            with self.assertRaises(ValueError):
                dev.__enter__()
        self.assertEqual(self.fake.messages + self.fake.spi, [])

    def test_short_ioctls_fail_and_close(self):
        f = self.fake
        for cfg, path, op in ((I2C, BUS, b._RDWR), (SPI, CHIP, b._SPI_MESSAGE)):
            f.fail[op] = lambda _: 1
            with self.assertRaisesRegex(ValueError, "short"), b.LinuxBus(cfg, path, {}) as dev:
                dev.transfer(b"X", 1)
        self.assertEqual(f.closed, [11, 12])
        self.assertEqual(f.mode, 0)

    def test_busy_or_unsupported_adapter_stops_before_transfer(self):
        f = self.fake
        f.fail[b._SLAVE] = Mock(side_effect=OSError("busy"))
        with self.assertRaisesRegex(OSError, "busy"):
            b.LinuxBus(I2C, BUS, {}).__enter__()
        del f.fail[b._SLAVE]
        f.fail[b._FUNCS] = lambda arg: 0
        with self.assertRaisesRegex(ValueError, "combined"):
            b.LinuxBus(I2C, BUS, {}).__enter__()
        f.mode = 16
        with self.assertRaisesRegex(ValueError, "special mode"):
            b.LinuxBus(SPI, CHIP, {}).__enter__()
        self.assertEqual(f.closed, [11, 12, 13])
        self.assertEqual(f.messages + f.spi + f.modes, [])

    def test_busy_and_out_of_bounds_lines(self):
        f = self.fake
        f.fail[b._GET_LINE] = Mock(side_effect=OSError("busy"))
        with b.LinuxBus(I2C, BUS, {**LINES, "bad": "/dev/gpiochip2:32"}) as dev:
            with self.assertRaisesRegex(ValueError, "outside"):
                dev.pin("bad", 0)
            with self.assertRaisesRegex(OSError, "busy"):
                dev.pin("reset", 0)
        self.assertEqual(f.closed, [12, 13, 11])


class NodeTests(unittest.TestCase):
    def test_no_regular_files_symlinks_wrong_major_or_swapped_device(self):
        fake = Mock()
        fake.path.samestat = os.path.samestat
        fake.major.return_value = 89
        fake.minor.return_value = 1
        fake.O_CLOEXEC, fake.O_NOFOLLOW, fake.O_NOCTTY, fake.O_NONBLOCK = 4, 8, 16, 32
        fake.O_RDONLY, fake.O_RDWR = 0, 2
        fake.open.return_value = 19
        node = SimpleNamespace(st_mode=stat.S_IFCHR, st_dev=4, st_ino=8, st_rdev=123)
        with patch.object(b, "os", fake):
            for mode in (stat.S_IFREG, stat.S_IFLNK, stat.S_IFIFO):
                fake.stat.return_value = SimpleNamespace(st_mode=mode)
                with self.assertRaises(ValueError):
                    b._open(BUS, "i2c")
            fake.stat.return_value = node
            with self.assertRaises(ValueError):
                b._open(CHIP, "spi")
            fake.open.assert_not_called()
            fake.fstat.return_value = SimpleNamespace(st_mode=stat.S_IFREG)
            with self.assertRaises(ValueError):
                b._open(BUS, "i2c")
            fake.close.assert_called_once_with(19)
            fake.fstat.return_value = node
            self.assertEqual(b._open(BUS, "i2c"), 19)
            self.assertTrue(fake.open.call_args[0][1] & fake.O_NOFOLLOW)
            fake.write.assert_not_called()

    @unittest.skipUnless(b._linux() and shutil.which("cc"), "Linux C headers required")
    def test_abi_against_kernel_headers(self):
        # Compile assertions only. No native binary or device access is needed.
        source = [
            "#include <stddef.h>",
            "#include <linux/ioctl.h>",
            "#include <linux/i2c.h>",
            "#include <linux/i2c-dev.h>",
            "#include <linux/spi/spidev.h>",
            "#include <linux/gpio.h>",
        ]
        layouts = {
            "i2c_msg": b._Message,
            "i2c_rdwr_ioctl_data": b._Combined,
            "spi_ioc_transfer": b._Transfer,
            "gpiochip_info": b._Chip,
            "gpio_v2_line_config_attribute": b._Output,
            "gpio_v2_line_config": b._Config,
            "gpio_v2_line_request": b._Request,
            "gpio_v2_line_values": b._Values,
        }
        expected = {
            "I2C_SLAVE": b._SLAVE,
            "I2C_FUNCS": b._FUNCS,
            "I2C_RDWR": b._RDWR,
            "I2C_M_RD": b._READ,
            "I2C_FUNC_I2C": b._FUNC_I2C,
            "SPI_IOC_MESSAGE(1)": b._SPI_MESSAGE,
            "SPI_IOC_RD_MODE32": b._GET_MODE,
            "SPI_IOC_WR_MODE32": b._SET_MODE,
            "GPIO_GET_CHIPINFO_IOCTL": b._CHIP_INFO,
            "GPIO_V2_GET_LINE_IOCTL": b._GET_LINE,
            "GPIO_V2_LINE_SET_VALUES_IOCTL": b._SET_VALUES,
            "GPIO_V2_LINE_FLAG_OUTPUT": b._OUTPUT,
            "GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES": b._OUTPUT_VALUES,
        }
        for name, cls in layouts.items():
            expected[f"sizeof(struct {name})"] = C.sizeof(cls)
            for field, _ in cls._fields_:
                member = "attr." + field if cls == b._Output and field != "mask" else field
                expected[f"offsetof(struct {name}, {member})"] = getattr(cls, field).offset
        for expr, value in expected.items():
            source.append(f'_Static_assert(({expr}) == {value}u, "{expr}");')
        result = subprocess.run(
            ["cc", "-std=c11", "-x", "c", "-fsyntax-only", "-"],
            check=False,
            input="\n".join(source),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

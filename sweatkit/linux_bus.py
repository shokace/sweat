"""Explicit Linux userspace peripheral bindings for a validated Sweat bus.

No file is opened by construction or discovery. Use the context manager only
after authorization. Linux controls the I2C clock, so the declared I2C rate
must already be configured on the adapter. SPI speed is specified per message.
GPIO offsets refer to one named chip, never a header pin number. Pin levels
are physical. Releasing a line does not guarantee its subsequent level.
"""

import ctypes as C
import os
import platform
import re
import stat
import sys
from contextlib import ExitStack

from . import bus
from .model import check


# Native layouts from Linux UAPI i2c.h, i2c-dev.h, spi/spidev.h and gpio.h.
# Only I2C embeds native pointer fields. SPI uses u64 even on 32-bit ARM.
class _Message(C.Structure):
    _fields_ = [
        ("addr", C.c_uint16),
        ("flags", C.c_uint16),
        ("len", C.c_uint16),
        ("buf", C.c_void_p),
    ]


class _Combined(C.Structure):
    _fields_ = [("msgs", C.POINTER(_Message)), ("nmsgs", C.c_uint32)]


class _Transfer(C.Structure):
    _fields_ = [
        ("tx_buf", C.c_uint64),
        ("rx_buf", C.c_uint64),
        ("len", C.c_uint32),
        ("speed_hz", C.c_uint32),
        ("delay_usecs", C.c_uint16),
        ("bits_per_word", C.c_uint8),
        ("cs_change", C.c_uint8),
        ("tx_nbits", C.c_uint8),
        ("rx_nbits", C.c_uint8),
        ("word_delay_usecs", C.c_uint8),
        ("pad", C.c_uint8),
    ]


class _Chip(C.Structure):
    _fields_ = [("name", C.c_char * 32), ("label", C.c_char * 32), ("lines", C.c_uint32)]


class _Output(C.Structure):
    _fields_ = [
        ("id", C.c_uint32),
        ("padding", C.c_uint32),
        ("values", C.c_uint64),
        ("mask", C.c_uint64),
    ]


class _Config(C.Structure):
    _fields_ = [
        ("flags", C.c_uint64),
        ("num_attrs", C.c_uint32),
        ("padding", C.c_uint32 * 5),
        ("attrs", _Output * 10),
    ]


class _Request(C.Structure):
    _fields_ = [
        ("offsets", C.c_uint32 * 64),
        ("consumer", C.c_char * 32),
        ("config", _Config),
        ("num_lines", C.c_uint32),
        ("event_buffer_size", C.c_uint32),
        ("padding", C.c_uint32 * 5),
        ("fd", C.c_int32),
    ]


class _Values(C.Structure):
    _fields_ = [("bits", C.c_uint64), ("mask", C.c_uint64)]


def _ioc(direction, group, nr, payload):
    return (direction << 30) | (C.sizeof(payload) << 16) | (group << 8) | nr


_SLAVE = 0x0703
_FUNCS = 0x0705
_RDWR = 0x0707
_READ = 1
_FUNC_I2C = 1
_SPI_MESSAGE = _ioc(1, ord("k"), 0, _Transfer)
_GET_MODE = _ioc(2, ord("k"), 5, C.c_uint32)
_SET_MODE = _ioc(1, ord("k"), 5, C.c_uint32)
_CHIP_INFO = _ioc(2, 0xB4, 1, _Chip)
_GET_LINE = _ioc(3, 0xB4, 7, _Request)
_SET_VALUES = _ioc(3, 0xB4, 15, _Values)
_OUTPUT = 1 << 3
_OUTPUT_VALUES = 2
_NUMBER = r"(0|[1-9][0-9]{0,9})"
_DEVICES = {"i2c": "/dev/i2c-" + _NUMBER, "spi": "/dev/spidev" + _NUMBER + r"\." + _NUMBER}
_GPIO = "/dev/gpiochip" + _NUMBER + ":" + _NUMBER


def _linux():
    # These architectures share the asm-generic ioctl encoding above.
    return (
        sys.platform == "linux"
        and sys.byteorder == "little"
        and re.fullmatch(
            r"x86_64|amd64|i[3-6]86|aarch64|arm64|armv[678]l|riscv32|riscv64",
            platform.machine().lower(),
        )
    )


def _path(pattern, value):
    match = type(value) is str and re.fullmatch(pattern, value)
    check(match and all(int(n) < 1 << 32 for n in match.groups()), "invalid Linux device path")
    return match


def _open(path, kind):
    """Reject symlinks, ordinary files and a node replaced during open."""
    before = os.stat(path, follow_symlinks=False)
    check(stat.S_ISCHR(before.st_mode), "expected a character device")
    if kind == "i2c":
        check(
            os.major(before.st_rdev) == 89
            and os.minor(before.st_rdev) == int(path.rsplit("-", 1)[1]),
            "expected the specified i2c-dev adapter",
        )
    elif kind == "spi":
        check(os.major(before.st_rdev) == 153, "expected a spidev node")
    mode = os.O_RDONLY if kind == "gpio" else os.O_RDWR
    fd = os.open(path, mode | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        after = os.fstat(fd)
        check(
            stat.S_ISCHR(after.st_mode)
            and os.path.samestat(before, after)
            and before.st_rdev == after.st_rdev,
            "device changed during open",
        )
    except BaseException:
        os.close(fd)
        raise
    return fd


def _ioctl(fd, code, payload):
    import fcntl

    return fcntl.ioctl(fd, code, payload)


def _control(fd, code, payload):
    check(_ioctl(fd, code, payload) == 0, "unexpected device control result")


class LinuxBus:
    """One explicit, single-use I2C or SPI binding with optional GPIO outputs."""

    def __init__(self, config, device, lines):
        check(
            type(config) is dict and set(config) == {"protocol", "address", "hz", "mode"},
            "expected protocol, address, hz and mode",
        )
        proto = config["protocol"]
        check(type(proto) is str and proto in bus.PROTOCOLS, "choose i2c or spi")
        _path(_DEVICES[proto], device)
        addr, hz, mode = config["address"], config["hz"], config["mode"]
        cap, minimum, maximum = bus.PROTOCOLS[proto]
        check(all(type(n) is int for n in (addr, hz, mode)), "expected integer bus settings")
        check(minimum <= hz <= maximum, "bus clock outside supported range")
        if proto == "i2c":
            check(8 <= addr <= 0x77 and mode == 0, "I2C requires address 0x08..0x77 and mode 0")
        else:
            check(addr == 0 and 0 <= mode <= 3, "SPI requires address 0 and mode 0..3")
        check(type(lines) is dict and len(lines) <= bus.MAX_ROLES, "invalid GPIO bindings")
        self._lines = {}
        for role, line in lines.items():
            check(
                type(role) is str and bus.ROLE.fullmatch(role) and role.lower() not in bus.RESERVED,
                "expected an auxiliary GPIO role",
            )
            match = _path(_GPIO, line)
            pair = (line.split(":")[0], int(match[2]))
            check(pair not in self._lines.values(), "GPIO line assigned more than once")
            self._lines[role] = pair
        self._device, self._proto, self._cap = device, proto, cap
        self._addr, self._hz, self._mode = addr, hz, mode
        self._stack = ExitStack()
        self._fd = None
        self._pins = {}
        self._closed = False

    def __enter__(self):
        check(_linux(), "LinuxBus needs Linux with a supported ioctl ABI")
        check(not self._closed and self._fd is None, "bus already opened or closed")
        fd = _open(self._device, self._proto)
        self._stack.callback(os.close, fd)
        try:
            if self._proto == "i2c":
                # Ordinary address selection rejects clients bound to a driver.
                _control(fd, _SLAVE, self._addr)
                functions = C.c_ulong()
                _control(fd, _FUNCS, functions)
                check(functions.value & _FUNC_I2C, "adapter lacks combined I2C support")
            else:
                previous = C.c_uint32()
                _control(fd, _GET_MODE, previous)
                check(previous.value <= 3, "SPI device already has special mode flags")
                if previous.value != self._mode:
                    _control(fd, _SET_MODE, C.c_uint32(self._mode))
                    self._stack.callback(_control, fd, _SET_MODE, previous)
                    actual = C.c_uint32()
                    _control(fd, _GET_MODE, actual)
                    check(actual.value == self._mode, "SPI mode unavailable")
        except BaseException:
            self.close()
            raise
        self._fd = fd
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def close(self):
        self._closed = True
        self._fd = None
        self._pins.clear()
        self._stack.close()

    def pin(self, role, level):
        check(self._fd is not None, "bus is not open")
        check(type(role) is str and role in self._lines, "unmapped GPIO role")
        check(type(level) is int and level in (0, 1), "expected GPIO level 0 or 1")
        if role in self._pins:
            _control(self._pins[role], _SET_VALUES, _Values(level, 1))
            return
        path, offset = self._lines[role]
        chip = _open(path, "gpio")
        try:
            info = _Chip()
            _control(chip, _CHIP_INFO, info)
            check(offset < info.lines, "GPIO offset outside chip")
            # Request the first physical level atomically with output mode.
            request = _Request()
            request.fd = -1
            request.consumer = b"sweat"
            request.offsets[0] = offset
            request.num_lines = 1
            request.config.flags = _OUTPUT
            request.config.num_attrs = 1
            request.config.attrs[0] = _Output(_OUTPUT_VALUES, 0, level, 1)
            result = _ioctl(chip, _GET_LINE, request)
            check(
                request.fd >= 0
                and request.fd not in (chip, self._fd)
                and request.fd not in self._pins.values(),
                "missing GPIO request descriptor",
            )
            self._stack.callback(os.close, request.fd)
            check(result == 0, "GPIO request failed")
            self._pins[role] = request.fd
        finally:
            os.close(chip)

    def transfer(self, data, read=0):
        check(self._fd is not None, "bus is not open")
        check(
            type(data) is bytes
            and type(read) is int
            and read >= 0
            and 1 <= len(data) + read <= self._cap,
            "invalid combined transfer size",
        )
        if self._proto == "i2c":
            return self._i2c(data, read)
        return self._spi(data, read)

    def _i2c(self, data, read):
        # Keep buffers and message vector alive through the synchronous ioctl.
        messages = (_Message * 2)()
        count = 0
        if data:
            tx = (C.c_uint8 * len(data)).from_buffer_copy(data)
            messages[0] = _Message(self._addr, 0, len(data), C.addressof(tx))
            count += 1
        if read:
            rx = (C.c_uint8 * read)()
            messages[count] = _Message(self._addr, _READ, read, C.addressof(rx))
            count += 1
        result = _ioctl(self._fd, _RDWR, _Combined(messages, count))
        check(result == count, "short I2C transaction")
        return bytes(rx) if read else b""

    def _spi(self, data, read):
        total = len(data) + read
        tx = (C.c_uint8 * total).from_buffer_copy(data + bytes(read))
        rx = (C.c_uint8 * total)() if read else None
        transfer = _Transfer(
            tx_buf=C.addressof(tx),
            rx_buf=C.addressof(rx) if read else 0,
            len=total,
            speed_hz=self._hz,
            bits_per_word=8,
        )
        result = _ioctl(self._fd, _SPI_MESSAGE, transfer)
        check(result == total, "short SPI transaction")
        return bytes(rx)[-read:] if read else b""

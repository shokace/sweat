"""Opt-in ESP32 serial bridge. Construction and import never probe a device.

Use a dedicated POSIX serial port after explicit authorization. A challenge round
trip checks protocol compatibility, not the identity or trustworthiness of a board.
Only HELLO is retried. A failed transfer may already have reached the peripheral.
"""

import os
import re
import secrets
import select
import stat
import struct
import time
import zlib
from contextlib import suppress

from . import bus
from .model import check

PINS = {
    "esp32": (4, 13, 14, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33),
    "esp32c3": (0, 1, 3, 4, 5, 6, 7, 10),
    "esp32s3": (1, 2, *range(4, 19), 21, 47),
}
_CHIPS = {1: "esp32", 2: "esp32c3", 3: "esp32s3"}
_PORT = re.compile(
    r"/dev/(?:cu\.[A-Za-z0-9._-]+|tty\.[A-Za-z0-9._-]+|tty(?:USB|ACM|S|AMA|THS)[0-9]+)"
)
_ALIAS = re.compile(r"/dev/(?:serial[0-9]+|serial/by-(?:id|path)/[a-zA-Z0-9._:+-]+)")
_HEADER = struct.Struct("<4sBIIH")
_CRC = struct.Struct("<I")
_CAPS = struct.Struct("<8sBBHBQ")
_CONFIG = struct.Struct("<BBBI4BB")
_MAGIC = b"SWB1"
_HELLO, _CONFIGURE, _PIN, _TRANSFER, _RELEASE = range(1, 6)
_ERRORS = {
    1: "bridge is busy",
    2: "session expired",
    3: "unexpected command sequence",
    4: "configuration rejected",
    5: "invalid GPIO binding",
    6: "transfer rejected",
    7: "peripheral I/O failed",
    8: "unknown command",
}
_MAX_DATA = 4098
_MAX_FRAME = _HEADER.size + _MAX_DATA + _CRC.size
_HELLO_TIMEOUT = 3.2
_COMMAND_TIMEOUT = 2.5


def _device_name(path):
    check(
        type(path) is str
        and len(path) <= 512
        and (_PORT.fullmatch(path) or _ALIAS.fullmatch(path)),
        "expected a dedicated /dev/cu.*, /dev/ttyUSB*, /dev/ttyACM* or serial port",
    )
    return path


class _Serial:
    """Raw 115200 8N1 with a bounded deadline. No DTR or RTS toggles."""

    def __init__(self, path):
        check(os.name == "posix", "ESP bridge requires a POSIX serial host")
        import fcntl
        import termios as t

        _device_name(path)
        # Allow common Linux serial aliases only when they resolve to a serial node.
        if _ALIAS.fullmatch(path):
            path = os.path.realpath(path)
        check(_PORT.fullmatch(path), "invalid serial device target")
        before = os.stat(path, follow_symlinks=False)
        check(stat.S_ISCHR(before.st_mode), "expected a serial character device")
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY | os.O_NOFOLLOW)
        try:
            after = os.fstat(fd)
            check(
                stat.S_ISCHR(after.st_mode)
                and os.path.samestat(before, after)
                and before.st_rdev == after.st_rdev
                and os.isatty(fd),
                "serial device changed during open",
            )
            fcntl.ioctl(fd, t.TIOCEXCL)
            attrs = t.tcgetattr(fd)
            attrs[:6] = [0, 0, t.CS8 | t.CLOCAL | t.CREAD, 0, t.B115200, t.B115200]
            attrs[6][t.VMIN] = attrs[6][t.VTIME] = 0
            t.tcsetattr(fd, t.TCSANOW, attrs)
            t.tcflush(fd, t.TCIFLUSH)
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd

    def close(self):
        os.close(self.fd)

    def _ready(self, deadline, writing):
        left = deadline - time.monotonic()
        if left > 0:
            rd, wr, _ = select.select(
                [] if writing else [self.fd], [self.fd] if writing else [], [], left
            )
            if rd or wr:
                return
        raise TimeoutError("ESP bridge timed out")

    def send(self, data, deadline):
        pending = memoryview(data)
        while pending:
            self._ready(deadline, True)
            try:
                n = os.write(self.fd, pending)
            except BlockingIOError:
                continue
            check(n > 0, "ESP bridge disconnected during write")
            pending = pending[n:]

    def read(self, deadline):
        while True:
            self._ready(deadline, False)
            try:
                data = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            check(data, "ESP bridge disconnected during read")
            return data


def _packet(op, sequence, session, payload):
    check(len(payload) <= _MAX_DATA, "oversized ESP payload")
    body = _HEADER.pack(_MAGIC, op, sequence, session, len(payload)) + payload
    body += _CRC.pack(zlib.crc32(body))
    return b"\x7e" + body.replace(b"\x7d", b"\x7d\x5d").replace(b"\x7e", b"\x7d\x5e") + b"\x7e"


class _Frames:
    """Discard boot noise, incomplete packets, oversized packets and corrupt CRCs."""

    def __init__(self):
        self.body = bytearray()
        self.started = self.escaped = False

    def feed(self, data):
        for byte in data:
            if byte == 0x7E:
                if self.started and not self.escaped and len(self.body) >= _HEADER.size + 4:
                    magic, op, seq, session, n = _HEADER.unpack_from(self.body)
                    if (
                        magic == _MAGIC
                        and _HEADER.size + n + 4 == len(self.body)
                        and _CRC.unpack_from(self.body, -4)[0] == zlib.crc32(self.body[:-4])
                    ):
                        yield op, seq, session, bytes(self.body[_HEADER.size : -4])
                self.body.clear()
                self.started, self.escaped = True, False
            elif self.started:
                if self.escaped:
                    byte ^= 0x20
                    self.escaped = False
                    if byte not in (0x7D, 0x7E):
                        self.started = False
                        continue
                elif byte == 0x7D:
                    self.escaped = True
                    continue
                if len(self.body) == _MAX_FRAME:
                    self.started = False
                else:
                    self.body.append(byte)


class _Link:
    def __init__(self, port):
        self.port = port
        self.seq = self.ticket = 0
        self.failed = False

    def _exchange(self, op, data, deadline):
        self.port.send(_packet(op, self.seq, self.ticket, data), deadline)
        decoder = _Frames()
        while True:
            for cmd, seq, ticket, payload in decoder.feed(self.port.read(deadline)):
                if cmd != (op | 0x80) or seq != self.seq:
                    continue
                if op != _HELLO and ticket != self.ticket:
                    continue
                check(payload, "empty ESP bridge reply")
                status = payload[0]
                if status:
                    raise OSError("ESP bridge: " + _ERRORS.get(status, "unknown error"))
                return ticket, payload[1:]

    def hello(self):
        nonce = secrets.token_bytes(8)
        end = time.monotonic() + _HELLO_TIMEOUT
        while time.monotonic() < end:
            try:
                ticket, data = self._exchange(_HELLO, nonce, min(end, time.monotonic() + 0.4))
            except TimeoutError:
                continue
            check(len(data) == _CAPS.size and ticket, "invalid ESP identity")
            challenge, chip, i2c, spi, aux, mask = _CAPS.unpack(data)
            check(challenge == nonce and chip in _CHIPS, "unrecognized ESP bridge identity")
            target = _CHIPS[chip]
            check(
                (i2c, spi, aux) == (bus.PROTOCOLS["i2c"][0], bus.PROTOCOLS["spi"][0], bus.MAX_ROLES)
                and mask == sum(1 << n for n in PINS[target]),
                "incompatible ESP bridge capabilities",
            )
            self.ticket = ticket
            return {
                "bridge": "SWB1",
                "chip": target,
                "baud": 115200,
                "pins": list(PINS[target]),
                "max_i2c": i2c,
                "max_spi": spi,
                "max_aux": aux,
                "idle_ms": 60000,
            }
        raise TimeoutError("no compatible Sweat ESP bridge handshake")

    def command(self, op, data=b"", read=0):
        check(
            self.ticket and self.seq < 0xFFFFFFFF and (not self.failed or op == _RELEASE),
            "ESP bridge session unavailable",
        )
        self.seq += 1
        try:
            _, out = self._exchange(op, data, time.monotonic() + _COMMAND_TIMEOUT)
            check(len(out) == read, "unexpected ESP response length")
            return out
        except BaseException:
            self.failed = True
            raise


def identify(device):
    """Send only a nonce challenge. Opening a port can still reset some adapters."""
    port = _Serial(device)
    try:
        return _Link(port).hello()
    finally:
        port.close()


class EspBus:
    """Bind one validated configuration during a single explicit with-block."""

    def __init__(self, config, device, lines):
        self._device = _device_name(device)
        check(
            type(config) is dict and set(config) == {"protocol", "address", "hz", "mode"},
            "expected protocol, address, hz and mode",
        )
        proto, addr, hz, mode = (config[k] for k in ("protocol", "address", "hz", "mode"))
        check(type(proto) is str and proto in ("i2c", "spi"), "choose i2c or spi")
        check(all(type(n) is int for n in (addr, hz, mode)), "expected integer bus settings")
        cap, lo, hi = bus.PROTOCOLS[proto]
        check(lo <= hz <= hi, "bus clock outside supported range")
        if proto == "i2c":
            check(8 <= addr <= 0x77 and mode == 0, "I2C requires address 0x08..0x77 and mode 0")
            required = ("sda", "scl")
        else:
            check(addr == 0 and 0 <= mode <= 3, "SPI requires address 0 and mode 0..3")
            required = ("sck", "mosi", "cs")
        check(
            type(lines) is dict
            and len(lines) <= 4 + bus.MAX_ROLES
            and all(k in lines for k in required),
            "required ESP lines: " + ", ".join(required),
        )
        check(
            all(
                type(role) is str
                and bus.ROLE.fullmatch(role)
                and type(pin) is int
                and any(pin in pins for pins in PINS.values())
                for role, pin in lines.items()
            ),
            "invalid ESP GPIO role or number",
        )
        check(len(set(lines.values())) == len(lines), "duplicate ESP GPIO assignment")
        aux = sorted(set(lines) - set(required) - ({"miso"} if proto == "spi" else set()))
        check(
            len(aux) <= bus.MAX_ROLES and not any(k.lower() in bus.RESERVED for k in aux),
            "invalid auxiliary ESP GPIO roles",
        )
        self._cap = cap
        self._can_read = proto == "i2c" or "miso" in lines
        order = [lines[k] for k in required]
        if proto == "spi":
            order.append(lines.get("miso", 255))
        else:
            order.extend([255, 255])
        self._roles = {k: i for i, k in enumerate(aux)}
        self._pins = tuple(lines.values())
        self._config = _CONFIG.pack(
            1 if proto == "i2c" else 2, addr, mode, hz, *order, len(aux)
        ) + bytes(lines[k] for k in aux)
        self._link = None
        self._closed = False

    def configuration(self, chip):
        """Return the checked binary bus configuration for this chip without opening a port."""
        check(type(chip) is str and chip in PINS, "expected esp32, esp32c3 or esp32s3")
        check(
            all(n in PINS[chip] for n in self._pins),
            "GPIO excluded by the " + chip + " pin policy",
        )
        return self._config

    def __enter__(self):
        check(not self._closed and self._link is None, "bus already opened or closed")
        link = _Link(_Serial(self._device))
        try:
            self._info = link.hello()
            link.command(_CONFIGURE, self.configuration(self._info["chip"]))
        except BaseException:
            self._closed = True
            if link.ticket and link.seq:
                with suppress(OSError, ValueError):
                    link.command(_RELEASE)
            link.port.close()
            raise
        self._link = link
        return self

    def identify(self):
        """Return the already verified board identity without touching the serial port."""
        check(self._link is not None, "bus is not open")
        return {**self._info, "pins": list(self._info["pins"])}

    def pin(self, role, level):
        check(self._link is not None, "bus is not open")
        check(type(role) is str and role in self._roles, "unmapped auxiliary GPIO role")
        check(type(level) is int and level in (0, 1), "expected GPIO level 0 or 1")
        self._link.command(_PIN, bytes([self._roles[role], level]))

    def transfer(self, data, read=0):
        check(self._link is not None, "bus is not open")
        check(
            type(data) is bytes
            and type(read) is int
            and read >= 0
            and 1 <= len(data) + read <= self._cap,
            "invalid combined transfer size",
        )
        check(not read or self._can_read, "SPI read requires a configured miso line")
        return self._link.command(_TRANSFER, struct.pack("<H", read) + data, read)

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.close()
        else:
            with suppress(OSError, ValueError):
                self.close()

    def close(self):
        self._closed = True
        link, self._link = self._link, None
        if link is not None:
            try:
                link.command(_RELEASE)
            finally:
                link.port.close()

"""Produce a ROM-loadable, volatile hardware test from a structured SWT5 entry.

The only device-specific code ahead of the actual function is a directly encoded
ABI entry (esp_entry). It does not initialize flash, clocks, radios, external
GPIO or any attached bus. Its sole output is a short frame on the ROM console.
There are no device opens in this module.
"""

import hashlib
import struct
from functools import reduce
from operator import xor

from . import esp_entry, images, modules, wire
from .machine import Image
from .model import check
from .sim import simulate

SCHEMA = "sweat.ram.v1"
# chip_id, encoder, IRAM, DRAM, UART0 FIFO, USB Serial/JTAG IN endpoint
CHIPS = {
    "esp32": (0, "xtensa", 0x40090000, 0x3FFD0000, 0x3FF40000, None),
    "esp32c3": (5, "rv32im", 0x40380000, 0x3FC90000, 0x60000000, 0x60043000),
    "esp32s3": (9, "xtensa", 0x40378000, 0x3FCA8000, 0x60000000, 0x60038000),
}
MAX_DATA = 8192
MAX_CODE = 32 * 1024
TEXT = 256
ENTRY = 32
WINDOW = 64
RETURN = 32
MAX_STEPS = 1_000_000


def fnv32(data):
    value = 0x811C9DC5
    for b in data:
        value = (value ^ b) * 0x01000193 & 0xFFFFFFFF
    return value


def _pad(data):
    return data + bytes(-len(data) % 4)


def _binary(chip_id, entry, segments):
    """Espressif image v2. Both segments in RAM. No flash-mapped regions."""
    out = bytearray(struct.pack("<BBBBI", 0xE9, len(segments), 2, 0x20, entry))
    out += struct.pack("<BBBBHBHH4xB", 0xEE, 0, 0, 0, chip_id, 0, 0, 0xFFFF, 1)
    checksum = 0xEF
    for where, data in segments:
        out += struct.pack("<II", where, len(data))
        out += data
        checksum = reduce(xor, data, checksum)
    out += bytes((15 - len(out)) % 16)
    out.append(checksum)
    return bytes(out) + hashlib.sha256(out).digest()


def _inputs(index, case, a, b, hex):
    if case is not None:
        check(type(case) is str and a is b is hex is None, "case replaces a, b and hex")
        v = index.by.get(case)
        check(v is not None and v.op == "case", "unknown case")
        check(len(v.args[2]) <= MAX_DATA, "case exceeds RAM test window")
        return v.args[:3]
    x, y = (0 if v is None else modules.number(v) for v in (a, b))
    check(max(x, y) <= 0xFFFFFFFF, "arguments exceed 32 bits")
    data = b"" if hex in (None, "") else wire.binary(hex, MAX_DATA)
    return x, y, data.ljust(index.span, b"\0")


class Trial:
    def __init__(
        self,
        index,
        chip,
        link="uart",
        case=None,
        a=None,
        b=None,
        hex=None,
        *,
        gpio=None,
        repeat=False,
        carrier=None,
        charge=None,
        steps=MAX_STEPS,
    ):
        check(type(chip) is str and chip in CHIPS, "choose esp32, esp32c3 or esp32s3")
        check(link in ("uart", "usb"), "choose uart or usb")
        check(index.p.bits == 32, "the RAM harness needs a 32-bit program")
        self.pad = None
        check(
            type(repeat) is bool
            and (not repeat or (gpio is not None and chip == "esp32" and link == "uart")),
            "repeat requires an audited classic ESP32 GPIO program",
        )
        self.repeat = repeat
        if gpio is not None:
            from .esp_gpio import Pad

            self.pad = Pad(index, chip, gpio)
            if repeat:
                check(
                    self.pad.wait >= 1_000_000 and self.pad.samples,
                    "repeat needs measured GPIO levels and a timed body",
                )
        else:
            check(
                not index.opaque and not index.physical,
                "RAM test requires structured computation without physical access",
            )
        check(index.span <= MAX_DATA, "test window exceeds 8192 bytes")
        ident, isa, iram, dram, uart, usb = CHIPS[chip]
        tx = uart if link == "uart" else usb
        check(tx is not None, "classic ESP32 needs UART0 via a serial adapter")
        x, y, window = _inputs(index, case, a, b, hex)
        remaining = 8 << 20

        def spend(n):
            nonlocal remaining
            remaining -= n
            check(remaining >= 0, "RAM simulation work limit")
            if charge:
                charge(n)

        spend(len(window))
        expected = simulate(
            index, x, y, window, limit=min(MAX_STEPS, steps), charge=spend, peripheral=self.pad
        )
        self.value = int(expected["result"])
        self.sample = expected["memory"][:RETURN]
        self.fingerprint = fnv32(expected["memory"])
        if case is not None:
            v = index.by[case]
            check(
                self.value == v.args[3] and (not v.args[4] or expected["memory"] == v.args[4]),
                "case failed in simulation",
            )
        self.chip = chip
        self.link = link
        self.source = "encoded from records"
        self.stored_offset = None
        if carrier is not None and carrier.target == isa:
            check(index is carrier.index, "wrong carrier for trial")
            self.stored_offset = carrier.text_offset()
            check(
                self.stored_offset is not None and carrier.directory == 0,
                "stored target bytes do not match the binary records",
            )
            self.source = "stored native section"
            self.image = carrier.image
            program = carrier.raw[self.stored_offset :]
        else:
            self.image = Image(index, isa)
            program = self.image.data
        check(TEXT + len(program) <= MAX_CODE, "RAM test text exceeds 32 KiB")
        self.base = iram + TEXT
        self.entry = iram + ENTRY
        # The downward-growing stack is separate from the window and ROM.
        # 64 nested frames at 16 B each fit well inside the reserved 8 KiB.
        prefix = struct.pack(
            "<7I4x", dram + 0x6000, dram, self.base, tx, 600000, 0x811C9DC5, 0x01000193
        )
        launch = esp_entry.encode(isa, link, self.repeat)
        check(ENTRY + len(launch) <= TEXT, "entry exceeds reserved space")
        code = _pad((prefix + launch).ljust(TEXT, b"\0") + program)
        args = struct.pack("<5I", x, y, len(window), 24 + len(self.sample), int(link == "usb"))
        self.marker = b"SWR1" + hashlib.sha256(code + args + window).digest()[:8]
        ram = _pad(args + bytes(20) + self.marker + bytes(12) + window)
        self.segments = ((dram, ram), (iram, code))
        self.raw = _binary(ident, self.entry, self.segments)
        self.report = dict(
            schema=SCHEMA,
            chip=chip,
            isa=isa,
            link=link,
            case=case,
            revision=index.p.revision(),
            text_address=self.base,
            entry=self.entry,
            window_address=dram + WINDOW,
            code_bytes=len(self.image.data),
            window_bytes=len(window),
            image_bytes=len(self.raw),
            sha256=images.digest(self.raw),
            expected=self.value,
            sample_hex=self.sample.hex(),
            simulated_steps=expected["steps"],
            scope="entry computation only, no bus or pin actions",
        )
        if self.pad:
            self.report.update(
                scope="one explicitly assigned GPIO pulse trial", pad=self.pad.report()
            )
        if self.repeat:
            self.report.update(
                repeat=True, scope="repeat a single-pin cycle from RAM until EN reset or power loss"
            )

    def locate(self, record=None, address=None, offset=None):
        from .esp_map import locate

        out = self.report.copy()
        out["native"] = dict(
            source=self.source,
            swt_offset=self.stored_offset,
            sha256=images.digest(self.image.data),
            image_offset=40 + len(self.segments[0][1]) + TEXT,
        )
        if any(arg is not None for arg in (record, address, offset)):
            out["owner"] = locate(self, record, address, offset)
        return out

    def decode(self, incoming):
        """Locate the tagged response; ignore unrelated serial text."""
        i = incoming.find(self.marker)
        if i < 0 or len(incoming) < i + 24 + len(self.sample):
            return None
        value, cycles, fingerprint = struct.unpack_from("<III", incoming, i + 12)
        sample = incoming[i + 24 : i + 24 + len(self.sample)]
        check(value == self.value, f"CPU returned {value}, simulator expected {self.value}")
        check(fingerprint == self.fingerprint, "CPU memory checksum differs from simulator")
        check(sample == self.sample, "CPU memory sample differs from simulator")
        return dict(
            result=value,
            cycles=cycles,
            memory_hex=sample.hex(),
            verified=True,
            checked_bytes=len(sample),
            window_fnv1a=f"{fingerprint:08x}",
            counter_scope="one call including harness overhead",
        )

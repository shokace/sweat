"""Static audit of straight-line, single-pad classic ESP32 transactions.

No driver or blink sequence here. The SWT owns all addresses, timing and
instructions. This policy restricts an explicitly granted trial to one pad.
"""

from .model import check
from .mmio import location

# Active-mode GPIO IO_MUX offsets for ESP32. Pin 2 is the DOIT DevKit V1 LED
# after the ROM has sampled boot straps. There is no automatic pin selection.
MUX = {
    2: 0x40,
    4: 0x48,
    13: 0x38,
    14: 0x30,
    18: 0x70,
    19: 0x74,
    21: 0x7C,
    22: 0x80,
    23: 0x8C,
    25: 0x24,
    26: 0x28,
    27: 0x2C,
}
BASE = 0x3FF44000
SET, CLEAR, ENABLE, DISABLE, INPUT = (BASE + v for v in (8, 12, 0x24, 0x28, 0x3C))
MAX_WAIT = 400_000_000


class Pad:
    def __init__(self, index, chip, pin):
        check(
            chip == "esp32" and type(pin) is int and pin in MUX,
            "choose an available classic ESP32 GPIO",
        )
        check(
            not index.opaque and len(index.functions) == 1 and not index.buses,
            "one structured entry, no bus or opaque code",
        )
        self.pin = pin
        self.mask = 1 << pin
        self.level = 0
        self.index = index
        self.wait = 0
        self.wave = []
        self.samples = []
        enabled = low = False
        mux = 0x3FF49000 + MUX[pin]
        matrix = BASE + 0x530 + 4 * pin
        pad = BASE + 0x88 + 4 * pin
        allowed = {
            SET: {self.mask},
            CLEAR: {self.mask},
            ENABLE: {self.mask},
            DISABLE: {self.mask},
            mux: {0x2200, 0x2600},
            matrix: {0x500, 0x100},
            pad: {0},
        }
        configured = set()
        seq = index.functions[index.p.entry]
        check(len(seq) <= 1024, "GPIO trial exceeds 1024 instructions")
        for i, v in enumerate(seq):
            op = v.op
            check(
                op
                in {
                    "lit",
                    "rdio",
                    "wrio",
                    "fence",
                    "wait_cycles",
                    "extract",
                    "or",
                    "shl",
                    "write",
                    "ret",
                    "mov",
                    "nop",
                },
                "GPIO trial requires bounded straight-line computation",
            )
            if op == "wait_cycles":
                self.wait += index.resolve(v)[0]
                check(self.wait <= MAX_WAIT, "GPIO cycle budget exceeded")
            if op not in ("rdio", "wrio"):
                continue
            reg = location(index, v.values()["reg"])
            address = reg["address"]
            check(reg["bytes"] == 4, "GPIO accesses must be 32-bit")
            if op == "rdio":
                check(address == INPUT and enabled, "only sample the enabled pad")
                dst = v.args[0]
                check(
                    i + 1 < len(seq)
                    and seq[i + 1].op == "extract"
                    and index.resolve(seq[i + 1]) == (dst, dst, pin, 1),
                    "sample only the granted GPIO bit",
                )
                self.samples.append(self.level)
                continue
            check(
                i > 0 and seq[i - 1].op == "lit" and seq[i - 1].args[0] == v.args[1],
                "pin writes need an adjacent literal",
            )
            data = index.resolve(seq[i - 1])[1]
            check(
                address in allowed and data in allowed[address],
                "write outside the single-pad grant",
            )
            if address == DISABLE:
                check(not enabled or not self.level, "lower the pad before release")
                enabled = False
            elif address == CLEAR:
                low = True
                self.level = 0
                if enabled:
                    self.wave.append((self.wait, 0))
            elif address == ENABLE:
                check(
                    not enabled and low and not self.level and configured == {mux, matrix, pad},
                    "prepare a low pad before enabling",
                )
                enabled = True
            elif address == SET:
                check(enabled, "enable the configured pad first")
                self.level = 1
                self.wave.append((self.wait, 1))
            else:
                check(
                    i >= 2
                    and seq[1].op == "wrio"
                    and location(index, seq[1].args[0])["address"] == DISABLE
                    and not enabled,
                    "disable the pin before configuring it",
                )
                configured.add(address)
        check(
            not enabled and self.wave and self.wave[-1][1] == 0, "finish low and release the output"
        )
        check(
            len(self.wave) <= 64 and len(self.samples) <= 64,
            "at most 64 edges and samples per trial",
        )
        self.level = 0

    def __call__(self, op, args):
        if op == "rdio":
            return self.mask if self.level else 0
        addr = location(self.index, args[0])["address"]
        if addr in (SET, CLEAR):
            self.level = int(addr == SET)
        return None

    def report(self):
        return dict(
            gpio=self.pin,
            wait_cycles=self.wait,
            levels=[list(row) for row in self.wave],
            samples=self.samples,
            final="released",
        )

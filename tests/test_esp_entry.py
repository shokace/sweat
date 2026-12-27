"""Every byte in a generated ESP RAM entry has a stable, machine-readable owner."""

import hashlib
import unittest

from sweatkit import esp_entry, esp_ram, modules, starters

# Fingerprints of the exact five launchers before the switch to direct encoding.
# Keep these independent of the installed SDK and any new encoder implementation.
SHAPES = {
    ("xtensa", "uart", False): (
        138,
        "c544349a8ee7b93f7cb59b26214a596797da3d088d4a2a01d8d9eb8700d20579",
    ),
    ("xtensa", "usb", False): (
        162,
        "48b2ecf514371f77dbd1e5a3f5818f2ff92e9f849a73a02d8f14a018dfa2f130",
    ),
    ("rv32im", "uart", False): (
        176,
        "91c1d166b1487c7c0713c0b39291cad0aeb9b3578bd0bc9e65aef060e9f2b457",
    ),
    ("rv32im", "usb", False): (
        208,
        "1ea7a631555e2be5cc2e8468034b1e61287bae215073396877a0f35ad9bd6a76",
    ),
    ("xtensa", "uart", True): (
        174,
        "5097972848b4342b179e799ce4a32e0b97baf9106468d8056e2847f9408328cd",
    ),
}


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def target(isa, pc, word):
    """Independently read the target of an encoded direct control transfer."""
    if isa == "xtensa":
        if word & 63 == 6:
            return pc + 4 + signed(word >> 6, 18)
        if word & 63 == 0x16:
            return pc + 4 + signed(word >> 12, 12)
        if word & 0xF00F == 0xE007:
            return pc + 4 + signed(word >> 16, 8)
    elif word & 127 == 0x63:
        delta = ((word >> 31) << 12) | (((word >> 7) & 1) << 11)
        delta |= (((word >> 25) & 63) << 5) | (((word >> 8) & 15) << 1)
        return pc + signed(delta, 13)
    elif word & 127 == 0x6F:
        delta = ((word >> 31) << 20) | (word & 0xFF000)
        delta |= (((word >> 20) & 1) << 11) | (((word >> 21) & 1023) << 1)
        return pc + signed(delta, 21)
    return None


def table_index(isa, pc, word):
    """Recover the relative byte address of an encoded literal-table access."""
    if isa == "xtensa" and word & 15 == 1:  # L32R
        return 32 + ((pc + 3) & ~3) + ((word >> 8) - 65536) * 4
    if isa == "rv32im" and word & 0xFF07F == 0x42003:  # LW from s0
        return 32 + signed(word >> 20, 12)
    return None


class EspEntryTests(unittest.TestCase):
    def test_exact_images_and_regions(self):
        for key, (size, digest) in SHAPES.items():
            with self.subTest(key=key):
                data = esp_entry.encode(*key)
                self.assertEqual(len(data), size)
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                rows = esp_entry.regions(*key)
                width = 3 if key[0] == "xtensa" else 4
                self.assertEqual(len(set(r["name"] for r in rows)), len(rows))
                self.assertEqual([r["offset"] for r in rows], list(range(0, size, width)))
                for row in rows:
                    self.assertEqual(row["size"], width)
                    self.assertTrue(row["name"].startswith("entry."))
                    self.assertTrue(row["purpose"].strip())
                    piece = data[row["offset"] : row["offset"] + width]
                    self.assertEqual(piece == bytes(width), row["name"] == "entry.usb.padding")
                rows[0]["offset"] = 20
                self.assertEqual(esp_entry.regions(*key)[0]["offset"], 0)

    def test_every_encoded_edge_and_table_access(self):
        for key in SHAPES:
            isa, link, repeat = key
            with self.subTest(key=key):
                data = esp_entry.encode(*key)
                rows = esp_entry.regions(*key)
                labels = {row["offset"]: row["name"][6:] for row in rows}
                jumps = {}
                table = {}
                for row in rows:
                    pc = row["offset"]
                    word = int.from_bytes(data[pc : pc + row["size"]], "little")
                    address = target(isa, pc, word)
                    if address is not None:
                        self.assertIn(address, labels)
                        jumps[labels[pc]] = labels[address]
                    offset = table_index(isa, pc, word)
                    if offset is not None:
                        table[labels[pc]] = offset
                # Check observed destinations against semantic intent. No
                # branch may point into the middle of an operation or padding.
                expect = {
                    "checksum.empty": "checksum.save",
                    "checksum.loop": "checksum.read",
                    "delay.loop": "delay.count",
                    "send.loop": "usb.budget" if link == "usb" else "send.byte",
                    "send.finish": "repeat.order" if repeat else "idle.order",
                }
                literals = {
                    "setup.stack": 0,
                    "setup.control": 4,
                    "call.target": 8,
                    "send.port": 12,
                    "delay.load": 16,
                    "checksum.basis": 20,
                    "checksum.prime": 24,
                }
                if isa == "xtensa":
                    literals["setup.restore"] = 4
                if link == "usb":
                    expect.update(
                        {
                            "usb.ready": "send.byte",
                            "usb.poll": "usb.order",
                            "usb.timeout": "idle.order",
                        }
                    )
                    literals["usb.budget"] = 16
                if repeat:
                    expect.update(
                        {
                            "repeat.select": "cycle.control",
                            "repeat.restart": "setup.stack",
                            "cycle.loop": "cycle.control",
                        }
                    )
                    literals.update({"repeat.control": 4, "cycle.control": 4, "cycle.target": 8})
                else:
                    expect["idle.loop"] = "idle.order"
                self.assertEqual(jumps, expect)
                self.assertEqual(table, literals)

    def test_program_is_outside_the_launcher(self):
        index = modules.Index(starters.starter("sensor", bits=32))
        for chip, (_, isa, iram, *_rest, usb) in esp_ram.CHIPS.items():
            for link in ("uart", "usb") if usb is not None else ("uart",):
                with self.subTest(chip=chip, link=link):
                    trial = esp_ram.Trial(index, chip, link, case="meter.reading")
                    origin, data = trial.segments[1]
                    entry = esp_entry.encode(isa, link)
                    self.assertEqual(origin, iram)
                    self.assertEqual(trial.entry, origin + 32)
                    self.assertEqual(trial.base, origin + 256)
                    self.assertEqual(data[32:256], entry.ljust(224, b"\0"))
                    self.assertEqual(data[256 : 256 + len(trial.image.data)], trial.image.data)

    def test_reject_unsupported_variants(self):
        for bad in (
            ("x86_64", "uart", False),
            ("xtensa", "USB", False),
            ("xtensa", "usb", True),
            ("rv32im", "uart", True),
            ("xtensa", "uart", 1),
            ([], "uart", False),
        ):
            for fn in (esp_entry.regions, esp_entry.encode):
                with self.assertRaises(ValueError):
                    fn(*bad)

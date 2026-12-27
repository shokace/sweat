"""Verify direct Xtensa edits against newly projected SWT5 documents."""

import random
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from sweatkit import inverse, machine, modules, native, sim, starters, translate, xtensa_inverse
from sweatkit.mcp_binary import Draft
from sweatkit.xtensa import Xtensa

STEP = "m.f.work"


def image(step, *, members=(), prefix=(), suffix=(("m.f.out", "ret", "r0"),)):
    rows = (("m", "module"), *members, ("m.f", "fn"), *prefix, (STEP, *step), *suffix)
    return machine.Image(modules.Index(modules.Program.new(32, "m.f", rows)), "xtensa")


def cpu(im, step=STEP):
    return im.data[slice(*im.ranges[step])]


class XtensaInverseTests(unittest.TestCase):
    def pairs(self, series, key=STEP):
        widths = {}
        count = 0
        for im in series:
            data = cpu(im)
            previous = widths.get(len(data))
            if previous is not None and cpu(previous) != data:
                with self.subTest(old=previous.index.by[key], expected=im.index.by[key]):
                    item = xtensa_inverse.lift(previous, STEP, data)
                    self.assertEqual(item, im.index.by[key])
                    p = previous.index.p
                    fresh = replace(p, items=tuple(item if v.name == key else v for v in p.items))
                    self.assertEqual(machine.Image(modules.Index(fresh), "xtensa").data, im.data)
                count += 1
            widths[len(data)] = im
        self.assertGreater(count, 0)

    def test_numeric_decoder(self):
        # Exhaustive short values, unsigned edges and every ADDI/SUBI.
        temp = SimpleNamespace(data=bytearray(), bits=32)
        encoder = Xtensa(temp)
        rng = random.Random(4815)
        for n in list(range(4096)) + [rng.getrandbits(32) for _ in range(4096)]:
            for word in (n, 0xFFFFFFFF - n):
                temp.data.clear()
                encoder.lit(2, word)
                self.assertEqual(xtensa_inverse._number(temp.data, True), word)
        for n in range(-4095, 4096):
            temp.data.clear()
            encoder.addi(2, 3, n)
            self.assertEqual(xtensa_inverse._number(temp.data, False), n)

    def test_immediates_and_shared_owners(self):
        rng = random.Random(140)
        values = [
            0,
            1,
            15,
            16,
            95,
            96,
            127,
            128,
            200,
            250,
            255,
            256,
            511,
            512,
            1024,
            2047,
            2048,
            2176,
            3554,
            4095,
        ]
        for op in ("addi", "subi"):
            self.pairs(image([op, "r0", "r1", n]) for n in values)
            self.pairs(
                (image([op, "r0", "r1", "m.k"], members=[["m.k", "const", n]]) for n in values),
                "m.k",
            )
        values += [
            32767,
            32768,
            0xFFFF,
            0x10000,
            0x3FF40000,
            0x3FF40080,
            0x80000000,
            0xFFFFFD00,
            0xFFFFFFFF,
        ] + [rng.getrandbits(32) for _ in range(40)]
        self.pairs(image(["lit", "r0", n]) for n in values)
        self.pairs(
            (
                image(["lit", "r0", "m.k"], members=[["m.k", "const", n, {"note": "Gain"}]])
                for n in values
            ),
            "m.k",
        )

    def test_fields_packed_shifts_and_operators(self):
        for size in (1, 2, 4):
            for op in (["read", "r0", "m.loc"], ["write", "m.loc", "r1"]):
                offsets = (
                    0,
                    1,
                    15,
                    16,
                    128,
                    255,
                    256,
                    1024,
                    2049,
                    3002,
                    4095,
                    0x4000,
                    0x1FFFF,
                    0x7FFFF,
                    modules.MAX_SPAN // size - 1,
                )
                self.pairs(
                    (
                        image(op, members=[["m.loc", "field", n * size, f"u{8 * size}"]])
                        for n in offsets
                    ),
                    "m.loc",
                )
        for op in ("shl", "shr", "sar", "ror"):
            self.pairs(image([op, "r1", "r0", n]) for n in range(32))
        self.pairs(image(["extract", "r0", "r0", 0, n]) for n in range(1, 33))
        self.pairs(image(["extract", "r0", "r0", n, 8]) for n in range(25))
        self.pairs(image([op, "r0", "r0", "r1"]) for op in ("xor", "or", "and", "mul", "sub"))
        self.pairs(image(["add", r, "r0", "r1"]) for r in modules.REG[:-1])
        self.pairs(image(["mov", "r0", r]) for r in ("n", "r0", "r1"))
        self.pairs(image(["ret", r], suffix=()) for r in ("n", "r1", "n"))

    def test_branches_and_calls_preserve_pc(self):
        for op in ("jz", "jnz", "je", "jne", "jsge", "jslt", "jlt", "jge"):
            args = ["r0"] if op in ("jz", "jnz") else ["r0", "r1"]
            self.pairs(
                image(
                    [op, *args, "m.f." + label],
                    prefix=[["m.f.top", "nop"], ["m.f.prev", "nop"]],
                    suffix=[["m.f.skip", "nop"], ["m.f.out", "ret", "r0"]],
                )
                for label in ("skip", "out", "top", "prev")
            )
        self.pairs(
            image(["jump", "m.f." + label], prefix=[["m.f.top", "jnz", "r1", "m.f.out"]])
            for label in ("out", "top")
        )
        for n in range(4):
            self.pairs(
                image(
                    ["call", label],
                    members=[
                        ["m.one", "fn"],
                        ["m.one.ret", "ret", "r0"],
                        ["m.two", "fn"],
                        ["m.two.ret", "ret", "r1"],
                    ],
                    prefix=[[f"m.f.x{i}", "neg", "r0", "r0"] for i in range(n)],
                )
                for label in ("m.one", "m.two")
            )

    def test_sensor_lifts_from_physical_address(self):
        idx = modules.Index(starters.starter("sensor", bits=32))
        raw, _ = native.assemble(idx, "xtensa")
        req = SimpleNamespace(work=lambda n: None, api=SimpleNamespace(device=None))
        req.draft = Draft(req, {"target": "xtensa"}, raw)
        view = translate.Bridge(req)
        im = req.draft.old.image
        owner = "scale.convert.factor"
        self.assertEqual(cpu(im, owner).hex(), "0c26")
        self.assertEqual(view.at(pc=im.starts[owner] + 1)["region"]["owner"], owner)
        receipt = view.patch(
            address=0x40080000 + im.starts[owner] + 1,
            base=0x40080000,
            expected="26",
            data="36",
            mask="10",
        )
        self.assertEqual(
            (receipt["owner"], receipt["path"], receipt["arg"]), (owner, "scale.gain", "word")
        )
        self.assertTrue(receipt["verified"])
        edited = native.extract(req.draft._view().raw)
        self.assertEqual(edited.index.by["scale.gain"].args, (3,))
        self.assertEqual(cpu(edited.image, owner).hex(), "0c36")
        self.assertEqual(sim.simulate(edited.index, data=b"\1,")["result"], "900")
        self.assertEqual(sim.simulate(idx, data=b"\1,")["result"], "600")

    def test_fail_closed(self):
        im = image(["lit", "r0", 7])
        for wanted in (
            b"",
            cpu(im),
            b"\x00",
            b"\0\0",
            cpu(im) + b"\0",
            cpu(image(["lit", "r1", 8])),
        ):
            with self.assertRaises(ValueError):
                xtensa_inverse.lift(im, STEP, wanted)
        im = image(["mov", "r0", "r0"])
        alias = cpu(image(["mov", "r0", "r1"]))
        # An eventual second way to express the same bytes must not win
        # through candidate ordering.
        choices = [modules.Item(STEP, op, ("r0", "r1")) for op in ("mov", "s32")]
        with patch.object(xtensa_inverse, "_choices", return_value=choices):
            with self.assertRaisesRegex(ValueError, "no unique"):
                xtensa_inverse.lift(im, STEP, alias)
        im = image(
            ["rdio", "r0", "m.port"],
            members=[
                ["m.shadow", "field", 0, "u32"],
                ["m.port", "register", "m.shadow", 0x40000000, "read-only", "none", "none"],
            ],
        )
        with self.assertRaises(ValueError):
            xtensa_inverse.lift(im, STEP, bytes(len(cpu(im))))
        with self.assertRaises(ValueError):
            inverse.lift(im, STEP, bytes(len(cpu(im))), [STEP, "lit", "r0", 1])

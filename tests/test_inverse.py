"""Re-emit structured edits and lift the resulting Sweat step bytes back."""

import random
import unittest
from dataclasses import replace
from types import SimpleNamespace

from sweatkit import inverse, modules, native, translate
from sweatkit.machine import Image
from sweatkit.mcp_binary import Draft

TARGETS = (
    ("aarch64", 32),
    ("aarch64", 64),
    ("x86_64", 32),
    ("x86_64", 64),
    ("thumbv7m", 32),
    ("rv32im", 32),
)
STEP = "m.f.work"


def program(bits, step, *, members=(), prefix=(), suffix=(("m.f.out", "ret", "r0"),)):
    rows = (("m", "module"), *members, ("m.f", "fn"), *prefix, (STEP, *step), *suffix)
    return modules.Program(bytes(16), bits, "m.f", tuple(map(modules.Item.parse, rows)))


def changed(p, item):
    return replace(p, items=tuple(item if v.name == item.name else v for v in p.items))


def cpu(image, key=STEP):
    a, b = image.ranges[key]
    return image.data[a:b]


def bridge(p, target, device=None):
    raw, _ = native.assemble(modules.Index(p), target)
    request = SimpleNamespace(work=lambda n: None, api=SimpleNamespace(device=device))
    request.draft = Draft(request, {"target": target}, raw)
    return translate.Bridge(request)


class InverseTests(unittest.TestCase):
    def pairs(self, target, series, key=STEP):
        """Only same-width changes can be expressed by the guarded byte API."""
        last = {}
        count = 0
        for p in series:
            image = Image(modules.Index(p), target)
            data = cpu(image)
            previous = last.get(len(data))
            if previous is not None and data != cpu(previous):
                expected = image.index.by[key]
                with self.subTest(
                    target=target, bits=p.bits, before=previous.index.by[key], after=expected
                ):
                    recovered = inverse.lift(previous, STEP, data)
                    self.assertEqual(recovered, expected)
                    self.assertEqual(changed(previous.index.p, recovered), p)
                count += 1
            last[len(data)] = image
        self.assertGreater(count, 0)

    def roundtrip(self, p, target, replacement, via=False):
        """Exercise the actual draft, coordinate translation and final image check."""
        view = bridge(p, target)
        old = view.d.old.image
        new = changed(p, replacement)
        expected = Image(modules.Index(new), target)
        first, second = cpu(old), cpu(expected)
        self.assertEqual(len(first), len(second))
        differing = [i for i, (a, b) in enumerate(zip(first, second)) if a != b]
        self.assertTrue(differing)
        lo, hi = differing[0], differing[-1] + 1
        pc = old.starts[STEP] + lo
        here = view.at(pc=pc)
        self.assertEqual(here["region"]["owner"], STEP)
        receipt = view.patch(
            address=0x8000000 + pc,
            base=0x8000000,
            expected=first[lo:hi].hex(),
            data=second[lo:hi].hex(),
            mask=bytes(x ^ y for x, y in zip(first[lo:hi], second[lo:hi])).hex(),
            via=replacement.row() if via else None,
        )
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["path"], replacement.name)
        self.assertEqual(receipt["owner"], STEP)
        actual = native.extract(view.d._view().raw)
        self.assertEqual(actual.p, new)
        self.assertEqual(actual.image.data, expected.data)
        self.assertEqual(actual.text_offset() + expected.starts[STEP] + lo, receipt["draft_offset"])
        return receipt

    def test_literal_forms_and_complements(self):
        rng = random.Random(4809)
        for isa, bits in TARGETS:
            maximum = (1 << bits) - 1
            values = [
                0,
                1,
                200,
                250,
                255,
                256,
                2047,
                2048,
                4095,
                4096,
                0x7FFF,
                0x8000,
                0xFFFF,
                0x10000,
                0x1FFFF,
                0xFFFF0000,
                0x7FFFFFFF,
                0x80000000,
                0xFFFFF800,
                0xFFFFFFFF,
                maximum,
                maximum - 1,
                maximum - 0xABCD0000,
                maximum ^ (0x1234 << (bits - 16)),
            ]
            values.extend(rng.getrandbits(bits) for _ in range(20))
            if bits == 64:
                values.extend((0x1234000056780000, 0xFFFF8000FFFF3210, 1 << 63))
            self.pairs(isa, (program(bits, ["lit", "r0", n]) for n in values))
            for op in ("addi", "subi"):
                samples = (0, 1, 127, 128, 255, 1024, 2047, 2048, 2049, 3002, 4095)
                self.pairs(isa, (program(bits, [op, "r0", "r1", n]) for n in samples))

    def test_fields_all_sizes_and_address_forms(self):
        for isa, bits in TARGETS:
            for kind, size in modules.FIELDS.items():
                if size * 8 > bits:
                    continue
                offsets = [
                    0,
                    size,
                    size * 2,
                    31 * size,
                    32 * size,
                    127,
                    128,
                    1024,
                    2047,
                    2048,
                    4095,
                    4096,
                    4095 * size,
                    4096 * size,
                    0x10000,
                    0x1FFFF,
                    0x2FFFF,
                    0x7F0000,
                    modules.MAX_SPAN - size,
                ]
                for step in (["read", "r0", "m.loc"], ["write", "m.loc", "r1"]):
                    self.pairs(
                        isa,
                        (
                            program(
                                bits, step, members=[["m.loc", "field", off // size * size, kind]]
                            )
                            for off in offsets
                        ),
                        "m.loc",
                    )

    def test_shift_extract_edges_and_reference_values(self):
        for isa, bits in TARGETS:
            for op in ("shl", "shr", "sar", "ror"):
                self.pairs(
                    isa,
                    (program(bits, [op, "r0", "r1", k]) for k in (0, 1, 7, 15, bits - 1)),
                )
            self.pairs(
                isa,
                (
                    program(bits, ["extract", "r0", "r1", 1, size])
                    for size in (1, 7, 8, 16, 25, 30, bits - 1)
                ),
            )
            self.pairs(
                isa,
                (
                    program(bits, ["extract", "r0", "r1", "m.k", 7], members=[["m.k", "const", k]])
                    for k in (1, 2, 15, 24, bits - 8)
                ),
                "m.k",
            )

    def test_shared_numeric_and_field_edits_across_the_draft_bridge(self):
        for isa, bits in TARGETS:
            with self.subTest(isa=isa, bits=bits):
                p = program(
                    bits,
                    ["lit", "r0", "m.limit"],
                    members=[["m.limit", "const", 200, {"note": "Tank limit"}]],
                    prefix=[["m.f.read", "lit", "r1", "m.limit"]],
                )
                r = self.roundtrip(p, isa, modules.Item("m.limit", "const", (250,), "Tank limit"))
                self.assertEqual((r["arg"], r["consumer_count"]), ("word", 2))
                p = program(
                    bits,
                    ["write", "m.data", "r1"],
                    members=[["m.data", "field", 8, "u32"]],
                    prefix=[["m.f.read", "read", "r0", "m.data"]],
                )
                r = self.roundtrip(p, isa, modules.Item("m.data", "field", (12, "u32")))
                self.assertEqual((r["arg"], r["consumer_count"]), ("offset", 2))

    def test_compatible_operations_and_register_allocation(self):
        for isa, bits in TARGETS:
            for source, dest in (
                (["add", "r0", "r0", "r1"], ["sub", "r0", "r0", "r1"]),
                (["or", "r0", "r0", "r1"], ["xor", "r0", "r0", "r1"]),
                (["mov", "r0", "r1"], ["mov", "r0", "n"]),
                (["sub", "r1", "r0", "r0"], ["sub", "r0", "r0", "r0"]),
            ):
                with self.subTest(target=isa, bits=bits, source=source):
                    self.roundtrip(program(bits, source), isa, modules.Item.parse([STEP, *dest]))
        for isa in ("windows-x86_64", "linux-x86_64", "macos-x86_64"):
            for bits in (32, 64):
                self.pairs(
                    isa,
                    (program(bits, ["fmul", out, "r0", "r0"]) for out in ("r1", "r0", "r1")),
                )

    def test_existing_labels_only_in_both_directions(self):
        for isa, bits in TARGETS:
            with self.subTest(target=isa, bits=bits):
                for op, args in (("jz", ["r0"]), ("jlt", ["r0", "r1"])):
                    p = program(
                        bits,
                        [op, *args, "m.f.out"],
                        prefix=[["m.f.top", "nop"]],
                        suffix=[["m.f.skip", "nop"], ["m.f.out", "ret", "r1"]],
                    )
                    v = modules.Item.parse([STEP, op, *args, "m.f.top"])
                    self.roundtrip(p, isa, v)
                    self.roundtrip(changed(p, v), isa, modules.Index(p).by[STEP])
                p = program(bits, ["jump", "m.f.out"], prefix=[["m.f.top", "jnz", "r0", "m.f.out"]])
                self.roundtrip(p, isa, modules.Item(STEP, "jump", ("m.f.top",)))
                p = program(
                    bits,
                    ["call", "m.next"],
                    members=[
                        ["m.entry", "fn"],
                        ["m.entry.ret", "ret", "r0"],
                        ["m.next", "fn"],
                        ["m.next.ret", "ret", "r1"],
                    ],
                )
                self.roundtrip(
                    replace(p, entry="m.entry"), isa, modules.Item(STEP, "call", ("m.entry",))
                )

    def test_ambiguous_x86_commutative_edits_need_explicit_choice(self):
        p = program(64, ["add", "r0", "r0", "r0"], suffix=[["m.f.out", "ret", "r1"]])
        a = modules.Item(STEP, "add", ("r0", "n", "r0"))
        b = modules.Item(STEP, "add", ("r0", "r0", "n"))
        image, first, second = [
            Image(modules.Index(i), "x86_64") for i in (p, changed(p, a), changed(p, b))
        ]
        self.assertEqual(cpu(first), cpu(second))
        with self.assertRaisesRegex(ValueError, "no unique"):
            inverse.lift(image, STEP, cpu(first))
        self.roundtrip(p, "x86_64", a, via=True)
        self.roundtrip(p, "x86_64", b, via=True)

    def test_reject_mixed_instruction_and_offset_changes_without_via(self):
        p = program(32, ["read", "r0", "m.field"], members=[["m.field", "field", 2, "u8"]])
        q = changed(p, modules.Item("m.field", "field", (3, "u8")))
        q = changed(q, modules.Item(STEP, "read", ("r1", "m.field")))
        for isa in ("aarch64", "rv32im", "thumbv7m"):
            with self.subTest(isa=isa):
                image, other = (Image(modules.Index(i), isa) for i in (p, q))
                with self.assertRaisesRegex(ValueError, "no unique"):
                    inverse.lift(image, STEP, cpu(other))

    def test_device_operations_keep_explicit_record_edits(self):
        declarations = [
            ["m.shadow", "field", 0, "u32"],
            ["m.port", "register", "m.shadow", 0x40000010, "read-write", "none", "none"],
            ["m.enabled", "bitfield", "m.port", 0, 1, "read-write", "none", "none"],
        ]
        for isa in modules.DEVICES:
            for step in (["rdio", "r0", "m.port"], ["wrio", "m.port", "r0"]):
                with self.subTest(target=isa, op=step[0]):
                    p = program(32, step, members=declarations)
                    view = bridge(p, isa, device=isa)
                    image = view.d.old.image
                    revised = modules.Item.parse(
                        [*declarations[1][:3], 0x40000014, *declarations[1][4:]]
                    )
                    expected = Image(modules.Index(changed(p, revised)), isa)
                    with self.assertRaises(ValueError):
                        inverse.lift(image, STEP, cpu(expected))
                    region = next(
                        r
                        for r in view.layout("m.port", limit=64)["regions"]
                        if r["kind"] == "operand" and r["arg"] == "address"
                    )
                    self.assertEqual(region["size"], 8)
                    receipt = view.patch(offset=region["offset"], expected="10", data="14")
                    self.assertTrue(receipt["verified"])
                    self.assertEqual(view.d._view().image.data, expected.data)

    def test_invalid_ranges_and_via_cannot_bypass_full_reemission(self):
        p = program(32, ["lit", "r0", 25])
        view = bridge(p, "aarch64")
        image = view.d.old.image
        wanted = cpu(Image(modules.Index(program(32, ["lit", "r0", 26])), "aarch64"))
        for label, data in (
            ("missing", wanted),
            ("m.f", wanted),
            (STEP, b""),
            (STEP, wanted[:-1]),
            (STEP, cpu(image)),
        ):
            with self.assertRaises(ValueError):
                inverse.lift(image, label, data)
        for via in (
            ["m.f.out", "ret", "r1"],
            [STEP, "native", "aarch64", wanted.hex()],
            [STEP, "rdio", "r0", "m.port"],
            [STEP, "wrio", "m.port", "r0"],
        ):
            with self.assertRaises(ValueError):
                inverse.lift(image, STEP, wanted, via)
        with self.assertRaisesRegex(ValueError, "round trip"):
            view.patch(
                pc=image.starts[STEP],
                expected=cpu(image).hex(),
                data=wanted.hex(),
                via=[STEP, "lit", "r0", 27],
            )

"""Address maps use only in-memory fixtures. No generated instructions run."""

import unittest
from collections import defaultdict
from dataclasses import replace
from unittest.mock import patch

from sweatkit import images, model, modules, native
from sweatkit.address import AddressMap
from sweatkit.starters import starter


def carrier(program, target, variant=0):
    raw, _ = native.assemble(modules.Index(program), target, variant)
    return native.extract(raw)


DESKTOP = [t for t in modules.TARGETS if (native.NATIVE_PACKS / (t + "-0")).is_file()]


class AddressTests(unittest.TestCase):
    def partition(self, m):
        """Check total coverage, both ends of every field, paging and reverse lookup."""
        cursor = 0
        owners = defaultdict(list)
        while cursor < m.size:
            page = m.regions(cursor, 7)
            self.assertTrue(1 <= len(page["regions"]) <= 7)
            for row in page["regions"]:
                self.assertEqual(row["offset"], cursor)
                self.assertGreater(row["size"], 0)
                self.assertEqual(m.at(cursor), dict(row, byte=0, bit=0))
                last = row["size"] - 1
                expected = dict(row, byte=last, bit=last * 8 + 7)
                if row["kind"] == "code":
                    expected["pc"] += last
                    self.assertEqual(m.pc(expected["pc"], 7), expected)
                self.assertEqual(m.at(cursor + last, 7), expected)
                if row["owner"] is not None:
                    owners[row["owner"]].append(row)
                cursor += row["size"]
            self.assertEqual(page["next"], cursor if cursor < m.size else None)
        self.assertEqual(cursor, m.size)
        for owner, rows in owners.items():
            self.assertEqual(m.owned(owner), rows)

    def test_swt5_every_target_and_real_operand_widths(self):
        p = starter("panel")
        for target in [native.PORTABLE, *modules.DEVICES, *DESKTOP]:
            with self.subTest(target=target):
                c = carrier(p, target)
                m = AddressMap.for_native(c)
                self.partition(m)
                self.assertEqual(m.text_offset, c.text_offset())
                self.assertEqual(m.at(c.directory + 63)["kind"], "checksum")
                self.assertEqual(m.at(c.doc + 16)["field"], "bits")
                for item in p.items:
                    rows = m.owned(item.name)
                    values = [r for r in rows if r["kind"] == "operand"]
                    self.assertEqual([r["arg"] for r in values], modules.SIG[item.op])
                    for row, arg in zip(values, item.args):
                        if type(arg) is int:
                            expected, encoding = arg.to_bytes(8, "little"), "u64"
                        elif type(arg) is str:
                            expected, encoding = arg.encode(), "utf8"
                        else:
                            expected, encoding = arg, "bytes"
                        start = row["offset"]
                        self.assertEqual(c.raw[start : start + row["size"]], expected)
                        self.assertEqual(row["encoding"], encoding)
                        before = m.at(start - 1)
                        self.assertEqual(before["arg"], row["arg"])
                        self.assertEqual(before["kind"], "tag" if type(arg) is int else "length")
                if target == native.PORTABLE:
                    self.assertEqual(m.text_status, "portable")
                    with self.assertRaises(ValueError):
                        m.pc(0)
                    continue
                self.assertEqual(m.text_status, "matched")
                title = m.at(c.directory + 72)
                self.assertEqual(title["owner"], "ui.window")
                self.assertEqual(title["size"], len(c.index.title.encode()))
                self.assertEqual(m.at(title["offset"] + title["size"])["kind"], "padding")
                event = m.at(c.directory + 160)
                self.assertEqual((event["owner"], event["arg"]), ("ui.items", "event"))
                self.assertEqual((event["kind"], event["size"]), ("descriptor", 4))
                for name, (start, end) in c.image.ranges.items():
                    cpu = [r for r in m.owned(name) if r["kind"] == "code"]
                    self.assertEqual(len(cpu), int(start != end))
                    if start != end:
                        self.assertEqual((cpu[0]["pc"], cpu[0]["size"]), (start, end - start))

    def test_zero_sized_values_and_asset_payload(self):
        p = starter()
        body = b"\x00" + modules.MAGIC + b"\xff" * 280
        asset = modules.Item("app.logo", "asset", ("/logo", "image/png", body), "水量")
        empty = modules.Item("app.test", "case", (0, 0, b"", 0, b""))
        raw = replace(p, items=p.items + (asset, empty)).portable()
        m = AddressMap.for_native(native.extract(raw))
        self.partition(m)
        payload = m.at(raw.index(body) + 1, 2)
        self.assertEqual(
            (payload["arg"], payload["size"], payload["bit"]), ("bytes", len(body), 10)
        )
        length = m.at(payload["offset"] - 1)
        self.assertEqual((length["kind"], length["size"]), ("length", 4))
        note = m.at(raw.index("水量".encode()))
        self.assertEqual((note["field"], note["size"]), ("note", 6))
        for arg in ("input", "after"):
            fields = [r["kind"] for r in m.owned("app.test") if r["arg"] == arg]
            self.assertEqual(fields, ["tag", "length"])
        self.assertEqual(m.at(len(raw) - 1)["kind"], "length")

    def test_opaque_native_steps_own_their_precise_mirrors(self):
        for isa in modules.DEVICES:
            with self.subTest(isa=isa):
                p = modules.Program.new(
                    32,
                    "m.run",
                    [
                        ["m", "module"],
                        ["m.run", "fn"],
                        ["m.run.one", "native", isa, "11223344"],
                        ["m.run.two", "native", isa, "55443322"],
                    ],
                )
                c = carrier(p, isa)
                m = AddressMap.for_native(c)
                self.partition(m)
                for pc, owner in ((0, "m.run.one"), (4, "m.run.two")):
                    hit = m.pc(pc + 3, 5)
                    self.assertEqual((hit["owner"], hit["arg"], hit["bit"]), (owner, "bytes", 29))
                    self.assertEqual((hit["kind"], hit["encoding"]), ("code", "native"))
                    self.assertEqual(m.at(m.text_offset + pc + 3, 5), hit)
                    self.assertEqual(m.regions(hit["offset"] + 1, 1)["regions"][0]["pc"], pc)

    def test_prologue_elision_and_unclaimed_emitter_ranges(self):
        c = carrier(starter("sensor"), "aarch64")
        m = AddressMap.for_native(c)
        self.assertEqual(m.pc(0)["field"], "prologue")
        self.assertEqual(m.pc(0)["owner"], "meter.decode")
        self.assertFalse(any(r["kind"] == "code" for r in m.owned("scale.convert")))
        # A future emitter may have an unnamed alignment block or trailer.
        for name in ("meter.decode", "meter.decode.order", "scale.convert.out"):
            del c.image.ranges[name]
        m = AddressMap.for_native(c)
        self.partition(m)
        for pc in (0, c.image.starts["meter.decode.order"], m.text_size - 1):
            self.assertEqual((m.pc(pc)["owner"], m.pc(pc)["field"]), (None, "gap"))

    def test_unmatched_and_extra_device_bytes_are_not_code(self):
        c = carrier(starter(), "x86_64")
        for raw in (c.raw[:-1] + b"\x00", c.raw + c.image.data, b"prefix" + c.raw, c.raw[:-1]):
            m = AddressMap.for_native(native.extract(raw))
            self.partition(m)
            self.assertEqual((m.text_status, m.text_offset, m.text_size), ("unavailable", None, 0))
            with self.assertRaises(ValueError):
                m.pc(0)

    @unittest.skipUnless(DESKTOP, "no local desktop pack")
    def test_desktop_unavailable_pack_or_changed_text(self):
        c = carrier(starter(), DESKTOP[0])
        pos = c.text_offset()
        changed = bytearray(c.raw)
        changed[pos] ^= 1
        altered = AddressMap.for_native(native.extract(bytes(changed)))
        with patch.object(native, "template", side_effect=ValueError("not installed")):
            no_pack = AddressMap.for_native(c)
        for m in (no_pack, altered):
            self.partition(m)
            self.assertEqual(m.text_status, "unavailable")
            self.assertNotIn("pc", m.at(pos))
            self.assertEqual(m.at(pos)["kind"], "host")
            with self.assertRaises(ValueError):
                m.pc(0)

    @unittest.skipUnless(DESKTOP, "no local desktop pack")
    def test_desktop_slot_boundaries_and_variant(self):
        target = DESKTOP[0]
        variant = 1 if target.endswith("arm64") else 2
        for size in (0, 1, 2):
            if not (native.NATIVE_PACKS / f"{target}-{size}").is_file():
                continue
            n = modules.SIZES[size - 1][1] if size else 16
            p = starter("sum")
            blob = modules.Item("data.asset", "asset", ("/", "text/plain", bytes(n)))
            c = carrier(replace(p, items=p.items + (blob,)), target, variant)
            m = AddressMap.for_native(c)
            self.partition(m)
            self.assertEqual(m.at(c.directory + 17)["field"], "variant")
            self.assertEqual(c.raw[c.directory + 17], variant)
            text, directory = modules.SIZES[size]
            for pos, length in ((m.text_offset, text), (c.directory, directory)):
                pad = m.at(pos + length - 1)
                self.assertEqual(pad["kind"], "padding")
                self.assertEqual(pad["offset"] + pad["size"], pos + length)

    def test_maximum_record_stream_is_indexed_once(self):
        p = starter()
        items = tuple(
            modules.Item(f"app.n{i}", "const", (i,)) for i in range(len(p.items), modules.MAX_ITEMS)
        )
        c = native.extract(replace(p, items=p.items + items).portable())
        with patch.object(modules.Item, "encode", side_effect=AssertionError("re-encoded")):
            m = AddressMap.for_native(c)
            for i in (0, 32768, len(items) - 1):
                name = items[i].name
                offset, size = c.index.offset[name]
                last = c.doc + offset + size - 1
                self.assertEqual(m.at(last, 7)["bit"], 63)
                self.assertEqual(m.at(last)["owner"], name)
                self.assertEqual(m.regions(last, 1)["regions"], [m.owned(name)[-1]])
            self.assertIsNone(m.regions(m.size - 1)["next"])

    def test_graph_pages_and_desktop(self):
        graph = model.Graph(
            {
                100: model.Node(100, "add", (3, 10)),
                10: model.Node(10, "constant", value=2**64 - 1, label="水"),
                3: model.Node(3, "state", (100,), 13, "x" * 24),
            },
            100,
        )
        chain = model.create(graph)
        blobs = [model.page(chain, model.TARGETS[0], 0, False)]
        for target in model.TARGETS:
            if (images.PACKS / target).is_file():
                blobs.append(images.compose(chain, target, 0, False))
        for raw in blobs:
            page = model.extract(raw)[-1]
            m = AddressMap.for_graph(raw, chain[0], page)
            self.partition(m)
            self.assertEqual(m.text_status, "graph")
            self.assertEqual(m.owned("3"), m.owned(3))
            self.assertEqual(m.at(page + 160)["owner"], 3)
            self.assertEqual(m.at(page + 168)["arg"], "next")
            self.assertEqual(m.at(page + 172)["kind"], "padding")
            self.assertEqual(m.at(page + 199, 7)["bit"], 63)
            self.assertEqual(m.at(page + 223)["size"], 24)
            self.assertEqual(m.at(page + 264)["size"], 3)
            self.assertEqual(m.at(page + 267)["kind"], "padding")
            second = m.at(page + 300)
            self.assertEqual(
                (second["owner"], second["arg"], second["encoding"]), (100, "b", "u32")
            )
            self.assertEqual(m.at(page + 320)["kind"], "padding")
            self.assertEqual(m.at(page + model.CAPACITY - 1)["kind"], "padding")

    def test_graph_legacy_journal_is_opaque(self):
        first = model.create(model.Graph({4: model.Node(4, "input")}, 4))
        graph = model.Graph({4: model.Node(4, "constant", value=32)}, 4)
        chain = model.evolve(first, graph)
        for entries in (chain, chain[:1]):
            raw = model.page(entries, "linux-x86_64", 0, False, legacy=True)
            m = AddressMap.for_graph(raw, model.extract(raw)[0][0], 0)
            self.partition(m)
            journal = m.at(224)
            self.assertEqual((journal["kind"], journal["owner"]), ("history", None))
            self.assertEqual(m.at(224 + journal["size"])["kind"], "padding")
            self.assertEqual(m.at(80)["kind"], "history")
            with self.assertRaises(ValueError):
                AddressMap.for_graph(raw, first[0], 0)

    def test_reject_out_of_range_and_ambiguous_types(self):
        m = AddressMap.for_native(carrier(starter(bits=32), "rv32im"))
        for method, upper in ((m.at, m.size), (m.regions, m.size), (m.pc, m.text_size)):
            for invalid in (-1, upper, False, 1.0, "1", None, []):
                with self.assertRaises(ValueError):
                    method(invalid)
        for bit in (True, -1, 8, 1.0, None):
            with self.assertRaises(ValueError):
                m.at(0, bit)
        for limit in (True, 0, 257, 1.0, None):
            with self.assertRaises(ValueError):
                m.regions(0, limit)
        for key in ("missing.path", 1, [], None):
            with self.assertRaises(ValueError):
                m.owned(key)

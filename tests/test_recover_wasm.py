"""In-memory metadata fixtures. Body markers are deliberately non-executable."""

import unittest

from sweatkit.recover_wasm import describe


HEADER = b"\0asm\x01\0\0\0"
TYPE = b"\x01\x04\x01\x60\0\0"
FIRST = b"\0\xfffirst"
SECOND = b"\0\xffsecond"


def number(n):
    out = bytearray()
    while n >= 128:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out) + bytes([n])


def block(payload):
    return number(len(payload)) + payload


def section(kind, payload):
    return bytes([kind]) + block(payload)


def vector(*items):
    return number(len(items)) + b"".join(items)


def names(*pairs):
    items = vector(*(number(i) + block(name) for i, name in pairs))
    return section(0, block(b"name") + section(1, items))


def code(*bodies):
    return section(10, vector(*(block(body) for body in bodies)))


def functions(result):
    return [row for row in result["ranges"] if row["kind"] == "function"]


class RecoverWasm(unittest.TestCase):
    def test_header_and_standard_section_spans(self):
        self.assertEqual(describe(HEADER), {
            "format": "WebAssembly", "architecture": "wasm", "entry": None,
            "ranges": [dict(name="wasm.header", kind="data", offset=0, size=8,
                            note="WebAssembly magic and version 1")],
        })
        parts = [
            (1, "type"), (2, "import"), (3, "function"), (4, "table"),
            (5, "memory"), (13, "tag"), (6, "global"), (7, "export"),
            (9, "element"), (12, "data_count"), (10, "code"), (11, "data"),
        ]
        data = HEADER + b"".join(section(i, b"\0") for i, _ in parts)
        rows = describe(data)["ranges"][1:]
        self.assertEqual([r["name"] for r in rows], ["wasm." + n for _, n in parts])
        for index, row in enumerate(rows):
            self.assertEqual((row["offset"], row["size"]), (8 + index * 3, 3))
            self.assertEqual(row["kind"], "data")
            self.assertEqual(set(row), {"name", "kind", "offset", "size", "note"})

    def test_function_offsets_account_for_mixed_imports_and_late_names(self):
        imports = vector(
            block(b"m") + block(b"table") + b"\x01\x70\0\0",
            block(b"m") + block(b"external") + b"\0\0",
            block(b"") + block(b"memory") + b"\x02\x01\0\x02",
            block(b"m") + block(b"global") + b"\x03\x7f\0",
            block(b"m") + block(b"tag") + b"\x04\0\0",
        )
        exports = vector(
            block(b"_start") + b"\0\x01", block(b"alias") + b"\0\x01",
            block(b"external") + b"\0\0", block(b"table") + b"\x01\0",
        )
        body = FIRST + b"." * 130
        data = (HEADER + TYPE + section(2, imports) + section(3, b"\x02\0\0")
                + section(7, exports) + section(8, b"\x02") + code(body, SECOND)
                + names((0, b"import"), (1, b"debug"), (2, "café".encode())))
        result = describe(data)
        self.assertEqual(result["entry"], data.index(SECOND))
        one, two = functions(result)
        self.assertEqual((one["name"], two["name"]), ("_start", "café"))
        self.assertIn("export", one["note"])
        self.assertIn("name section", two["note"])
        for row, marker in ((one, body), (two, SECOND)):
            self.assertEqual(row["offset"], data.index(marker))
            self.assertEqual(row["size"], len(marker))
        record = next(r for r in result["ranges"] if r["name"] == "wasm.import.m.external")
        self.assertEqual(record["kind"], "data")
        self.assertEqual(data[record["offset"]:record["offset"] + record["size"]],
                         block(b"m") + block(b"external") + b"\0\0")
        for label, suffix in ((b"alias", b"\0\x01"), (b"table", b"\x01\0")):
            row = next(r for r in result["ranges"] if r["name"] == "wasm.export." + label.decode())
            self.assertEqual(row["kind"], "data")
            self.assertEqual(data[row["offset"]:row["offset"] + row["size"]], block(label) + suffix)

    def test_body_spans_include_local_records_without_expanding_them(self):
        prefix = HEADER + TYPE + section(3, b"\x01\0") + section(8, b"\0")
        body = vector(number(1000000) + b"\x7f", b"\x03\x7c") + b"\xffopaque"
        data = prefix + code(body)
        result = describe(data)
        self.assertEqual(result["entry"], data.index(body))
        self.assertEqual(functions(result)[0]["size"], len(body))
        for broken in (b"\x01\0", b"\x01\x01\x7f", b"\x01\x01\xff\xff",
                       vector(number(0xffffffff) + b"\x7f", b"\x01\x7e") + b"\xff"):
            self.assertIsNone(describe(prefix + code(broken)))

    def test_passive_data_sizes_and_opaque_initializers(self):
        prefix = (section(5, b"\x01\0\x01") + section(6, b"\x01\x7f\0\xff")
                  + section(9, b"\x01\x01\0\0") + section(12, b"\x02"))
        passive = b"\x01" + block(b"payload")
        for other in (b"\x01\0", b"\0\xff\0", b"\x02\0\xff\0"):
            data = HEADER + prefix + section(11, vector(passive, other))
            self.assertEqual(describe(data)["ranges"][-1]["name"], "wasm.data")
        self.bad(
            prefix + section(11, vector(passive)),
            prefix + section(11, vector(passive, b"\x01\x02x")),
            prefix + section(11, vector(passive, b"\x02\x01\xff\0")),
            section(6, b"\x01\xff\0\xff"), section(9, b"\x01\x08\0\0"),
        )

    def test_element_indices_use_the_correct_index_space(self):
        prefix = TYPE + section(2, vector(b"\0\0\0\0")) + section(4, b"\x01\x70\0\0")
        for segment in (b"\0\xff\0", b"\x01\0\x01\0", b"\x05\x70\0", b"\x07\x6f\x01\xff"):
            self.assertIsNotNone(describe(HEADER + prefix + section(9, vector(segment))))
        self.bad(
            prefix + section(9, vector(b"\x01\0\x01\x01")),
            prefix + section(9, vector(b"\x02\x01\xff\0\0")),
            prefix + section(9, vector(b"\x03\xff\0")),
        )

    def test_only_an_explicit_local_start_has_an_entry_offset(self):
        prefix = (HEADER + TYPE + section(2, vector(b"\0\0\0\0"))
                  + section(3, b"\x01\0") + section(7, vector(block(b"_start") + b"\0\x01")))
        for start in (b"", section(8, b"\0")):
            result = describe(prefix + start + code(FIRST))
            self.assertIsNone(result["entry"])
            self.assertEqual([r["name"] for r in functions(result)], ["_start"])
        data = HEADER + TYPE + section(3, b"\x01\0") + section(8, b"\0") + code(FIRST)
        self.assertEqual(describe(data)["entry"], data.index(FIRST))
        self.assertEqual(functions(describe(data))[0]["name"], "wasm.function.0")

    def test_multibyte_indices_and_custom_metadata_before_code(self):
        custom = section(0, block(b"opaque") + b"\xff" * 250)
        imports = section(2, number(128) + b"\0\0\0\0" * 128)
        data = (HEADER + custom + names((128, b"Existing.Name")) + TYPE + imports
                + section(3, b"\x01\0") + section(8, number(128)) + code(SECOND))
        result = describe(data)
        self.assertEqual(result["entry"], data.index(SECOND))
        self.assertEqual(functions(result)[0]["name"], "Existing.Name")
        self.assertEqual(result["ranges"][1]["name"], "wasm.custom.opaque")
        self.assertEqual(result["ranges"][1]["size"], len(custom))

    def test_unusable_labels_cannot_create_features_or_claim_behavior(self):
        for label in (b"", b"\0", b"line\nbreak"):
            data = HEADER + TYPE + section(3, b"\x01\0") + names((0, label)) + code(FIRST)
            self.assertEqual(functions(describe(data))[0]["name"], "wasm.function.0")
        data = HEADER + TYPE + section(3, b"\x01\0") + names((0, b"saveFile")) + code(FIRST)
        result = describe(data)
        self.assertEqual(functions(result)[0]["name"], "saveFile")
        for row in result["ranges"]:
            self.assertIn(row["kind"], ("data", "function"))
            self.assertNotIn("saveFile", row["note"])

    def test_unknown_or_malformed_envelopes(self):
        for n in range(len(HEADER)):
            self.assertIsNone(describe(HEADER[:n]))
        for data in (b"anything", b"\0asm\x02\0\0\0", b"\0asm\x0d\0\x01\0"):
            self.assertIsNone(describe(data))
        # A padded, five-byte encoding of 1 is legal for a u32.
        self.assertIsNotNone(describe(HEADER + b"\0\x81\x80\x80\x80\0\0"))
        self.bad(
            b"\0", b"\x0e\x01\0", b"\x01\x80", b"\0\x80\x80\x80\x80\x80\0",
            b"\0\x81\x80\x80\x80\x10\0", b"\0\xff\xff\xff\xff\x0f",
            b"\0\0", b"\0\x02\x01\xff", b"\0\x03\x02x", b"\0\x01\x02" + TYPE,
            TYPE + TYPE, section(5, b"\0") + TYPE, code() + section(12, b"\0"),
            section(12, b"\x01"), section(11, b"\0\0"), section(9, b"\x01"),
            section(1, b"\xff\xff\xff\xff\x0f"), section(1, b"\x01\x60\0"),
            section(4, b"\x01\x70\x01\x02\x01"), section(5, b"\x01\x02\0"),
        )

    def test_inconsistent_declarations_or_out_of_bounds_records(self):
        single = TYPE + section(3, b"\x01\0")
        imported = TYPE + section(2, vector(b"\0\0\0\0"))
        self.bad(
            section(2, vector(b"\0\0\x05\0")), section(2, vector(b"\0\0\x01\x70")),
            section(2, vector(b"\0\0\0\0")), TYPE + section(3, b"\x01\x01") + code(FIRST),
            single, single + code(), code(FIRST), single + code(FIRST, SECOND),
            single + code(b""), single + code(b"x"), single + section(10, b"\x01\x04xx") + names(),
            single + section(10, b"\x01\x02xxx"), single + section(8, b"\x01") + code(FIRST),
            imported + section(8, b"\0\0"), section(8, b"\0"),
            section(1, b"\x01\x60\x01\x7f\0") + section(2, vector(b"\0\0\0\0")) + section(8, b"\0"),
            imported + section(7, vector(b"\0\0\x01")), imported + section(7, vector(b"\0\x05\0")),
            imported + section(7, vector(b"\x01a\0\0", b"\x01a\0\0")),
            imported + section(7, vector(b"\x01\xff\0\0")),
        )

    def test_names_are_scoped_to_their_own_subsection(self):
        imported = TYPE + section(2, vector(b"\0\0\0\0"))
        self.bad(
            imported + names((1, b"missing")), imported + names((0, b"one"), (0, b"two")),
            imported + names((0, b"\xff")), imported + names() + names(),
            section(0, block(b"name") + section(1, b"\x01\0\x02") + section(2, b"xx")),
            section(0, block(b"name") + section(1, b"\0\0")),
            section(0, block(b"name") + section(1, b"\0") * 2),
        )
        custom = section(0, block(b"name") + section(2, b"opaque"))
        self.assertIsNotNone(describe(HEADER + custom))

    def test_metadata_budgets_are_per_file(self):
        self.bad(
            section(0, block(b"x" * ((2 << 20) + 1))),
            section(0, block(b"name") + section(2, b"") * 65534),
        )
        self.assertIsNotNone(describe(HEADER + section(0, block(b"ok"))))

    def bad(self, *suffixes):
        for i, suffix in enumerate(suffixes):
            with self.subTest(case=i):
                self.assertIsNone(describe(HEADER + suffix))


if __name__ == "__main__":
    unittest.main()

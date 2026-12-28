"""Queries operate on local map data. No check or application is launched."""

import json
import unittest

from tearskit import pair
from tearskit.pair_select import MAX_BYTES, select


def fixture(extra=0, note="", args=None):
    rows = [
        {"name": "entry", "kind": "function", "offset": 0, "size": 8},
        {"name": "ice.line", "kind": "data", "offset": 4, "size": 2, "note": "Cold"},
        {"name": "ice.set", "kind": "code", "offset": 2, "size": 2,
         "links": ["ice.line"], "note": "Straße"},
        {"name": "ice.work", "kind": "memory", "offset": 0, "size": 4},
    ]
    rows.extend({
        "name": f"probe.n{i}", "kind": "code", "offset": 0, "size": 1, "note": note
    } for i in range(extra))
    rows.append({"name": "ice", "kind": "feature", "links": [r["name"] for r in rows[:256]]})
    return pair.create(bytes(8), {
        "target": "x86_64", "kind": "bare", "span": 4, "ranges": rows,
        "dependencies": ["Desktop input", "UTF-8 text", "Desktop output"],
        "checks": [{
            "name": "cold.test", "args": args or ["5"], "note": "Threshold",
            "links": ["ice.line"], "exit": 42, "stdout_sha256": "0" * 64,
        }],
    })


class Queries(unittest.TestCase):
    def setUp(self):
        self.p = fixture()

    def test_map_order_projection_and_cursor_follow_filtered_rows(self):
        q = dict(where={"prefix": "ice"}, fields=["name", "offset"], limit=2)
        first = select(self.p, **q)
        self.assertEqual(first, {
            "total": 4, "next": 2,
            "items": [{"name": "ice.line", "offset": 4}, {"name": "ice.set", "offset": 2}],
        })
        last = select(self.p, start=first["next"], **q)
        self.assertEqual(last, {
            "total": 4, "next": None,
            "items": [{"name": "ice.work", "offset": 0}, {"name": "ice"}],
        })
        self.assertEqual(select(self.p, start=65535, **q), {"total": 4, "items": [], "next": None})
        self.assertEqual(select(self.p)["items"][0], {
            "name": "entry", "kind": "function", "offset": 0, "size": 8,
        })

    def test_filters_are_conjunctive_and_search_casefolds_unicode(self):
        filters = {"prefix": "ice.", "contains": "STRASSE", "kind": "code", "linked": "ice.line"}
        self.assertEqual(select(self.p, where=filters, fields=["name"]),
                         {"total": 1, "items": [{"name": "ice.set"}], "next": None})
        for field in ({"prefix": "Ice"}, {"linked": "ice"}, {"kind": "feature"}):
            self.assertEqual(select(self.p, where=dict(filters, **field))["items"], [])
        self.assertEqual(select(self.p, where={"contains": "ICE.SET"})["total"], 1)

    def test_summaries_cover_every_match_independently_of_page(self):
        self.assertEqual(select(self.p, summary="count", limit=1, start=3), {"total": 5})
        self.assertEqual(select(self.p, summary="kind", where={"linked": "ice.line"}), {
            "total": 2, "kind": {"code": 1, "feature": 1},
        })
        self.assertEqual(select(self.p, summary="kind", where={"contains": "absent"}), {
            "total": 0, "kind": {},
        })

    def test_dependencies_checks_and_list_projections_are_independent(self):
        self.assertEqual(select(self.p, "dependencies", where={"prefix": "Desk", "contains": "PUT"}), {
            "total": 2, "items": [{"name": "Desktop input"}, {"name": "Desktop output"}],
            "next": None,
        })
        self.assertEqual(select(self.p, "checks")["items"], [{"name": "cold.test", "exit": 42}])
        args = dict(where={"linked": "ice.line", "contains": "thresh"},
                    fields=["stdout_sha256", "args", "links", "link_count"])
        row = select(self.p, "checks", **args)["items"][0]
        self.assertEqual(row, {"stdout_sha256": "0" * 64, "args": ["5"],
                               "links": ["ice.line"], "link_count": 1})
        row["args"].clear()
        row["links"].clear()
        original = self.p.spec["checks"][0]
        self.assertEqual(original["args"], ["5"])
        self.assertEqual(original["links"], ["ice.line"])
        self.assertEqual(select(self.p, "checks", summary="count"), {"total": 1})
        self.assertEqual(select(self.p, "dependencies", summary="count"), {"total": 3})

    def test_many_links_are_explicitly_truncated(self):
        p = fixture(300)
        row = select(p, where={"kind": "feature"}, fields=["links", "link_count"])["items"][0]
        self.assertEqual(row["links"], p.spec["ranges"][-1]["links"][:12])
        self.assertEqual(row["link_count"], 256)
        self.assertEqual(row["links_next"], 12)

    def test_utf8_byte_cap_preserves_continuation_without_skipping(self):
        p = fixture(23, "🌋" * 256)
        names = []
        cursor = 0
        while cursor is not None:
            page = select(p, where={"prefix": "probe."}, fields=["name", "note"],
                          start=cursor, limit=64)
            encoded = json.dumps(page, separators=(",", ":"), ensure_ascii=False).encode()
            self.assertLessEqual(len(encoded), MAX_BYTES)
            self.assertEqual(page["total"], 23)
            self.assertGreater(len(page["items"]), 0)
            names.extend(row["name"] for row in page["items"])
            cursor = page["next"]
            if cursor is not None:
                self.assertEqual(cursor, len(names))
        self.assertEqual(names, [f"probe.n{i}" for i in range(23)])

    def test_exact_page_limit_includes_the_filtered_cursor_and_json_escapes(self):
        checks = [
            dict(self.p.spec["checks"][0], name=f"case{i}") for i in range(66)
        ]
        for extra in (0, 5, 6):
            checks[64]["args"] = ['"' * 253 + ("a" if i < extra else "") for i in range(16)]
            p = pair.create(self.p.code, dict(self.p.spec, checks=checks))
            with self.subTest(extra=extra):
                if extra == 6:
                    with self.assertRaisesRegex(ValueError, "8 KiB"):
                        select(p, "checks", fields=["args"], start=64, limit=1)
                    continue
                page = select(p, "checks", fields=["args"], start=64, limit=2)
                self.assertEqual(page["items"], [{"args": checks[64]["args"]}])
                self.assertEqual(page["next"], 65)
                encoded = json.dumps(page, separators=(",", ":"), ensure_ascii=False).encode()
                self.assertEqual(len(encoded), MAX_BYTES - 5 + extra)
                tail = select(p, "checks", fields=["args"], start=page["next"])
                self.assertEqual(tail, {"total": 66, "items": [{"args": ["5"]}], "next": None})

    def test_escaped_text_in_one_oversized_row_fails_without_partial_data(self):
        p = fixture(args=['"' * 256] * 16)
        with self.assertRaisesRegex(ValueError, "8 KiB"):
            select(p, "checks", fields=["args"])
        self.assertEqual(select(p, "checks", fields=["name"])["items"], [{"name": "cold.test"}])

    def test_guard_interrupts_large_scans_even_after_page_is_full(self):
        p = fixture(350)
        seen = []

        def guard():
            seen.append(True)
            if len(seen) == 3:
                raise ValueError("deadline")

        with self.assertRaisesRegex(ValueError, "deadline"):
            select(p, limit=1, cancel=guard)
        with self.assertRaisesRegex(ValueError, "cancelled"):
            select(p, summary="kind", cancel=lambda: True)
        self.assertEqual(select(p, summary="count", cancel=lambda: False), {"total": 355})

    def test_rejects_non_data_and_malformed_requests(self):
        with self.assertRaises(ValueError):
            select(None)
        invalid = [
            {"table": []}, {"table": "binary"}, {"limit": False}, {"limit": 65},
            {"start": -1}, {"start": True}, {"start": 65536}, {"cancel": "yes"},
            {"where": []}, {"where": {"prefix": 2}}, {"where": {"contains": ""}},
            {"where": {"contains": "🌋" * 65}}, {"where": {"contains": "\ud800"}},
            {"where": {"kind": "range"}}, {"where": {"linked": "ice.*"}},
            {"where": {"query": "anything"}}, {"where": {"kind": ["data"]}},
            {"fields": "name"}, {"fields": ["name", "name"]}, {"fields": ["name", []]},
            {"fields": []}, {"fields": ["binary"]}, {"fields": ["args"]},
            {"summary": "other"}, {"summary": []}, {"summary": "count", "fields": ["name"]},
            {"table": "checks", "where": {"kind": "feature"}},
            {"table": "checks", "fields": ["size"]}, {"table": "checks", "summary": "kind"},
            {"table": "dependencies", "where": {"linked": "ice.line"}},
            {"table": "dependencies", "fields": ["note"]},
        ]
        for filters in invalid:
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                select(self.p, **filters)


if __name__ == "__main__":
    unittest.main()

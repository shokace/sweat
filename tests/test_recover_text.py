"""Literal text queries over disposable, inert byte fixtures."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from tearskit import recover_file, recover_text
from tearskit.recover_text import locate


class TextQueries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "data.bin"

    def source(self, data):
        self.path.write_bytes(data)
        return recover_file.Source(self.path)

    def collect(self, source, text, *, start=0, limit=1, encoding="auto"):
        items = []
        while True:
            page = locate(source, text, start=start, limit=limit, encoding=encoding)
            encoded = json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()
            self.assertLessEqual(len(encoded), 8 << 10)
            self.assertLessEqual(len(page["items"]), limit)
            self.assertLessEqual(page["scanned_to"], source.size)
            self.assertTrue(all(start <= row["offset"] < page["scanned_to"]
                                for row in page["items"]))
            items.extend(page["items"])
            if page["complete"]:
                self.assertIsNone(page["next"])
                self.assertEqual(page["scanned_to"], source.size)
                return items
            self.assertEqual(page["scanned_to"], page["next"])
            self.assertGreater(page["next"], start)
            start = page["next"]

    def test_ascii_is_literal_and_case_sensitive_with_file_offsets(self):
        data = b"abbbc A.*c\0one a.*c two\xffelsewhere"
        src = self.source(data)
        self.assertEqual(locate(src, "a.*c"), dict(
            items=[dict(offset=15, size=4, encoding="utf-8", hex="612e2a63",
                        context="one a.*c two", context_offset=11)],
            next=None, complete=True, scanned_to=len(data)))
        self.assertEqual(locate(src, "a.*c", start=16)["items"], [])
        self.assertEqual(locate(src, "a.*c", encoding="utf-16le")["items"], [])
        self.assertEqual(self.path.read_bytes(), data)

    def test_auto_sorts_encodings_and_decodes_relative_to_an_odd_match(self):
        text = "É水🌋"
        data = b""
        expected = []
        for encoding in ("utf-16be", "utf-8", "utf-16le"):
            data += b"\0\0" if len(data) % 2 else b"\0\0\0"
            context = "ø " + text + " 雪"
            prefix = "ø ".encode(encoding)
            needle = text.encode(encoding)
            expected.append(dict(offset=len(data) + len(prefix), size=len(needle),
                                 encoding=encoding, hex=needle.hex(),
                                 context=context, context_offset=len(data)))
            data += context.encode(encoding)
        src = self.source(data)
        self.assertEqual(locate(src, text)["items"], expected)
        self.assertEqual(self.collect(src, text), expected)
        for row in expected:
            result = locate(src, text, encoding=row["encoding"], start=row["offset"])
            self.assertEqual(result["items"], [row])
        self.assertEqual(locate(src, "E\u0301水🌋")["items"], [])

    def test_overlaps_and_same_offset_ties_survive_single_item_pages(self):
        src = self.source(b"aaaaaa")
        self.assertEqual([r["offset"] for r in self.collect(src, "aaa")], [0, 1, 2, 3])
        self.assertEqual([r["offset"] for r in self.collect(src, "aaa", start=2)], [2, 3])
        src = self.source(b"A\0\0A\0")
        self.assertEqual([(r["offset"], r["encoding"]) for r in self.collect(src, "A")],
                         [(0, "utf-8"), (2, "utf-16be"), (3, "utf-8")])
        wide = self.collect(src, "A", encoding="utf-16le")
        self.assertEqual([r["offset"] for r in wide], [0, 3])
        self.assertEqual(locate(src, "A")["items"][0]["alternatives"],
                         [dict(encoding="utf-16le", size=2, hex="4100")])
        # U+0101 has identical encodings in both byte orders.
        src = self.source(b"\x01" * 6)
        self.assertEqual([(r["offset"], r["encoding"]) for r in self.collect(src, "ā")],
                         [(i, "utf-16le") for i in range(5)])

    def test_unicode_and_context_cross_every_split_in_a_chunk(self):
        text = "文🌋é"
        context = "à" + text + "日"
        with patch.object(recover_text, "CHUNK", 23):
            for name in ("utf-8", "utf-16le", "utf-16be"):
                raw = context.encode(name)
                for split in range(len(raw) + 1):
                    with self.subTest(encoding=name, split=split):
                        prefix = bytes(23 - split)
                        src = self.source(prefix + raw + bytes(35))
                        row, = locate(src, text)["items"]
                        self.assertEqual(row["offset"], len(prefix) + len("à".encode(name)))
                        self.assertEqual(row["encoding"], name)
                        self.assertEqual(row["context_offset"], len(prefix))
                        self.assertEqual(row["context"], context)

    def test_partial_code_points_at_context_edges_are_excluded(self):
        for name in ("utf-8", "utf-16le", "utf-16be"):
            with self.subTest(encoding=name):
                side = "x" * ((recover_text.CONTEXT - 2) // len("x".encode(name)))
                valid = side + "雪" + side
                data = b"!" + ("🌋" + valid + "🌋").encode(name)
                row, = locate(self.source(data), "雪", encoding=name)["items"]
                self.assertEqual(row["context"], valid)
                self.assertEqual(row["context_offset"], 5)

    def test_truncated_encodings_empty_file_and_start_at_eof(self):
        text = "Ω🐾"
        for name in ("utf-8", "utf-16le", "utf-16be"):
            needle = text.encode(name)
            for i in range(len(needle)):
                with self.subTest(encoding=name, length=i):
                    src = self.source(needle[:i])
                    result = dict(items=[], next=None, complete=True, scanned_to=i)
                    self.assertEqual(locate(src, text), result)
                    self.assertEqual(locate(src, text, start=i), result)
            src = self.source(needle)
            self.assertTrue(locate(src, text, limit=1)["complete"])
            self.assertEqual(locate(src, text)["items"][0]["hex"], needle.hex())

    def test_scan_budget_includes_overlap_and_resumes_a_split_match(self):
        budget = 16 << 20
        text = "🐾End"
        needle = text.encode("utf-16be")
        with self.path.open("wb") as output:
            output.seek(budget - 3)
            output.write(needle)
        src = recover_file.Source(self.path)
        self.assertIsNone(src.data)
        with self.path.open("rb") as reader, patch.object(src, "_open", return_value=reader):
            with patch.object(reader, "read", wraps=reader.read) as read:
                first = locate(src, text)
                sizes = [args[0] for args, _ in read.call_args_list]
        self.assertLessEqual(max(sizes), 64 << 10)
        self.assertEqual(sum(sizes), budget)
        self.assertFalse(first["complete"])
        self.assertEqual(first["items"], [])
        self.assertGreater(first["next"], budget - 1024)
        self.assertLessEqual(first["next"], budget - 3)
        row, = self.collect(src, text, start=first["next"])
        self.assertEqual((row["offset"], row["hex"]), (budget - 3, needle.hex()))

    def test_dense_overlaps_are_bounded_by_result_bytes_and_advance(self):
        text = '"' * 256
        src = self.source((text + '"' * 75).encode("utf-16le"))
        first = locate(src, text, encoding="utf-16le", limit=64)
        self.assertTrue(0 < len(first["items"]) < 64)
        rows = self.collect(src, text, limit=64, encoding="utf-16le")
        self.assertEqual([row["offset"] for row in rows], list(range(0, 152, 2)))
        self.assertTrue(all(row["size"] == 512 for row in rows))

    def test_mixed_hits_and_empty_pages_match_independent_byte_starts(self):
        data = (bytes(73) + b"\x01" * 33 + "ā".encode() * 9) * 3
        src = self.source(data)
        expected = []
        for i in range(21, len(data)):
            if data.startswith(b"\x01\x01", i):
                expected.append((i, "utf-16le"))
            elif data.startswith(b"\xc4\x81", i):
                expected.append((i, "utf-8"))
        with patch.multiple(recover_text, CHUNK=7, MAX_SCAN=63, CONTEXT=16):
            for limit in (1, 3, 64):
                rows = self.collect(src, "ā", start=21, limit=limit)
                self.assertEqual([(r["offset"], r["encoding"]) for r in rows], expected)

    def test_large_file_positions_remain_exact_across_pages(self):
        # Simulate a final window without hashing the preceding virtual gap.
        base = (1 << 53) + 1
        left = recover_text.CONTEXT
        tail = bytes(left) + b"cat cat"

        class LastWindow(BytesIO):
            def seek(self, offset):
                return super().seek(offset - base)

        src = self.source(tail)
        src.size += base
        with patch.object(src, "_open", side_effect=lambda: LastWindow(tail)):
            rows = self.collect(src, "cat", start=base + left)
        self.assertEqual([r["offset"] for r in rows], [base + left, base + left + 4])
        self.assertEqual([r["context_offset"] for r in rows], [base + left] * 2)

    def test_invalid_requests_are_rejected_before_reading(self):
        src = self.source(b"text")
        with patch.object(src, "_open", side_effect=AssertionError("unexpected read")):
            self.assertRaises(ValueError, locate, None, "x")
            for text in (None, False, 1, b"text", [], "", "x\0", "\n", "\ud800",
                         "x" * 257, "🐾" * 65):
                with self.subTest(text=text):
                    self.assertRaises(ValueError, locate, src, text)
            for key, values in (
                ("encoding", (None, [], True, "ascii", "UTF-8", "utf-16", "utf8")),
                ("start", (None, True, -1, 1.0, "1", 5, 1 << 64)),
                ("limit", (None, True, 0, 1.0, "1", -1, 65)),
                ("guard", (True, 1, "cancel")),
            ):
                for value in values:
                    with self.subTest(key=key, value=value):
                        self.assertRaises(ValueError, locate, src, "x", **{key: value})

    def test_cancellation_interrupts_scans_and_full_pages(self):
        src = self.source(bytes(3 * recover_text.CHUNK))
        calls = []

        def cancel():
            calls.append(None)
            if len(calls) == 2:
                raise RuntimeError("deadline")

        with self.assertRaisesRegex(RuntimeError, "deadline"):
            locate(src, "missing", guard=cancel)
        for data in (b"", b"abcd"):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                locate(self.source(data), "x", guard=lambda: True)
        calls.clear()
        with self.assertRaisesRegex(RuntimeError, "deadline"):
            locate(self.source(b"xyzxyz"), "xyz", limit=1, guard=cancel)

    def test_short_read_or_stale_source_fails_without_partial_results(self):
        src = self.source(b"here and here")
        with patch.object(src, "_open", return_value=BytesIO(b"here")):
            with self.assertRaisesRegex(ValueError, "short"):
                locate(src, "here")
        self.path.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "changed"):
            locate(src, "here")

"""Cross-target handoff reports for saved and previewed native pairs."""

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import pair, pair_mcp, pair_review

OLD = bytes.fromhex("b82a000000c3")
NEW = bytes.fromhex("40058052c0035fd6")
SOURCE = "Answer.swt"
DEST = "Port.swt"


def spec(port):
    check = {
        "name": "output",
        "links": ["result"],
        "args": ["43"] if port else ["42"],
        "stdout_sha256": pair.sha(b"43\n" if port else b"42\n"),
        "exit": int(port),
    }
    return {
        "kind": "bare",
        "target": "aarch64" if port else "x86_64",
        "ranges": [
            {"name": "fn", "kind": "function", "offset": 0, "size": len(NEW if port else OLD)},
            {
                "name": "result",
                "kind": "feature",
                "links": ["fn"],
                "note": "new" if port else "old",
            },
            {"name": "stable", "kind": "feature", "links": ["fn"]},
            {"name": "added" if port else "legacy", "kind": "feature", "links": ["result"]},
        ],
        "dependencies": ["console", "v2" if port else "v1"],
        "checks": [check, {"name": "smoke" if port else "retired", "stdout_sha256": pair.sha(b"")}],
    }


class Handoff(unittest.TestCase):
    def setUp(self):
        self.src = pair.create(OLD, spec(False))
        self.dst = pair.port(self.src, NEW, spec(True))
        self.digest = self.src.artifact
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        pair.publish(self.root / SOURCE, self.src, "new")
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)

    def call(self, ops, **options):
        return self.api.call("execute", {"file": DEST, "ops": ops, **options})

    def test_exact_coverage_and_paged_expectation_differences(self):
        report = pair_review.compare(self.src, self.dst, self.digest)
        self.assertTrue(report["same_project"])
        self.assertTrue(report["origin_matches_source"])
        self.assertTrue(report["different_target"])
        self.assertEqual(report["destination"]["origin"], report["source"]["artifact"])
        self.assertEqual(report["source"]["binary_sha256"], pair.sha(OLD))
        self.assertFalse(report["executed"])
        self.assertEqual(report["equivalence"], "unclaimed")
        self.assertEqual(
            report["features"],
            {
                "source": 3,
                "destination": 3,
                "shared": 2,
                "modified": 1,
                "missing": 1,
                "added": 1,
                "unchanged": 1,
            },
        )
        self.assertEqual(
            report["checks"],
            {
                "source": 2,
                "destination": 2,
                "shared": 1,
                "modified": 1,
                "missing": 1,
                "added": 1,
                "unchanged": 0,
                "changed_expectations": 1,
                "changed_arguments": 1,
            },
        )
        self.assertEqual(
            report["dependencies"],
            {
                "source": 2,
                "destination": 2,
                "shared": 1,
                "missing": 1,
                "added": 1,
            },
        )
        self.assertEqual(report["total"], 8)
        self.assertIsNone(report["next"])
        edit = next(i for i in report["changes"] if i["name"] == "output")
        self.assertEqual(set(edit["fields"]), {"args", "exit", "stdout_sha256"})
        self.assertEqual(edit["before"], {"exit": 0, "stdout_sha256": pair.sha(b"42\n")})
        self.assertEqual(edit["after"], {"exit": 1, "stdout_sha256": pair.sha(b"43\n")})
        changes, cursor = [], 0
        while cursor is not None:
            page = pair_review.compare(self.src, self.dst, self.digest, start=cursor, limit=3)
            self.assertEqual(page["total"], 8)
            self.assertLessEqual(len(page["changes"]), 3)
            changes.extend(page["changes"])
            cursor = page["next"]
        self.assertEqual(changes, report["changes"])

    def test_unrelated_pair_and_identical_descriptions_make_no_behavior_claim(self):
        unrelated = pair.create(OLD, spec(False))
        report = pair_review.compare(self.src, unrelated, self.digest)
        self.assertFalse(report["same_project"])
        self.assertFalse(report["origin_matches_source"])
        self.assertFalse(report["different_target"])
        self.assertFalse(report["executed"])
        self.assertEqual(report["equivalence"], "unclaimed")
        self.assertEqual(report["total"], 0)
        self.assertEqual(report["checks"]["unchanged"], 2)

    def test_integrity_stale_review_and_bounds(self):
        bad_src = dataclasses.replace(self.src, binary=b"\0" * len(OLD))
        bad_dst = dataclasses.replace(self.dst, sidecar=self.dst.sidecar[:-1])
        for a, b, expected in (
            (bad_src, self.dst, self.digest),
            (self.src, bad_dst, self.digest),
            (self.src, self.dst, "0" * 64),
        ):
            with self.assertRaises(ValueError):
                pair_review.compare(a, b, expected)
        for kw in ({"limit": 0}, {"limit": 9}, {"start": -1}, {"start": True}):
            with self.assertRaises(ValueError):
                pair_review.compare(self.src, self.dst, self.digest, **kw)

    def test_long_dependency_deltas_fit_wire_budget(self):
        refs = [str(n) + "\\" * 509 for n in range(255)]
        unrelated = pair.create(NEW, {**spec(True), "dependencies": refs})
        out = pair_review.compare(self.src, unrelated, self.digest, start=8)
        self.assertEqual(out["dependencies"]["added"], len(refs))
        self.assertEqual(out["next"], 16)
        self.assertLessEqual(len(json.dumps(out).encode()), pair_mcp.MAX_RESULT)

    def test_preview_and_saved_result_match_and_pin_source(self):
        compare = ["compare", SOURCE, self.digest]
        port = ["port", SOURCE, self.digest, NEW.hex(), spec(True)]
        preview = self.call([port, compare], stage=True)
        self.assertEqual(preview["status"], "preview")
        self.assertFalse((self.root / DEST).exists())
        self.assertEqual(preview["result"]["destination"]["artifact"], preview["preview"])
        saved = self.call([compare], draft=preview["draft"], commit="new")
        self.assertEqual(saved["result"], preview["result"])
        self.assertEqual(self.call([compare])["result"], saved["result"])
        self.assertEqual(pair.load(self.root / SOURCE), self.src)
        for name, base in ((SOURCE, "f" * 64), ("../Answer.swt", self.digest), (DEST, self.digest)):
            with self.assertRaises(ValueError):
                self.call([["compare", name, base]])

    def test_source_pinned_until_publication_for_an_existing_review(self):
        pair.publish(self.root / DEST, self.dst, "new")
        compare = ["compare", SOURCE, self.digest]
        preview = self.call([["patch", 0, "40", "60"], compare], stage=True)
        original = pair.publish
        revised = pair.edit(self.src, [{"offset": 1, "expect": "2a", "hex": "2b"}])

        def race(*args, **kw):
            original(self.root / SOURCE, revised, self.digest)
            return original(*args, **kw)

        with (
            patch.object(pair, "publish", side_effect=race),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.call([["verify"]], draft=preview["draft"], commit=self.dst.artifact)
        self.assertEqual(pair.load(self.root / DEST).artifact, self.dst.artifact)
        self.assertEqual(pair.load(self.root / SOURCE).artifact, revised.artifact)


if __name__ == "__main__":
    unittest.main()

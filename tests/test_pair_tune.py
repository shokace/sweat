"""Test actual native approvals and use synthetic times for selection decisions."""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sweatkit import pair, pair_checks, pair_live
from sweatkit import pair_tune as tune

TARGET = pair.probe()["target"]


class Decision(unittest.TestCase):
    def test_check_order_and_notes_are_descriptive_arguments_are_binding(self):
        first = dict(name="first", args=["2"], exit=0, stdout_sha256="0" * 64)
        second = dict(first, name="second", args=["3"])

        def workload(*cases):
            p = SimpleNamespace(spec=dict(kind="console", checks=cases))
            return tune._workload(p)

        original = workload(first, second)
        self.assertEqual(list(original), ["first", "second"])
        self.assertEqual(original, workload(second, dict(first, note="updated")))
        self.assertNotEqual(original, workload(second, dict(first, args=["9"])))

    def test_strict_wins_median_mad_and_same_binary(self):
        self.assertEqual(tune._dispersion([1, 2, 3, 3]), (2.5, 0.5))
        baseline = [100, 102, 100, 98, 99, 101]
        samples = [baseline, [70] * 6]
        report = tune._decision(samples, ["a", "b"])
        self.assertEqual((report["selected"], report["decisive"]), (1, True))
        a, b = report["results"]
        self.assertEqual((a["median_ns"], a["mad_ns"], a["wins"]), (100, 1, 0))
        self.assertEqual((b["paired_gain_ns"], b["paired_mad_ns"]), (30, 1))
        self.assertEqual(b["wins"], 6)
        report = tune._decision(samples, ["a", "a"])
        self.assertEqual((report["selected"], report["decisive"]), (0, False))
        self.assertEqual(report["results"][1]["reason"], "identical binary")

    def test_ties_small_gains_reversals_and_variability_keep_baseline(self):
        for values, reason in (
            ([100] * 9, "insufficient paired wins"),
            ([75] * 7 + [120, 110], "insufficient paired wins"),
            ([96] * 9, "under 5% median gain"),
            ([98] * 4 + [85] + [70] * 4, "inconsistent paired gain"),
        ):
            with self.subTest(values=values):
                result = tune._decision([[100] * 9, values], ["a", "b"])
                self.assertEqual((result["selected"], result["decisive"]), (0, False))
                self.assertEqual(result["results"][1]["reason"], reason)

    def test_multiple_contenders_and_deterministic_tiebreaks(self):
        self.assertEqual(tune._minimum_wins(5, 1), 5)
        self.assertIsNone(tune._minimum_wins(5, 2))
        self.assertEqual(tune._minimum_wins(9, 1), 8)
        self.assertEqual(tune._minimum_wins(9, 5), 9)
        self.assertEqual(tune._minimum_wins(31, 5), 25)
        samples = [[100] * 9, [78, 80, 82] * 3, [80] * 9, [80] * 9]
        self.assertEqual(tune._decision(samples, "abcd")["selected"], 2)
        samples[3] = [70] * 9
        self.assertEqual(tune._decision(samples, "abcd")["selected"], 3)

    def test_exact_five_percent_win_and_adjustment_for_more_comparisons(self):
        samples = [[100] * 9, [95] * 8 + [120]]
        result = tune._decision(samples, "ab")
        self.assertEqual((result["selected"], result["minimum_wins"]), (1, 8))
        samples.extend([[105] * 9 for _ in range(4)])
        result = tune._decision(samples, "abcdef")
        self.assertEqual((result["selected"], result["minimum_wins"]), (0, 9))

    def test_invalid_requests_never_review_or_run(self):
        paths = ["A.swt", "B.swt"]
        trusts = ["0" * 64, "1" * 64]
        requests = [
            (paths[:1], trusts[:1], 9),
            (paths * 4, trusts * 4, 9),
            (paths, trusts[:1], 9),
            (paths, [trusts[0], "bad"], 9),
            (paths, [trusts[0]] * 2, 9),
            (paths, trusts, 4),
            (paths, trusts, 32),
            (paths, trusts, True),
            (paths, trusts, 5.0),
        ]
        with patch.object(pair_live, "reviewed") as review:
            for args in requests:
                self.assertRaises(ValueError, tune.measure, *args)
            review.assert_not_called()

    def test_multi_case_sum_uses_remaining_budget_and_checked_output_limit(self):
        program = SimpleNamespace(spec={"width": 2, "height": 3})
        path = Path("Meter.swt")
        app = Path("Meter")
        item = tune._Candidate(path, app, program, "a" * 64, ())
        cases = {
            "first": (("--frame", "2"), 0, "a" * 64),
            "last": (("--frame", "9"), 0, "b" * 64),
        }
        with (
            patch.object(tune, "_stamp", return_value=()),
            patch.object(tune, "monotonic", return_value=4.75),
            patch.object(tune, "perf_counter_ns", side_effect=[100, 150, 500, 570]),
            patch.object(pair_live, "_snapshot", return_value=nullcontext(app)) as copy,
            patch.object(
                pair_checks, "_capture", side_effect=[(0, "a" * 64), (0, "b" * 64)]
            ) as capture,
        ):
            self.assertEqual(tune._suite([item], 0, cases, deadline=5), 120)
        self.assertEqual(copy.call_count, 2)
        for call, (args, _, _) in zip(capture.call_args_list, cases.values()):
            self.assertEqual(call.args, (app, args, 1042))
            self.assertEqual(call.kwargs, {"timeout": 0.25})


@unittest.skipUnless(TARGET in pair.TARGETS, "requires a supported desktop")
class LocalComparison(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = pair.example(TARGET)
        self.variant = pair.variant(self.base)
        self.paths = [self.save(self.base), self.save(self.variant)]
        self.trusts = [self.base.artifact, self.variant.artifact]

    def save(self, p):
        path = self.root / ("Test" + p.artifact + ".swt")
        if not path.exists():
            pair.publish(path, p, "new")
        return path

    def test_actual_whole_images_unchanged_and_identical_binary_retained(self):
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        result = tune.measure(self.paths, self.trusts, rounds=5)
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual((result["selected"], result["decisive"]), (0, False))
        self.assertEqual(result["rounds"], 5)
        self.assertEqual(result["cases"], 1)
        self.assertEqual(result["results"][1]["reason"], "identical binary")
        self.assertEqual([r["artifact"] for r in result["results"]], self.trusts)
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_approval_hardware_and_origin_checked_before_first_snapshot(self):
        with patch.object(pair_live, "_snapshot") as snapshot:
            with self.assertRaisesRegex(ValueError, "trusted"):
                tune.measure(self.paths, [self.trusts[0], "0" * 64])
            with (
                patch(
                    "sweatkit.pair_profile.eligibility",
                    side_effect=[{"allowed": True}, {"allowed": False}],
                ) as eligible,
                self.assertRaisesRegex(ValueError, "ineligible"),
            ):
                tune.measure(self.paths, self.trusts)
            self.assertEqual(eligible.call_count, 2)
            first = eligible.call_args_list[0].args[1]
            self.assertIs(first, eligible.call_args.args[1])
            origin = pair_live._origin

            def blocked(path):
                if path == self.paths[1]:
                    raise ValueError("download marker")
                origin(path)

            with (
                patch.object(pair_live, "_origin", blocked),
                self.assertRaisesRegex(ValueError, "download marker"),
            ):
                tune.measure(self.paths, self.trusts)
            snapshot.assert_not_called()

    def test_mismatched_metadata_or_workload_never_runs(self):
        p = self.variant
        case = p.spec["checks"][0]
        ranges = [r for r in p.spec["ranges"] if r["kind"] != "feature"]
        invalid = (
            ({"project": "ab" * 16}, "project"),
            ({"origin": "a" * 64}, "origin"),
            ({"checks": []}, "1 to 8"),
            ({"checks": [dict(case, name=f"case{i}") for i in range(9)]}, "1 to 8"),
            ({"checks": [dict(case, args=["1"])]}, "no arguments"),
            ({"checks": [dict(case, name="renamed")]}, "different checks"),
            ({"checks": [dict(case, exit=43)]}, "different checks"),
            ({"checks": [dict(case, stdout_sha256="0" * 64)]}, "different checks"),
            ({"ranges": ranges, "checks": [dict(case, links=[])]}, "features"),
        )
        with patch.object(pair_live, "_snapshot") as snapshot:
            for changes, error in invalid:
                with self.subTest(error=error, fields=list(changes)):
                    bad = pair.create(p.binary, dict(p.spec, **changes))
                    paths = [self.paths[0], self.save(bad)]
                    with self.assertRaisesRegex(ValueError, error):
                        tune.measure(paths, [self.base.artifact, bad.artifact], 5)
            snapshot.assert_not_called()

    def test_stale_earlier_input_fails_at_end_of_review(self):
        reviewed = pair_live.reviewed

        def change(path, trust, **kwargs):
            result = reviewed(path, trust, **kwargs)
            if path == self.paths[1]:
                self.replace_map()
            return result

        with (
            patch.object(pair_live, "reviewed", change),
            patch.object(pair_live, "_snapshot") as snapshot,
            self.assertRaisesRegex(ValueError, "changed during comparison"),
        ):
            tune.measure(self.paths, self.trusts, rounds=5)
        snapshot.assert_not_called()

    def test_same_bytes_replaced_during_final_validation_are_stale(self):
        load = pair.load
        launches = 0

        def capture(*args, **kwargs):
            nonlocal launches
            launches += 1
            case = self.base.spec["checks"][0]
            return case["exit"], case["stdout_sha256"]

        def change(path):
            if launches == 12 and path == self.paths[-1]:
                self.replace_map()
            return load(path)

        with (
            patch.object(pair_checks, "_capture", capture),
            patch.object(pair, "load", change),
            self.assertRaisesRegex(ValueError, "changed during comparison"),
        ):
            tune.measure(self.paths, self.trusts, rounds=5)

    def replace_map(self):
        other = self.root / "replacement"
        other.write_bytes(self.base.sidecar)
        os.replace(other, self.paths[0])

    def test_every_round_and_warmup_must_match_and_finish_in_budget(self):
        case = self.base.spec["checks"][0]
        for run, failure, error in (
            (1, "exit", "failed approved"),
            (12, "digest", "failed approved"),
            (12, "total timeout", "budget"),
            (12, "case timeout", "exceeded"),
            (12, "stale", "changed during comparison"),
        ):
            now = elapsed = calls = 0

            def capture(app, args, cap, timeout):
                nonlocal now, elapsed, calls
                calls += 1
                self.assertLessEqual(timeout, tune.CASE_SECONDS)
                self.assertEqual(tuple(args), ())
                self.assertEqual(cap, 1024)
                status, digest = case["exit"], case["stdout_sha256"]
                if calls == run:
                    if failure == "exit":
                        status += 1
                    elif failure == "digest":
                        digest = "0" * 64
                    elif failure == "total timeout":
                        now = tune.TOTAL_SECONDS
                    elif failure == "case timeout":
                        elapsed += (tune.CASE_SECONDS + 1) * 1_000_000_000
                    elif failure == "stale":
                        self.replace_map()
                return status, digest

            with (
                self.subTest(failure=failure),
                patch.object(tune, "monotonic", lambda: now),
                patch.object(tune, "perf_counter_ns", lambda: elapsed),
                patch.object(pair_checks, "_capture", capture),
                self.assertRaisesRegex(ValueError, error),
            ):
                tune.measure(self.paths, self.trusts, rounds=5)
            self.assertEqual(calls, run)

    def test_rotation_and_warmup_exclude_snapshot_overhead(self):
        q = self.variant
        other = pair.edit(q, [], dict(q.spec, dependencies=["extra"]))
        paths = self.paths + [self.save(other)]
        trusts = self.trusts + [other.artifact]
        elapsed = 0
        order = []

        @contextmanager
        def snapshot(p, original, path):
            nonlocal elapsed
            order.append(paths.index(path))
            elapsed += 1_000_000
            yield original
            elapsed += 1_000_000

        def capture(app, *args, **kwargs):
            nonlocal elapsed
            elapsed += 999 if len(order) <= 3 else 100 + order[-1]
            case = self.base.spec["checks"][0]
            return case["exit"], case["stdout_sha256"]

        with (
            patch.object(pair_live, "_snapshot", snapshot),
            patch.object(tune, "perf_counter_ns", lambda: elapsed),
            patch.object(pair_checks, "_capture", capture),
        ):
            report = tune.measure(paths, trusts, rounds=5)
        self.assertEqual(len(order), 18)
        self.assertEqual(order[::3], [0, 1, 2, 0, 1, 2])
        for index in range(0, len(order), 3):
            self.assertEqual(sorted(order[index : index + 3]), [0, 1, 2])
        self.assertEqual([r["median_ns"] for r in report["results"]], [100, 101, 102])
        self.assertEqual([r["wins"] for r in report["results"]], [5, 0, 0])
        self.assertIn("more rounds", report["note"])

"""Compare approved local pairs. Only the explicit CLI measurement path runs them."""

import os
from dataclasses import dataclass
from math import comb
from pathlib import Path
from statistics import median
from time import monotonic, perf_counter_ns

from . import pair, pair_checks, pair_live
from .pair_format import SHA, number, require, sha

TOTAL_SECONDS = 120
CASE_SECONDS = 10


@dataclass(frozen=True)
class _Candidate:
    path: Path
    app: Path
    program: pair.Pair
    artifact: str
    stamp: tuple


def _remaining(deadline):
    remaining = deadline - monotonic()
    require(
        remaining > 0,
        f"comparison exceeded its {TOTAL_SECONDS} s budget. "
        "Use fewer rounds or a shorter approved workload",
    )
    return remaining


def _stamp(path, app):
    return pair_live._identity(path), pair_live._identity(app)


def _unchanged(candidates, deadline, *, full=False):
    if full:
        for item in candidates:
            _remaining(deadline)
            require(
                pair.load(item.path).artifact == item.artifact,
                "pair changed during comparison",
            )
            pair_live._origin(item.path)
            pair_live._origin(item.app)
            require(os.access(item.app, os.X_OK), "application lost execute permission")
    # Check all identities after the slowest read, including the first input.
    for item in candidates:
        require(
            _stamp(item.path, item.app) == item.stamp, "pair changed during comparison"
        )
    return _remaining(deadline)


def _workload(p):
    cases = p.spec["checks"]
    require(1 <= len(cases) <= 8, "compare 1 to 8 approved checks per pair")
    return {
        row["name"]: (
            tuple(pair_checks._args(p, row["args"])),
            row["exit"],
            row["stdout_sha256"],
        )
        for row in cases
    }


def _features(p):
    return {r["name"] for r in p.spec["ranges"] if r["kind"] == "feature"}


def _review(paths, trusts, deadline):
    require(
        type(paths) in (tuple, list)
        and 2 <= len(paths) <= 6
        and all(isinstance(p, (str, Path)) for p in paths),
        "supply a baseline and 1 to 5 local candidate paths",
    )
    require(
        type(trusts) in (tuple, list)
        and len(trusts) == len(paths)
        and all(type(t) is str and SHA.fullmatch(t) for t in trusts),
        "supply each path's reviewed artifact SHA-256 in the same order",
    )
    require(len(set(trusts)) == len(trusts), "supply distinct reviewed pairs")
    hw = pair.probe()
    candidates = []
    for index, (path, trust) in enumerate(zip(paths, trusts)):
        _remaining(deadline)
        path = Path(path).absolute()
        p, app = pair_live.reviewed(path, trust, hardware=hw)
        if index == 0:
            baseline = p.spec
            workload = _workload(p)
            features = _features(p)
        else:
            require(
                all(p.spec[k] == baseline[k] for k in ("project", "target", "kind")),
                f"pair {index} differs in project, target or kind",
            )
            require(
                p.spec["origin"] == trusts[0],
                f"pair {index} must name the reviewed baseline as its origin",
            )
            require(_workload(p) == workload, f"pair {index} has different checks")
            require(features <= _features(p), f"pair {index} lacks baseline features")
        candidates.append(_Candidate(path, app, p, trust, _stamp(path, app)))
    # Earlier inputs may have changed while a later input was under review.
    _unchanged(candidates, deadline, full=True)
    return candidates, workload


def _suite(candidates, index, workload, deadline):
    item = candidates[index]
    spec = item.program.spec
    cap = 3 * spec["width"] * spec["height"] + 1024
    total = 0
    # Run cases in baseline order even if a candidate reordered its map.
    for name, (args, expected_exit, expected_stdout) in workload.items():
        _remaining(deadline)
        with pair_live._snapshot(item.program, item.app, item.path) as app:
            timeout = min(CASE_SECONDS, _unchanged(candidates, deadline))
            start = perf_counter_ns()
            try:
                status, digest = pair_checks._capture(app, args, cap, timeout=timeout)
            except ValueError as exc:
                _remaining(deadline)
                raise ValueError(f"pair {index} check {name} failed ({exc})") from exc
            elapsed = perf_counter_ns() - start
        _remaining(deadline)
        require(
            elapsed <= CASE_SECONDS * 1_000_000_000,
            f"pair {index} check {name} exceeded {CASE_SECONDS} s",
        )
        require(
            (status, digest) == (expected_exit, expected_stdout),
            f"pair {index} failed approved check {name} (exit or stdout differs)",
        )
        total += elapsed
    return total


def _dispersion(values):
    # Retain exact half-nanoseconds for even sample counts until reporting.
    center = median(values)
    return center, median(abs(x - center) for x in values)


def _minimum_wins(rounds, challengers):
    # A tie counts against the challenger. Require a one-sided sign test at
    # 0.05 divided by the number of challengers, plus at least 80% wins.
    for wins in range((4 * rounds + 4) // 5, rounds + 1):
        tail = sum(comb(rounds, k) for k in range(wins, rounds + 1))
        if tail * 20 * challengers <= 1 << rounds:
            return wins
    return None


def _decision(samples, binaries):
    """Compare each challenger only with its paired baseline observations."""
    rounds = len(samples[0])
    minimum = _minimum_wins(rounds, len(samples) - 1)
    baseline = samples[0]
    baseline_median = median(baseline)
    results = []
    faster = []
    for index, trials in enumerate(samples):
        center, mad = _dispersion(trials)
        gains = [a - b for a, b in zip(baseline, trials)]
        gain, spread = _dispersion(gains)
        if index == 0:
            wins = sum(r[0] < min(r[1:]) for r in zip(*samples))
            reason = "baseline"
        else:
            wins = sum(d > 0 for d in gains)
            if binaries[index] == binaries[0]:
                reason = "identical binary"
            elif minimum is None or wins < minimum:
                reason = "insufficient paired wins"
            elif 20 * min(gain, baseline_median - center) < baseline_median:
                reason = "under 5% median gain"
            elif gain <= 3 * spread:
                reason = "inconsistent paired gain"
            else:
                reason = "clear advantage over baseline"
                faster.append((center, mad, index))
        results.append(
            {
                "binary_sha256": binaries[index],
                "median_ns": round(center),
                "mad_ns": round(mad),
                "wins": wins,
                "paired_gain_ns": round(gain),
                "paired_mad_ns": round(spread),
                "reason": reason,
            }
        )
    return {
        "selected": min(faster)[2] if faster else 0,
        "decisive": bool(faster),
        "rounds": rounds,
        "minimum_wins": minimum,
        "results": results,
    }


def measure(paths, trusts, rounds=9):
    """Measure approved native suites locally and return the decision without saving."""
    number(rounds, 31, "use 5 to 31 measured rounds", 5)
    deadline = monotonic() + TOTAL_SECONDS
    candidates, workload = _review(paths, trusts, deadline)
    count = len(candidates)
    samples = [[] for _ in candidates]
    # Rotate first position, then reverse traversal after each complete cycle.
    # The initial round checks every case and warms up without adding a sample.
    for trial in range(rounds + 1):
        step = -1 if (trial // count) % 2 else 1
        for slot in range(count):
            index = (trial + step * slot) % count
            elapsed = _suite(candidates, index, workload, deadline)
            if trial:
                samples[index].append(elapsed)
    report = _decision(samples, [sha(item.program.binary) for item in candidates])
    for row, item in zip(report["results"], candidates):
        row["artifact"] = item.artifact
    report.update(
        target=candidates[0].program.spec["target"],
        project=candidates[0].program.spec["project"],
        kind=candidates[0].program.spec["kind"],
        cases=len(workload),
        warmup_rounds=1,
        total_budget_s=TOTAL_SECONDS,
        case_budget_s=CASE_SECONDS,
        method=(
            "Interleaved wall time includes startup, output and supervision. Review "
            "and copies are excluded. Baseline wins beat all others. Challengers "
            "need 80% wins against baseline and a one-sided sign test at 5% divided "
            "by challenger count. Both the drop in median time and the median paired "
            "gain must reach 5% of the baseline median. Paired gain must exceed "
            "three median absolute deviations (MAD). Rank by median, MAD, then order."
        ),
        scope=(
            "Only the approved inputs on this machine. Other behavior and workloads "
            "are untested."
        ),
    )
    if report["minimum_wins"] is None:
        report["note"] = "Too few rounds for this many challengers. Use more rounds."
    _unchanged(candidates, deadline, full=True)
    return report

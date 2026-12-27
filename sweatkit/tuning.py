"""Measure trusted native variants with a local fixture. No user program is timed."""

import json
import os
import random
import statistics
import subprocess as sp
import tempfile
import time
from pathlib import Path

from . import native
from .hardware import probe
from .images import CACHE, digest, readfile
from .machine import Image
from .modules import MAX_SPAN, Index, check
from .starters import starter

NAMES = ("baseline", "dotprod", "avx2", "pairwise", "unrolled")


def available(hw):
    if hw["target"].endswith("-arm64"):
        return [0, 1, 3] if {"dotprod", "asimddp"} & set(hw["features"]) else [0, 3]
    if hw["target"].endswith("-x86_64") and "avx2" in hw["features"]:
        return [0, 2, 4]
    return [0]


def cache_path(hw, project=None):
    idx = Index(starter("sum"))
    key = [hw["target"], hw["processor"], hw["os_version"], hw["features"]]
    # Host updates can change function alignment even with identical instructions.
    manifest = native.NATIVE_PACKS / "manifest.json"
    if manifest.is_file():
        key.append(json.loads(manifest.read_text()).get(hw["target"] + "-0"))
    if project is not None:
        key.append(project.hex())
    for v in available(hw):
        key.append(digest(Image(idx, hw["target"], v).data))
    return CACHE / ("native-" + digest(json.dumps(key).encode()) + ".json")


def cached(hw, project=None):
    path = cache_path(hw, project)
    try:
        record = json.loads(path.read_text())
        if (
            type(record["selected"]) is int
            and record["selected"] in available(hw)
            and record["cache"] == path.name
            and 0 <= time.time() - record["time"] < 7 * 86400
        ):
            return record
    except (OSError, ValueError, TypeError, KeyError):
        pass


def remember(report, hw, project=None):
    path = cache_path(hw, project)
    check(report["cache"] == path.name, "calibration target changed")
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CACHE, mode="w", delete=False) as f:
        json.dump(report, f)
    os.replace(f.name, path)


def measure(hw, trials=7, *, sample_bytes=None, project=None, incumbent=None):
    size = 1 << 20 if sample_bytes is None else sample_bytes
    check(type(size) is int and 1 <= size <= MAX_SPAN, "sample size must be 1..8388608 bytes")
    check(
        3 <= trials <= 101 and hw["ram_budget_bytes"] >= 32 << 20,
        "need 3..101 trials and a 32 MiB budget",
    )
    target = hw["target"]
    variants = available(hw)
    files = {}
    samples = {v: [] for v in variants}
    fixture = bytes(range(256)) * ((max(32773, size) + 255) // 256)
    data = fixture[:size]
    expect = sum(data)
    # Aim for 2 GiB of work, limiting overhead for very short packets.
    rounds = min(8 << 20, (2 << 30) // size)
    rng = random.Random(137)
    with tempfile.TemporaryDirectory() as d:
        for v in variants:
            path = Path(d) / ("measure%d" % v + (".exe" if os.name == "nt" else ".swt"))
            native.stage(path, Index(starter("sum")), target, v)
            files[v] = path
            boundaries = (0, 1, 7, 31, 32, 63, 64, 65, 123, 271, 1024, 8191, 8192, 8193, 32773)
            if v == 4:
                boundaries += (127, 128, 129, 159, 160, 161, 255, 256, 257)
            for n in boundaries:
                result = sp.check_output([path, "--stdin"], input=fixture[:n], timeout=10)
                check(int(result) == sum(fixture[:n]), "byte-sum boundary check failed")
        for t in range(-2, trials):
            order = variants.copy()
            rng.shuffle(order)
            for v in order:
                start = time.perf_counter_ns()
                result = sp.check_output(
                    [files[v], "--stdin", "--repeat", str(rounds)], input=data, timeout=30
                )
                elapsed = time.perf_counter_ns() - start
                check(int(result) == expect, "byte-sum validation failed")
                if t >= 0:
                    samples[v].append(round(elapsed / 1e6, 5))
    med = {k: statistics.median(v) for k, v in samples.items()}
    if incumbent not in variants:
        incumbent = (cached(hw, project) or {}).get("selected", 0)
    choice = min(variants, key=med.get)
    if med[choice] >= 0.97 * med[incumbent]:
        choice = incumbent
    path = cache_path(hw, project)
    report = dict(
        cache=path.name,
        time=time.time(),
        target=target,
        selected=choice,
        previous=incumbent,
        applies_to="project" if project is not None else "machine",
        name=NAMES[choice],
        median_ms={NAMES[k]: v for k, v in med.items()},
        samples_ms={NAMES[k]: v for k, v in samples.items()},
        calls=rounds,
        bytes_per_call=len(data),
        sum=expect,
        scope="native sum8, shared input; includes launch and stdin. Three percent switching margin.",
    )
    if project is None:
        remember(report, hw)
    return report


def optimize(a, c, hw):
    check(
        c.revision == a.base and (not a.artifact or a.artifact == c.artifact),
        "stale optimization request",
    )
    check(c.target == hw["target"], "adapt to this device first")
    native.verified(c)
    tunable = any(v.op == "sum8" for v in c.p.items)
    check(a.sample_bytes is None or tunable, "--sample-bytes requires an SWT5 sum8 workload")
    if a.watch is not None:
        check(a.watch > 0 and tunable, "watch needs a sum8 record and positive interval")
    while True:
        report = (
            measure(hw, sample_bytes=a.sample_bytes, project=c.p.project, incumbent=c.image.variant)
            if tunable
            else None
        )
        check(readfile(a.file) == c.raw, "file changed during optimization")
        selection = report["selected"] if report else 0
        changed = selection != c.image.variant
        if changed:
            result = native.publish(a.file, c.p, c.target, hw, old=c, variant=selection)
            c = native.extract(readfile(a.file))
            check(c.artifact == result["artifact"], "file changed while optimizing")
        # Publish calibration only after the external write guard succeeds.
        if report:
            remember(report, hw, c.p.project)
        output = dict(
            revision=c.revision,
            artifact=c.artifact,
            changed=changed,
            variant=selection,
            calibration=report,
            scope="native sum8" if tunable else "no tunable kernel in this file",
        )
        if not a.watch:
            return output
        print(json.dumps(output), flush=True)
        time.sleep(a.watch)
        check(readfile(a.file) == c.raw, "file changed during optimization")
        hw = probe()
        check(hw["target"] == c.target, "target changed")

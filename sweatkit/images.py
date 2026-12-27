"""Assemble only trusted local packs. A foreign executable is a data carrier."""

import contextlib
import hashlib
import json
import os
import random
import statistics
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

from . import history
from .model import (
    CAPACITY,
    MAGIC,
    TARGETS,
    Graph,
    Node,
    check,
    create,
    extract,
    page,
)

HOME = Path(__file__).resolve().parents[1]
PACKS = HOME / "packs"
CACHE = Path(os.getenv("SWEAT_CACHE", Path.home() / ".cache" / "sweat"))
KERNELS = ["linear", "four-way", "packed"]
MAX_FILE = 16 << 20


def digest(data):
    return hashlib.sha256(data).hexdigest()


def readfile(path):
    p = Path(path)
    check(not p.is_symlink() and p.is_file(), "expected a regular file")
    with p.open("rb") as stream:
        raw = stream.read(MAX_FILE + 1)
    check(len(raw) <= MAX_FILE, "file too large for SWT4")
    return raw


def template(target):
    check(target in TARGETS, "unsupported target")
    manifest = PACKS / "manifest.json"
    check(manifest.is_file(), "install trusted native packs or run build_hosts.py first")
    hashes = json.loads(manifest.read_text())
    check(target in hashes, f"host pack missing for {target}")
    raw = readfile(PACKS / target)
    check(
        digest(raw) == hashes[target] and raw.count(MAGIC) == 1, "untrusted or malformed local pack"
    )
    start = raw.index(MAGIC)
    check(
        len(raw) >= start + CAPACITY
        and raw[start + 16] == TARGETS.index(target) + 1
        and not any(raw[start + 17 : start + CAPACITY]),
        "wrong pack profile",
    )
    return raw, start


def compose(chain, target, kernel, gpu, *, legacy=False):
    check(not gpu or target.startswith("macos-"), "unavailable renderer")
    raw, start = template(target)
    return raw[:start] + page(chain, target, kernel, gpu, legacy=legacy) + raw[start + CAPACITY :]


def stage(path, chain, target, kernel, gpu, *, legacy=False):
    check(
        not target.startswith("macos-") or sys.platform == "darwin",
        "macOS targets require local signing on a Mac",
    )
    blob = compose(chain, target, kernel, gpu, legacy=legacy)
    path.write_bytes(blob)
    path.chmod(0o700)
    if target.startswith("macos-"):
        sp.run(
            [
                "/usr/bin/codesign",
                "--force",
                "-s",
                "-",
                "--timestamp=none",
                "-i",
                "org.sweat.program",
                path,
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
    built = path.read_bytes()
    c, t, k, g, _ = extract(built)
    head = chain[0] if legacy else history.current(chain[0])
    check((c[0].id, t, k, g) == (head.id, target, kernel, gpu), "staging verification failed")
    return built


def verified(blob):
    chain, target, kernel, gpu, offset = extract(blob)
    with tempfile.TemporaryDirectory() as tmp:
        expected = stage(Path(tmp) / "program.swt", chain, target, kernel, gpu, legacy=True)
        check(blob == expected, "host differs from trusted local pack; adapt to a fresh file first")
    return chain, target, kernel, gpu, offset


def estimate(graph, gpu=False):
    # Upper bound on our explicit buffers, excluding OS framework allocations.
    ram = (8 << 20) + 4 * graph.width * graph.height + (1 << 20)
    if graph.width:
        ram += 4 * graph.width * graph.height
    vram = (((graph.width * 4 + 255) // 256 * 256) + 12 * graph.width) * graph.height if gpu else 0
    return ram + vram, vram


def cache_key(hw):
    info = [
        hw["processor"],
        hw["os_version"],
        hw["target"],
        hw["features"],
        digest(template(hw["target"])[0]),
    ]
    return digest(json.dumps(info, sort_keys=True).encode())


def profile(hw):
    key = cache_key(hw)
    try:
        result = json.loads((CACHE / (key + ".json")).read_text())
        if (
            result.get("key") == key
            and 0 <= time.time() - result["time"] < 7 * 86400
            and type(result.get("kernel")) is int
            and result["kernel"] in range(3)
        ):
            return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass


def calibrate(hw, trials=7):
    check(3 <= trials <= 101, "trials must be 3..101")
    check(hw["ram_budget_bytes"] >= 32 << 20, "insufficient tuning budget")
    # Always benchmark our own small trusted fixture, never a downloaded file.
    key = cache_key(hw)
    previous = profile(hw)
    graph = create(Graph({1: Node(1, "sum8")}, 1))
    buf = bytes(range(256)) * 4096
    expected = str(sum(buf)).encode()
    rounds = 128
    samples = [[], [], []]
    rng = random.Random(41)
    with tempfile.TemporaryDirectory() as d:
        programs = []
        for k in range(3):
            path = Path(d) / ("test" + str(k) + (".exe" if os.name == "nt" else ".swt"))
            stage(path, graph, hw["target"], k, False)
            programs.append(path)
        for trial in range(-2, trials):
            order = list(range(3))
            rng.shuffle(order)
            for k in order:
                start = time.perf_counter_ns()
                out = sp.check_output(
                    [str(programs[k]), "--stdin", "--frame", str(rounds)], input=buf, timeout=20
                )
                elapsed = (time.perf_counter_ns() - start) / 1e6
                check(out.strip() == expected, "kernel failed independent checksum")
                if trial >= 0:
                    samples[k].append(round(elapsed, 5))
    med = list(map(statistics.median, samples))
    winner = med.index(min(med))
    incumbent = previous["kernel"] if previous else 0
    if med[winner] >= 0.97 * med[incumbent]:
        winner = incumbent
    report = dict(
        key=key,
        time=time.time(),
        target=hw["target"],
        kernel=winner,
        selected=KERNELS[winner],
        calls=rounds,
        bytes_per_call=len(buf),
        checksum=int(expected),
        median_ms=dict(zip(KERNELS, med)),
        samples_ms=dict(zip(KERNELS, samples)),
        scope="native sum8 kernels, includes process launch and stdin; 3% switching margin",
    )
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False, mode="w") as f:
        json.dump(report, f, indent=2)
    os.replace(f.name, CACHE / (key + ".json"))
    return report


def plan(hw, graph, target, renderer="auto", tune=True):
    local = hw["target"] == target
    check(target in TARGETS, "unknown target")
    has_gpu = (
        local and target.startswith("macos-") and hw["graphics"] == "metal" and bool(graph.width)
    )
    ram, vr = estimate(graph, True)
    gpu = (
        has_gpu
        and renderer != "cpu"
        and ram <= hw["ram_budget_bytes"]
        and vr <= hw["gpu_budget_bytes"]
    )
    check(renderer != "metal" or gpu, "Metal unavailable or exceeds this device budget")
    ram, vr = estimate(graph, gpu)
    if local:
        check(ram <= hw["ram_budget_bytes"], "app buffers exceed current RAM budget")
    need = any(n.op == "sum8" for n in graph.nodes.values())
    record = None
    if need and local:
        record = profile(hw)
        if record is None and tune and hw["ram_budget_bytes"] >= 32 << 20:
            record = calibrate(hw)
    k = record["kernel"] if record else 0
    return dict(
        target=target,
        local=local,
        pack_present=(PACKS / target).is_file(),
        signing_available=not target.startswith("macos-") or sys.platform == "darwin",
        kernel=k,
        selected=KERNELS[k],
        tuning="measured" if record else "baseline" if need else "not applicable",
        renderer="metal" if gpu else "cpu" if graph.width else "none",
        estimated_buffers=ram,
        estimated_gpu=vr,
        workers=1,
        presentation=("mac-window" if target.startswith("macos-") else "ppm")
        if graph.width
        else "console",
    )


@contextlib.contextmanager
def locked(path):
    # A directory lock also serializes separate command processes on Windows.
    lock = path.with_name(path.name + ".swt-lock")
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise ValueError("writer lock exists: " + str(lock))
    try:
        yield
    finally:
        lock.rmdir()


def publish(
    path,
    chain,
    settings,
    expected=None,
    *,
    source=None,
    checkpoint=False,
    portable=False,
    guard=None,
):
    path = Path(path)
    target = settings["target"]
    recording = history.mode() == "external"
    check(recording or not checkpoint, "checkpoint requires local history")
    check(
        path.suffix.lower() == ".swt"
        or (target.startswith("windows-") and path.name.lower().endswith(".swt.exe")),
        "use .swt or Windows .swt.exe",
    )
    check(not path.is_symlink(), "refuse symlink destination")
    with locked(path):
        if expected is None:
            check(not path.exists(), "destination exists; choose a fresh path")
        else:
            previous = readfile(path)
            check(digest(previous) == expected, "file changed during edit")
            original = extract(previous)[0]
            check(
                recording or not history.is_legacy(original),
                "preserve the original journal with sweat adapt FILE OUT before editing",
            )
        with tempfile.TemporaryDirectory(dir=path.parent) as d:
            tmp = Path(d) / "program.swt"
            kernel, gpu = settings["kernel"], settings["renderer"] == "metal"
            if portable:
                # Browser downloads have no executable host. Preserve that representation.
                blob = page(chain, target, kernel, gpu)
                tmp.write_bytes(blob)
                tmp.chmod(0o600)
                check(
                    extract(tmp.read_bytes())[0] == [history.current(chain[0])],
                    "portable staging verification failed",
                )
            else:
                blob = stage(tmp, chain, target, kernel, gpu)
            with tmp.open("rb+") as f:
                os.fsync(f.fileno())
            if guard is not None:
                guard()
            if expected is not None:
                check(readfile(path) == previous, "file changed during publication")
            else:
                check(not path.is_symlink() and not path.exists(), "destination exists")
            if expected is None:
                if recording:
                    history.record(path, chain, source, checkpoint)
                os.link(tmp, path)
            else:
                if recording and original[0].id != chain[0].id:
                    history.edit(path, original, chain)
                elif history.is_legacy(original):
                    history.record(path, original)
                os.replace(tmp, path)
    head = history.current(chain[0])
    return dict(
        file=str(path),
        project=chain[0].project.hex(),
        revision=head.id,
        artifact=digest(blob),
        size=len(blob),
        history=history.mode(),
        **settings,
    )

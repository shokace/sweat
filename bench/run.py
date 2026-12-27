"""Measure functions extracted from real SWT5 executables. Requires Clang and rustc."""

import argparse
import collections
import json
import statistics
import subprocess as sp
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
sys.path.insert(0, str(ROOT))

from sweatkit.hardware import probe
from sweatkit.modules import Index, Program
from sweatkit.native import extract, stage
from sweatkit.objects import obj
from sweatkit.starters import starter
from sweatkit.tuning import available


def samples():
    yield (
        "mix",
        Program.new(
            64,
            "math.step",
            [
                ["math", "module"],
                ["math.step", "fn"],
                ["math.step.affine", "madd", "r0", "r0", "r1", "r1"],
                ["math.step.out", "ret", "r0"],
            ],
        ),
    )
    yield (
        "packet",
        Program.new(
            64,
            "wire.scale",
            [
                ["wire", "module"],
                ["wire.bits", "field", 0, "u32"],
                ["wire.scale", "fn"],
                ["wire.scale.load", "read", "r2", "wire.bits"],
                ["wire.scale.sample", "extract", "r2", "r2", 5, 12],
                ["wire.scale.affine", "madd", "r0", "r2", "r1", "r0"],
                ["wire.scale.out", "ret", "r0"],
            ],
        ),
    )
    yield "sum", starter("sum")


def functions(path, target, variant):
    """Reuse the extracted text. The linked driver checks every byte again."""
    objects = []
    arrays = []
    for name, program in samples():
        raw = stage(path / (name + ".swt"), Index(program), target, variant if name == "sum" else 0)
        carrier = extract(raw)
        image = carrier.image
        off = carrier.text_offset()
        if off is None or raw[off : off + len(image.data)] != image.data:
            raise RuntimeError(f"SWT5 text mismatch for {name}")
        code = raw[off : off + len(image.data)]
        arrays.append(
            "static const uint8_t expected_" + name + "[] = {" + ",".join(map(str, code)) + "};"
        )
        dest = path / (name + ".o")
        dest.write_bytes(obj(image, "swt_" + name))
        objects.append(dest)
    (path / "bench_expected.h").write_text("\n".join(arrays) + "\n")
    return objects


def settings(hw, tuned, pairwise=False, unrolled=False):
    arch = hw["target"].split("-")[1]
    if sys.platform not in ("darwin", "linux") or arch not in ("arm64", "x86_64"):
        raise SystemExit("use native macOS or Linux on ARM64 or x86-64")
    if hw.get("translated_probe"):
        raise SystemExit("run native tools, not translated Python")
    options = available(hw)
    if sum((tuned, pairwise, unrolled)) > 1:
        raise SystemExit("choose one benchmark variant at a time")
    if pairwise and arch != "arm64":
        raise SystemExit("--pairwise is a separate ARM64 NEON variant")
    if unrolled and 4 not in options:
        raise SystemExit("--unrolled requires x86-64 AVX2")
    feature = 1 if arch == "arm64" else 2
    if tuned and feature not in options:
        raise SystemExit("--tuned requires ARM dot product or x86-64 AVX2. Use the baseline here.")
    variant = feature if tuned else 0
    if pairwise or unrolled:
        variant = 3 if pairwise else 4
    cflags = ["-O3", "-mcpu=native" if arch == "arm64" else "-march=native"]
    rflags = [
        "--edition=2021",
        "-C",
        "opt-level=3",
        "-C",
        "target-cpu=native",
        "-C",
        "panic=abort",
        "-C",
        "codegen-units=1",
    ]
    # Compiler comparisons always use the local feature set, including when
    # Sweat and the matching assembly reference use their baseline paths.
    if 2 in options:
        cflags += ["-mavx2", "-DBENCH_AVX2"]
        rflags += ["-C", "target-feature=+avx2", "--cfg", "bench_avx2"]
    if 1 in options:
        cflags += ["-Xclang", "-target-feature", "-Xclang", "+dotprod", "-DBENCH_DOT"]
        rflags += ["-C", "target-feature=+dotprod", "--cfg", "bench_dot"]
    return arch, variant, cflags, rflags


def collect(output, trials, has_dot):
    identity, checked, counts = {}, {}, {}
    samples_ns = collections.defaultdict(lambda: collections.defaultdict(list))
    for line in output.splitlines():
        if line.startswith("identity "):
            _, name, size, ref, equal = line.split()
            identity[name] = {
                "bytes": int(size),
                "assembly_bytes": int(ref),
                "match": bool(int(equal)),
            }
        elif line.startswith("checked "):
            _, name, count = line.split()
            checked[name] = int(count)
        else:
            name, n, impl, trial, calls, elapsed = line.split()
            key = name + "-" + n
            values = samples_ns[key][impl]
            if int(trial) != len(values) or counts.setdefault(key, int(calls)) != int(calls):
                raise RuntimeError(f"inconsistent sample order or count for {key}")
            values.append(round(int(elapsed) / int(calls), 6))

    if (
        set(identity) != {"mix", "packet", "sum"}
        or set(checked) != set(identity)
        or min(checked.values()) < 1
    ):
        raise RuntimeError("incomplete preflight checks")
    workloads = {"mix-4", "packet-4", "sum-1024", "sum-1048576"} if trials else set()
    if set(samples_ns) != workloads:
        raise RuntimeError("incomplete timing data")
    medians = {}
    for key, data in samples_ns.items():
        expected = {"sweat", "asm", "clang", "rust"}
        if key.startswith("sum-"):
            expected |= {"clang_simd", "rust_simd"}
            if has_dot:
                expected |= {"clang_dot", "rust_dot_asm"}
        if set(data) != expected or any(len(v) != trials for v in data.values()):
            raise RuntimeError(f"incomplete implementation data for {key}")
        medians[key] = {impl: round(statistics.median(v), 5) for impl, v in sorted(data.items())}
    return {
        "identical_to_assembly": identity,
        "checks_per_implementation": checked,
        "calls_per_trial": counts,
        "median": medians,
        "samples": samples_ns,
    }


def run(trials, tuned=False, pairwise=False, unrolled=False):
    hw = probe()
    target = hw["target"]
    arch, variant, cflags, rflags = settings(hw, tuned, pairwise, unrolled)
    defines = {1: "TUNED", 2: "TUNED", 3: "PAIRWISE", 4: "UNROLLED"}
    asm_flags = ["-D" + defines[variant]] if variant else []
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        objects = functions(path, target, variant)
        sp.run(
            [
                "rustc",
                *rflags,
                "--crate-type=lib",
                "--emit=obj",
                BENCH / "compare.rs",
                "-o",
                path / "rust.o",
            ],
            check=True,
        )
        sp.run(
            [
                "clang",
                *cflags,
                *asm_flags,
                "-I",
                path,
                BENCH / "measure.c",
                BENCH / "compare.c",
                BENCH / ("hand_" + arch + ".S"),
                *objects,
                path / "rust.o",
                "-o",
                path / "test",
            ],
            check=True,
        )
        result = sp.check_output([path / "test", str(trials)], text=True, timeout=240)
    compiler_simd = "neon" if arch == "arm64" else "avx2" if 2 in available(hw) else "sse2"
    baseline = "neon" if arch == "arm64" else "sse2"
    return {
        "variant": variant,
        "target": target,
        "cpu": hw["processor"],
        "features": hw["features"],
        "os_version": hw["os_version"],
        "clang": sp.check_output(["clang", "--version"], text=True).splitlines()[0],
        "rust": sp.check_output(["rustc", "-V"], text=True).strip(),
        "clang_flags": cflags,
        "rust_flags": rflags,
        "assembly_defines": asm_flags,
        "sweat_sum": [baseline, "dotprod", "avx2", "pairwise", "unrolled"][variant],
        "intrinsics": compiler_simd,
        "arm_dot_comparisons": 1 in available(hw),
        "trials": trials,
        "warmups": 3 if trials else 0,
        "unit": "ns per function call",
        "scope": "Single-threaded indirect calls on reused inputs. Includes call overhead.",
        **collect(result, trials, 1 in available(hw)),
    }


if __name__ == "__main__":
    q = argparse.ArgumentParser(description=__doc__)
    modes = q.add_mutually_exclusive_group()
    modes.add_argument(
        "--trials", type=int, default=17, help="5 to 101 measured trials per implementation"
    )
    modes.add_argument(
        "--check", action="store_true", help="verify linked bytes and outputs without timing"
    )
    q.add_argument("--output", type=Path, help="save JSON including individual samples")
    variants = q.add_mutually_exclusive_group()
    variants.add_argument(
        "--tuned", action="store_true", help="use the supported dotprod or AVX2 Sweat variant"
    )
    variants.add_argument(
        "--pairwise", action="store_true", help="use ARM64 NEON with bounded u16 accumulators"
    )
    variants.add_argument(
        "--unrolled", action="store_true", help="use the four-way x86-64 AVX2 sum"
    )
    a = q.parse_args()
    if not 5 <= a.trials <= 101:
        q.error("trials must be 5..101")
    report = run(0 if a.check else a.trials, a.tuned, a.pairwise, a.unrolled)
    if a.output:
        a.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    del report["samples"]
    print(json.dumps(report, indent=2))

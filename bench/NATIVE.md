# Comparing native kernels

The driver measures a single function inside a running process. It stages three SWT5 executables in a temporary directory, extracts each function and puts the same bytes in a linkable object. The driver checks the linked bytes against the original executable before any timing. Only the comparison programs and measurement driver need Clang and Rust.

## Run locally

Use native ARM64 or x86-64 on macOS or Linux. Run from the repository root with Python 3, Clang and rustc on PATH. Linux also needs LLD and the system C development headers. macOS uses the command line developer tools and local signing. Build the blank host packs once if missing.

```sh
python3 build_native.py
python3 bench/run.py --check
mkdir -p build
python3 bench/run.py --trials 17 --output build/baseline.json
```

On an ARM64 CPU with dot product, or an x86-64 CPU with AVX2, repeat with the optional feature enabled.

```sh
python3 bench/run.py --check --tuned
python3 bench/run.py --trials 17 --tuned --output build/tuned.json
```

ARM64 has another NEON implementation with bounded 16-bit accumulators. It works independently of dot-product support.

```sh
python3 bench/run.py --check --pairwise
python3 bench/run.py --trials 17 --pairwise --output build/pairwise.json
```

On x86-64 with AVX2, compare the original two-vector kernel (`--tuned`, variant 2) with the four-vector kernel (`--unrolled`, variant 4). Both use the same inputs and compiler flags.

```sh
python3 bench/run.py --check --unrolled
python3 bench/run.py --trials 17 --unrolled --output build/unrolled.json
```

Variant 4 processes 128 bytes per iteration in four independent accumulators. It handles up to three remaining complete vectors before finishing 0 to 31 bytes individually. Its larger function trades code size for fewer loop-control instructions. Compare the 1 KiB and 1 MiB results separately. The local tuner measures 1 MiB inputs and retains its previous choice unless another variant clears the switching margin.

For CI use `--check` to validate linked bytes and results without taking timings. A missing target pack, unsupported requested variant, link mismatch or wrong answer causes a nonzero exit. The separate `identical_to_assembly` field reports whether Sweat and the hand-written version use the exact same instructions. A correct alternate encoding may have `match: false`.

## What runs

Every implementation uses the same four arguments, an unsigned 64-bit result and the same indirect call loop. A trial starts with `a = 1` and `b = 23`. Each result becomes the next `a`. The two scalar operations wrap at 64 bits. The two sums read prefixes of the same seeded, 128-byte-aligned, 1 MiB buffer.

| Workload | Result | Calls per trial |
| --- | --- | ---: |
| `mix-4` | `a * b + b`, buffer unused | 4,000,000 |
| `packet-4` | Load a little-endian 32-bit word, extract bits 5 through 16, multiply by b and add a | 4,000,000 |
| `sum-1024` | Sum 1,024 unsigned bytes | 131,072 |
| `sum-1048576` | Sum 1,048,576 unsigned bytes | 128 |

### Comparisons

* `sweat` is the function extracted from a real Sweat image. `asm` is a separately assembled implementation of the same algorithm. The assembler supplies exact function lengths, excluding alignment padding. Matching bytes prove equal encodings for those functions.
* `clang` and `rust` are ordinary optimized implementations. Their sum loops allow automatic vectorization. Clang uses `-O3` and the native CPU. Rust uses [native CPU features and optimization level 3](https://doc.rust-lang.org/rustc/codegen-options/index.html), one codegen unit and abort-on-panic. There is no cross-implementation inlining or link-time optimization.
* `clang_simd` and `rust_simd` are explicit vector sums. On ARM64 they accumulate pairs of unsigned bytes into four independent sets of 16-bit lanes. Each lane receives at most 128 pairs of 255, for a maximum of 65,280. The loops widen the lanes and fold the totals after each 8 KiB chunk.
* On x86-64 the explicit loops use four [AVX2 byte-difference sums](https://doc.rust-lang.org/core/arch/x86_64/fn._mm256_sad_epu8.html) against zero, or SSE2 when AVX2 is unavailable. A CPU reporting AVX2 gets `-mavx2` and `-C target-feature=+avx2` on top of native flags. Native flags can enable further CPU features in compiler-generated code.
* On ARM64 with dot product, `clang_dot` uses the unsigned dot-product intrinsic and `rust_dot_asm` uses one inline UDOT instruction per vector to support Rust toolchains predating [stable vdotq_u32](https://doc.rust-lang.org/core/arch/aarch64/fn.vdotq_u32.html). The compiler controls the surrounding loop. The pairwise Rust comparison uses intrinsics throughout.

The compiler comparisons retain these hardware features in every run. Only the Sweat and matching assembly sum variants change.

| Option | ARM64 | x86-64 |
| --- | --- | --- |
| default | NEON widening to 32-bit lanes | SSE2 |
| `--tuned` | UDOT if available | two-way AVX2 if available |
| `--pairwise` | NEON with bounded 16-bit lanes | unavailable |
| `--unrolled` | unavailable | four-way AVX2 if available |

## Reading the report

Before timing, every scalar function receives the same 1,000 input cases. Every sum receives 16,566 cases, including all lengths from 0 to 511 at each byte offset from 0 to 31, zeros, all 255s, chunk boundaries, and a full 1 MiB buffer. Every warm-up and timed trial also checks its final result against an independent reference.

The driver shuffles implementation order each round using a fixed seed. It performs three warm-up rounds, then 5 to 101 measured rounds per workload, with 17 by default. JSON on stdout includes compiler versions, flags, CPU, validation counts, exact byte comparisons and median nanoseconds per call. The file from `--output` also contains the individual samples. Compare the spread and repeat on an idle machine before interpreting small differences.

The measurements include call and loop overhead. The same buffer is read repeatedly, so cache state and the memory hierarchy matter. CPU scheduling, frequency changes and code alignment can affect the results. The driver excludes program startup, I/O, editing, host construction, graphics and network work. These three kernels give no basis for a language-wide speed ranking. A cross-build can check instruction encodings. Native timing requires the CPU and operating system being reported.

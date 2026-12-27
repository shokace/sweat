# Verification report

[Current cross-platform checks](https://github.com/shokace/sweat/actions/workflows/check.yml) · [Release guide](RELEASE.md)

## Sweat 0.7.1 · First public preview

The [tagged release](https://github.com/shokace/sweat/releases/tag/v0.7.1) carries the desktop editor, agent skill and 42 blank hosts. The [release workflow](https://github.com/shokace/sweat/actions/runs/52111012534) passed on all three runners. Counts describe the primary test discovery pass and exclude separate follow-up jobs.

| Runner | Passed | Skipped |
| --- | ---: | ---: |
| macOS ARM64 | 308 | 38 |
| Linux x86-64 | 325 | 21 |
| Windows x86-64 | 283 | 60 |

Fresh runners on the same three platforms also fetched the 3,369,422-byte kit from the public site over HTTPS. They checked the installer digest, installed under an isolated prefix, checked for updates, listed both MCP tools, previewed a program without writing it, then created and ran the sensor. All returned 600. The [Summit verification record](https://sweat-lang.org/summit/verification.json) identifies the release archive and the matching raw RGB frame from each platform. Other desktop architectures have separate test coverage. Only the three combinations above were exercised in this live install check.

Local Apple silicon checks covered CPython 3.9 through 3.14. A temporary 0.7.0 test build with the update protocol enabled upgraded to the published 0.7.1 archive, rolled back offline and upgraded again. The generated MCP configuration and a sample program's digest remained unchanged. The earlier preview installer predates this protocol. Use the current installer once to move to the managed desktop kit.

Historical commit and job identifiers below describe earlier development runs.

## Sweat 0.7 · 27 December 2026

[Feature guide](FEATURES.md) · [Command reference](docs/COMMANDS.md) · [Record index](docs/OPERATIONS.md) · [Platform matrix](docs/PLATFORM-INDEX.md)

### Summit

A first AI session authored a 1280 × 720 native canvas program with 1,222 records. We passed only the Mac file to a fresh session with the general Sweat tools and a request to light the highest ridges, preserve the motion and adapt it for Windows and Linux. It received no original project folder or chat. The map identified the terrain, camera, survey light and rendering path. The second session used guarded direct operations to add 107 records and change one, leaving the height field, camera and working memory intact. On the local M1 the edited app rendered 513 frames. Each adjacent pair differed. Frame 513 matched frame 1.

[Three independent native checks passed](https://sweat-lang.org/summit/verification.json). The runners installed the offline kit, treated the received Mac executable as data, recreated a fresh local image, verified it, then rendered frame 72. They repeated the test with the 67,886-byte portable download. Both inputs produced the same 2,764,800 raw RGB bytes on each host.

| Target | Native function bytes | Frame size | Output |
| --- | ---: | --- | --- |
| macOS ARM64 | 8,516 | 1280 × 720 | Matched |
| Windows x86-64 | 9,289 | 1280 × 720 | Matched |
| Linux x86-64 | 9,096 | 1280 × 720 | Matched |

The shared content revision is `64716b4b80b37a97ac83385f465dfd0b5d4aca3e80b7aad9ce4e68bcf86a42a5`. The RGB SHA-256 is `c442b8575ac2cf31bb97616212d9a8af9f0efa5179709790b7881b0e76212e4a`. This checks one headless frame on all three systems. It does not measure graphics throughput or certify other programs.

The first handoff used the CLI for cross-machine output because MCP originally refused explicit foreign desktop targets. The corrected direct MCP path on the Mac reproduced both the verified Windows and Linux artifacts byte for byte. Test data and the verifier live in the separate website repository. The development kit contains no example projects.

[The full story checks](https://sweat-lang.org/summit/snow.json) exercise the desktop MCP handoff on all three systems with kit `103bc5f04a7512a3`. Each Mac executable was pinned by its whole-file digest, reconstructed and verified on the runner before comparing its executable text. Different macOS versions can sign identical instructions differently. The first edit changed 809 bits in a 256-byte window at file offset 19,736. This fixed-position comparison includes shifted instructions.

The second request lowered the snowline from 167 to 107 terrain units. One record feeds three native instructions. Each of 31 levels was generated and verified separately on Apple silicon and rendered at frame 72. At the two endpoints, six native instruction bytes and 521,599 of 921,600 pixels differed. These counts exclude metadata and signing bytes. The browser seeks a recording of the verified renders.

### Execution and packaging

All three jobs passed for a9839d9. Counts below use each job’s main discovery pass. The follow-up suites can include some of the same cases with an optional dependency enabled. Skips are excluded from passes.

| Environment | Passed | Skipped | Additional checks |
| --- | ---: | ---: | --- |
| Local Apple M1 | 333 | 2 | Nine additional emulator checks passed. The desktop window and Espressif parser were enabled. The two skips require native x86-64 AVX2 and Linux headers |
| macOS | 298 | 38 | Mac hosts, installation and the applicable assembly checks |
| Linux x86-64 | 315 | 21 | Eight native canvas checks with Xvfb, nine emulator checks, assembly comparisons and an isolated install from the archive |
| Windows x86-64 | 273 | 60 | Fourteen Code Mode checks with the optional interpreter installed |

Use `python3 -m unittest discover -s tests -v` in a prepared checkout. Run `python3 -m unittest discover -s tests -p 'emulated*.py'` with the emulator dependencies installed. Set `SWEAT_WINDOW_TEST=1` on a machine with a desktop to include a bounded interactive window. A CI pass covers that runner and its configured dependencies. It cannot certify hardware outside that environment.

The original 0.7 kit includes 42 blank hosts and the standard data-only MCP server. Installation and native sample checks passed locally using CPython 3.9 through 3.14. A corrupted archive was rejected without replacing the existing launcher. Tests separately exercised the optional interpreter, guarded direct saves, linked records, native windows and service replies. A local comparison preserved the original hashes of all 69 pre-existing programs.

### Scope of the new capabilities

* **Map and edits.** Check all 87 SWT5 operations, 33 SWT4 graph operations, the CLI and the named platform routes with `python3 build_reference.py --check`. The format tests exercise canonical records, address ownership, register dependencies, bit masks, inverse instruction edits and invalid changes.
* **A visual program.** The launch film used a 79-record native program and its edited revision. The two modified color records changed five bytes of a 460-byte ARM64 instruction stream. Whole-file differences also include records, digests and signing data. Motion graphics illustrate the map. The light wave was captured from the executable.
* **Platform routes.** An offline audit produced all 45 object handoffs for a small 32-bit function and 35 for a 64-bit function. Ten routes correctly refused the wider program. Five other entries describe adapters. Object generation checks neither destination startup nor peripheral operation.
* **Target evidence.** The four named Pico SDK references matched the local files used for the example. The profile still showed its unresolved RISC-V claim. Mismatches blocked assessment. The tests cover short reads, file replacement, Windows metadata consistency and restrictions on MCP paths.
* **Device images.** Three offline display programs round-tripped across ESP32, S3 and C3 runner images. Each of the nine recovered 4 MiB images contained the original portable document. No attached display was involved. [The recorded physical runs](DEVICES.md#a-volatile-hardware-test) cover only a classic ESP32 CPU trial and GPIO2 measurements. Preparing a flash image is separate from performing a physical transfer.
* **Agent traffic.** [The revised benchmark](bench/CODE_MODE.md) verifies data-only and sandboxed requests and the modeled comparison. For 16 readings, computing the edit inside the sandbox took 244 warm tokens. With the new rows already known, sending them through direct operations took 448. The two tasks have different inputs.

The 0.6 records below are historical measurements for specific kernels, tool versions and hosts. They remain useful for reproducing those comparisons. They do not predict the speed of an arbitrary 0.7 application.

## Sweat 0.6 · 27 December 2026

This report separates program execution from editor startup, installation, transport and model costs. The implementation and fixtures are available in this repository. The local measurements use an Apple M1 with 8 GiB unified memory. The hosted measurements use an AMD EPYC 9V74. See the [archived measurements](bench/results/) for the original results.

### Hosted platform checks

All three jobs passed at commit `114cdd9`. Each runner discovered 91 standard tests. The skipped tests depend on optional tools, hardware or host packs.

| Runner | Standard tests passed / skipped | Additional verification |
| --- | --- | --- |
| macOS ARM64 | 79 / 12 | Both Mac hosts, installation, linked assembly checks for baseline and pairwise NEON |
| Linux x86-64 | 90 / 1 | Eight emulation tests, both AVX2 variants, full source archive, isolated MCP install and a native program created from the archive |
| Windows x86-64 | 78 / 13 | Host packs from the Linux job, installation and a separate run of all 14 Code Mode tests with the optional interpreter |

### Local coverage

* The complete local macOS ARM64 environment passed 90 standard tests. One test requires native x86-64 AVX2. All eight optional emulation tests passed separately.
* A fresh SDK client used the installed preview configuration from outside the example workspace. It discovered two tools and six programs, recalibrated both Mac and Thumb meter drafts, changed one Rally radius record, repriced an invoice, adjusted a counter and changed the simulated UART byte. File digests and timestamps were unchanged after all previews. Graph checks covered the binary page and its structure. Device checks used simulation.
* The standard suite covers both file formats, guarded edits, external history and recovery, adaptation, named contexts, links, raw records, live-worker replacement, loopback protocols, browser controls, packaging and MCP. The checks include malformed data, budget exhaustion and cancellation observed before publication.
* The six SWT5 desktop host families were generated with three slot capacities each. The smallest empty templates here were 107,136 and 72,352 bytes for Mac ARM64 and x86-64, 23,168 each for Linux, and 25,088 each for Windows. These sizes vary by host toolchain. A portable sensor example with 15 records is 755 bytes. Host file sizes exclude the live memory window.
* The macOS AppKit panel responded to a headless control action. An independent agent created an invoice panel and used the HTTP adapter to raise its price from 11 to 13 with four items selected. The total changed from 44 to 52, then back to 44. Reverting the edit restored the original artifact hash.
* An independent agent created a gain-four sensor using Code Mode. The native executable returned 1,200 for `012c` and 262,140 for `ffff`. A stale write failed. The Thumb copy shared the logical revision. Device simulation checked the inputs separately.
* SDK clients 1.30.0 and 2.4.1 created a real native sensor, edited it from 600 to 900 and tested the saved executable. An explicit cancellation observed before publication prevented saving. In this test client 1.30.0 did not send cancellation for a timeout automatically. Re-read state after a lost response.
* CPU emulation compares structured machine instructions with the simulator for AArch64, x86-64 including the Windows ABI, ARM Thumb-2 and RV32IM. The firmware fixtures exercise reset, ready and busy UART registers in emulated memory. No real board, kernel loading or physical peripheral was exercised. `sweat test` runs local host CPU code and the independent simulator, even when the input file targets a different device.
* C callers linked against exported Mach-O objects ran on native ARM64 and under x86-64 Rosetta. LLD accepted cross-target ELF and COFF objects. Object linking alone is not a hardware test.

### State and calibration checks

* Three native platform jobs exercised an idle speculative HTTP socket, a partial TCP body and two simultaneous WebSocket clients sharing one counter. Shutdown signals use a separate socket pair so final responses can still drain. A local stress test filled all 16 connection slots and verified a seven-message limit.
* In two actual Chrome tabs a web panel showed 21, changed to 28 through the slider, then to 44 with the same four items after a Code Mode save. Reset in the other tab changed both totals to 11. Reproduce with `PYTHON=python3.12 node tests/panel-browser.cjs` after MCP setup, with Chrome and `playwright-core` installed.
* A local 1 KiB calibration used 2,097,152 repeated sums of the same fixture per trial. Each sum returned 130,560. The project-specific cache left unrelated projects and the global setting untouched. A live session accepted an instruction variant change with the same project and revision. The tests also check stale edits and incompatible feature flags.
* The independent Sweat History recorder exported an SWT5 sensor shared between Mac ARM64 and Thumb targets. Inspection in an empty store returned the original portable revision and a simulated reading of 600.

### Native function measurements

31 measured trials per implementation, three warmups, single-threaded indirect calls with data reused across iterations. The driver validates the original executable bytes against the linked object. Each implementation first passes 1,000 multiply-add checks, 1,000 packet checks and 16,566 byte-sum checks as applicable. Baseline C uses Apple Clang 16 at `-O3 -mcpu=native`. Rust 1.83 uses `opt-level=3` and `target-cpu=native`. The explicit vector rows are substantially stronger than the simple source loops.

| Apple M1 workload | Sweat | Hand assembly | Clang | Rust | Clang intrinsics | Rust intrinsics |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Multiply and add | 0.942 ns | 0.944 ns | 0.943 ns | 0.944 ns | — | — |
| Packet bit field and multiply-add | 0.940 ns | 0.940 ns | 0.939 ns | 0.941 ns | — | — |
| Sum 1 KiB | 8.30 ns | 8.32 ns | 63.02 ns | 63.15 ns | 8.62 ns | 8.52 ns |
| Sum 1 MiB | 12.379 µs | 12.380 µs | 61.866 µs | 61.877 µs | 12.513 µs | 12.442 µs |

For these three kernels the linked functions and the independent assembly reference had identical bytes, 8, 16 and 160 respectively with the pairwise implementation. Differences between near-equal medians are within normal measurement variation. The smaller scalar tests include call overhead. File editing, OS launch, I/O, network, GPU and model latency are excluded. There is no general ranking of languages here. Initial x86-64 baseline execution under Rosetta also matched 11, 18 and 119-byte assembly.

### Linux x86-64 with AVX2

The native Linux job executed all correctness cases and 17 measured trials on an AMD EPYC 9V74 runner. The three AVX2 run functions matched 11, 18 and 124-byte hand assembly. Rust 1.100.1 explicitly enabled AVX2 with native CPU tuning, as did Clang 21.1.8. The 1 MiB sum took 10.865 µs for Sweat, 10.847 µs for assembly, 10.942 µs for vector Rust and 10.804 µs for vector C. At 1 KiB the vector Rust result of 6.08 ns beat Sweat at 6.82 ns. Clang also won the multiply-add test at 1.36 ns versus 2.18 ns. A shared hosted runner is noisy. See [the complete median table](bench/results/linux-epyc-avx2.json).

A second job ran both AVX2 variants sequentially on the same runner. Each run checked against separately assembled bytes and repeated the compiler baselines. Measurements are medians, with 17 trials per row. The CI artifact `linux-avx2-measurements` includes the individual samples for the retention period of that run.

| Variant | Function bytes | Sweat 1 KiB | Assembly 1 KiB | Rust SIMD 1 KiB | Sweat 1 MiB | Assembly 1 MiB | Rust SIMD 1 MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Two-way](bench/results/linux-epyc-two-way.json) | 124 | 6.817 ns | 6.821 ns | 6.074 ns | 10.847 µs | 10.849 µs | 10.977 µs |
| [Four-way](bench/results/linux-epyc-unrolled.json) | 177 | 6.278 ns | 6.051 ns | 6.088 ns | 10.997 µs | 10.953 µs | 11.170 µs |

Four-way used 53 extra bytes. It was about 8% faster than the two-way variant at 1 KiB and about 1.4% slower at 1 MiB in this run. Equal instruction bytes did not always produce equal times. Alignment, scheduling and frequency shifts can change these small measurements. Select for the workload and check again on the intended machine.

[Pairwise samples](bench/results/apple-m1-pairwise.json) · [Baseline samples](bench/results/apple-m1-baseline.json) · [Dot product samples](bench/results/apple-m1-dotprod.json) · [Reproduction and compiler flags](bench/NATIVE.md)

The Linux JSON files also retain the individual trial samples downloaded from the original CI artifacts. Their SHA-256 digests were checked against the GitHub artifact metadata before import.

### Model-facing traffic

A single Code Mode request recalibrated a sensor and checked 16 readings in 244 warm tokens. A modeled compact read-and-patch workflow needed 715 tokens across two requests. For one reading the latter needed 110 versus 192 for Code Mode. Both comparisons use real Sweat record operations and a deterministic tokenizer. The preview left the input untouched. Padding the project to 65,535 records left the one-request output size bounded. Read the [full benchmark](bench/CODE_MODE.md) for wire framing, disclosure costs and limitations.

### Reproduce

From a trusted checkout on a machine with local host tools and CPython 3.12, prepare the optional test environment. Use the corresponding `Scripts/python.exe` inside the venv on Windows.

```sh
python3 build_hosts.py
python3 build_native.py
python3 -m venv build/tests
build/tests/bin/python -m pip install --only-binary=:all: --require-hashes -r sweatkit/mcp.lock
build/tests/bin/python -m pip install mcp==2.4.1 unicorn==2.1.4 pyelftools==0.33 pefile==2024.8.26
build/tests/bin/python -m unittest discover -s tests -v
build/tests/bin/python -m unittest discover -s tests -p 'emulated*.py' -v
python3 package.py
```

Run both host scripts with `all` on Linux or macOS to also generate the cross-platform packs used by the complete legacy host emulator suite. Use `python3 bench/run.py --pairwise --trials 31` on ARM64. See the [benchmark instructions](bench/NATIVE.md) for baseline, dot-product and AVX2 variants.

## Earlier SWT4 checks

Local run on 24 December 2026. The primary machine was an Apple M1 with eight logical CPUs, four performance cores, 8 GiB unified memory and Metal. Available memory is sampled on each probe.

| Target | Blank host bytes | What was executed |
|---|---:|---|
| macOS ARM64 | 121,888 | Native console, image replay, live state and visuals, AppKit and Metal presentation |
| macOS x86-64 | 83,440 | Console and identical animated frame through Rosetta on ARM64 |
| Linux ARM64 | 46,128 | Emulated CPU with simulated Linux console calls |
| Linux x86-64 | 43,088 | Emulated CPU with simulated Linux console calls |
| Windows ARM64 | 48,128 | Emulated CPU with simulated Windows console imports |
| Windows x86-64 | 46,592 | Emulated CPU with simulated Windows console imports |

Sizes reflect one toolchain. Application signing can change final sizes. All six containers were generated and their architecture headers, program identities and local reconstruction were checked. Linux and Windows produced 42 for the arithmetic fixture and exact RGB bytes for a small canvas under emulation. The table describes local execution. See the hosted results below for native OS tests. Linux and Windows standalone canvas hosts write PPM. The optional Tk live viewer handles interactive windows on those systems. Drawing is CPU-based on all targets. Metal presents completed frames on compatible Macs.

### Hosted checks

GitHub Actions run 51642236302 passed all 18 standard tests on each of three runners at commit `468d3aa`.

| Runner | Additional checks |
| --- | --- |
| macOS ARM64 | Built both Mac hosts and tested installation |
| Linux x86-64 | Built Linux and Windows packs for both CPUs, passed the four-target emulation suite and packaged the tools |
| Windows x86-64 | Loaded the Windows packs from the Linux build and tested installation |

These runs cover headless application execution, including numeric results, frame output and live state updates. Linux ARM64 and Windows ARM64 still have emulation coverage only. The hosted tests do not exercise interactive desktop windows or GPU drivers.

### Behavioral checks

- The original 18 standard tests cover graph validation, every opcode, byte stream boundaries, state continuity, incompatible live updates, rendered pixels, drawing order, clipping, cross-target merging, conflicts, checkpoints, binary batches, stale writes, corruption rejection, target headers and tuning.
- An edited image with a damaged native header failed exact verification. Adapting its intact graph recovered the original local executable. A damaged portable record was rejected without creating an output.
- A live counter produced 0, 1, 2, then 3, 8 after its increment changed from one to five. An incompatible state rename was rejected and the same process advanced to 13.
- ARM64 and translated x86-64 returned identical PPM bytes for frame 20 of a 640 × 360 scene. Object picking at (84, 180) selected the circle and traced its radius, position and color inputs. A separate test adapted a Windows image to the Mac and doubled only the radius. Pixel comparisons passed at frames 1, 256, 511 and 512.

### Performance sample

On this M1, 11 timed trials per kernel followed two warmup trials. Each invocation includes launch, reading 1 MiB and 128 scans of that buffer. The input repeats bytes 0 through 255 and the independently checked sum is 133,693,440.

| sum8 implementation | Median elapsed |
|---|---:|
| Linear | 18.84833 ms |
| Four-way | 20.04646 ms |
| Packed | 14.46871 ms |

The selected packed kernel took approximately 23.2% less elapsed time than the linear kernel in this run. Two further watch cycles selected packed and retained the logical revision. A concurrent edit stopped the watcher. This comparison covers one operation on one machine. It supplies no general speed ranking against other languages or evidence of optimality for other workloads.

### Reproduce

From an environment directory with trusted packs, run the following commands.

```sh
python3 -m unittest discover -v tests
python3 sweat tune --trials 11
```

Set SWEAT_ROSETTA=1 on an Apple Silicon Mac with Rosetta and both Mac packs for the translated console test. Optional cross-CPU checks require all four Linux and Windows packs. In a separate Python environment, run the following commands.

```sh
python3 -m pip install unicorn==2.1.4 pefile==2024.8.26 pyelftools==0.33
python3 -m unittest discover -v -s tests -p emulated_hosts.py
```

The emulation test builds only its own fixed fixtures with local packs. The larger scene, personal applications and benchmark cache are excluded from the distribution.

### Local history checks in 0.5

The 22-test suite passed on macOS ARM64. Added tests check private old labels and ancestry hashes are absent from new program files, clean files can be verified without a history library, restoring previous content adds a distinct event, older journal files migrate without changing the source, failed history writes leave the executable intact, and recording can be disabled without losing legacy journals. Other platform results above refer to the earlier host release.

A separate stress check saved 600 successive changes to a one-record program. The library returned all 601 events. Each portable page remained 32,768 bytes with zero ancestry fields and zero padding after the current record.

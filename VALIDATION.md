# Validation and measurement

## Check the release inputs

Start at the root of a clean, trusted checkout or unpacked [source kit](RELEASE.md). Record the revision, host and CPython version (3.9–3.14). On Windows replace `python3` with `py -3`. These commands identify the editor and check the support archives without launching an application.

```sh
python3 -B tears --version
python3 -B -c "from tearskit.distribution import packs; print(packs())"
```

`packs()` checks both archive digests, 48 console and canvas startup layouts and six complete Probe pairs. Packaging preserves the [startup files](https://github.com/shokace/tears/blob/v0.9.3/support/README.md) previously prepared with conventional tools. Probe is a stored whole image with its own entry point and no startup slot. These checks cannot establish how the bytes were originally produced or how they behave on a destination.

## Verify a source-free label edit

Record the original file digest before starting. Use `tears identify App` and `tears text App "Hello"` on a trusted test copy. Inspect each match and the containing range. Treat aliases, toolkit names and inferred UI roles as hypotheses. [Preview and save](MCP.md#copy-a-display-label) only the intended data in a separate pair.

Reopen both maps from a fresh connection. Compare the whole original and edited files, including every byte outside the approved spans and each terminator. Compare the recovered observations with a fresh analysis of the edited file. Check that added annotations describe the actual changes. A correct digest alone cannot establish that the right text was chosen.

With permission to run both files, use the same clean profile and window size, repeat the same actions and inspect the output. Measure fresh startup separately from repeated work in an open connection. Report failures, exclusions and the actual coverage of any accuracy checks.

## Repeat the standalone check

Use Linux, macOS or Windows on x86-64 or ARM64. Confirm that `hardware` reports the intended target. The self-test, suite and installer checks run native code with your privileges. Use only trusted inputs and a temporary directory that allows execution.

```sh
python3 -B tears hardware
python3 -B tears selftest
python3 -B -W error::ResourceWarning -m unittest discover -v tests
```

The [self-test](tearskit/pair_checks.py) verifies a temporary copy of the local Probe pair. For both launches it moves the map aside, empties `PATH`, redirects stdin to the null device and requires empty stdout and stderr. The first exit must be **42** (35 + 7). The self-test checks the old byte at `math.combine`, changes addition to subtraction and updates the notes and expected exit. It saves against the original artifact and verifies the revised pair. The second exit must be **28** (35 − 7). No application compiler, assembler or linker runs.

Look for `"verified":true`, `"standalone":true`, `"exit_statuses":[42,28]` and `"changed_application_bytes":1`. The byte changes from `01` to `29` on x86-64, or `0b` to `4b` in the fourth byte of the ARM64 instruction. On macOS, local ad hoc signing with `/usr/bin/codesign` changes additional bytes. `tests/test_pair_image.py` checks that `changed_file_bytes` equals one plus `changed_signature_bytes`.

The suite covers malformed maps and OS layouts, guarded saves and recovery, ports, hardware observations, live approvals, timing, MCP transport and the example requests in the MCP guide and skill. Updater tests simulate downloads and self-tests. The separate [release check](RELEASE.md#verify-from-a-clean-checkout) exercises both locally packaged kits.

The [0.9.3 workflow](https://github.com/shokace/tears/blob/v0.9.3/.github/workflows/check.yml) requests Python 3.13 and checks the reported target on each of six OS/CPU combinations. Inspect the [run for the exact revision](https://github.com/shokace/tears/actions/workflows/check.yml) and record passes, failures and skips per target. Some tests need platform-specific permissions or download metadata. To include the visible window test, set `TEARS_WINDOW_TEST=1` before running the suite on a desktop with Tk. The workflow does not set this flag. Skips, hardware fixtures and cross-target parsing provide no evidence of execution on that destination.

## Check map recovery

Work with a trusted disposable copy, keeping the original pair and its backup outside the test folder. Record the original digest and permissions. Check that renaming a separate `Probe.swt` to `Probe.trs` preserves its verified artifact. Withhold the map before testing recovery. Run `tears recover Probe` twice against the same unmapped copy. The previews must agree. Save with `tears recover Probe --expect BINARY_SHA256 --save PREVIEW_SHA256` after review. Substitute the real filename on Windows. Check both digests with `tears verify Probe.trs --expect PREVIEW_SHA256` and confirm the executable stayed unchanged. Retrying recovery must refuse the existing map.

Repeat in a fresh directory with a matching `--from-map` backup. The saved map must match the backup byte for byte. A fresh description without the backup can legitimately contain fewer names and checks. For SWTR1, test the observed file offsets, annotation changes and rejection of ordinary SWT6 byte edits independently of runtime behavior. A valid recovery digest gives no permission to execute the program.

Test `patch_copy` with an SWTR1 file in a disposable folder. Check that wrong old bytes, an incorrect preview digest and an existing destination prevent publication. Verify the two original hashes are unchanged. Reopen the new pair and compare every edited range with the reviewed bytes.

For an approved Linux label copy, reread every modified span, verify the original and the copy independently, then exercise known inputs in an isolated profile. Only the separate `launch` command runs a native SWTR1 companion. Automated launch tests stub execution.

## Make an identical control

Work in a new directory outside the checkout. Use the verified launcher for `tears`, or substitute `python3 -B /absolute/path/to/tears`. Review **both files** before authorizing execution. `verify` checks integrity and layout, plus macOS signatures on a Mac. It cannot establish safety, behavior or the truth of annotations.

```sh
tears create Base.trs --example
tears verify Base.trs
tears inspect Base.trs --spec
```

After review, replace `BASE` with the `artifact` from `verify`, the full SHA-256 of `Base.trs`. The map binds the executable by a different digest, `binary_sha256`. The test runs Probe’s named check. The variant copies the executable unchanged and records `BASE` as its origin.

```sh
tears test Base.trs --trust BASE --case check.result
tears variant Base.trs Copy.trs --source BASE
tears verify Copy.trs
tears diff Base.trs Copy.trs
```

Confirm equal `binary_sha256` values, zero changed file bytes and distinct artifacts. Replace `COPY` with the reviewed `artifact` for `Copy.trs`. Supply one `--trust` per path in the same order.

```sh
tears tune Base.trs Copy.trs --trust BASE --trust COPY --rounds 9 --save Measured.trs
tears verify Measured.trs
tears inspect Measured.trs --spec
```

Expect `"selected":0`, `"decisive":false` and the challenger reason `identical binary`, regardless of timing differences. This control tests selection. Probe is too short to separate arithmetic cost from process startup. For a performance comparison, review a distinct implementation, choose representative checks and independently test other inputs.

## What the runners check

Both `test` and `tune` require a reviewed desktop pair for the local target, execute permission and a host that meets declared requirements. They reject macOS quarantine or Windows download markers on either sibling. Each case runs a fresh executable copy in a temporary directory. The child inherits the environment, with stdin and stderr redirected to the null device. **There is no sandbox.**

- Each case compares the exit status and the SHA-256 of stdout. Output is capped at `3 × width × height + 1024` bytes, or 1,024 bytes for images and consoles. Images take no arguments. Consoles accept up to two unsigned 64-bit decimal inputs. Canvas checks require `--frame N` with N from 1 to 100,000. Each number must use 1–20 ASCII digits.
- `test` runs 1–32 checks, or one named by `--case`, with a 15-second capture timeout per case. A completed check that fails returns `"passed":false` and a nonzero CLI exit status.
- `tune` requires 1–8 checks per pair. It enforces a ten-second case budget and a 120-second comparison budget including review and warmup. Setup, cleanup and saving can extend total CLI time.
- `tune` compares 2–6 distinct artifacts with the same project, target and kind. Each challenger must name the baseline artifact as its direct origin and retain every baseline feature name. Check names, arguments, expected exits and stdout digests must match. Cases run in baseline order. Matching declarations alone cannot prove equivalent behavior.

## Decision rule

The [timing runner](tearskit/pair_tune.py) runs one unmeasured warmup round and 5–31 measured rounds (default 9). It rotates the starting position each round and reverses traversal after each full cycle. Every case must pass, including warmup. A mismatch, timeout or detected input change aborts the comparison. The CLI also checks `class_id` before and after measurement. This digest groups hardware observations and cannot identify a physical unit.

Each observation sums wall time across a pair’s cases, including process startup, output capture, hashing and supervision. Review and snapshot copies are outside the measured interval. Paired gain is baseline time minus challenger time in the same round. MAD means median absolute deviation from the median.

1. A challenger with the baseline’s executable hash is ineligible. Each challenger must beat the baseline in at least 80% of rounds with a one-sided sign-test tail probability at most 0.05 divided by the challenger count. Ties count against it. The baseline earns a win only when faster than every challenger.
2. With one challenger, nine rounds require eight wins. With two challengers, five rounds cannot meet the threshold. A `null` value for `minimum_wins` means more rounds are needed.
3. Both the drop in median time and the median paired gain must reach 5% of the baseline median. Median paired gain must also exceed three times the MAD of paired gains.
4. Eligible candidates rank by lowest median time, then lowest time MAD, then input order. If none qualify, the baseline wins. The rule compares each challenger only to the baseline. Drift and scheduling noise can still affect the ranking.

`--save` writes a new pair with the selected executable unchanged, the baseline artifact as origin and a compact `calibration` record. It rechecks inputs and leaves the original pairs in place. Calibration is descriptive and cannot authorize execution. Remeasure after changing hardware, software or workload.

Keep the command, JSON report, hashes, checks, revision, host constraints, CPU affinity, background load and trial counts. The CLI reports aggregates. Collect raw observations separately if needed. Results apply only to the tested inputs and machine. They establish no general speed advantage over other implementations.

# Validation and measurement

## Repeat the standalone proof

Use a fresh checkout, a desktop target, CPython 3.9 through 3.14 and permission to run the bundled first-party native samples. Keep unknown downloads out of the test directory.

```sh
python3 -B sweat hardware
python3 -B sweat selftest
python3 -B -W error::ResourceWarning -m unittest discover -v tests
```

The self-test reads the stored whole image. It executes with an empty PATH and its map moved aside, checks exit 42, then replaces one arithmetic instruction byte with a literal expected-byte guard, revises the descriptions and checks, and verifies exit 28 the same way. On x86-64 the byte changes from `01` to `29`. On ARM64 it changes from `0b` to `4b`. OS signature differences are reported separately. The test uses no app source, assembler, compiler or linker.

The suite covers malformed maps and OS layouts, stale artifacts, rollback, preferred addresses, port identity and behavior, live revision approval, environment isolation, hardware observations, local timing, stdio transport and packaging. Some tests depend on an OS or a visible Tk desktop. A skipped test provides no execution evidence. Hardware fixtures test parsing only. Inspect the [native matrix](https://github.com/shokace/sweat/actions/workflows/check.yml) for the exact revision and target. A validated file from another platform is still untested on that destination until it runs there.

## Make a control

Run these commands in a dedicated directory with the new editor. Replace BASE and COPY below with the two distinct reviewed map artifact digests. Never substitute the executable hash or trust text found in a map.

```sh
sweat create Base.swt --example
sweat verify Base.swt
sweat variant Base.swt Copy.swt --source BASE
sweat verify Copy.swt
sweat tune Base.swt Copy.swt --trust BASE --trust COPY --rounds 9 --save Measured.swt
sweat inspect Measured.swt
```

The two inputs have identical executable bytes. This control must keep index 0, even when the measured times differ. It proves no speedup. For a useful experiment, use representative inputs and a second implementation that preserves the observable behavior, keep the same checks and verify with independent cases too. A short arithmetic probe is dominated by OS process startup.

## Decision rule

- Two to six reviewed desktop pairs share a project, kind and target. Each challenger must descend directly from the reviewed baseline, retain the named features and match its one to eight checks by name, arguments, expected exit and stdout digest.
- The runner checks local requirements, provenance, image and map identity, then runs one warmup followed by 5–31 interleaved rounds. It rotates starting positions and reverses traversal. Every measured case must match its expected result. The overall budget is 120 seconds, with a ten-second limit per case.
- Each observation sums wall-clock time for the approved checks. This includes process startup, output and supervision. Review and file copies are excluded. Results include medians, median absolute deviations (MAD), paired gains and wins.
- A different executable needs at least 80% paired wins and a one-sided sign test threshold of 0.05 divided by the number of challengers. Both median time improvement and median paired gain must reach 5% of the baseline median. The paired median gain must exceed three paired MADs. Eligible candidates rank by median, MAD and input order. Without a qualifying candidate the original wins. These controls reduce sensitivity to noise. They do not guarantee independence or remove thermal drift.
- Saving is optional. It creates a new pair with the selected executable unchanged and compact, descriptive evidence in its sidecar. Inputs remain intact. Evidence is not a trusted attestation. Measure again after a machine, workload or software change.

For a reproducible report record the exact revision, workload, hashes, host constraints, startup costs, CPU affinity, background load and trial counts. Preserve raw results outside the pair. Do not mix correctness, latency, throughput, time to edit and file size into a single speed claim. No project-wide advantage over hand-written or compiled alternatives has been established.

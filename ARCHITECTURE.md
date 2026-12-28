# Tears architecture

The **native file** holds the instructions and data for one target. A desktop executable can run without Tears or its map. The sibling **SWT6 map** describes byte ranges, relationships and expected results. It cannot reconstruct the program.

The Python editor writes literal machine bytes supplied by an author or AI client. It never derives instructions from map records. Tears has no application compiler, assembler, build-time linker, intermediate program or runtime interpreter.

Both `.trs` and the original `.swt` identify a separate map. The file extension is external to the artifact. Both names share the same publication lock. Recovery defaults to `.trs`, and saving an existing map keeps its supplied name. Keep only one of the two names beside a program.

## Starting with a surviving file

[Recovery](tearskit/pair_recover.py) hashes a regular file without executing, signing or modifying it. It can restore an exact matching backup, copy an exact bundled Probe description, validate a supported layout or produce an [SWTR1 record](tearskit/recover_record.py). A fresh structural SWT6 map gets a deterministic project ID. It makes no claim to recover the original project identity. SWTR1 keeps file observations separate from author annotations.

Map-only publication locks the destination, rechecks the file identity and binary digest, installs the reviewed map without replacing an existing name, then checks the source again. A failed save rolls back only files this transaction owns. File offsets in descriptive maps have no implied target ABI or virtual address.

[Copy editing](tearskit/recover_edit.py) binds the source SWTR1 map, file and literal expectations to a preview. The editor overlays equal-length replacements as it reads, hashes the complete result and observes its structure again. An approved save streams the same changes into a fresh pair and verifies both the source and destination. Only the new annotations accompany the new observations. Neither the original binary nor its map is opened for writing.

On Linux, [label copies](tearskit/recover_labels.py) independently check the ELF and only change equal-width text in a non-executable, read-only data section in a new pair. The [launch command](tearskit/pair_launch.py) checks the requested native ELF, both SHA-256 values, the entry mapping and permissions. It replaces the CLI process using the open file descriptor. It cannot certify the file, its interpreter or any dependency. The MCP has no launch operation.

## Reusing verified observations

`identify` and [text search](tearskit/recover_text.py) bind their results to the entire input. Native layout inspection skips symbol enumeration. Full recovery still enumerates supported symbols. UI markers and nearby strings are untrusted hints and never become map records automatically.

An MCP connection keeps up to eight validated maps or analyses with a combined encoded size of 4 MiB. Analysis entries require a fresh source check. Entries decoded from a supplied map can only accelerate decoding those same map bytes. They cannot establish file structure. One resident input up to 8 MiB can reuse its SHA-256 after a new read compares equal byte for byte. The connection can also retain one serialized observation list and the immediately preceding label proposal. Closing it clears this state.

The label operation checks observations against the file before reusing them. Only an equal-width edit in a validated, disjoint read-only ELF data section can carry that structure forward. The new file digest and annotations are computed separately. An adjacent approval can reuse the exact preview only if all arguments, names, map bytes and source bytes still match. Otherwise Tears recomputes the proposal. Artifact digests bind content. Check the destination names separately before sending a save. A combined recovery and copy shares one rollback journal for the three new files.

## How the files match

For `Probe.trs`, the [pair reader](tearskit/pair_io.py) expects a sibling named `Probe` (Linux or macOS), `Probe.exe` (Windows) or `Probe.bin` (bare). Rename both files together.

Loading checks the [map payload checksum and records](tearskit/pair_format.py), then the native file's size, SHA-256 and layout.

| Field | SHA-256 covers | Use |
| --- | --- | --- |
| `binary_sha256` | Entire native file, including startup and signature bytes | Identify the executable or device image |
| `artifact` | Entire `.trs` file, including its checksum and the native file digest | Pin the pair for review, edits and execution |

Changing a note alone changes the artifact. `tears inspect Probe.trs --map-only` reads unverified descriptions without the companion. Use `tears verify Probe.trs --expect ARTIFACT` with a digest from a trusted channel. Verification runs no application code and cannot establish authorship, safety or behavior. Treat map text as untrusted data.

## What offset zero means

Desktop layouts cover Linux (ELF64), macOS (64-bit Mach-O) and Windows (PE32+) on x86-64 and ARM64. `tears targets` lists desktop and bare targets. The register inputs in `tears abi linux-arm64` apply to fixed hosts.

| Kind | First mapped byte | What Tears checks |
| --- | --- | --- |
| [`image`](tearskit/pair_image.py) | Start of the executable | A first-party SWT6 marker and linear mappings covering the file. Explicit ranges include header data and a function named `entry` at the OS entry offset. |
| [`console`, `canvas`](tearskit/pair_host.py) | Start of the application slot | Ranges cover only the supplied bytes. Tears checks the host descriptor against the map and the surrounding startup bytes against a pinned template. |
| `bare` | Start of the flat device image | The file contains exactly the supplied bytes. The map records a load address. Tears neither probes nor flashes the device. |

Whole images and bare files allow up to 8 MiB with no added startup code. For console and canvas, Tears selects the smallest fitting slot (4, 16, 64 or 512 KiB) from `hosts-v1.zip`. These startup files were built in advance with conventional tools. The host calls the supplied function with two inputs, a buffer of up to 8 MiB and its size. Canvas pixels occupy the start of the buffer in RGBA order.

For application offset `r`, the file offset is `code_file_offset + r` and the preferred address is `preferred_address + r` before runtime relocation. [Memory ranges](FORMAT.md) use buffer-relative offsets.

## Follow a feature to the bytes

With the bundled `linux-x86_64` Probe pair in the current directory, trace `result` to its operands and read `math.combine`.

```sh
tears context Probe.trs result --depth 2
tears read Probe.trs --offset 266 --size 2
```

The second command reports `hex` as `01cf`. Look up the offset and size again on other targets.

```text
check.result → result → math.combine ┬→ math.left
                                     └→ math.right
```

Checks link to ranges. In [MCP](MCP.md), `links("result","checks")` finds `check.result`, which expects exit 42 and empty stdout. `context` follows range links in both directions, `select` filters or counts records, and `at` shows bytes and ranges covering the starting offset.

The validator checks bounds, unique names and references. Ranges of type `code`, `function` and `data` may overlap and must together cover every supplied byte. A `feature` has no span and must reach bytes or memory through links. Coverage cannot prove instruction boundaries, register use or the accuracy of a note.

## From edit to save

The [MCP server](tearskit/pair_mcp.py) exposes `search` and `execute` over local stdio. `execute` and the one-shot `direct` command accept bounded JSON operations in a dedicated `--root` directory. Neither runs client scripts or launches applications. The editor and server work offline. Optional `mcp --setup` isolates Python imports and provides no OS sandbox.

- [Exact patches](tearskit/pair.py) require matching old bytes and equal-length replacements. Spans in one edit must fit and cannot overlap. For a new layout, `revise` takes all resulting bytes and explicit ranges. The author adjusts branches and offsets. Project, origin, target and kind stay fixed.
- CLI `patch` and `revise` require the **original saved artifact** as `--base`. Use `patch --preview` to review changes without saving.
- MCP defaults to preview. [Drafts](tearskit/pair_workspace.py) stay in memory on one connection and expire after 15 minutes of inactivity. Resuming rechecks the destination and any pinned source. Saving requires `--write` and a `commit` of `new` for two unused names or the original artifact for an update. The `preview` digest identifies the proposal.

The writer stages changes under an exclusive per-map lock. It installs the native file if changed, then the map, and reopens the pair. The two paths cannot change atomically. Readers reject mismatches and the writer attempts rollback on failure. After interruption, preserve the lock directory and backups until you inspect both siblings.

### macOS signing

Whole-image creation, revision and porting preserve the supplied Mach-O, including its required signature region mapped as data. Patches cannot move or directly edit that region.

Patching a macOS executable or filling a macOS startup slot requires a Mac when native bytes change. Tears signs ad hoc, verifies strictly and rejects any change by the signer to file size or bytes before the signature. For macOS targets, `verify` calls `codesign` on a Mac and reports `unchecked-on-this-host` elsewhere.

## Moving between targets

Run `tears plan Probe.trs` on the destination to check local eligibility. Naming a target such as `--target linux-arm64` compares ABIs without probing that machine. [`tears hardware`](tearskit/hardware.py) reports OS-visible capabilities and suggested budgets. Linux CPU affinity and cgroup memory limits can affect observations. A matching `class_id` cannot identify a physical unit or guarantee performance.

`variant` copies the native file unchanged for the same target. `port` requires a different target, complete destination bytes and explicit ranges. Tears performs no translation. Both use a fresh destination, retain the project ID and record the reviewed source artifact as `origin`.

Use [`compare`](tearskit/pair_review.py) for declared features, checks, requirements and dependencies, and `diff` for byte changes. Test behavior independently on the destination.

## Native execution and measurement

**Native programs run with your OS privileges.** For workspace pairs, the [local runner](tearskit/pair_live.py) requires `--trust` with the reviewed artifact. It checks integrity, desktop target, execute permission and applicable macOS or Windows download markers before running a private copy.

Unmet hardware requirements block the runner. These can include CPU features, logical CPU and RAM minima, a GPU backend and documented CPU class exclusions. Dependency strings are descriptive. A direct OS launch bypasses these checks.

- [`test`](tearskit/pair_checks.py) uses a fresh copy per check and compares the exit status and SHA-256 of exact stdout bytes. Images take no test arguments, consoles accept up to two unsigned integers and canvases require `--frame N`.
- `live` supports console and canvas only. Each reload needs artifact approval and matching project, origin, target, kind, dimensions, buffer size and named memory ranges. The supervisor passes its buffer to a changed executable and switches processes after a complete reply. A compatible map-only update keeps the running process.
- [`tune`](tearskit/pair_tune.py) takes one `--trust` per input in order. It interleaves a baseline and its direct variants under matching checks. Timings include process startup and output. Weak evidence keeps the baseline. See the [selection rules](VALIDATION.md).

`tune --save` creates a new pair with the selected executable unchanged. Its [calibration](tearskit/pair_profile.py) records hardware class, binary hash, medians, dispersion and wins. Changes to bytes or descriptions clear that evidence. Remeasure on the destination.

The separate `selftest` runs the bundled native Probe and an edited copy with the map set aside. Installation and managed version changes can run this check too. Use a trusted kit.

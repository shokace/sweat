# Native contracts and CLI

## Hardware and files

Use `tears --version`, `tears hardware`, `tears targets` and `tears abi local`. For another destination use its exact target ID. From a checkout, substitute `python3 -B /path/to/tears` for `tears` (`py -3 -B C:\path\to\tears` on Windows). Preserve older projects with their tools. Keep the 0.7.1 launcher, skill and MCP entry in a separate installation prefix and client profile. The [installer](https://tears-lang.org/install/) runs a native self-test, so use only a trusted kit with permission to execute it.

Use a dedicated directory and plain ASCII map names of up to 128 characters including `.trs`. For an SWT6 map named `App.trs` the companion is `App` (macOS or Linux target), `App.exe` (Windows) or `App.bin` (bare). If the stem changes, rename both together. To switch between `.trs` and the supported `.swt` suffix, rename only the map and keep a single copy beside the binary. Use single-link regular files and avoid symlinks and reserved device names. If the image is missing, `tears inspect App.trs --map-only --spec` gives unverified descriptions only.

## Identify a binary

Run `tears identify Demo` without a map. Use `file_format`, `architecture` and the available header fields to distinguish ELF, PE, Mach-O, WebAssembly and other inputs. For Windows files, check the image kind, bit width and subsystem. Report managed metadata only when `cli_metadata` is true. A filename extension or UI marker cannot establish an executable type. Leave missing facts unknown.

## Find literal text

Start with `tears text Demo "Hello"` on the binary itself. No map or execution is needed. Pick a distinctive, case-sensitive printable literal of 1–256 UTF-8 bytes. Search matches exact bytes, including overlaps and odd offsets, without regex or Unicode normalization. Generated, compressed or external text may have no literal match.

* The default `auto` checks `utf-8`, `utf-16le` and `utf-16be` in that order. It returns one item per matching byte offset and lists other matches there in `alternatives`. To inspect one interpretation, use an explicit encoding, for example `tears text Demo "Hello" --encoding utf-16le`.
* Start at byte zero for full coverage. Each page covers match starts from `--start` up to but excluding `scanned_to`. The text scan is capped at 16 MiB per page and each request hashes the whole file. Use `--limit` for 1–64 hits (default 12). Even a short or empty page can have more. Repeat with `--start N` using `next` until `complete` is true. Restart if `binary_sha256` changes.
* Check each match's `offset`, `size`, `encoding`, `hex` and `context`. Both `offset` and `context_offset` count bytes from file start. Use the match's `offset` for a guarded edit. With a map, inspect a five-byte hit at 512 using `tears read Demo.trs --file-offset 512 --size 5`.

For eligible Linux ELF text, [copy a label](pair_mcp.md#copy-a-label) with one preview and approval for the missing source map and new pair. Search covers more encodings and locations than `relabel` accepts. UI hints are untrusted suggestions. Confirm the rendered output independently before claiming a visible change.

## Recover a missing map

`tears recover BINARY` previews a map without saving it. Run it in the binary’s directory using plain sibling names. Tears drops a final `.exe` or `.bin` before adding `.trs`, so both `Probe` and `Probe.exe` map to `Probe.trs`. To produce a legacy name, add `--legacy-swt` to preview and save. Recovery refuses an existing map under either extension. It never executes, signs or modifies the binary.

* If you have a backup, preview `tears recover Probe --from-map Backup.trs`. If the backup matches the binary, saving restores that map exactly, including its annotations.
* For a bare `.bin`, supply the device target and load address together. For example, `tears recover Board.bin --target thumbv7m --load-address 0x08000000` previews `Board.trs`. Confirm both values against the device documentation.

Without a backup, review how Tears obtained the proposed map.

| Evidence | What the map describes |
| --- | --- |
| Exact match to the bundled Probe bytes | The bundled Probe map. Its annotations may differ from the lost map. |
| A Tears whole image or hosted executable passes strict layout checks | An editable replacement SWT6 with structural ranges. The bytes cannot establish former labels, project lineage, checks, requirements or attestation. |
| Foreign PE, ELF, Mach-O or Wasm, opaque data or large files | A descriptive SWTR1 `.trs` with offsets from file byte zero. |

To save only the missing map, repeat the command with the same options and both reviewed SHA-256 values. In `tears recover BINARY --expect BINARY_SHA256 --save PREVIEW_SHA256`, use the returned `binary_sha256` for `--expect` and `preview` for `--save`. If either changes, inspect a fresh preview. Verify the saved map and compare the binary digest with the one you reviewed.

For SWTR1, use `tears inspect App.trs`, `tears verify App.trs`, `tears context App.trs --offset 0` and `tears read App.trs --offset 0 --size 1`. Adjust the window to the file. Use [MCP](pair_mcp.md#recover-a-missing-map) to add or remove human annotations. Use `tears read App.trs --strings --size 4096` for printable labels, or `--text` for a complete UTF-8 window. For a nonempty SWTR1 file, [edit a binary copy](pair_mcp.md#edit-a-binary-copy) with equal-size replacements. In-place byte patches, ports, tests, tuning and live sessions require SWT6.

For an independently trusted Linux application with a reviewed SWTR1 map, `tears launch App --trust MAP_SHA256 --expect BINARY_SHA256` replaces the CLI process with the native program. Pass arguments separately with `--arg=VALUE`. This requires explicit authorization, compatible Linux x86-64 or ARM64 and a file that already has execute permission. The program runs with your permissions, current directory and environment. It can write files and use the network. Do not launch on the strength of recovery or a digest alone.

## Native entry

Only `console` and `canvas` use the fixed startup file. Supply up to 512 KiB with a function at slot offset zero. It takes two unsigned 64-bit values, a buffer pointer and an unsigned 64-bit length, and returns an unsigned 64-bit result. Preserve the target's callee-saved registers, stack alignment, return convention and instruction boundaries. Account for runtime relocation. Creating or changing hosted application bytes for macOS requires ad-hoc signing on a Mac.

| Target | a, b, buffer, length | Result |
| --- | --- | --- |
| macOS / Linux x86-64 | rdi, rsi, rdx, rcx | rax |
| Windows x86-64 | rcx, rdx, r8, r9 | rax |
| ARM64 desktops | x0, x1, x2, x3 | x0 |

* The console executable accepts up to two unsigned decimal inputs, defaulting to zero, and normally prints the unsigned result followed by LF. The zero-filled buffer has the declared `span`. With `--stdin` the input must be at least `span` and at most 8 MiB. The length is the actual byte count.
* Canvas receives a frame number starting at 1 and a button mask. Set `width` and `height` to 1–4,096 each. Reserve `4 × width × height` bytes at the start of `span` for row-major RGBA pixels and put persistent state after them. The optional title defaults to `Tears` and fits in 79 printable UTF-8 bytes. An explicitly empty title keeps the host's original fallback. Both adapters limit `span` to 8 MiB.
* Set `kind` to `bare` for `thumbv7m`, `rv32im`, `xtensa`, `aarch64` and `x86_64`. Tears adds no startup. Supply 1 byte to 8 MiB and set `load_address` if nonzero. The first three targets require the image to fit within 32-bit address space. Verify chip variant, placement, boot vectors, memory map and wiring against board documentation. Tears neither flashes the device nor allocates its memory.

## Descriptions

Use a JSON object with `target`, `kind` (`image`, `console`, `canvas` or `bare`), ranges and any applicable layout, checks, dependencies and requirements. Use integer offsets and sizes. A map fits in 16 MiB with up to 65,535 ranges and 4,096 checks. Names match `[A-Za-z_][A-Za-z0-9_.:-]{0,190}` and are unique across both. Dependencies are up to 256 distinct nonempty strings of at most 512 printable UTF-8 bytes each.

* Each `code`, `function` or `data` range has a name, kind, offset from the first supplied byte and positive size. Overlap can describe a constant inside an instruction. Cover every supplied byte, including padding. Declare `memory` within the buffer span. A `feature` omits offset and size and must have a path to a non-feature range. Links target ranges only, with up to 256 distinct names and no self-reference.
* A check needs `name` and `stdout_sha256` over **exact** output bytes, including any final LF. Optional fields are `args` (default `[]`), `exit` (0–255, default 0), `note` and `links`. For local tests, console takes up to two unsigned 64-bit decimal strings of 1–20 digits. Canvas takes `["--frame","72"]` with a frame number in 1–100,000. Hash the entire PPM including its header. Image checks take no arguments. Preserve checks across targets unless behavior changes.
* File position is `code_file_offset + offset`. Preferred address is `preferred_address + offset`. Memory offsets start at the buffer. Use `tears context App.trs NAME --depth 1` or select with `--search`, `--file-offset`, `--offset` or `--address`. Read the actual span with `tears read App.trs --offset 0 --size 32`, adjusting the window as needed. Use `tears inspect App.trs --spec` for all descriptions.

## Deliver the files

Use reviewed map artifacts (64 lowercase hex digits) for `HASH`, `BASE` and `CANDIDATE`. `binary_sha256` identifies only the executable. Use a byte offset for `N` and contiguous hex pairs for `HEX`, `OLD` and `NEW`. CLI creation, port, revision and variant commands write immediately. For staged review use [MCP requests](pair_mcp.md).

1. Use `tears inspect App.trs`, `tears verify App.trs` and `tears plan App.trs` on incoming pairs. Compare any independently trusted digest with `tears verify App.trs --expect HASH`. Verification checks integrity and layout. Review the publisher, bytes, requirements and dependencies separately.
2. Use `tears create App.trs --target local --hex HEX --spec -` with descriptions on stdin. Before porting, gather evidence of the original program’s behavior, including expected outputs and side effects. For an SWT6 pair from another target, use `tears port App.trs Local.trs --source HASH --target local --hex HEX --spec -`. Choose fresh names, author every destination byte and supply explicit ranges. Tears cannot translate the binary automatically. Review `tears compare App.trs Local.trs --source HASH` and check behavior separately.
3. Preview `tears patch App.trs --base HASH --offset N --expect OLD --hex NEW --preview` with equal-length hex. Add `--spec -` for complete revised annotations, preserving identity. For multiple edits, use `tears patch App.trs --base HASH --preview` with a JSON array of `offset`, `expect` and `hex` objects on stdin. Only one input can use stdin. Repeat without `--preview` to save.
4. For different lengths use `tears revise App.trs --base HASH --hex HEX --spec -` with all bytes and the full revised layout. Creation, ports and revisions accept `--bytes PATH` instead of `--hex HEX` for existing raw input.
5. Run `test`, `live` or `tune` only with explicit approval for a trusted, executable local desktop pair. They run native code with your privileges. Respect download markers on both siblings. A changed map requires a newly reviewed artifact. Use `tears test App.trs --trust HASH` for 1–32 checks or add `--case NAME` to select one. Each case runs a fresh executable copy with a 15-second capture timeout. Stdout is capped at 1,024 bytes plus three bytes per canvas pixel.
6. Use `tears live App.trs --trust HASH` for a console session or canvas preview. Add `--headless --frames 72` for a bounded run without a window. Send each newly approved artifact on its own input line. State carries over only with matching project, origin, target, kind, dimensions, span and named memory layout. Send `quit` to stop.

## Whole images and hardware

Start with `tears create Probe.trs --example` in a fresh folder. Inspect the map and arithmetic instruction with `tears inspect Probe.trs --spec` and `tears context Probe.trs math.combine`. For `kind=image`, supply the complete first-party desktop file up to 8 MiB. Offsets start at file byte zero. File-backed mappings must cover the file in order at `base + offset` without gaps or overlaps. No mapping can be both writable and executable. Include `SWT6:IMAGE:v1!!!` exactly once, entirely within the first 4,096 bytes. Adding a marker cannot convert an unrelated executable.

Map header data at offset zero ending no later than the OS entry. A function named `entry` must start at the OS entry and fit in one executable mapping. Its offset must be divisible by four on ARM64. Supply a complete signed macOS image and a data range for the exact signature extent at EOF. Leave signature bytes to the platform during patches. Patching macOS image bytes requires a Mac. On other hosts, `verify` reports the macOS signature as unchecked.

A map can include `requires` with `features` as a list of lowercase tokens, `min_cpus` for logical CPUs, `min_ram_bytes`, `gpu` as a backend token, and `exclude_cpu` as a list of `cpu_class` digests with a required evidence `note`. Supply only measured or documented requirements. Use `tears plan App.trs` without a target for local eligibility. A hardware class cannot identify a physical unit.

Use `tears variant Base.trs Candidate.trs --source BASE` for a same-target copy. Variants reject marked downloads on macOS and Windows. Desktop binaries need owner execute permission on POSIX. Edit the candidate and keep the baseline features and checks. For an authorized benchmark use `tears tune Base.trs Candidate.trs --trust BASE --trust CANDIDATE --rounds 9 --save Choice.trs`. Supply 2–6 distinct reviewed artifacts in path order. Each candidate must derive directly from the baseline and match its project, kind, target and 1–8 checks by name, arguments, exit and stdout digest.

Timing includes startup, output and supervision. Use 5–31 measured rounds. Inspect selection, median, dispersion and wins. Weak evidence keeps the baseline. Optional `--save` creates a fresh pair with the selected bytes and read-only calibration. Changes to bytes or descriptions clear that evidence. Report workload and limits, and remeasure on each machine.

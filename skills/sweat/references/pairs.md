# Native contracts and CLI

## Hardware and files

Use `sweat --version`, `sweat hardware`, `sweat targets` and `sweat abi local`. For another destination use its exact target ID. If the installed command predates 0.8, use a fresh kit from [the installer](https://sweat-lang.org/install/) or a separate prefix. Keep older tools for older projects.

Work in a dedicated directory with one simple ASCII basename per pair. For `App.swt`, its executable is `App` (macOS or Linux), `App.exe` (Windows) or `App.bin` (bare). Name both siblings together. They must be regular files without extra hard links. Never substitute arbitrary executables for the supported startup layout. Use `sweat inspect App.swt --map-only` for unverified metadata if the image is missing.

## Native entry

The desktop startup calls the supplied machine instructions with four unsigned 64-bit arguments. Preserve the target's callee-saved registers, stack alignment, return convention and instruction boundaries. Avoid depending on the preferred image base at runtime. The binary may be relocated.

| Target | a, b, buffer, length | Result |
| --- | --- | --- |
| macOS / Linux x86-64 | rdi, rsi, rdx, rcx | rax |
| Windows x86-64 | rcx, rdx, r8, r9 | rax |
| ARM64 desktops | x0, x1, x2, x3 | x0 |

* Console accepts up to two unsigned decimal inputs and prints its unsigned result followed by LF. The zero-filled buffer has the declared span. With `--stdin` it receives up to 8 MiB of input and length is the actual byte count, at least span. Inspect the host contract before depending on other switches.
* Canvas uses frame number and button mask. The buffer starts with width × height × 4 bytes of row-major RGBA pixels. Allocate any persistent state after them in span. Desktop images have up to 512 KiB of supplied bytes and up to 8 MiB of memory. macOS placement uses local ad-hoc signing on a Mac.
* A bare `thumbv7m`, `rv32im`, `xtensa`, `aarch64` or `x86_64` image has no added entry point. Supply at most 8 MiB. Verify the chip variant, load address, vector/boot requirements, memory map and board wiring from the right documentation. The kit writes files only. A map does not flash, allocate memory or establish hardware compatibility.

## Descriptions

Supply a data object with target, kind (`image`, `console`, `canvas` or `bare`), span, optional canvas width, height and title, optional bare load_address, dependencies as an array of strings, ranges and checks. Use whole numbers. Keep project identity on edits. Names must be unique ASCII identifiers with letters, digits, dot, colon, underscore or hyphen, starting with a letter or underscore.

* Each `code`, `function` or `data` range has name, kind, offset from the first supplied byte and positive size. Overlap is useful for a constant inside an instruction inside a routine. Declare `memory` relative to the application buffer. A `feature` has links to named regions and no offset or size. Add concise notes. Cover every supplied byte, including padding.
* A check has a unique name, args as strings, expected exit (default 0), stdout_sha256 over the **exact** output and optional links to named ranges. For local console checks use up to two unsigned decimal strings. For canvas use `["--frame","72"]` and hash the full emitted PPM. Preserve behavioral checks across targets unless the specification changes.
* Use file position = code_file_offset + offset. Preferred address = preferred_address + offset. Memory offsets are a separate address space. Use `sweat context App.swt NAME --depth 1` or select with `--search`, `--file-offset`, `--offset` or `--address`. Use `sweat read App.swt --offset 0 --size 32` before editing. Inspect `sweat inspect App.swt --spec` for all descriptions.

## Deliver the files

1. Read `sweat inspect App.swt` and `sweat plan App.swt` on an incoming pair. Pin the reviewed map artifact and compare with any independently trusted digest using `sweat verify App.swt --expect HASH`. The two siblings must match even when no expected digest was supplied.
2. Use `sweat create App.swt --target local --hex HEX --spec -` with descriptions on stdin. For a new target use `sweat port App.swt Local.swt --source HASH --target local --hex HEX --spec -`. Supply every destination byte and the new layout. Review `sweat compare App.swt Local.swt --source HASH`. Matching names do not prove behavior.
3. For an edit preview use `sweat patch App.swt --base HASH --offset N --expect OLD --hex NEW --preview`. For a multi-edit supply a list of offset, expect and hex objects on stdin. Save the reviewed change by omitting `--preview`. For different lengths use `sweat revise App.swt --base HASH --hex HEX --spec -`. The CLI accepts `--bytes PATH` for a raw input instead of hex. Avoid persisting intermediate application descriptions.
4. For authorized execution of a reviewed local pair use `sweat test App.swt --trust HASH` or select one `--case NAME`. A changed map requires a new reviewed hash. Use `sweat live App.swt --trust HASH` for an approved local canvas. Send each reviewed replacement's artifact as its own input line to retain compatible buffer state. `--headless --frames 72` allows a bounded preview. This is native execution with user privileges.

## Whole images and hardware

Start with `sweat create Probe.swt --example` in a fresh folder. Inspect the complete native file with `sweat inspect Probe.swt --spec` and `sweat context Probe.swt math.combine`. For `kind=image` the bytes already include **every** OS header, segment and entry. Offsets start at the first file byte. Supply an explicit data range for the header, a function named `entry` at the declared OS entry, and data for the exact macOS signature extent. The supported linear layouts require the marker `SWT6:IMAGE:v1!!!` once within the first 4,096 bytes. Preserve it. Do not convert an unrelated executable by adding a marker. Image checks take no arguments. Only the optional console and canvas adapters use the four-register contract above.

A map can include `requires` with `features` as lowercase tokens, `min_cpus`, `min_ram_bytes`, `gpu` as a backend token, and `exclude_cpu` as a list of CPU class digests with an evidence `note`. Supply only measured or documented requirements. Use `plan` without a target for local eligibility. Review hardware uncertainty and OS provenance before any execution.

For a matching target use `sweat variant Base.swt Candidate.swt --source BASE`. Edit the candidate, preserve the checks and review both artifacts. With explicit local execution approval use `sweat tune Base.swt Candidate.swt --trust BASE --trust CANDIDATE --rounds 9 --save Choice.swt` with actual digests. The inputs remain intact. Inspect selection, median, dispersion and wins. Keep the baseline on weak evidence. Report workload and limits. Calibration is read-only and expires on edits. Repeat measurements on a different physical machine, even if its reported class matches.

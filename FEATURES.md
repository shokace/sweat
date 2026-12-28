# Tears capabilities and limits

Start with a binary and [recover its map](#recover-a-missing-map), or try the [Probe walkthrough](README.md). Prefix CLI commands with `tears` and replace uppercase placeholders. Keep each `.trs` map beside its native file. Both must be regular files without extra hard links.

For `HASH`, use the reviewed **`artifact`** from `verify` or `inspect`. This is the SHA-256 of the entire map. The map stores the native file's separate `binary_sha256`.

Tears accepts both `.trs` and `.swt` for separate SWT6 and SWTR1 maps. Use `.trs` for new projects. To recover a missing map for an older two-file editor, include `--legacy-swt` in both preview and save. Recovery refuses an existing map under either name.

## Pick a target

`hardware` reports local capabilities. `targets` lists supported layouts. Check calling conventions and limits with `abi local` or, for example, `abi linux-arm64`. Register inputs and results apply to console and canvas functions. Whole images use the OS entry point in the header.

| Destination | Target IDs | Companion for `App.trs` |
| --- | --- | --- |
| Linux · ELF64 | `linux-x86_64`, `linux-arm64` | `App` |
| macOS · Mach-O | `macos-x86_64`, `macos-arm64` | `App` |
| Windows · PE32+ | `windows-x86_64`, `windows-arm64` | `App.exe` |
| Bare · flat bytes | `thumbv7m`, `rv32im`, `xtensa`, `aarch64`, `x86_64` | `App.bin` |

Run `plan App.trs` on the destination to check the target and declared hardware requirements. `plan App.trs --target linux-arm64` compares contracts without probing that machine. Check dependencies separately. A profile cannot identify a physical unit or manufacturing lot, detect hidden defects or establish performance.

## Choose what to supply

`create App.trs --example` copies the local desktop Probe. Add `--target ID` for another desktop.

For your own bytes use `create App.trs --bytes FILE --spec -` with JSON map fields on stdin. You can replace `--bytes FILE` with `--hex HEX`. The CLI defaults to the local target and infers `console` for desktops or `bare` for devices. Set `kind` explicitly for an image or canvas.

| Kind | Supplied bytes and limits |
| --- | --- |
| `image` | Complete first-party desktop file up to 8 MiB. Requires the SWT6 image marker, a linear file-backed layout and explicit whole-file ranges including header data and a function named `entry` at the OS entry. |
| `console` | Native function in a fixed startup file. Tears selects the smallest fitting slot of 4, 16, 64 or 512 KiB. Buffer `span` up to 8 MiB. |
| `canvas` | Same slot and buffer limits. Each dimension (`width`, `height`) is 1–4,096. The first `4 × width × height` bytes of `span` hold RGBA pixels. |
| `bare` | Up to 8 MiB exactly as supplied. Verify `load_address`, vectors, peripherals and wiring for the board. No added bootloader, board probing, device access or flashing. |

[Map ranges](FORMAT.md) must cover every supplied byte. The 16 MiB map limit allows up to 65,535 ranges and 4,096 checks. Review the author's explanations independently.

For macOS whole images, supply the signed file and map its signature as data. Placing a macOS host function or patching macOS executable bytes requires a Mac for signing. Elsewhere `verify` reports `unchecked-on-this-host` for the Mac signature.

## Inspect a file before recovery

`tears identify App.exe` reads the file directly. It checks headers independently of the filename. An unknown input still gets an exact byte count and SHA-256. Missing fields indicate unavailable evidence.

| Format | Evidence available from supported layouts |
| --- | --- |
| ELF | Declared type, bit width, byte order, architecture and file-backed entry where known. Both shared libraries and position-independent executables can use ET_DYN. |
| Windows PE | Executable, DLL or other image, bit width, machine, subsystem name and number. `cli_metadata` reports a recognized managed metadata layout. A recognized NSIS overlay describes the installer container. |
| Mach-O | Image kind, bit width and CPU. Universal files report slice identities individually and have no single entry. |
| WebAssembly, scripts and other bytes | Recognized module structure or interpreter declaration where available. A filename alone cannot establish a runtime or bare target. |

`tears text App.exe "Hello"` returns [literal matches](MCP.md#find-text-before-mapping) with file offsets and exact hex. Set `--encoding utf-16le` to restrict the search. Pass each `next` to `--start` until `complete` is true. On every page compare the SHA-256 with the first result. The scanner can find overlapping spans. A program can also construct, translate or decompress text at runtime.

UI evidence includes matched bytes and offsets for recognizable module or symbol names in the first 64 KiB of files up to 8 MiB, or the first 4 KiB of larger files. A match can be incidental. Absence of a marker says nothing about the rest of the file. A markup or toolkit hint never authorizes a change.

## Recover a missing map

`tears recover App` previews a missing `App.trs`. Add `--from-map Backup.trs` for an exact matching backup. Supply `--target DEVICE --load-address ADDRESS` together for a bare `.bin` with a known ABI. Without that information the bytes can still be described as data. Repeat the same preview with `--expect BINARY_SHA256 --save PREVIEW_SHA256` to save only the new map.

A bundled Probe match recovers its bundled description. A supported whole image or console or canvas layout gets a replacement SWT6 map. The original annotations, project history and checks may be absent. Foreign files get an [SWTR1 map](FORMAT.md#descriptive-recovery-maps) with file-relative observations. Available metadata varies by format and by file. Inspect with `inspect`, `verify`, `context` and `read`. `--strings` scans the selected window for printable ASCII and UTF-16LE labels, and `--text` decodes a complete UTF-8 window.

Use MCP `map` to annotate an SWTR1 file. Use [`patch_copy`](MCP.md#edit-a-binary-copy) to edit a new copy without source code. Review the old and new bytes. Each range must keep its size, up to 4,096 bytes per range and 32,768 bytes across 1–16 ranges. On Linux the standalone [relabel operation](MCP.md#copy-a-display-label) can make a separate ELF copy with equal-width text changes. In-place byte editing, ports, tests, live sessions and tuning require SWT6. Recovery never grants execution permission.

## Inspect and edit without launching the app

| Command | What to check |
| --- | --- |
| `inspect App.trs --spec` | Read all map fields. `inspect App.trs --map-only` reads unverified metadata even without the companion. |
| `verify App.trs --expect HASH` | Compare with an independently trusted artifact when available. Verification covers integrity and layout. |
| `context App.trs NAME --depth 1` | Follow declared links and consumers to depth 0–4. MCP `find`, `select` and `at` locate ranges. Use `links` to page through references and associated checks. |
| `read App.trs --offset 0 --size 32` | Request 1–4,096 bytes. Offset zero is the first supplied byte. Alternatives are `--file-offset` and a preferred `--address` before relocation. |
| `patch App.trs --base HASH --offset N --expect OLD --hex NEW --preview` | Supply exact old and new hex of equal length. Batched spans must be disjoint. Check instruction boundaries and references. Use `--spec` for a complete revised description. Omitting `--preview` saves the patch. |
| `revise App.trs --base HASH --bytes FILE --spec -` | Replace all bytes and supply explicit ranges. Project, origin, target and kind stay fixed. For a canvas, repeat `width`, `height` and `span`. Omitted optional fields reset to defaults. Adjust branches and addresses yourself. |
| `variant App.trs Copy.trs --source HASH` | Start a new same-target pair with identical native bytes. Its map records the source artifact. |
| `port App.trs Port.trs --source HASH --bytes FILE --spec -` | Supply a different target, complete destination bytes and explicit ranges. Both variants and ports require fresh names and retain the project ID. |
| `diff App.trs Copy.trs` | Review changed byte spans and whether the descriptions differ. |
| `compare App.trs Port.trs --source HASH` | Review origin, features, requirements, checks and dependencies. Test behavior separately on the destination. |

Platform APIs, networking, GPU pipelines and new targets require their own implementations. Tears includes no general UI library, driver generator, system emulator or automatic translator for arbitrary apps.

## Run only trusted local code

**These commands run native software with your privileges.** Review both files first. On Linux, `tears launch App --trust MAP_SHA256 --expect BINARY_SHA256` explicitly runs a trusted, native x86-64 or ARM64 ELF described by SWTR1. Supply each argument with `--arg=VALUE`. The program inherits your environment, access and working directory. This is an ordinary process launch with no sandbox or test harness.

For the SWT6 commands below, Tears checks the local desktop target, declared hardware requirements, execute permission and exact artifact. It rejects macOS quarantine or Windows download markers on either file. A direct OS launch bypasses these checks.

- `test App.trs --trust HASH` compares exit status and stdout SHA-256 for 1–32 checks. Select one with `--case NAME`. Image checks take no arguments, console checks take up to two unsigned 64-bit decimal inputs and canvas checks take `--frame N` with N from 1 to 100,000.
- `live App.trs --trust HASH` supports console and canvas. A visible canvas needs Tk and a desktop. Use `--headless --frames 60` for a bounded run. Enter each reviewed replacement artifact on its own line or type `quit`. Changed native bytes run in a new process with compatible buffer state. Incompatible layouts require a restart.
- `tune App.trs Copy.trs --trust HASH --trust COPY_HASH` compares a baseline with 1–5 direct variants. Supply one artifact per path in order. Retain the baseline feature names and match its 1–8 checks by name, arguments and expectations. Tears checks every trial over one warmup and 5–31 interleaved measured rounds, including process startup. Weak evidence selects the baseline. Optional `--save Choice.trs` creates a new pair with [measurement evidence](VALIDATION.md).

## Automate and maintain

`mcp --root DIR --config` prints a configuration for **search** and **execute** in an existing dedicated folder. For optional Python import isolation, run `mcp --setup` separately first. Regenerate settings and reconnect when changing environments. Preview changes with `edit` and `map`. Saves require `--write`. Use the preview digest for `recover` and `relabel`, `new` for ordinary creation and the previous artifact for edits.

`direct --root DIR --file App.trs` reads one operations array from stdin. Its save flags are `--write --commit new` or `--write --commit HASH`. Neither interface launches the app. See the [MCP guide](MCP.md) for batch limits and draft handling.

`update --check` contacts the release site. Only a managed install can apply a newer release with `update --expect ARCHIVE_SHA256` or switch back with `update --rollback` when an intact, compatible previous kit exists. Both actions run a native self-test before switching. After a source reinstall, regenerate the MCP configuration and reconnect. [Release guide](RELEASE.md)

Keep SWT4 and SWT5 projects with the [0.7.1 kit](https://github.com/shokace/tears/tree/95feb0f5c3187669dbdd5efb3b93c105c9a9bc3a) in a separate directory. The SWT6 editor cannot open or migrate those single-file projects.

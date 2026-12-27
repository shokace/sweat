# Sweat 0.8 capabilities and limits

Start with the [Probe walkthrough](README.md). Prefix CLI commands with `sweat` and replace uppercase placeholders. Keep each `.swt` map beside its native file. Both must be regular files without extra hard links.

For `HASH`, use the reviewed **`artifact`** from `verify` or `inspect`. This is the SHA-256 of the entire map. The map stores the native file's separate `binary_sha256`.

## Pick a target

`hardware` reports local capabilities. `targets` lists supported layouts. Check calling conventions and limits with `abi local` or, for example, `abi linux-arm64`. Register inputs and results apply to console and canvas functions. Whole images use the OS entry point in the header.

| Destination | Target IDs | Companion for `App.swt` |
| --- | --- | --- |
| Linux · ELF64 | `linux-x86_64`, `linux-arm64` | `App` |
| macOS · Mach-O | `macos-x86_64`, `macos-arm64` | `App` |
| Windows · PE32+ | `windows-x86_64`, `windows-arm64` | `App.exe` |
| Bare · flat bytes | `thumbv7m`, `rv32im`, `xtensa`, `aarch64`, `x86_64` | `App.bin` |

Run `plan App.swt` on the destination to check the target and declared hardware requirements. `plan App.swt --target linux-arm64` compares contracts without probing that machine. Check dependencies separately. A profile cannot identify a physical unit or manufacturing lot, detect hidden defects or establish performance.

## Choose what to supply

`create App.swt --example` copies the local desktop Probe. Add `--target ID` for another desktop.

For your own bytes use `create App.swt --bytes FILE --spec -` with JSON map fields on stdin. You can replace `--bytes FILE` with `--hex HEX`. The CLI defaults to the local target and infers `console` for desktops or `bare` for devices. Set `kind` explicitly for an image or canvas.

| Kind | Supplied bytes and limits |
| --- | --- |
| `image` | Complete first-party desktop file up to 8 MiB. Requires the SWT6 image marker, a linear file-backed layout and explicit whole-file ranges including header data and a function named `entry` at the OS entry. |
| `console` | Native function in a fixed startup file. Sweat selects the smallest fitting slot of 4, 16, 64 or 512 KiB. Buffer `span` up to 8 MiB. |
| `canvas` | Same slot and buffer limits. Each dimension (`width`, `height`) is 1–4,096. The first `4 × width × height` bytes of `span` hold RGBA pixels. |
| `bare` | Up to 8 MiB exactly as supplied. Verify `load_address`, vectors, peripherals and wiring for the board. No added bootloader, board probing, device access or flashing. |

[Map ranges](FORMAT.md) must cover every supplied byte. The 16 MiB map limit allows up to 65,535 ranges and 4,096 checks. Review the author's explanations independently.

For macOS whole images, supply the signed file and map its signature as data. Placing a macOS host function or patching macOS executable bytes requires a Mac for signing. Elsewhere `verify` reports `unchecked-on-this-host` for the Mac signature.

## Inspect and edit without launching the app

| Command | What to check |
| --- | --- |
| `inspect App.swt --spec` | Read all map fields. `inspect App.swt --map-only` reads unverified metadata even without the companion. |
| `verify App.swt --expect HASH` | Compare with an independently trusted artifact when available. Verification covers integrity and layout. |
| `context App.swt NAME --depth 1` | Follow declared links and consumers to depth 0–4. MCP `find`, `select` and `at` locate ranges. Use `links` to page through references and associated checks. |
| `read App.swt --offset 0 --size 32` | Request 1–4,096 bytes. Offset zero is the first supplied byte. Alternatives are `--file-offset` and a preferred `--address` before relocation. |
| `patch App.swt --base HASH --offset N --expect OLD --hex NEW --preview` | Supply exact old and new hex of equal length. Batched spans must be disjoint. Check instruction boundaries and references. Use `--spec` for a complete revised description. Omitting `--preview` saves the patch. |
| `revise App.swt --base HASH --bytes FILE --spec -` | Replace all bytes and supply explicit ranges. Project, origin, target and kind stay fixed. For a canvas, repeat `width`, `height` and `span`. Omitted optional fields reset to defaults. Adjust branches and addresses yourself. |
| `variant App.swt Copy.swt --source HASH` | Start a new same-target pair with identical native bytes. Its map records the source artifact. |
| `port App.swt Port.swt --source HASH --bytes FILE --spec -` | Supply a different target, complete destination bytes and explicit ranges. Both variants and ports require fresh names and retain the project ID. |
| `diff App.swt Copy.swt` | Review changed byte spans and whether the descriptions differ. |
| `compare App.swt Port.swt --source HASH` | Review origin, features, requirements, checks and dependencies. Test behavior separately on the destination. |

Platform APIs, networking, GPU pipelines and new targets require their own implementations. Sweat includes no general UI library, driver generator, system emulator or automatic translator for arbitrary apps.

## Run only trusted local code

**These commands run native software with your privileges.** Review both files first. Sweat checks the local desktop target, declared hardware requirements, execute permission and exact artifact. It rejects macOS quarantine or Windows download markers on either file. A direct OS launch bypasses Sweat's checks.

- `test App.swt --trust HASH` compares exit status and stdout SHA-256 for 1–32 checks. Select one with `--case NAME`. Image checks take no arguments, console checks take up to two unsigned 64-bit decimal inputs and canvas checks take `--frame N` with N from 1 to 100,000.
- `live App.swt --trust HASH` supports console and canvas. A visible canvas needs Tk and a desktop. Use `--headless --frames 60` for a bounded run. Enter each reviewed replacement artifact on its own line or type `quit`. Changed native bytes run in a new process with compatible buffer state. Incompatible layouts require a restart.
- `tune App.swt Copy.swt --trust HASH --trust COPY_HASH` compares a baseline with 1–5 direct variants. Supply one artifact per path in order. Retain the baseline feature names and match its 1–8 checks by name, arguments and expectations. Sweat checks every trial over one warmup and 5–31 interleaved measured rounds, including process startup. Weak evidence selects the baseline. Optional `--save Choice.swt` creates a new pair with [measurement evidence](VALIDATION.md).

## Automate and maintain

`mcp --root DIR --config` prints a configuration for **search** and **execute** in an existing dedicated folder. For optional Python import isolation, run `mcp --setup` separately first. Regenerate settings and reconnect when changing environments. Preview changes with `edit` and `map`. Saves require `--write` and a `commit` of `new` or the original saved artifact.

`direct --root DIR --file App.swt` reads one operations array from stdin. Its save flags are `--write --commit new` or `--write --commit HASH`. Neither interface launches the app. See the [MCP guide](MCP.md) for batch limits and draft handling.

`update --check` contacts the release site. Only a managed install can apply a newer release with `update --expect ARCHIVE_SHA256` or switch back with `update --rollback` when an intact, compatible previous kit exists. Both actions run a native self-test before switching. After a source reinstall, regenerate the MCP configuration and reconnect. [Release guide](RELEASE.md)

Keep SWT4 and SWT5 projects with the [0.7.1 kit](https://github.com/shokace/sweat/tree/95feb0f5c3187669dbdd5efb3b93c105c9a9bc3a) in a separate directory. The SWT6 editor cannot open or migrate those single-file projects.

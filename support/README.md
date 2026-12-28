# Native support files

Tears ships six complete example pairs and 48 optional startup files. The [release inventory](../tearskit/distribution.py) names both ZIPs explicitly. Packaging does not search user workspaces for programs. See the project's [license](../LICENSE) and [notice](../NOTICE).

| Archive | Files | ZIP bytes | SHA-256 of the ZIP |
| --- | ---: | ---: | --- |
| `probes-v1.zip` | 12 | 8,676 | `778760835eb6cb58941fe57d1740f1ef3cdf178a3237e03c15aeed612b9cde8b` |
| `hosts-v1.zip` | 48 | 268,579 | `54b5edb5336f7576a55990401c5233c9cd2089e9fb7fdcd7c04fbf61791e9888` |

The [source archive](../package.py) and [source installation](../install.py) keep both ZIPs under `support/` relative to the kit root. The [web packager](../web_release.py) puts the same ZIP bytes under `packs/`. The source archive also includes this README, the [host references](../host/) and `tearskit/distribution.py`. Both installed kits omit those files.

## Complete example applications

Each target directory in `probes-v1.zip` contains `Probe` (`Probe.exe` on Windows) and `Probe.swt`. The pinned archive keeps its original filenames. At a fresh destination, `tears create Probe.trs --example` copies the local target's pair byte for byte. The [SWT6 image map](../FORMAT.md#whole-image) covers the entire executable, including its OS header and any signature. The executable needs no map at launch. The map alone cannot restore the program.

Sizes are uncompressed bytes. The last three columns give decimal byte offsets from the start of the executable.

| Target | Format | Executable bytes | Map bytes | `entry` | `math.combine` | Self-test edit |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `linux-arm64` | ELF64 | 276 | 1,066 | 256 | 264 | 267 |
| `linux-x86_64` | ELF64 | 275 | 1,067 | 256 | 266 | 266 |
| `macos-arm64` | Mach-O | 34,704 | 1,921 | 4,096 | 4,104 | 4,107 |
| `macos-x86_64` | Mach-O | 34,800 | 1,922 | 4,096 | 4,106 | 4,106 |
| `windows-arm64` | PE32+ | 8,192 | 1,332 | 4,096 | 4,104 | 4,107 |
| `windows-x86_64` | PE32+ | 8,192 | 1,333 | 4,096 | 4,106 | 4,106 |

The Linux entries issue an exit system call. For each CPU, the macOS and Windows examples have identical `entry` bytes and different OS headers. Both macOS maps cover the ad hoc signature from offset 16,400 to the end of the file.

All six maps share project `e172f1a9c5e14fb4baf198939c1b09af`. The `windows-x86_64` map has an empty origin. The other five declare its artifact as their origin. That artifact is the SHA-256 of the complete `windows-x86_64/Probe.trs` file (`c19f0e5f9a16a57ce0c84eaa7e4850d8e96fa93942417a5807eebaff113bd41d`). Check behavior independently on each destination.

Each map ships with one check, `check.result`, for a launch with no arguments, exit status 42 (35 + 7) and empty stdout.

[`tears selftest`](../tearskit/pair_checks.py) runs a temporary copy of the local Probe with its map set aside for each launch. It requires exit 42, then edits one instruction byte, updates the map and requires exit 28 (35 − 7). Both runs must leave stdout and stderr empty. The edit checks and replaces the first byte of `math.combine` on x86-64 (`01` to `29`) or the fourth on ARM64 (`0b` to `4b`). On macOS, re-signing can change additional signature bytes. Only run this native test with a trusted kit.

## Console and canvas startup files

`hosts-v1.zip` contains one file per target, mode and slot capacity. Names are `<target>-<index>` for console and `<target>-<index>-canvas` for canvas. Indices 0 through 3 reserve 4,096, 16,384, 65,536 and 524,288 bytes respectively. Whole images, including Probe, and bare device images use none of these files.

[`host/native.c`](../host/native.c) describes the platform entry point as linked ahead of time. It handles startup and I/O and calls `swt_entry(a, b, buffer, length)` directly. [`host/native.S`](../host/native.S) defines the slot for the author's native instructions. The editor fills a copy of an existing host without rebuilding it.

[The host reader](../tearskit/pair_host.py) selects the smallest fitting slot. In the blank host, `SWT6:TEXT:SLOT!!` marks the slot and `SWT6:HOST:EMPTY!` marks space for a separate [160-byte descriptor](../FORMAT.md#fixed-desktop-host). The reader requires exactly one of each marker. For code, function and data ranges, offset zero is the first supplied byte in the slot. For example, `linux-x86_64-0` has its descriptor at file offset 352, OS entry at 576 and slot at 2,400.

When validating a pair, the reader checks the descriptor and compares the surrounding bytes with the pinned host up to the macOS signature or the end of the file.

### Linux canvas requirements

The Linux canvas files use `/lib64/ld-linux-x86-64.so.2` on x86-64 and `/lib/ld-linux-aarch64.so.1` on ARM64. Even for a headless frame, the loader must resolve `dlopen`, `dlsym` and `dlclose` from `libc.so.6`. [glibc 2.34](https://sourceware.org/pipermail/libc-announce/2021/000032.html) incorporated those functions into libc.

Opening the native window also requires `libX11.so.6` and an X display. The [window code](../host/native_canvas.h) expects a little-endian 32-bit XImage with four bytes per pixel and red, green and blue masks of `0xff0000`, `0xff00` and `0xff`. These requirements are specific to the canvas host. The Linux console and Probe files need no ELF interpreter.

## Provenance

The [project overview](../README.md#choose-a-layout-and-destination) records prior toolchain use for the optional hosts. The source references describe the interface, but the kit includes no recipe to reproduce the archived binaries byte for byte. The following observations hold for both CPUs. Missing fields and zero values cannot establish how Probe was authored.

| Platform | Console and canvas hosts | Probe executables |
| --- | --- | --- |
| Linux | The ELF `.comment` section reads `Linker: LLD 17.0.6`. | No section header table or program interpreter. |
| macOS | `LC_BUILD_VERSION` records SDK 15.2 and tool ID 3, version 1115.7.3. | SDK 14.4 and no tool records in `LC_BUILD_VERSION`. |
| Windows | The PE linker version fields read `14.0`. | The same fields read `0.0`. The import directory is empty. |

## Verification

From the root of a clean, trusted checkout or unpacked source kit, check both ZIP digests, all six pairs and all 48 startup layouts offline. Use `py -3` in place of `python3` on Windows.

```sh
python3 -B -c "from tearskit.distribution import packs; print(packs())"
```

The [image reader](../tearskit/pair_image.py) checks the executable digest, target, layout and OS entry against each map. Both readers prefer a matching filename under `packs/`, so use a checkout without that directory when inspecting `support/`. The command checks the bounds of the Mach-O signature regions without invoking `codesign` or launching a bundled executable.

Compare the ZIP digests with a trusted copy. Matching hashes cannot authenticate a publisher or prove behavior. For a support-file change, review the bytes and maps, update the matching digest and this inventory, and repeat [native validation](../VALIDATION.md) on each destination.

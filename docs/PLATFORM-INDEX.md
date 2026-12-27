# Platform index

**50 named routes cover 45 object handoffs and five device adapters.** Six desktop targets also produce standalone executables. An app for a phone, a bootable board image and a desktop executable each need a different last step.

| I want to… | Start here | What I get |
| --- | --- | --- |
| Launch a program or change it while it runs | [Desktop hosts](#desktop-hosts) | A native executable for a matching OS and CPU. The optional supervisor can keep state through compatible edits. |
| Call Sweat from a phone, OS component or firmware application | [SDK integrations](#sdk-integrations) | Callable functions in one relocatable object. The destination application links and calls it. |
| Bring up a device from a known CPU and memory layout | [Freestanding CPUs](#freestanding-cpus) | An object, or a separate export of raw instructions or a minimal startup image. |
| Choose a Raspberry Pi OS, bare-metal or Pico 2 route | [Raspberry Pi](#raspberry-pi) | One of four mappings to an existing CPU and calling convention. |
| Drive a peripheral or run a temporary ESP32 test | [Device adapters](#device-adapters) | An offline preview followed by a separate binding, runner image or authorized RAM test. |
| Check an unfamiliar board or OS | [Evidence and coverage](#evidence-and-coverage) | A list of conflicts, missing evidence and remaining integration checks. |

## Read a route

Run `sweat platforms --limit 64` to list the registry. `sweat targets` separately lists installed desktop packs and the freestanding encoders. To check a specific program without launching it, use `sweat platform NAME --file FILE.swt`. In [MCP](../MCP.md), the corresponding calls are `sw.platforms()`, `sw.platform(name)` and `sw.fit(name)`.

```sh
sweat new meter.swt --template sensor --target portable
sweat platform android-arm64 --file meter.swt
sweat handoff meter.swt --platform android-arm64 --out phone
```

The preview returns `object` if Sweat generated the object, header and byte map in memory. `needs-binding` identifies a bus stream, `ram-candidate` identifies a possible volatile test, and `blocked` explains a missing requirement. The preview does no linking, flashing or device discovery.

For an object route, `handoff` writes a fresh directory with `sweat.o` or `sweat.obj`, `sweat.h`, `program.swt`, `map.json` and `manifest.json`. Keep editing `program.swt`. The map relates its records to CPU instructions and object offsets. The final linker chooses the loaded addresses. See the [handoff guide](../PLATFORMS.md) for the file layout and checks.

**Words** gives the program's allowed integer widths in bits. All object routes here are little-endian. The caller passes two unsigned words, an aligned memory pointer and a byte length, then receives one unsigned word. The length follows the project word size. The pointer follows the machine ABI, even for a 32-bit project on a 64-bit OS. The default handoff symbol is `sweat_entry`. Set `--prefix` to choose another. Supply a window at least as large as `memory_bytes` in the manifest and check any additional runtime needs.

## Desktop hosts

**Six core targets.** Use `sweat adapt meter.swt local.swt` to re-encode for the current machine. To prepare another desktop image, select one of these tags with `--target` and install the matching blank host pack. A direct executable runs without the editor or Python. Linking the object in the table is a separate way to embed the same functions in an existing app.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `macos-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | Apple Silicon. Use a Mac to sign the executable. |
| `macos-x86_64` | `x86_64` | 32/64 | Mach-O · Darwin AMD64 | Intel Mac or a compatible Rosetta environment. Sign on a Mac. |
| `linux-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | 64-bit Arm Linux host. Interactive canvas uses X11 or XWayland. |
| `linux-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | 64-bit x86 Linux host. Interactive canvas uses X11 or XWayland. |
| `windows-arm64` | `arm64` | 32/64 | COFF · Windows ARM64 | Windows on Arm. Use `.swt.exe` for the executable. |
| `windows-x86_64` | `x86_64` | 32/64 | COFF · Microsoft x64 | 64-bit x86 Windows. Use `.swt.exe` for the executable. |

### What runs directly

- **Console and canvas.** SWT5 hosts support numeric calls, a byte window and [RGBA canvas programs](../CANVAS.md) with keyboard input and headless PPM frame capture. The CPU draws. macOS presents with AppKit and optional Metal, Linux uses glibc 2.34+ and `libX11.so.6` for interactive canvas windows, and Windows uses Win32/GDI.
- **Control panels.** macOS has standalone AppKit controls. The optional Tk viewer in `sweat live` and the loopback browser panel in `sweat serve FILE.swt --panel` provide editor-hosted controls on compatible desktops.
- **Pack limits.** A desktop image uses a regular or canvas pack with a matching slot size. The largest holds 512 KiB of instructions and 4 MiB of directory data. The program's input and state window has a separate 8 MiB limit. Check `sweat plan FILE.swt` for the selected representation and pack.
- **Existing SWT4 programs.** The same six desktop names also identify the older graph hosts. Those evaluate a record graph. macOS supports its interactive window, while the standalone Linux and Windows graph hosts can emit PPM frames. The object and device tables in this index describe SWT5.

### What needs a running host

A direct launch keeps the revision it loaded. With `sweat live FILE.swt`, the supervisor checks the next revision and tries a replacement worker on the next input. Compatible updates retain working memory. Keep the same project, word width, fields, controls, title and canvas definition. A layout change needs a fresh session.

`sweat serve` and `sweat request` expose local HTTP, WebSocket, TCP and UDP workflows through loopback. A browser can operate a panel while the application logic runs on the host. `sweat interact` supplies a separate event loop for [named services](../PROVIDERS.md), mock replies and explicit grants for document slots, SQLite, clocks or a trusted native library. A plain function call leaves service dispatch, seeds, assets, UI and bus transport to the caller.

## SDK integrations

These **30 profiles** generate objects for a destination SDK or firmware project. They share machine encoders with the core targets. A handoff needs no installed desktop pack. The receiving project supplies the entry point, runtime, memory, final link, application lifecycle, UI and any required permissions or signatures.

### Apple applications

These **13 profiles** encode the Mach-O build platform and minimum OS version shown in the last column. Select the matching Xcode SDK and app target. A simulator and a device may share ARM64 instructions while requiring different platform metadata. A simulator entry also requires a compatible runtime on the host.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `ios-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 15.0+ · iOS device app. |
| `ios-simulator-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 15.0+ · iOS Simulator app for Arm. |
| `ios-simulator-x86_64` | `x86_64` | 32/64 | Mach-O · Darwin AMD64 | 15.0+ · iOS Simulator app for Intel. |
| `tvos-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 15.0+ · Apple TV device app. |
| `tvos-simulator-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 15.0+ · tvOS Simulator app for Arm. |
| `tvos-simulator-x86_64` | `x86_64` | 32/64 | Mach-O · Darwin AMD64 | 15.0+ · tvOS Simulator app for Intel. |
| `watchos-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 26.0+ · LP64 watchOS device app. Older `arm64_32` callers are incompatible. |
| `watchos-simulator-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 9.0+ · watchOS Simulator app for Arm. |
| `watchos-simulator-x86_64` | `x86_64` | 32/64 | Mach-O · Darwin AMD64 | 9.0+ · watchOS Simulator app for Intel. |
| `visionos-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 1.0+ · visionOS device app. |
| `visionos-simulator-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 1.0+ · visionOS Simulator app for Arm. |
| `maccatalyst-arm64` | `arm64` | 32/64 | Mach-O · Apple ARM64 | 15.0+ · Mac Catalyst app for Apple Silicon. |
| `maccatalyst-x86_64` | `x86_64` | 32/64 | Mach-O · Darwin AMD64 | 15.0+ · Mac Catalyst app for Intel. |

### Android, BSD and Fuchsia

These **10 profiles** use ELF64. The app supplies OS-specific startup and APIs. An Android handoff belongs in the NDK native library. Fuchsia requires a component wrapper. Check the target's hardening and packaging policies before linking.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `android-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | Android API 21+, NDK `arm64-v8a` and app wrapper. |
| `android-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | Android API 21+, NDK `x86_64` and app wrapper. |
| `freebsd-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | FreeBSD base toolchain and application. |
| `freebsd-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | FreeBSD base toolchain and application. |
| `netbsd-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | NetBSD toolchain, startup objects and application. |
| `netbsd-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | NetBSD toolchain, startup objects and application. |
| `openbsd-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | OpenBSD toolchain and app. Exported entries include BTI landing pads. |
| `openbsd-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | OpenBSD toolchain and app. Exported entries include ENDBR64. |
| `fuchsia-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | Fuchsia SDK and component. No shadow call stack instrumentation in the object. |
| `fuchsia-x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | Fuchsia SDK and component. No shadow call stack instrumentation in the object. |

### UEFI

These **two profiles** export guest functions. The firmware project implements its EFI entry point, selects the PE32+ application subsystem, supplies the firmware services and handles boot policy and signing.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `uefi-arm64` | `arm64` | 32/64 | COFF · EFIAPI AAPCS64 | Arm firmware application with an EFIAPI caller. |
| `uefi-x86_64` | `x86_64` | 32/64 | COFF · EFIAPI Microsoft x64 | x64 firmware application. Use the supplied declaration for a compiler defaulting to System V. |

### Board SDKs and real-time systems

These **five profiles** accept 32-bit projects. Link the object into the matching port, component or task. The board project supplies reset and exception handling, linker layout, clocks, stack, scheduler, peripheral ownership and deployment.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `zephyr-thumbv7m` | `thumbv7m` | 32 | ELF32 · AAPCS32 base, Thumb-2 EABI5 | Zephyr Cortex-M3 class board and application with the base procedure call standard. |
| `zephyr-rv32im` | `rv32im` | 32 | ELF32 · RISC-V ILP32 soft-float | Zephyr board with the RV32IM instruction subset and ILP32 ABI. |
| `freertos-thumbv7m` | `thumbv7m` | 32 | ELF32 · AAPCS32 base, Thumb-2 EABI5 | FreeRTOS Cortex-M3 class port and task using the base calling convention. |
| `freertos-rv32im` | `rv32im` | 32 | ELF32 · RISC-V ILP32 soft-float | FreeRTOS RV32IM port, task and compatible interrupt setup. |
| `esp-idf-rv32im` | `rv32im` | 32 | ELF32 · RISC-V ILP32 soft-float | ESP-IDF component and `app_main` for an ESP32-C3 RV32IMC caller using the RV32IM subset. |

## Freestanding CPUs

**Five core targets** produce callable machine instructions without a desktop host. A freestanding `.swt` carries the editable document alongside its machine section. To run it on a board, arrange for a caller or loader to place those instructions at an executable address, supply memory and stack, and enter with the correct register convention.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `aarch64` | `aarch64` | 32/64 | ELF64 · AAPCS64 | AArch64 boot code, linker script, board setup and aligned stack. |
| `x86_64` | `x86_64` | 32/64 | ELF64 · System V AMD64 | Long mode, matching boot code and a System V caller with an aligned stack. |
| `thumbv7m` | `thumbv7m` | 32 | ELF32 · AAPCS32 base, Thumb-2 EABI5 | Thumb-2 Cortex-M3 class board, vector table, reset path and base ABI. |
| `rv32im` | `rv32im` | 32 | ELF32 · RISC-V ILP32 soft-float | RV32IM startup, aligned stack and ILP32 caller. |
| `xtensa` | `xtensa` | 32 | ELF32 · Xtensa CALL0 | ESP32 LX6 or ESP32-S3 LX7 subset. CALL0 caller, aligned memory and stack. |

**Xtensa requires CALL0.** The arguments use `a2` through `a5`, the result uses `a2`, `a0` holds the return address and `a1` holds the 16-byte aligned stack. Align the image and buffer to four bytes. The generated header checks the caller ABI. Ordinary ESP-IDF windowed callers are incompatible. Floating-point operations are unavailable on this backend.

For [memory-mapped peripherals](../DEVICES.md#direct-hardware-registers), bind a register to an aligned field, define bit ranges and verify accesses against the actual board. Hosted encoders reject absolute peripheral operations. Freestanding encoders and the explicit Zephyr, FreeRTOS and ESP-IDF embedded profiles allow them subject to instruction support. A simulated shadow value cannot establish electrical behavior. An opaque native body needs its exact freestanding ISA, independent ABI and effect review, and cannot use an SDK profile or a custom declaration.

### Single-file exports

`sweat export FILE.swt OUTPUT --format FORMAT` writes one artifact. Select the underlying desktop or CPU name with `--target` when needed. Use `handoff --platform` for SDK-specific object metadata. For instance, an ARM64 Android handoff selects the NDK-facing contract, while `linux-arm64` selects the desktop backend.

| Format | Contents and remaining work |
| --- | --- |
| `portable` | Editable SWT5 records without an executable host. Adapt, simulate or hand off this copy. |
| `obj` and `header` | A relocatable object or separate declarations. The default export symbol is `sweat_main`. Choose matching `--symbol` values for both files. |
| `map` | Function offsets, per-record instruction spans, register assignments and code digest. |
| `bin` | Raw generated text. The caller supplies loading, entry and initial state. |
| `firmware` | Minimal startup for `thumbv7m` or `rv32im`. Choose the correct `--address`, `--stack` and `--memory`. The stub calls the entry once with both words zero and loops on return. |
| `hex` | Intel HEX with an address base. Supplying stack and memory includes the same minimal firmware stub on either supported CPU. |

The Thumb stub supplies a basic exception vector table. The RV32IM stub sets the stack and starts the routine. Confirm the board's boot ROM requirements, reserved regions, memory initialization, interrupt handling, clocks, reset behavior and deployment process. Exporting writes a local file only.

## Raspberry Pi

**Four mapped routes** reuse existing backends. Use a Pi tag with `platform` or `handoff`. Use the underlying target shown in the last column for `adapt` or `export`. These mappings inherit one desktop and three freestanding contracts.

| Platform tag | CPU | Words | Object and calling convention | Destination requirements |
| --- | --- | --- | --- | --- |
| `raspberry-pi-arm64` | `arm64` | 32/64 | ELF64 · AAPCS64 | `linux-arm64` on 64-bit Raspberry Pi OS. Use Linux adapters for bus access. |
| `raspberry-pi-baremetal-arm64` | `aarch64` | 32/64 | ELF64 · AAPCS64 | `aarch64` with model-specific boot configuration, memory map and peripherals. |
| `raspberry-pi-pico2-arm` | `thumbv7m` | 32 | ELF32 · AAPCS32 base, Thumb-2 EABI5 | `thumbv7m` subset on the RP2350 Cortex-M33. Select the matching Pico SDK core and base ABI. |
| `raspberry-pi-pico2-riscv` | `rv32im` | 32 | ELF32 · RISC-V ILP32 soft-float | `rv32im` subset on RP2350 Hazard3. Select the matching Pico SDK core and ILP32 ABI. |

The original RP2040 Pico's Cortex-M0+ uses ARMv6-M and cannot execute the current Thumb-2 output. A 32-bit Arm Linux native desktop host is also unavailable. A Pico 2 object still needs a caller, the correct board startup and a final SDK link. See the [Pico 2 evidence audit](../TARGETS.md) for a worked example with a measured object and unresolved evidence.

## Device adapters

These **five tags** select an integration workflow. Each needs a chosen hardware binding or runtime. None produces an object through `handoff`. The bus protocols use explicit device configuration and up to eight auxiliary GPIO roles. Preview with `sweat bus FILE.swt --name BUS` using recorded replies as needed. [Device workflows](../DEVICES.md) explain the separate reviews and authorizations for physical operations.

| Platform tag | Machine | Adapter | What to provide |
| --- | --- | --- | --- |
| `linux-i2c` | Linux host | Userspace I²C via `i2c-dev` | Exact `/dev/i2c-N`, permissions, controller clock and optional GPIO lines. |
| `linux-spi` | Linux host | Userspace SPI via `spidev` | Exact `/dev/spidevN.M`, permissions, mode, rate and optional GPIO lines. |
| `esp32` | Xtensa LX6 | Bridge, standalone runner or native RAM trial | Classic ESP32 configuration and UART. A separately audited single-GPIO trial supports timed repeats. |
| `esp32c3` | RV32IMC | Bridge, standalone runner or native RAM trial | C3 configuration. The RAM path uses RV32IM instructions. Use `esp-idf-rv32im` for an SDK object. |
| `esp32s3` | Xtensa LX7 | Bridge, standalone runner or native RAM trial | S3 configuration. Use the `xtensa` route only with a CALL0 caller. |

### Linux bindings

Use the existing kernel interfaces and an explicit GPIO v2 chip and line offset when required. These routes run in userspace and produce no kernel module. The adapter checks for a supported little-endian Linux ioctl layout separately from the desktop host list.

- I²C supports 7-bit addresses `0x08` through `0x77`, 10–400 kHz and up to 127 bytes per transaction. Configure the controller's actual clock through the OS. A combined write and read uses a repeated start.
- SPI supports modes 0–3, 100 kHz–20 MHz and up to 4,096 bytes per transfer, including dummy bytes for readback. The prefix and read phase share chip select.

### Three ways to use an ESP32

1. **Connected peripheral.** `sweat bus` can use a board already running [SweatBridge](../host/SweatBridge/README.md). The macOS or Linux host coordinates a validated bus stream over the selected serial link. Confirm wiring, voltage and GPIO roles.
2. **Autonomous bus stream.** `sweat onboard` prepares a data partition for the matching [standalone runner](../DEVICES.md#standalone-esp32). The 1 MiB partition includes the portable program, wiring, initial bytes, bus operations and derived instructions. The runner allows a 32 KiB data window and 64 KiB of interpreted compute instructions. Invoked functions require structured 32-bit code. `--full` adds a trusted device host and boot layout for a 4 MiB image. Installation is separate and can replace existing firmware. `sweat recover` checks and extracts the embedded portable program.
3. **Volatile CPU trial.** `sweat ram FILE.swt --chip CHIP` previews the native result offline. The ordinary route accepts structured 32-bit computation with up to 8,192 data bytes and 32,512 instruction bytes. Bus declarations stay idle. A separately approved trial resets the device, loads RAM and checks the result against simulation. Reset loses that program. Native USB Serial/JTAG on C3 and S3 is experimental. The classic ESP32 GPIO exception uses a separate restricted audit.

## Evidence and coverage

The [registry](../sweatkit/platforms.py), [SDK profiles](../sweatkit/portable_abi.py), [object writers](../sweatkit/objects.py) and [host selection](../sweatkit/native.py) define the available routes. Counting the Raspberry Pi mappings under their inherited kinds gives 7 desktop entries, 8 freestanding entries, 30 SDK entries and 5 adapters. Across the 45 object routes there are 26 ELF, 15 Mach-O and 4 COFF outputs. Ten require 32-bit projects and 35 accept either word width. Several routes share identical CPU instructions.

| Evidence | What it establishes |
| --- | --- |
| [Registry checks](../tests/test_platform_catalog.py) | A sample generated all 45 object packages. Tests check generated bytes, map positions and file hashes. Each new program still needs its own fit check. |
| [SDK checks](../tests/test_portable_abi.py) | The [recorded cross-link checks](../PLATFORMS.md#reproducing-the-checks) exercised integer and buffer calls for 30 SDK profiles in CPU emulation. Optional tools can be absent, and Apple checks can use a test-only system stub. Real SDK APIs, signing and deployment need separate verification. |
| [Desktop checks](../VALIDATION.md) | Recorded native execution includes Apple Silicon, Linux x86-64 and Windows x86-64. Mac x86-64 has Rosetta coverage. Linux and Windows ARM64 have CPU-emulation coverage. Test interactive windows and drivers on the destination. |
| [Physical ESP32 examples](../DEVICES.md#a-volatile-hardware-test) | A specific classic ESP32 returned the expected computation. Separate GPIO trials sampled one pad. These results leave other boards, peripherals and display output unverified. |

For a new target, collect the exact CPU, ABI, SDK or board revision, memory layout and peripheral evidence. Use [`sweat assess`](../TARGETS.md) to compare a profile with the program and optionally check downloaded documents by digest. A [pinned SVD](../DEVICE_MAPS.md) can clarify named registers and bitfields. A matching digest confirms bytes only.

A one-request declaration may reuse a known object contract if `arch`, `abi` and `format` match the base exactly. The report labels the compatibility as caller-declared. A new ISA needs an encoder, a new calling convention needs a matching ABI implementation, and a new platform needs integration tests. Keep the hardware-specific work and verification gaps visible when sharing a portable binary.

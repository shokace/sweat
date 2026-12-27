# Moving a Sweat program to another system

A single SWT5 program can carry its computation, data layout and peripheral operations between machines. Choose how the destination will call it.

| Goal | Route |
| --- | --- |
| Run a desktop program | Use `sweat targets` to check installed host packs, then `sweat adapt input.swt local.swt`. |
| Call Sweat from a mobile app, firmware project or desktop SDK | Use `sweat platform NAME --file input.swt` to preview a real object, then `sweat handoff`. The destination project links it. |
| Talk to a Linux peripheral | Select `linux-i2c` or `linux-spi`. Preview the validated bus stream and bind the actual device explicitly. |
| Run a computation on an ESP32 | Preview `sweat ram` for one volatile test. Use `sweat onboard` for an offline bus program and the matching runner. |

The registry has **50 routes**. These comprise 30 SDK profiles, six desktop targets, five freestanding targets, four Raspberry Pi mappings and five adapter routes. Several use the same CPU instructions. The count describes integration choices. See the [validation scope](#reproducing-the-checks) for coverage.

## Try a handoff

The sensor example turns a two-byte sample of 300 into 600. This example creates a portable program and previews exports for a phone and a microcontroller.

```sh
sweat new meter.swt --template sensor --target portable
sweat simulate meter.swt --hex 012c
sweat platforms android
sweat platform android-arm64 --file meter.swt
sweat handoff meter.swt --platform android-arm64 --out phone
sweat handoff meter.swt --platform esp-idf-rv32im --out controller --prefix read_litres
```

Choose fresh directories under an existing parent. The application stays binary throughout. The handoff re-encodes functions from the checked SWT5 records, without launching or copying a sender's desktop host. It cannot authenticate a download. Inspect unfamiliar programs before linking, especially ones marked `opaque` or `physical`.

| Output | What the recipient uses |
| --- | --- |
| `sweat.o` or `sweat.obj` | Relocatable, position-independent functions for the selected ABI. Add the file to the destination link. |
| `sweat.h` | Optional external declarations for the caller. The default entry is `sweat_entry`. |
| `program.swt` | Canonical portable binary with the original project ID and revision. Continue editing this copy. |
| `map.json` | Exact association between portable record bytes, CPU offsets, register bindings and object-file bytes. |
| `manifest.json` | Contract, entry, required memory, integration notes, byte counts and SHA-256 digests for the four files above. Written last. |

The caller provides two unsigned words, an aligned memory pointer and a length in bytes, in that order. The result is one unsigned word. The word and length widths follow the 32- or 64-bit project. The pointer uses the destination ABI's native width. Allocate at least the declared `memory_bytes`, pass the actual available length, and align the buffer to the widest accessed field. The sensor expects bytes `01 2c` in memory. An integration supplies the process or task, stack, startup, UI, assets, hardware bindings, SDK link, permissions and signing that its destination needs. Bus and window records remain in `program.swt` for their adapters.

## What fits

`sweat platforms "raspberry pi"` searches the built-in contracts. Use `--start` and `--limit` to page through results. `sweat platform NAME` returns the ABI, object format, matching machine backend, requirements and a primary reference. Adding `--file` runs the in-memory check for that SWT5 binary.

* **object** means the encoder produced the object and header, checked the exact text section and calculated the map and digests. It makes no claim about installed SDKs, host packs, final linking, application behavior or physical hardware.
* **needs-binding** means the program contains a suitable bus stream. Select one bus if several match, then supply actual pins or a Linux device. The corresponding preview checks the binding.
* **ram-candidate** means an ESP32 CPU image met static RAM-test size and instruction constraints. Preview the actual inputs with `sweat ram`.
* **blocked** explains a missing backend, incompatible ABI, word width or unsupported operation. An existing program is never silently narrowed from 64 to 32 bits.

### Object profiles

For paired platforms, use both parts of the name as in `android-arm64` or `uefi-x86_64`.

| Platforms | Architectures and requirements |
| --- | --- |
| `macos`, `linux`, `windows` | Each has `arm64` and `x86_64` desktop targets. The executable route uses the native adapter. The object route uses Mach-O, ELF or COFF respectively. See [Apple ARM64](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms), [System V AMD64](https://gitlab.com/x86-psABIs/x86-64-ABI) and [Microsoft x64](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention). |
| `ios`, `tvos`, `watchos`, `visionos` | Device objects use `arm64`. Minimum versions are iOS 15, tvOS 15, watchOS 26 and visionOS 1. [Apple Watch uses LP64 here](https://developer.apple.com/news/?id=zt8rydnt), excluding the older `arm64_32` ABI. |
| `ios-simulator`, `tvos-simulator`, `watchos-simulator`, `maccatalyst` | `arm64` and `x86_64`. Minimum versions 15, 15, 9 and 15 respectively. `visionos-simulator-arm64` uses version 1. Device, simulator and Catalyst objects carry distinct Mach-O build platforms. Check [Xcode's SDK and runtime support](https://developer.apple.com/xcode/system-requirements). |
| `android` | [NDK](https://developer.android.com/ndk/guides/abis) API 21+ with `arm64` mapped to `arm64-v8a` or `x86_64`. Link into the app's native library. |
| `freebsd`, `netbsd`, `openbsd`, `fuchsia` | `arm64` and `x86_64` ELF. The OS/ABI bytes match target Clang's relocatable objects. [OpenBSD](https://www.openbsd.org/74.html) gets BTI or ENDBR64 landing instructions at every exported function. [Fuchsia](https://fuchsia.dev/fuchsia-src/concepts/kernel/shadow_call_stack) interoperates with these uninstrumented functions. |
| `uefi` | `arm64` or `x86_64` COFF guest function. The caller implements the [UEFI application entry](https://uefi.org/specs/UEFI/2.11/02_Overview.html) and uses EFIAPI. The x64 header selects the Microsoft ABI for a GNU or Clang caller that defaults to System V. |
| `zephyr`, `freertos` | `thumbv7m` (Cortex-M3 class, base AAPCS32) or `rv32im` (ILP32 soft-float), 32-bit projects. Link to the [Zephyr](https://docs.zephyrproject.org/latest/hardware/arch/arm_cortex_m.html) or [FreeRTOS](https://www.freertos.org/Using-FreeRTOS-on-RISC-V) project for your board. |
| `esp-idf-rv32im` | [ESP-IDF](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-guides/build-system.html) component for an ESP32-C3 RV32IMC caller using the RV32IM subset and ILP32 ABI. |
| `aarch64`, `x86_64`, `thumbv7m`, `rv32im`, `xtensa` | Freestanding little-endian ELF. The first two support either word size. The others require 32-bit projects. Supply startup, stack, linker script and device initialization. See [AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst), [AAPCS32](https://github.com/ARM-software/abi-aa/blob/main/aapcs32/aapcs32.rst) and [RISC-V ELF](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/). |

**Xtensa requires CALL0.** The LX6/LX7 subset uses registers a2 through a5 for the four arguments, a2 for the result, a0 for return and a 16-byte aligned stack in a1. Use a word-aligned window. The header checks for a [CALL0 caller](https://gcc.gnu.org/onlinedocs/gcc/Xtensa-Options.html). Ordinary ESP-IDF windowed callers are incompatible. An ESP32 runner or bridge provides another integration path.

Absolute MMIO is confined to the freestanding and explicit embedded routes. Validate the board's address map, peripheral state and access permissions before use. Imported raw native bodies are limited to matching freestanding targets. Their behavior, register preservation and ABI are unchecked.

### Raspberry Pi and adapters

| Name | Route |
| --- | --- |
| `raspberry-pi-arm64` | `linux-arm64` on [64-bit Raspberry Pi OS](https://www.raspberrypi.com/news/raspberry-pi-os-64-bit/). The 32-bit Arm Linux host ABI is unsupported. |
| `raspberry-pi-baremetal-arm64` | `aarch64` routines. Supply model-specific [boot configuration](https://www.raspberrypi.com/documentation/computers/config_txt.html) and memory layout. |
| `raspberry-pi-pico2-arm`, `raspberry-pi-pico2-riscv` | [RP2350](https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html) Cortex-M33 or Hazard3. Use the Thumb-2 base ABI or RV32IM ILP32 subset and corresponding Pico SDK project. The original RP2040 Cortex-M0+ cannot run this Thumb-2 output. |
| `linux-i2c`, `linux-spi` | Linux userspace [I²C](https://docs.kernel.org/i2c/dev-interface.html), [SPI](https://docs.kernel.org/spi/spidev.html) and optional [GPIO v2](https://docs.kernel.org/userspace-api/gpio/chardev.html). These routes use existing kernel interfaces. They produce no kernel module. |
| `esp32`, `esp32c3`, `esp32s3` | [Espressif boards](https://docs.espressif.com/projects/arduino-esp32/en/latest/getting_started.html) with the matching runner, bridge or volatile test harness. |

The following commands preview work. Select the bus name and wiring from the actual board. `sweat ram` without a port simulates the requested input. A physical RAM trial resets the selected board and requires a separate authorized operation.

```sh
sweat bus display.swt --name lcd.bus
sweat ram meter.swt --chip esp32c3
sweat onboard --help
```

## Adding a contract without adding executable code

A platform name can also be an inline JSON declaration or the same plain object passed to the registry API. Copy `arch`, `abi` and `format` exactly from the base. The following example reuses RV32IM.

```sh
sweat platform '{"id":"lab-board","base":"rv32im","arch":"rv32im","abi":"RISC-V ILP32 soft-float","format":"elf"}' --file meter.swt
```

Pass the same declaration to `--platform` for a handoff. Optional `needs` adds context. Each declaration lasts one request and inherits the base machine backend, operating system, byte order, width checks and restrictions. It cannot replace a built-in ID, supply a path or command, select a new CPU, or assert compatibility for opaque bodies. A host whose ABI differs needs an actual backend or adapter. The output labels compatibility as caller-declared.

## Reading the map

Every `records` key names one portable record. The first two entries give the absolute byte offset and length in `program.swt`. Machine-producing records also carry the PC relative to text, byte count and absolute object offset. An elided operation has zero CPU bytes and a null object offset. Function records own the prologue. The `functions` table gives each entire function's external C name, PC and size. `padding` lists alignment gaps as PC and size pairs. `registers` and `bindings` describe the register convention and local overrides. None of these addresses is a loaded process address. The final linker controls placement.

## Reproducing the checks

```sh
python3 -m unittest discover -s tests -p 'test_portable_abi.py' -v
python3 -m unittest discover -s tests -p 'test_platform_catalog.py' -v
```

All 45 object routes were checked against generated bytes, portable record positions and package digests. With Clang 21, Apple ld or LLD, and Unicorn, the 30 additional SDK profiles were cross-linked with a caller and the linked CPU text was exercised in emulation. The test passes two integer arguments, a buffer and a length, calls a second Sweat function and checks the result and preserved registers. The ESP32-C3 handoff was also linked with Espressif GCC 15.2. Optional toolchain checks skip when their tools are unavailable.

The Apple cross-link test uses the target SDK’s system library stub where available. On a machine without that SDK, a test-only stub with no exports satisfies the linker’s dependency check. This exercises the two objects and their calling convention. It cannot verify system API calls, signing or device deployment.

These checks cover function-level interoperability. They do not establish device qualification, installed operating-system support, framework APIs, signing, a complete application build or physical peripheral behavior. The registry performs no downloads, device opens, flashing or process launches.

# From a record to a device

Use `sweat devices` for passive discovery. It reads OS metadata without opening a serial port or probing peripheral addresses. Match the module markings, board schematic, voltage, pull-ups, pin assignments and controller documentation before choosing a binding. A USB bridge identifies a transport. It cannot establish the model of the board behind it.

## Plan for a particular target

Start with the exact chip, board revision and SDK. A person or AI client researches the vendor manual, errata, clock setup, memory map and wiring. Sweat audits the supplied information locally. The following commands inspect files and contracts offline.

```sh
sweat platforms "raspberry pi"
sweat platform raspberry-pi-pico2-riscv --file meter.swt
sweat assess pico2.json
sweat assess pico2.json --file meter.swt
```

The [worked Pico 2 profile](TARGETS.md#try-a-real-pico-2-assessment) supplies `pico2.json` and the sensor template. The same calls are available as `sw.platforms`, `sw.platform`, `sw.fit`, `sw.profile` and `sw.assess`. Pass the profile data itself to MCP. A profile identifies sources by document digest and section. Keep it outside the binary and record its digest alongside the program revision. Sweat checks consistency and available encoders. It cannot authenticate the sources or establish that a device is present.

| What the program needs | Route | Limit of the result |
| --- | --- | --- |
| CPU routine for an existing firmware project | [`sweat handoff`](PLATFORMS.md) | The SDK must link a caller, place code and data, initialize hardware and handle interrupts. |
| Sensor or display on a bus | `sweat bus` | Simulation uses supplied replies. A real transfer needs an explicit Linux binding or a board already running SweatBridge. |
| Autonomous bus stream on a supported ESP | `sweat onboard` | Exports a partition or full image for the matching interpreter. Preparing the image performs no installation. |
| Volatile native test on a supported ESP | `sweat ram` | Previews offline. A separately authorized load resets the device and runs from RAM. An ordinary CPU test leaves bus declarations idle. |
| Memory-mapped peripheral | [Pinned register map](DEVICE_MAPS.md) and a freestanding function | Shadow simulation can check modeled effects. The board and startup environment determine actual access. |

## Direct editing

`sweat mcp --root PATH --direct` exposes `search` and `execute` with the standard install. Any compatible client can send an ordered array of typed calls in `execute.ops`. The same array works on stdin to `sweat direct --root PATH --file project.swt`. For example, `[["layout"]]` returns the first page of the byte map. A batch normally returns its last result. Name intermediate results with `as` to retain them.

Search for `at`, `record`, `effects`, `ingest` and `patch` to work with [addresses and bytes](FORMAT.md#mapping-bytes-to-behavior). A patch checks the expected bytes and updates the owning record. A structured machine edit must reproduce the requested bytes through the encoder. Unknown or ambiguous edits fail. Publication requires write permission and an exact artifact digest or `new`. Past revisions live outside the file.

## Reading an address

An address only makes sense in the image that defined it. Re-check the artifact and map after an edit, architecture change or relink.

| Coordinate | How to locate its owner |
| --- | --- |
| Byte in the saved `.swt` | `sw.at(offset=N, bit=0)` returns the containing region and available record metadata. |
| Byte in generated instructions | `sw.at(pc=N)` counts from generated text. `sw.at(address=A, base=B)` resolves the same PC when `A − B = N`. The base is the loaded text address. These calls read no process memory. |
| Byte in an object | Consult the handoff's `map.json` and later the linker's placement. Object offsets alone cannot determine a final CPU address. |
| ESP32 RAM trial | `sweat ram` accepts one of `--offset` in the ROM-loadable transfer, `--address` in device memory or `--record` in the program. |
| ESP32 runner partition | `sweat onboard` accepts one of `--at` relative to the partition, `--flash-at` relative to flash or `--record`. |
| Peripheral register | `sweat svd DEVICE.svd --address ADDRESS` queries vendor metadata. Its shadow field in the program uses a separate memory-window offset. |

## Structured peripherals

A named `bus` declares a protocol, address, frequency and mode. The ordered records `pin`, `pause`, `send`, `repeat`, `transfer`, `expect`, `invoke` and `sendmem` describe the transaction stream. `invoke` runs a named function on the same memory window. A driver can transform input, test a reply, then send bytes it just constructed. Display geometry, initialization commands and wiring belong to the particular panel.

I²C uses addresses 0x08–0x77, mode 0 and 10–400 kHz. SPI uses address 0, modes 0–3 and 100 kHz–20 MHz. A transfer including its prefix and reply can occupy up to 127 bytes on I²C or 4,096 on SPI. One stream allows 8,192 operations, 4,096 transfers, 2 MiB of traffic, five seconds of requested pauses, eight auxiliary roles and 128 invocations. These are framework limits. The selected peripheral can impose tighter requirements.

* `sweat bus FILE` simulates a stream. Add `--name NAME` for multiple buses, `--hex HEX` for data or `--reply PATH=HEX` for a recorded response. Missing responses stop the simulation. MCP uses `io`.
* `sweat bus FILE --linux /dev/i2c-1` previews a [Linux I²C](https://docs.kernel.org/i2c/dev-interface.html) binding. A [spidev](https://docs.kernel.org/spi/spidev.html) binding uses an explicit device and optional [GPIO lines](https://docs.kernel.org/userspace-api/gpio/chardev.html) such as `--line dc=/dev/gpiochip0:25`. These are userspace drivers. OS configuration controls I²C speed and device access.
* `sweat bus FILE --esp32 PORT --line sda=21 --line scl=22` previews the [serial bridge](host/SweatBridge/README.md) using illustrative GPIO numbers. This requires a board already running SweatBridge. `sweat bridge --identify PORT` actively opens a serial port and may reset the board.
* Only adding `--apply RECEIPT` to the same bus invocation performs the transfer. Recheck the hardware first. A receipt detects changed parameters. It cannot detect rewiring.

MCP `io` simulates a stream. `binding` previews a saved, unchanged SWT5 file. For a reviewed physical transaction the operator can start a separate direct server with `--io-once RECEIPT`, without `--write` or `--device`. It accepts `apply_io` only as the sole operation on that exact binding and consumes the grant before attempting I/O. External actions cannot be rolled back. Service declarations use the separate [provider workflow](PROVIDERS.md). No service grant is implied by a bus receipt.

## Standalone ESP32

The freestanding `xtensa` target produces native 32-bit integer functions for the ESP32 LX6 and ESP32-S3 LX7. Use `rv32im` for the C3. Exporting a function does not install firmware. The Xtensa target uses CALL0, which requires a matching caller and differs from the windowed ABI common in SDKs. Inputs are in a2, a3, a4 (memory) and a5 (length). The result comes back in a2. Align the image and window to four bytes and the stack to sixteen. Floating point is unavailable in this target. The target uses `memw` for explicit barriers.

The native function and the following interpreted bus runner are separate ways to use one portable document.

`python3 build_devices.py` prepares blank Arduino hosts once with Arduino CLI and the Espressif Arduino core (tested with 4.0.0). It does not open a port. Use the exact chip and confirmed pins. These example commands only produce files on disk.

```sh
sweat onboard panel.swt --chip esp32 --line sda=21 --line scl=22 --out panel.bin
sweat onboard panel.swt --chip esp32 --line sda=21 --line scl=22 --full --out board.bin
sweat recover board.bin --out recovered.swt
```

The standalone host reads an application partition starting at 0x300000 in its own 4 MiB layout. It executes a bounded transaction stream and a subset of structured 32-bit compute operations. The board interpreter is reusable across edits. The partition contains the portable program, wiring, initial data and derived instructions. `--record PATH`, `--at OFFSET` or `--flash-at OFFSET` connect the two representations. Recovery verifies the derived partition against the portable program. It does not authenticate a firmware image.

The partition fits in 1 MiB including its embedded portable SWT5 file. Its `SWTIO1` header precedes pin configuration, initial memory, compute records, the bus script, the portable file and a CRC32. The runner allows a 32 KiB memory window and up to 64 KiB of derived compute instructions. These 16-byte instructions belong to the runner. Native Xtensa or RISC-V output follows the separate object or RAM route.

The full image includes a bootloader and partition table. Using it on a board could replace existing firmware and data. A data partition is valid only for this exact layout and runtime. A prepared image alone establishes neither hardware compatibility nor a successful physical test.

## Direct hardware registers

Pin a matching local CMSIS-SVD file with `sweat mcp --direct --root PATH --svd DEVICE.svd --config`. The operator chooses the file. The server retains one snapshot and its digest until restart. `sw.svd(path=..., value=...)` decodes a supplied value. `sw.register_plan(path, name, offset, target)` proposes declarations or explains why it cannot do so. Neither call changes the draft or reads hardware.

Review the proposed address, width, access direction, aliases and side effects against the manual. Resolve any ambiguity before incorporating the chosen declarations in a record transaction. A register and its shadow occupy separate, naturally aligned ranges. Bitfields cannot overlap or grant access wider than the register. A write to the real register can affect reserved bits even when a simulation passes. See [map limitations](DEVICE_MAPS.md#input-profile-and-limits).

Freestanding targets can bind a memory field to a physical `register`, define `bitfield` slices and use `rdio` and `wrio` for absolute aligned transfers. Simulations operate on shadow memory and model selected register side effects. Hosted execution rejects physical access. Direct transfer instructions are checked in CPU emulators. Correct addresses, clock setup, interrupt handling, ordering requirements and permission to access a peripheral remain platform-specific.

## A volatile hardware test

`sweat ram FILE --chip esp32 --case paper.check` computes a preview. Sweat verifies and copies a matching stored native section or encodes one from the portable records. It lays out two RAM segments and calculates the expected result in the simulator. No application source, assembler or SDK is needed. A directly encoded entry sets up the ABI and reports a tagged result. Reference assembly under `tests/reference/esp_ram` is used only for independent byte comparisons.

For the [recorded Letterboard input](bench/results/esp32-letterboard.json), add `--record paper.print.word0`, `--address 0x40090105` or `--offset 589` to the same preview. All three locate one 14-byte instruction span beginning five bytes into generated text. The 281-byte native function begins at transfer offset 584, corresponding to RAM address 0x40090100. The complete transfer is 912 bytes. Its startup instructions, argument area and checksum belong to the loader and have paths beginning with `@`. MCP `ram` exposes the same mapping offline.

On 27 December 2026 a physical ESP32-D0WD-V3 v3.1 produced both 16-character rows and a matching checksum for the whole 224-byte window. The device measured 1,802 cycles for the call including harness overhead. This single measurement excludes transfer time, rendering on a physical screen and initialization. It establishes no general speed ranking. The UART reported a flash boot and an entry point afterward. Check the [recorded result](bench/results/esp32-letterboard.json) against the original portable file offline with `sweat ram letterboard.swt --chip esp32 --case paper.check --check-report bench/results/esp32-letterboard.json`. The comparison reproduces the image and outputs. A report alone cannot prove provenance or timing.

For a real board, use a known test board and a data cable. Disconnect other wiring for the first test. An active command interrupts the application, clears volatile state and requests a restart. Confirm restarting the installed application is appropriate. Never use a ROM-loadable test file as a flash image.

1. With CPython 3.11–3.14, `sweat esp --setup` installs the optional pinned esptool adapter into a private, local environment. It uses no serial port.
2. `sweat esp --identify PORT` actively resets one USB serial device and asks its ROM for the chip type. Use the resulting chip and link. A CP2102 adapter uses `--link uart`. Native USB Serial/JTAG on C3 and S3 is experimental.
3. Preview `sweat ram FILE --chip CHIP --link LINK --port PORT`. Review the arguments, output, exact binary identity and expected effects. `--apply RECEIPT` on the same invocation permits that particular [RAM launch](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/advanced-commands.html). The adapter checks the actual chip and console, rejects protected devices, uploads no flasher stub and issues no flash or eFuse writes. Its return includes the word result, first 32 memory bytes at most, an FNV-1a checksum over the window and a cycle counter delta. Verify restart separately if the ROM banner is absent.
4. The default trial rejects opaque code and physical memory operations. A bus declaration stays idle. Up to 8,192 bytes of data and 32,512 bytes of generated instructions fit this diagnostic.

## Physical GPIO and RAM loops

The [DOIT DevKit V1 pin map](https://github.com/espressif/arduino-esp32/blob/master/variants/doitESP32devkitV1/pins_arduino.h) identifies GPIO2 as its user LED. A similar-looking board may expose only a power indicator. Confirm the board and leave the pin free of external wiring. The program begins after the ROM has sampled the boot straps. See the [ESP32 technical reference](https://documentation.espressif.com/esp32_technical_reference_manual_en.pdf#page=135) for the matrix and write-one set and clear registers.

`sweat ram FILE --chip esp32 --gpio 2` audits a straight-line GPIO entry. It checks every absolute address, write mask, source literal, counter delay, sampled bit and final release against that one pad. A program supplies its own timing and waveform. Add `--repeat` to verify two periods, then leave the CPU repeating the entry from RAM without serial traffic. A matching `--port` preview and `--apply` are still required. Press EN or power-cycle the board to stop. A reset loses the RAM program. An application inside flash may take control of the same pins on restart.

The [five-pulse run](bench/results/esp32-gpio2.json) sampled high then low five times. The continuous loop used a different program. Its two delays reference one named record, `led.halfPeriod`. Sweat regenerated the native function after the edit. Each version was loaded into ESP32 RAM separately, leaving flash untouched.

| Continuous loop | Wait per state | Native function | Measured cycles per on/off period |
| --- | ---: | ---: | ---: |
| [First run](bench/results/esp32-loop.json) | 20,000,000 | 340 bytes | 40,002,172 |
| [Faster run](bench/results/esp32-loop-fast.json) | 10,000,000 | 336 bytes | 20,002,172 |

Each loop trial checked two periods before continuing. Counts include the intentional waits and harness overhead, excluding USB transfer. The shorter requested delays explain the timing change. GPIO readback establishes electrical levels. It cannot establish the brightness or color of an LED.

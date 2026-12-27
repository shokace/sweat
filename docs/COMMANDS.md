# Sweat command reference

Run `sweat --version` to check your install. This appendix covers the 55 commands in Sweat 0.7.1. Use `sweat -h` for the index or `sweat COMMAND --help` for a specific command. Every command accepts `-h` and `--help`. A built desktop program has [its own arguments](#desktop-program-arguments).

| I want to… | Start here |
| --- | --- |
| Find capabilities or start a new program | [Discovery and creation](#discovery-and-creation) |
| Trace behavior to a byte | [Inspection and addresses](#inspection-and-addresses) |
| Change records, constants or individual bits | [Edits and modules](#edits-and-modules) |
| Run a program, try inputs or check results | [Execution and testing](#execution-and-testing) |
| Connect an AI client or send tool calls locally | [Agent tools](#agent-tools) |
| Exchange messages or use the OS | [Networking and host services](#networking-and-host-services) |
| Check a new machine or export a binary | [Targets and delivery](#targets-and-delivery) |
| Simulate a device or review an operation | [Devices and board images](#devices-and-board-images) |
| Compare revisions, restore work or tune a loop | [Revisions and tuning](#revisions-and-tuning) |
| Work on a fixed graph or find a drawn object | [SWT4 graphs](#swt4-graphs) |

## Reading the commands

- **Inputs.** Replace names such as `file`, `out` and `PORT` with values. Brackets mean optional. A bar separates alternatives. Parentheses require a choice. Braced lists give literal choices. Omit the notation itself. Paging starts at zero. Most editor reports are JSON. Redirect raw records, images and other binary outputs to files.
- **Programs.** `new` creates an SWT5 module program. `init` creates an SWT4 graph. Both use `.swt`. A Windows desktop target also accepts `.swt.exe`. Use a fresh path for a new program or export. Use [the format reference](../FORMAT.md) to decode a record stream. It lacks the full program envelope.
- **Targets.** `DESKTOP` means `macos-arm64`, `macos-x86_64`, `linux-arm64`, `linux-x86_64`, `windows-arm64` or `windows-x86_64`. A freestanding `ISA` is `thumbv7m`, `rv32im`, `aarch64`, `x86_64` or `xtensa`. `TARGET` accepts a desktop, an ISA or `portable`. SWT4 accepts desktops only. A portable program carries the records alone. Freestanding output needs a caller or startup environment.
- **Saving.** Use the current `revision` from `inspect` as `--base BASE`. Add `--artifact ARTIFACT` with the whole-file SHA-256 to guard the exact machine image too. A logical revision can be identical across different encodings. Refresh the map and both IDs after saving. Agent tools use their own commit guard.
- **Review.** Inspect unfamiliar programs first. `verify` checks reconstruction against local tools. It cannot certify who made the program or what it will do. In particular, review hardware bindings and host grants before allowing any real effects.

Try this offline in a fresh directory. The two bytes encode 300 and the template doubles the reading to 600.

```sh
sweat new meter.swt --template sensor --target portable
sweat inspect meter.swt
sweat context meter.swt --search scale
sweat simulate meter.swt --hex 012c
sweat verify meter.swt
```

## Discovery and creation

### `sweat update`

Use `sweat update --check` to read the current release metadata without changing the installation. Use `sweat update` to install a newer desktop kit or `sweat update --expect SHA256` to require a specific digest. Automatic downgrades and replacements under the same version are refused. Only the website kit can switch versions this way. Reinstall source builds from the checkout.

Use `sweat update --rollback` to verify and select the previous compatible installation offline. Restart your MCP session and refresh any separately copied skill. Project binaries and their revision history stay untouched.

### `sweat hardware`

Show the editor machine’s OS, CPU features, memory and graphics budgets, plus cached calibration when available. Run this before choosing a local target.

### `sweat targets`

List installed SWT4 host packs with hashes, installed SWT5 desktop targets and supported freestanding encoders. Use `plan` to check the particular pack and slot your program requires.

### `sweat api`

Read the machine-readable catalog of SWT5 records, operand types, SWT4 wire layout, opcodes and targets. Use it to construct valid edits.

### `sweat templates`

List the SWT5 starters and their purpose. All their records remain editable.

### `sweat new`

`sweat new file [--target TARGET] [--template TEMPLATE] [--bits {32,64}] [--stdin]`

Start from `blank` or select `tool`, `sensor`, `driver`, `panel`, `sum`, `loop`, `filter`, `pl011`, `uart16550` or `counter`. The default target is this desktop. Thumb, RV32IM and Xtensa use 32-bit programs. Elsewhere `sensor`, `driver`, `panel`, `counter`, `pl011` and `uart16550` default to 32 bits and the other starters to 64. `--stdin` applies one JSON edit before publication. For physical registers choose a compatible freestanding target or `portable`.

## Inspection and addresses

### `sweat inspect`

`sweat inspect file`

Read the program identity, logical revision, artifact digest and structure. Use `context` for a smaller slice of an SWT5 program. Inspection does not execute the program.

### `sweat verify`

`sweat verify file`

Reconstruct the artifact and compare all bytes, including the host where present. An older legitimate pack or unavailable signing tool can prevent verification. `adapt` can write a fresh copy from valid records.

### `sweat trace`

`sweat trace file id`

Look up an SWT5 record by dotted path with two levels of related records, or an SWT4 node by numeric ID with its dependencies and offsets.

### `sweat context`

`sweat context file [name] [--pc PC] [--offset OFFSET] [--search SEARCH] [--depth DEPTH] [--limit LIMIT] [--start START]`

Browse SWT5 modules or use **one** selector. `name` is an exact record path. `--search` matches paths, operations and notes without regard to case. `--offset` is a byte position in a record or generated code, measured from the start of the file. `--pc` is relative to the first generated function and requires native text. Both accept decimal or `0x` values. Traverse children, dependencies and consumers with depth 0–8 (default 1). Page through 1–512 records at a time (default 32).

### `sweat disasm`

`sweat disasm file [name] [--pc PC] [--offset OFFSET] [--search SEARCH] [--depth DEPTH] [--limit LIMIT] [--start START]`

Read the SWT5 instruction map, byte counts, register bindings and up to 64 bytes per mapped record. Select and page as for `context`. With no selector it starts at the entry function. This relies on Sweat’s own map and does not decode arbitrary executables.

### `sweat records`

`sweat records file`

Write only the current records to standard output. Feed SWT5 length-prefixed records to `edit --binary` or SWT4 64-byte records to `batch`. These streams are format-specific. Keep the original program for project identity, entry or output and layout.

## Edits and modules

`set` supports both formats. The other three commands here edit SWT5 programs. They share `--dry-run`, which returns a proposed diff and target plan without saving, and `--test`, which requires the embedded cases to pass on a local native worker before publication. These two flags can be combined.

### `sweat set`

`sweat set file id value --base BASE [--artifact ARTIFACT]`

Replace a single stored integer. Use a dotted path for an SWT5 record with one unambiguous immediate, or the numeric ID of an SWT4 constant or initial state. For a particular operand use `bits` or `edit`.

### `sweat edit`

`sweat edit file --base BASE [--artifact ARTIFACT] [--dry-run] [--test] [--json JSON | --binary]`

Read one UTF-8 JSON object from standard input, or pass `--json` inline. `put` is an array of `[path, op, ...operands]` records and `drop` is a path array. `rename` maps old paths to new ones. `before` and `after` map inserted paths to fixed anchors. `entry` and `bits` change program metadata. `"replace": true` starts with an empty record list. Duplicate keys fail. JSON stdin is capped at 16 MiB. Alternatively, `--binary` replaces the complete item list with up to 8 MiB of raw records on stdin.

To preview changing the gain in the example above, substitute the `revision` and `artifact` from `inspect` for `REV` and `HASH`. The edit updates the expected reading at the same time. It checks both cases and leaves `meter.swt` untouched. Remove `--dry-run` to save the tested change.

```sh
sweat edit meter.swt --base REV --artifact HASH --dry-run --test --json '{"put":[["scale.gain","const",3],["meter.reading","case",0,0,"012c",900,"012c"]]}'
```

### `sweat bits`

`sweat bits file name bit value --base BASE [--artifact ARTIFACT] [--dry-run] [--test] [--width WIDTH] [--arg ARG]`

Set a slice in a stored integer or byte string at `name`. `bit` counts from zero, least significant bit first, advancing through bytes in file order. `--width` defaults to 1 and allows up to 64 bits within the operand. `value` must fit. Use `--arg` with the operand name from `api` to resolve ambiguity. For a reference, edit the named constant itself.

### `sweat link`

`sweat link file library module --base BASE [--artifact ARTIFACT] [--dry-run] [--test] [--as ALIAS]`

Copy `module` and its transitive dependencies from the SWT5 `library` file. Word sizes must agree. `--as` renames the selected module and rewrites references. Dependencies keep their names. Name collisions fail.

## Execution and testing

`run` and `live` support both formats. The other commands in this section use SWT5. Memory supplied to `layout` or `simulate` must cover the declared span and fit in 8 MiB.

### `sweat run`

`sweat run file [args ...]`

Recreate a temporary local desktop image from the validated program records, pass the remaining arguments through to the [desktop host](#desktop-program-arguments) and return its exit status. The file stays unchanged. SWT5 launches have a 30-second timeout except for a no-argument panel or canvas. Hosted execution excludes physical MMIO and opaque device code.

### `sweat live`

`sweat live file [--frames FRAMES] [--fps FPS] [--headless] [--number NUMBER] [--buttons BUTTONS]`

Watch for compatible revisions in a local supervisor. State survives a compatible swap. Restart for incompatible layouts. `--headless` prints frame reports. Timed loops run at 1–240 fps (default 60), with zero frames meaning until stopped. SWT4 caps a finite run at 100,000 frames. `--number` and `--buttons` default to zero. An SWT5 canvas supplies its own frame number. A visible SWT5 control panel is event-driven. Use headless mode for fixed input and timing.

### `sweat layout`

`sweat layout file [--hex HEX | --stdin] [--set FIELD=VALUE] [--raw]`

Inspect or pack an SWT5 memory window without editing the program. Start with zeroes or supply bytes as hex or raw stdin. Repeat `--set` to assign existing fields in little-endian order. Output includes offsets, sizes, values and full hex. `--raw` emits the packed bytes alone.

### `sweat simulate`

`sweat simulate file [a] [b] [--hex HEX | --stdin] [--steps STEPS] [--trace TRACE] [--function FUNCTION]`

Run a structured SWT5 entry or named function with two optional words (both default zero). Memory starts at zero unless supplied as hex or binary stdin. Set a step cap of 1–100,000,000 (default 1,000,000) and trace 0–4,096 steps (default off). Physical registers use shadow memory. Opaque native instructions require another harness.

### `sweat test`

`sweat test file`

Replay embedded SWT5 `case` records against the simulator and local native worker. Check the return word and any expected final memory. Physical-register programs use only simulated shadow registers. Check the reported case count and scope before drawing conclusions.

## Agent tools

Use a dedicated local directory for `--root`. It is required except for setup or a catalog search. Use `--svd` to pin one offline register map. `--device ISA` permits opaque instruction edits for one freestanding target. It grants no board access. See [MCP and Code Mode](../MCP.md).

For `direct` and `code`, use `--search QUERY` to look up methods without opening a program. Omit `--file`, `--commit` and `--svd` when searching. For program operations, `--file` selects one plain ASCII `.swt` or `.swt.exe` filename within the root. Paths and linked files are rejected. A preview is discarded after the request. To publish, repeat the request with `--write` and `--commit` set to the current file’s 64-character artifact digest, or `new` for a fresh file.

### `sweat mcp`

`sweat mcp [--root ROOT] [--svd FILE] [--device ISA] [--write] [--env ENV] [--direct] [--io-once RECEIPT] [--setup | --config]`

Start a local stdio server with `search` and `execute`. A fresh install supports direct batches. `--direct` forces this mode without a sandbox. `--config` prints client JSON for the chosen workspace instead of starting the server. `--setup` runs separately with optional `--env` and installs the pinned Monty sandbox on supported CPython 3.11–3.14 systems. An existing sandbox can enable Code Mode. Use the same `--env` to select a custom installation. Direct mode excludes setup and environment selection.

For **one reviewed bus operation**, launch a separate server with `--root` and `--io-once RECEIPT`. It uses direct mode and accepts the matching `apply_io` request as its own single-step batch. Do not mix it with writes, device editing, SVD, setup, environment or config flags.

### `sweat direct`

`sweat direct [--root ROOT] [--svd FILE] [--device ISA] [--write] [--file FILE] [--commit COMMIT] [--search SEARCH]`

Run one JSON array from stdin (1–512 calls, up to 256 KiB). A step is `["method", ...args]` or an object with `call` and optional `args`, `kw`, `pick` and `as`. Refer to an earlier named result with `{"$":["label","key"]}`. The response includes the named results if present, otherwise the final result. No virtual environment is needed.

```sh
printf '%s\n' '[["layout"]]' | sweat direct --root . --file meter.swt
```

### `sweat code`

`sweat code [--root ROOT] [--svd FILE] [--device ISA] [--write] [--env ENV] [--file FILE] [--commit COMMIT] [--search SEARCH]`

Read one bounded, Python-like Monty request from stdin (up to 16 KiB UTF-8). Call the same API through `sw` and return a final expression. Install the optional sandbox with `mcp --setup` first. Use `--env` when installed outside the default location.

## Networking and host services

### `sweat serve`

`sweat serve file [--protocol {udp,tcp,http,ws}] [--port PORT] [--limit LIMIT] [--panel] [--stateful] [--raw]`

Run a loopback-only SWT5 server with live revision checks. HTTP is the default (`POST /`). TCP prefixes each message with a four-byte big-endian length. UDP uses datagrams and `ws` uses WebSocket messages. Use port 1–65,535 or leave it at 0 to choose a free port. Limit 0 runs until interrupted. The window and ordinary messages are capped at 1 MiB, with smaller UDP limits.

Ordinary messages replace the window and must cover its span. `--stateful` retains memory and passes a little-endian word and message length instead. `--raw` replies with the resulting buffer in place of decimal text. `--panel` serves browser controls for HTTP programs with controls and excludes both flags.

### `sweat request`

`sweat request file [--hex HEX | --stdin] [--protocol {udp,tcp,http,ws}] --port PORT`

Send one hex or raw stdin message to a local port (1–65,535) using the matching protocol, default HTTP. The SWT5 `file` is the **client**. Its native function consumes the reply, which must cover the client’s span. The report includes response bytes, result and final memory.

### `sweat interact`

`sweat interact file [--limit LIMIT] [--replies REPLIES] [--native] [--grants GRANTS] [--apply RECEIPT]`

Start an SWT5 service conversation with a zeroed window and declared seeds. By default, simulate until completion or the next unanswered event. `--replies` is a JSON file of ordered objects with `event`, optional `status` and optional `hex`. `--native` checks mock turns on the local CPU against simulation. The event limit is 1–64 (default 32). JSON files are capped at 1 MiB and mock reply bytes at 256 KiB in total.

Alternatively, `--grants` selects a [provider permission file](../PROVIDERS.md) and previews possible effects. This excludes `--replies` and `--native`. Only `--apply RECEIPT` with the reviewed grant file dispatches real providers. Native libraries run with the host’s privileges.

## Targets and delivery

`plan` and `adapt` support both formats, as do `fork` and `checkpoint` below. They default to this desktop. `--renderer` applies only to SWT4, defaults to `auto` and accepts `cpu` or `metal`. Metal requires a suitable local Mac canvas and sufficient graphics budget. The remaining delivery commands work with SWT5.

### `sweat plan`

`sweat plan file [--target TARGET] [--renderer {auto,cpu,metal}]`

Check how the program would fit a target, including representation, host availability, memory and native text where applicable. No program is written. For a downloaded image, inspect the plan before adapting it.

### `sweat adapt`

`sweat adapt file out [--target TARGET] [--renderer {auto,cpu,metal}]`

Re-encode the validated program for a fresh destination, keeping its project identity. This uses the destination’s host where applicable. The original stays in place. Existing records must be supported by the selected target.

### `sweat export`

`sweat export file out [--target TARGET] --format {bin,obj,header,hex,portable,map,firmware} [--address ADDRESS] [--stack STACK] [--memory MEMORY] [--symbol SYMBOL]`

Write one SWT5 export to `out`. The target defaults to the saved encoding, or this desktop for a portable input. `portable` always writes the canonical editable program. Choose a concrete target for machine outputs.

| Format | Contents and options |
| --- | --- |
| `bin` | Native function bytes, without a desktop host. |
| `obj` | Relocatable Mach-O, ELF or COFF according to the target. |
| `header` | C/C++ declarations and minimum window size. |
| `map` | JSON symbols, register assignments, code hash and per-record `[offset, size]` in generated text. |
| `portable` | The editable SWT5 document in its portable envelope. |
| `firmware` | Thumbv7-M or RV32IM startup and functions. Supply `--stack` and `--memory`. `--address` sets the load base (default 0). |
| `hex` | Intel HEX at `--address` (default 0). Omit both startup addresses for native text alone or give both for firmware. |

`--symbol` sets the entry name for objects, headers and maps (default `sweat_main`, ASCII identifier up to 63 characters). For firmware, use a four-byte aligned memory window. Align the base and stack to 128 and 8 bytes on Thumb, or 4 and 16 bytes on RV32IM. Check placement and device startup separately. Export never flashes a board.

### `sweat platforms`

`sweat platforms [query] [--start START] [--limit LIMIT]`

Search [platform contracts](../PLATFORMS.md) by optional text. Return 1–64 matches per page (default 12). These describe object and device routes. Use `targets` for installed desktop packs.

### `sweat platform`

`sweat platform name [--file FILE]`

Inspect a lower-case platform ID. Add `--file` to check a particular SWT5 image offline. Both this selector and `handoff --platform` also accept a quoted JSON object up to 1,024 characters with `id`, `base`, `arch`, `abi`, `format` and optional `needs`. A new declaration must match the built-in base object contract exactly.

### `sweat assess`

`sweat assess profile [--file FILE] [--source ID=LOCAL_PATH]`

Audit a local [target profile](../TARGETS.md) (`sweat.target.v1` JSON, up to 32 KiB). `--file` tests the selected binary against the contract. Repeat `--source` up to 12 times to match cited SHA-256 digests against local documents (128 MiB each, 256 MiB total). Sweat does not fetch links, authenticate claims or contact hardware.

### `sweat handoff`

`sweat handoff file --platform PLATFORM --out OUT [--prefix PREFIX]`

For a compatible object route, create a new directory under an existing parent. It contains `sweat.o` or `sweat.obj`, `sweat.h`, `program.swt`, `map.json` and `manifest.json`. `--prefix` names the entry (default `sweat_entry`). The destination project supplies the SDK link, startup, permissions, UI or device setup it needs.

## Devices and board images

Review [the device guide](../DEVICES.md) before active operations. A receipt binds the reviewed inputs. It cannot detect rewiring. The commands below distinguish local image inspection, a preview of a specific binding, an active identification and an authorized operation.

### `sweat svd`

`sweat svd FILE [--query QUERY | --address ADDRESS | --path PATH] [--value VALUE | --plan] [--name NAME] [--offset OFFSET] [--target ISA] [--start START] [--limit LIMIT]`

Read a local [CMSIS-SVD XML map](../DEVICE_MAPS.md) up to 8 MiB. Search by text or address, or select a register or field path. `--value` decodes a supplied register value at that path. Lookup pages hold 1–64 entries (default 12).

`--plan` also requires a path. It proposes declarations using `--name` (default `module.register`), a private shadow `--offset` (default 0) and optional `--target` ISA. These three flags apply only to plans, which exclude paging. No register is read and no program is edited.

### `sweat devices`

`sweat devices [--kind {i2c,spi,gpio,serial,usb}] [--start START] [--limit LIMIT]`

List passive OS metadata, with an optional kind filter. Omit `--kind` to include all kinds. Page size 1–64 (default 24). A USB adapter alone does not establish which board is attached.

### `sweat bus`

`sweat bus file [--name NAME] [--a A] [--b B] [--hex HEX] [--reply PATH=HEX] [--start START] [--limit LIMIT] [--linux DEVICE | --esp32 PORT] [--line ROLE=LINE] [--apply RECEIPT]`

Simulate the selected SWT5 I²C or SPI stream. Supply `--name` when several exist. `--a` and `--b` default to zero. `--hex` initializes memory. Repeat `--reply` for simulated read results only. The operation trace shows 1–128 entries per page (default 12).

`--linux` previews an I²C or SPI device path. `--esp32` previews a binding to a board running SweatBridge through its serial port. Repeat `--line` to bind roles, for example `dc=/dev/gpiochip0:25` on Linux or `sda=21` on a verified board. Binding excludes simulated replies. Add `--apply RECEIPT` only to perform the reviewed transfer.

### `sweat bridge`

`sweat bridge --identify PORT`

**Active.** Open a serial port and ask an already installed [SweatBridge](../host/SweatBridge/README.md) to identify itself. Opening the port can reset the board.

### `sweat esp`

`sweat esp (--setup | --identify PORT)`

Choose one mode. `--setup` installs the pinned local esptool adapter on supported CPython 3.11–3.14 systems. `--identify` **actively resets** a specific board and asks its ROM for the chip and link. This is separate from the SweatBridge protocol.

### `sweat ram`

`sweat ram file --chip {esp32,esp32c3,esp32s3} [--repeat] [--gpio GPIO] [--link {uart,usb}] [--case CASE] [--a A] [--b B] [--hex HEX] [--record RECORD | --address ADDRESS | --offset OFFSET] [--out OUT | --check-report CHECK_REPORT | --port PORT] [--apply RECEIPT]`

Prepare a volatile 32-bit ESP test. A named `--case` replaces `--a`, `--b` and `--hex` (default zero words and zero-filled window). `uart` is the default link and required on classic ESP32. Native USB on C3 and S3 is experimental. Select one location by record path, RAM address or byte offset in the transfer image.

- **Offline.** Preview the transfer, write a new ROM-loadable `.bin` with `--out`, or compare a prior JSON capture up to 64 KiB with `--check-report`. The CPU route allows up to 8,192 data bytes and 32,512 instruction bytes. It excludes opaque code and physical registers and leaves bus operations idle.
- **Board.** `--port` produces a receipt for a planned reset and load. Repeating the reviewed invocation with `--apply RECEIPT` performs the RAM trial. A normal trial requests a restart. Reset loses the loaded program. Never flash this test file.
- **GPIO.** `--gpio` selects an audited, single-pad classic ESP32 program on pin 2, 4, 13, 14, 18, 19, 21, 22, 23, 25, 26 or 27. Confirm wiring first. For eligible timed programs, `--repeat` checks two periods then leaves the pin cycling until reset.

### `sweat onboard`

`sweat onboard file --chip {esp32,esp32c3,esp32s3} [--name NAME] [--a A] [--b B] [--hex HEX] [--period PERIOD] [--line ROLE=GPIO] [--out OUT] [--full] [--hosts HOSTS] [--at AT | --flash-at FLASH_AT | --record RECORD]`

Prepare an ESP bus-runner partition offline. Choose the bus with `--name`, bind its pins with repeated `--line` assignments and supply optional words and initial bytes as for `bus`. A period of 0 runs once. Otherwise allow 50–3,600,000 ms between runs. `--full` combines the partition with a matching host from `--hosts` (default `~/.local/share/sweat/boards/sweat.device.v1`). Use `--out` for a new `.bin` or omit it to inspect only. Neither mode installs the image.

### `sweat recover`

`sweat recover file [--out OUT] [--at AT | --flash-at FLASH_AT | --record RECORD]`

Validate the embedded device data in a saved partition or full runner image. Optionally recover the editable portable program to a new `.swt` with `--out`. Validation covers the data and records. It cannot certify the surrounding firmware.

For `onboard` and `recover`, choose at most one map selector. `--at` counts bytes from the partition start, `--flash-at` from the 4 MiB layout origin, and `--record` finds all derived regions for a path.

## Revisions and tuning

Both formats use external local history by default. `SWEAT_HISTORY_DIR` changes the unencrypted store location from `~/.local/share/sweat-history`. `SWEAT_HISTORY=off` skips recording and local lookup without deleting snapshots.

### `sweat history`

`sweat history file`

Show the reachable local timeline, or a validated embedded journal for a legacy graph. Current files travel as snapshots. Share the history store separately if the receiving machine needs old revisions.

### `sweat diff`

`sweat diff file other`

Compare `file` and `other` of the same format. Report changed records and whether the two project IDs, logical revisions and complete artifacts match. A target-only change can leave program logic identical.

### `sweat restore`

`sweat restore file revision --base BASE [--artifact ARTIFACT]`

Restore a previously available `revision` into the current file as a new event. `--base` must still name the current head. Restoring can return to an earlier logical hash.

### `sweat merge`

`sweat merge file other --base BASE [--artifact ARTIFACT]`

Apply independent changes from `other` to `file` using a common ancestor of the same project. Both histories must make that base available. Resolve conflicting changes before retrying. `other` stays unchanged.

### `sweat fork`

`sweat fork file out [--target TARGET] [--renderer {auto,cpu,metal}]`

Create a copy with a new project ID and independent history. Choose a new target or use the local desktop.

### `sweat checkpoint`

`sweat checkpoint file out [--target TARGET] [--renderer {auto,cpu,metal}]`

Create a clean copy with the same project and a separate local history starting at this snapshot. Recording must be enabled. Existing files and their timelines remain available.

### `sweat tune`

`sweat tune [--sample-bytes N] [--trials TRIALS] [--native]`

Calibrate byte summation on this machine and cache the result under `~/.cache/sweat` or `SWEAT_CACHE`. By default this tests SWT4 kernels. `--native` measures available SWT5 variants and permits `--sample-bytes` from 1 to 8,388,608 (default 1 MiB). Use 3–101 trials (default 7). The native run needs a 32 MiB RAM budget.

### `sweat optimize`

`sweat optimize file [--renderer {auto,cpu,metal}] [--sample-bytes N] [--watch SECONDS] --base BASE [--artifact ARTIFACT]`

Tune a saved **local** desktop program while keeping its logical revision. Adapt foreign targets first. `--sample-bytes` follows `tune --native` and requires an SWT5 `sum8`. `--watch` periodically retests a `sum8` workload in the foreground at a positive interval in seconds. Interrupt to stop. External edits also stop the watcher. Measure your own workload separately.

## SWT4 graphs

Use 1–256 nodes with distinct positive 32-bit IDs. Ordinary inputs must refer to lower IDs. `state` may point forward and updates after the frame. Labels allow 24 printable UTF-8 bytes. A canvas allows 4,096 pixels per axis and 4,194,304 in total. Drawing requires a canvas. `stdout_byte` requires numeric mode.

`OP` and the positional `op` use the following catalog. Check `sweat api` for exact operand order.

| Role | Operations |
| --- | --- |
| Values and inputs | `constant`, `input`, `length`, `sum8`, `byte`, `le32`, `be32`, `frame`, `buttons`, `state` |
| Arithmetic | `add`, `sub`, `mul`, `div`, `mod`, `min`, `max` |
| Bits | `and`, `or`, `xor`, `shl`, `shr`, `popcount`, `swap64` |
| Selection | `equal`, `less`, `signed_less`, `select` |
| Output | `clear`, `rect`, `circle`, `pixel`, `stdout_byte` |

### `sweat init`

`sweat init file [--target DESKTOP] [--renderer {auto,cpu,metal}] [--op OP] [--canvas CANVAS] [--value VALUE] [--label LABEL]`

Create a one-node graph with node 1 as the output. Start with a zero-input `OP` (`input` by default, or `constant`, `length`, `sum8`, `frame` or `buttons`). `--value` defaults to 0 and `--label` to empty. Set `--canvas` to `WIDTHxHEIGHT` for drawing, or `0x0` for numeric output.

### `sweat node`

`sweat node file id op [--value VALUE] [--label LABEL] [--inputs [INPUTS ...]] [--output] --base BASE [--artifact ARTIFACT]`

Add or replace one node. Supply the `id` and `op` before `--inputs`, which takes a variable-length list of ordered input IDs. The inputs and label default to empty and the value to 0. `--output` chooses this node as the numeric output. Only `constant` and `state` may carry nonzero immediates.

### `sweat drop`

`sweat drop file id --base BASE [--artifact ARTIFACT]`

Remove the named numeric ID. The resulting graph must retain a valid output and all referenced inputs. Use `batch` for interdependent changes.

### `sweat batch`

`sweat batch file [--replace] [--output OUTPUT] [--canvas CANVAS] --base BASE [--artifact ARTIFACT]`

Read up to 256 distinct fixed-size records from stdin. Update nodes by ID or start over with `--replace`. `--output` chooses a numeric output ID and `--canvas` changes the dimensions. All changes form a single revision. To remove an ID, supply a replacement set without it.

### `sweat pick`

`sweat pick file x y [--frame FRAME] [--buttons BUTTONS]`

Replay a point `(x, y)` in top-left pixel coordinates. Set `--frame` from 1 to 10,000 (default 1) and optionally hold a decimal button mask. The editor identifies the drawing node and traces its inputs. Offsets refer to the **local replay**. The limit is 500 million frame-pixels and ten seconds.

## Desktop program arguments

These arguments follow the filename in `sweat run file ...` or the executable name in a direct OS launch. For example, `sweat run scene.swt --frame 30 > frame.ppm` captures the final frame. A direct launch uses the existing native executable. Only the editor's `live` command watches for edits during an interactive desktop session.

The built-in hosts take unsigned decimal numbers. Frame counts are 1–100,000. For `--buttons MASK`, bits 0 through 9 are Left, Right, Up, Down, Space, W, S, A, D and Return. Add the values to hold multiple keys, such as 18 for Right and Space. Escape closes an interactive canvas. `--session` is a private worker protocol and is rejected by `sweat run`.

### SWT5 desktop function

`program [A] [B] [--stdin] [--raw] [--repeat N]`

Both words default to 0. Without input the host allocates a zeroed window of the declared span. `--stdin` supplies the whole window, from the declared minimum through 8 MiB. `--repeat` runs the entry 1–1,000,000,000 times (default 1), carrying the result into A and retaining B and the buffer. Output is the final unsigned decimal result or, with `--raw`, the complete final buffer. Service seeds and provider dispatch belong to `interact`.

### SWT5 controls and canvas

- **Controls.** A macOS program with controls opens an AppKit panel on a no-argument launch. `program --ui-test` exercises its interactive controls and prints the final result. On Linux and Windows, use `sweat live` or `sweat serve --panel` for the control UI. An ordinary desktop function call remains available.
- **[Canvas](../CANVAS.md).** A no-argument launch opens AppKit, X11 or Win32. `program --window-frames N` bounds the preview. `program --frame N [--buttons MASK]` writes the last frame as P6 PPM. `program --frames N [--buttons MASK]` writes every frame as concatenated PPM images. Keep the arguments in that order. The canvas retains its memory between frames.

### SWT4 desktop graph

`program [NUMBER] [--stdin] [--frame N] [--buttons MASK] [--pick X Y]`

The number defaults to zero. `--stdin` adds up to 8 MiB of bytes. Numeric graphs print the output node after the requested frames (default 1), unless `stdout_byte` emits the stream. Canvas output is a final P6 PPM. `--pick` prints the hit ID at an in-bounds point, or 0 for no hit. A macOS canvas opens a window unless `--frame` or `--pick` requests a batch result. Only the macOS graph host accepts `--window-frames N` for a bounded window. Linux and Windows graph hosts use PPM output. Use `sweat live` for an interactive graph preview there.

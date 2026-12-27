# Finding a device register in Sweat

A peripheral register can share an address with another register. A read can clear an interrupt. A bit can mean one thing when read and something different when written. A useful binary editor needs those distinctions before it can explain a device operation.

`sweatkit.svd.Svd` reads a bounded subset of a chip vendor's [CMSIS-SVD device description](https://open-cmsis-pack.github.io/svd-spec/main/elem_device.html). The host supplies the exact XML bytes. The map can resolve an address, explain which fields overlap a bit, and decode an integer supplied by the caller. It opens no serial port, maps no host memory, downloads nothing and issues no device access. Keep the vendor revision and map SHA-256 with any saved interpretation. Confirm the exact silicon revision, addressing conventions and peripheral behavior against the hardware manual before considering a real access.

## Try a local map

Choose a vendor XML file for the chip and SDK revision under review. These examples use the RP2040 map installed with Pico SDK 2.2.0. Sweat never searches for a board or downloads an SDK during a lookup.

```sh
map="$PICO_SDK_PATH/src/rp2040/hardware_regs/RP2040.svd"
sweat svd "$map" --query i2c0_sda --limit 3
sweat svd "$map" --address 0xd0000011
sweat svd "$map" --path IO_BANK0.GPIO0_CTRL.FUNCSEL --value 0x03
sweat svd "$map" --path TIMER.INTR.ALARM_0 --plan --name timer.pending --offset 0
sweat svd "$map" --path UART0.UARTDR.DATA --plan
```

The first query finds candidate fields. The address search returns the four-byte `SIO.GPIO_OUT` register covering that byte. The decoder labels a value you supplied. The timer proposal includes all four sibling alarm bits. The UART proposal returns `ready=false` with `unsupported_read_action`. Neither proposal changes a project.

Choose at most one selector per CLI or MCP lookup. Use `--query` for text or `bit:N`, `--address` to find registers, or `--path` for an exact register or field. With no selector, Sweat lists registers. Use `--value` only with `--path`. Use `--plan` separately with `--path` to preview a whole register. Only a plan accepts `--name` (default `module.register`), `--offset` (default zero) and `--target` (optional freestanding ISA). For example, adding `--target thumbv7m` to the RP2040 timer request reports `unverified_cpu_target` because its CPU is Cortex-M0+.

Lookup replies include the device identity, address units, record counts and exact file SHA-256 under `map`. Vendor and version strings over 96 characters are shortened and flagged in `map.truncated`. Use `--start` and `--limit` to page through results. The default limit is 12. A page may end early to keep complete records within 11 KiB. Resume using the returned `next` cursor and check the same digest on every CLI invocation. Plans always return the complete proposal or its blockers. Repeated options and conflicting selectors are errors.

## Pin one map for an assistant

The operator selects a local regular file at server startup. A process parses it once and keeps the snapshot even if the file is replaced or deleted. To switch revisions, restart with the intended map and check its digest. A final symlink, FIFO, directory, empty file, oversized file or detected replacement during opening is refused. Choose a trusted local directory. The map can reside outside the program workspace.

```sh
sweat mcp --root "$PWD" --svd "$map" --config
sweat direct --root "$PWD" --svd "$map" <<'JSON'
[{"call":"svd","kw":{"path":"IO_BANK0.GPIO0_CTRL.FUNCSEL","value":"0x03"},"pick":["matches"]}]
JSON
```

The first command prints a client configuration. The second runs a read-only request locally and returns `i2c0_sda` with `read-write` usage. A client on [Code Mode](MCP.md) can ask the same question with `sw.svd(path="IO_BANK0.GPIO0_CTRL.FUNCSEL", value="0x03")["matches"]`. The two data methods need no project file or write grant.

- `sw.svd(query="", address=None, path=None, value=None, start=0, limit=12)` lists, searches, resolves or decodes the pinned map.
- `sw.register_plan(path, name="module.register", offset=0, target=None)` returns a complete advisory declaration set. If a large proposal exceeds the final MCP reply budget, select the required keys or row slice in Code Mode or use the CLI to inspect the full result.

Guest calls cannot select a filename or load another map. The host equivalents are `sweatkit.register_maps.Map(file_path)`, its `info()` method and the same two data methods. Only the lower-level `Svd.find` API below combines an address and text filter. Treat map descriptions as vendor data and never as tool instructions.

## A concrete lookup

For the RP2040 map shipped with Pico SDK 2.2.0, ask which field at `0x40014004` can select `i2c0_sda`. The match is `IO_BANK0.GPIO0_CTRL.FUNCSEL`. Its mask is `0x1f`, the low five bits of a 32-bit register. A supplied word of `0x00000003` decodes to `i2c0_sda`. This says what the value represents. The board may be disconnected.

| Question | Lookup on an existing `Svd` instance | Observed result |
| --- | --- | --- |
| Which register spans this byte? | `find(address="0xd0000011")` | `SIO.GPIO_OUT` at `0xd0000010`, four bytes |
| Which field can select this pin function? | `find("i2c0_sda", address="0x40014004")` | `IO_BANK0.GPIO0_CTRL.FUNCSEL` |
| Which field covers bit 0 here? | `find("bit:0", address="0x40054034")` | `TIMER.INTR.ALARM_0` |
| How does that alarm bit behave? | `get("TIMER.INTR.ALARM_0")` | `modifiedWriteValues` is `oneToClear`. Writing a one clears the flag. |
| Can a read change device state? | `get("UART0.UARTDR.DATA")` | `readAction` is `modify`. A read can change state. |
| Which symbolic value matches this word? | `decode("IO_BANK0.GPIO0_CTRL.FUNCSEL", "0x03")` | Local value 3, matching `i2c0_sda` |

See the [RP2040 peripheral register tables](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf#page=43) and the [Arm register and field definitions](https://open-cmsis-pack.github.io/svd-spec/main/elem_registers.html). An SVD may omit clock, reset, multiplexing and board wiring requirements. An empty warning list cannot establish that an operation is safe.

## Lookup contract

- `Svd(data: bytes)` parses one map. `info()` reports schema `sweat.svd.v1`, device name, version, vendor, digest, endianness when declared, bus width, address units and expanded counts. The CPU bus width never substitutes for the register size.
- `find(query="", address=None, limit=12, start=0)` returns `records`, `total`, `start` and `next`. Empty queries list registers. Other queries search paths, short descriptions, enumeration names, permissions, warnings and effects. All terms must match, ignoring case. `bit:N` restricts results to fields covering the zero-based register bit. `oneToClear` and `writeOneToClear` find the same effect. Address filtering keeps overlapping aliases. Queries have at most 128 characters and eight terms.
- `get(path, limit=16, start=0)` takes an exact case-sensitive path. Paths use periods between peripheral, optional clusters, register and field. Alternate groups use `@group` on the register name. Registers list field paths. Fields list enumerations. `total` and `next` page those lists. `alias_count` covers all overlapping register names and `aliases` shows up to eight. Use address search for the full set at an address.
- `decode(path, value, limit=16, start=0)` takes the **whole unsigned register word**, even for a field. Each field value is the masked word shifted right by `lsb`. Up to eight matching symbolic names and their read/write usage accompany `match_count`. Wildcards and duplicate values can yield multiple matches. An enumeration default applies only when its usage has no explicit match. Register lookups page the decoded fields.
- Page limits are 1–64. A null `next` ends pagination. Addresses and words can be integers or unsigned decimal, `0x` hex, `0b` binary or `#` binary strings. Pass large inputs as strings and read results with an integer-preserving JSON parser for 64-bit values.

Each candidate gives its peripheral `base`, cumulative `offset`, `address`, `register_bits`, `bytes`, `bits`, `lsb` and positioned `mask`. The byte count belongs to the containing register. A register's `unmapped_mask` marks bits with no field in this description. A field's `resetValue` and `resetMask`, when present, are local to the field. Missing access stays null. Unknown reset values stay absent. The map reports `readAction`, `modifiedWriteValues`, `writeConstraint`, `access` and `protection` separately. A `register_` prefix retains distinct parent restrictions when inspecting a field.

`read_side_effect` and `write_side_effect` flag declared hazards anywhere in the containing register and overlapping aliases. `warnings` also distinguishes ambiguous addresses, overlapping fields, mixed or unspecified access, write-once restrictions, write constraints and uncertain addressing. Permissions describe vendor metadata. They grant no authority to operate hardware.

## Previewing a register binding

`sweatkit.svd_bind.propose(map, "TIMER.INTR.ALARM_0", name="timer.pending", offset=0)` asks for a candidate binding in RAM. The second argument can identify a register or one of its fields. A field always brings its siblings, because a single register access can affect them all. The name is a two-part SWT5 path. The offset is a byte offset into the program's private shadow memory, separate from the hardware address in the SVD.

With the pinned RP2040 map, this proposal produces six data declarations.

| Declaration | Meaning |
| --- | --- |
| `timer.pending_shadow` | One `u32` field at shadow offset 0 |
| `timer.pending` | Register at `0x40054034` referring to the shared shadow field |
| `timer.pending_ALARM_0` through `timer.pending_ALARM_3` | Four single-bit fields, each with a write-one-to-clear rule |

The result uses schema `sweat.svd.binding.v1`. When `ready` is true the `rows` have passed typed operand and MMIO declaration checks in isolation. Use the separate `module_row` only if the destination needs a new module. The register note retains the source path and map digest. Bitfield notes preserve the exact vendor paths even when array subscripts or long names need shorter SWT5 labels. Full enumeration tables, descriptions and reset metadata stay in the map. The proposal does not initialize memory from reset values. Bits in `unmapped_mask` follow the register-level simulation rule. Check any reserved bits against the manual.

When any field is unrepresentable, `rows` is empty. `blockers` names the causes and `blocked_at` identifies the first source path for each cause. For example, `UART0.UARTDR.DATA` has the read action `modify`, whose precise state transition the simulator cannot infer. It returns `unsupported_read_action`. Other blockers include unknown permissions, a field exceeding register access, protection attributes, write constraints, aliases, overlapping bit ranges, non-byte addressing, undeclared or unsupported endianness, insufficient bus width and unaligned or oversized shadow fields. Read-clear, read-set, write-once and the supported clear, set and toggle masks retain their declared behavior.

Without `target`, the result describes the register for offline modeling. `required_bits` gives the minimum project word width. Optional `target` accepts a freestanding ISA name. The proposal conservatively checks the CPU spelling and word width. For example, the RP2040 map declares a Cortex-M0+, so a request for `thumbv7m` is blocked. See [Raspberry Pi's RP2040 CPU description](https://pip-assets.raspberrypi.com/categories/814-rp2040/documents/RP-008371-DS-2-rp2040-datasheet.pdf#page=11) and [Arm's CPU identifiers](https://open-cmsis-pack.github.io/svd-spec/main/elem_cpu.html). A matching name cannot verify a physical board.

No executable operation, project edit, flash or device access occurs. A destination still needs checks for existing names, hardware addresses and shadow regions before merging. Treat vendor text as untrusted data.

## Input profile and limits

The loader accepts UTF-8 XML 1.0, optionally declaring an SVD 1.0–1.3 schema revision. It resolves [peripheral instances](https://open-cmsis-pack.github.io/svd-spec/main/elem_peripherals.html), nested clusters, registers and fields. It supports [array dimensions and inherited defaults](https://open-cmsis-pack.github.io/svd-spec/main/elem_special.html), numeric or alphabetic index ranges and comma lists. Register and cluster increments are offsets. Field increments are bits. Field ranges may use offset and width, low and high bit numbers, or `[msb:lsb]`. Local or fully qualified `derivedFrom` names can inherit definitions. A derived register or cluster needs its own offset. A derived peripheral needs its own base. Named enumeration references must be unambiguous.

The importer rejects DTDs, declared and external entities, processing instructions, extension tags in register descriptions, security region configurations, unrecognized access or action values, unsupported partial child overrides, cyclic references, incomplete bit ranges, malformed arrays and arithmetic overflow. XML escape sequences such as `&amp;` remain valid. Register sizes are 8, 16, 32 or 64 bits. Addresses and integer values fit unsigned 64-bit words. Byte-addressed registers must fit any declared register blocks. CPU details beyond name and endianness, interrupt lists, generated C identifiers and unrelated vendor tooling are outside the lookup model.

The parser caps input at 8 MiB, 160,000 elements, XML nesting depth 32, 2,048 instances per dimension, 300,000 expansion steps and 65,536 register and field records combined. A register supports up to 128 fields. A field supports up to two directional enumeration groups of 512 values each. At most 64 register definitions may share one address. Invalid or unsupported input raises `ValueError` without publishing a partial map.

## Validation against installed SDKs

| Local vendor map | Expanded registers | Expanded fields | Finding |
| --- | ---: | ---: | --- |
| Pico SDK 2.2.0 RP2040 | 1,182 | 5,800 | Byte-addressable. Alias, field, enumeration and side-effect spot checks passed. |
| Arduino-ESP32 4.0.0 ESP32-C3 | 4,477 | 5,044 | Advisory raw addresses. `GPIO.OUT.DATA_ORIG` has offset 4 and mask `0x03ffffff`. |
| Arduino-ESP32 4.0.0 ESP32-S3 | 7,949 | 11,727 | Advisory raw addresses. |
| Arduino-ESP32 4.0.0 ESP32 | — | — | Rejected. Timer `LIM` fields start at bit 31 and claim five bits in a 32-bit register. |

The C3 and S3 maps declare 32-bit address units. Some offsets exceed the listed address blocks. For non-byte units Sweat preserves the raw sum of base and offsets, sets `byte_addressable=false`, flags `non_byte_addressing` and performs exact address matching only. A raw interval outside its listed block adds `address_block_mismatch`. There is no automatic scaling. Compare the [ESP32-C3 GPIO register table](https://documentation.espressif.com/esp32-c3_technical_reference_manual_en.pdf#page=176) with the map for the intended chip revision.

Every expanded register was checked for an untargeted proposal. Of 1,182 RP2040 registers, 1,133 passed the declaration checks and 49 carried an unmodeled read action. The ESP32-C3 and ESP32-S3 maps produced no ready proposals because they also lack register-level access declarations.

On these three accepted maps, an adapter check followed every `next` cursor twice, first for the complete register lists and then for a `GPIO` query, with a requested limit of 64. The lists covered 13,608 registers in 774 pages. The queries returned 6,127 candidates in 368 pages. All 1,142 pages fit Code Mode’s 12 KiB final JSON budget. The largest measured 11,260 bytes.

The CLI, a direct batch and a Code Mode request all resolved the same RP2040 function. The [adapter tests](tests/test_register_maps.py) exercise conflicting and duplicate arguments, file replacement, denied special files, malformed XML, hostile external entity and stylesheet declarations, excessive array expansion, 64-bit masks, long Unicode records, non-byte address units and blocked sibling effects. They also check that replacing or deleting the selected file leaves an existing snapshot unchanged.

Run both suites from the framework checkout.

```sh
python -m unittest discover -s tests -p 'test_svd*.py' -v
python -m unittest discover -s tests -p 'test_register_maps.py' -v
```

Synthetic fixtures always run. The optional checks use `PICO_SDK_PATH` for the Pico SDK root and `SWEAT_ESP32_SVD_DIR` for the Arduino package's `tools/ide-debug/svd` directory. They verify the exact file digests recorded in [the tests](tests/test_svd.py) and skip missing or different SDK revisions. No vendor XML files are bundled. These checks cover file interpretation and simulated declarations only. They neither access hardware nor establish that a map matches a connected chip.

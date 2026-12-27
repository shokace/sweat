# Sweat binary formats

This describes Sweat 0.7.1. Use `sweat inspect FILE` for format and identity. `sweat api` lists both wire catalogs and positional operands. Numeric fields below are little endian. [Architecture](ARCHITECTURE.md) explains the execution models. [SWT4 ABI 1](#swt4-abi-1) remains supported.

## SWT5 modules v1

A portable file contains a 64-byte header and a canonical binary document. A desktop file contains a prebuilt OS host with a filled instruction slot and an aligned data directory. A freestanding `.swt` contains a header, descriptor, document and architecture-specific instructions in that order. Preserve the `.swt` when exporting raw instructions, Intel HEX or a relocatable object. A [handoff](PLATFORMS.md) includes a separate portable copy and map. The [ESP32 runner partition](DEVICES.md#standalone-esp32) is a different envelope that embeds a recoverable portable copy.

| Offset in directory | Size | Meaning |
| --- | ---: | --- |
| 0 | 16 | ASCII `SWT5:MODULES:v1!` |
| 16 | 4 | Target ID plus 256 × variant. Zero denotes a portable image. One-based native IDs follow `sweat api` under `native.targets` |
| 20 | 4 | CPU code length in bytes |
| 24 | 4 | Canonical document length |
| 28 | 4 | Presentation descriptor length |
| 32 | 32 | SHA-256 integrity field |
| 64 | variable | Descriptor, then document |

For portable files code and descriptor lengths are zero and the digest covers the document. For native files hash header bytes 16–31 followed by the descriptor and document. The digest excludes the instruction slot, OS wrapper and signature. `verify` reconstructs the complete image using trusted local tools for an exact comparison. A checksum cannot prove origin.

The low eight bits of the target word select the target. The remaining 24 bits hold the variant number. Target 0 requires variant 0. Desktop IDs 1–6 are `macos-arm64`, `macos-x86_64`, `linux-arm64`, `linux-x86_64`, `windows-arm64`, `windows-x86_64`. Freestanding IDs 7–11 are `thumbv7m`, `rv32im`, `aarch64`, `x86_64`, `xtensa`. Registry names for platform integrations have no additional wire IDs.

Variant 0 is the target baseline. Variant 1 selects ARM64 dot product, 2 selects x86-64 AVX2, 3 uses pairwise NEON with bounded halfword accumulation, and 4 uses a four-accumulator AVX2 loop. Variants select byte summation on appropriate desktop targets. The executable has no dynamic feature negotiation. Select a portable copy or adapt to the destination machine before running.

### Descriptor and slots

Every native descriptor starts with an 88-byte prefix consisting of u32 minimum memory span, u32 control count and 80 zero-padded UTF-8 bytes for the title. A program with no presentation has an empty title, zero controls and no additional bytes. A program can select one of two presentation forms.

| Form | Bytes after the prefix |
| --- | --- |
| Control panel | 1–32 entries of 96 bytes in document order. Six u32 values give kind, field offset, event ID, minimum, maximum and initial value. A 72-byte zero-padded UTF-8 caption follows. Kind IDs 1–6 mean button, slider, toggle, number, value and progress. Each binds an aligned u32 field. |
| Pixel canvas | Zero controls. Two u32 values give width and height at directory offsets 152 and 156. The descriptor totals 96 bytes and the document begins at directory offset 160. The desktop image uses a canvas host. |

Nonempty titles contain up to 79 printable UTF-8 bytes. Control captions contain 1–71. The directory offsets above are relative to the magic, which can occur at a different file offset for each host. The canonical records contain all presentation declarations. The editor regenerates the descriptor from them.

The desktop editor chooses the smallest trusted blank host satisfying both capacities.

| Code bytes | Directory bytes including header and descriptor |
| ---: | ---: |
| 4,096 | 16,384 |
| 65,536 | 524,288 |
| 524,288 | 4,194,304 |

The portable document limit exceeds the largest desktop slot. The encoder checks both capacities after generating instructions and the descriptor. A valid portable program can be too large for every installed desktop host.

### Canonical document

The document starts with a 16-byte project ID, u8 word width 32 or 64, u8 entry-name length, reserved u16 zero and u32 count. Then come the entry path and 1–65,535 records in document order. The entire document is capped at 8 MiB. A record begins with its u32 total byte length, u8 opcode, u8 path length, u16 note length and u16 operand count. Path and note bytes precede operands. Each operand has a one-byte tag.

Paths are case-sensitive ASCII, up to 191 bytes total with dot-separated identifiers of 1–63 characters. Each segment starts with a letter or underscore and continues with letters, digits or underscores. Use `module`, `module.member` and `module.function.step` for the three scopes. Notes are limited to 1,024 printable UTF-8 bytes. Lengths count bytes and there is no record padding.

| Operand tag | Payload |
| --- | --- |
| 0 | Unsigned u64 |
| 1 | u8 length and UTF-8 text such as a path or register |
| 2 | u32 length and raw bytes |

Integers retain the full eight-byte payload even in a 32-bit project. The editor accepts JSON transactions as transient input. `records` returns just the record stream. `edit --binary` replaces that stream while retaining the outer project metadata. MCP `pack` and `unpack` convert individual canonical records to and from hex. `ingest` inserts or replaces the rows in a concatenated packet. These conversions leave the wire format unchanged.

### SWT5 opcode directory

The zero-based u8 opcode and positional operands follow the insertion order of [`FORMS`](sweatkit/modules.py). Preserve existing numbers when appending operations. Use `sweat api` under `native.operators` or MCP `describe` for a specific operand contract and word-width restrictions.

```text
00–09  module fn const field window button slider toggle number value
10–19  progress case native lit mov add sub mul and or
20–29  xor addi subi shl shr sar not neg rev16 rev32
30–39  rev64 z8 z16 s8 s16 s32 read write at8 put8
40–49  jump jz jnz je jne jlt jge jslt jsge call
50–59  ret nop fence asset udiv umod madd ror extract sum8
60–69  fadd fsub fmul fdiv at16 at32 at64 put16 put32 put64
```

| Decimal | Operation | Ordered operands | Meaning |
| ---: | --- | --- | --- |
| 70 | `bus` | `protocol address hz mode` | Declare an I²C or SPI stream. |
| 71 | `pin` | `bus role level` | Set an auxiliary role to level 0 or 1. |
| 72 | `pause` | `bus us` | Request a pause in microseconds. |
| 73 | `send` | `bus bytes` | Send a nonempty literal. |
| 74 | `transfer` | `bus bytes field count` | Send a prefix and store the requested reply at the field offset. |
| 75 | `expect` | `bus field pattern mask` | Compare selected bits of the memory window. |
| 76 | `sendmem` | `bus field count` | Send bytes from the field offset. |
| 77 | `repeat` | `bus count bytes` | Send a literal pattern the specified number of times. |
| 78 | `invoke` | `bus function` | Run a structured function on the same window. |
| 79 | `register` | `field address access read_action write_action` | Associate a typed shadow field with an absolute peripheral address. |
| 80 | `bitfield` | `reg lsb width access read_action write_action` | Declare a nonoverlapping slice and its policies within a register. |
| 81 | `rdio` | `dst reg` | Read a register into a word register. |
| 82 | `wrio` | `reg src` | Write a word register to a peripheral register. |
| 83 | `wait_cycles` | `imm` | Wait for a cycle count, literal or named constant. |
| 84 | `canvas` | `width height caption` | Declare the persistent pixel surface. |
| 85 | `service` | `interface method event field count` | Bind an event ID to an interface, method and mailbox. |
| 86 | `seed` | `field bytes` | Initialize a byte range once at interaction start. |

Operations 81–83 are function steps. The other rows in this table are module members. Bus streams take their order from the subsequence referencing the same bus. The [device guide](DEVICES.md) gives adapter and transfer limits. `rdio` and `wrio` use a shadow window in simulation and absolute addresses in supported freestanding images. `wait_cycles` takes 1–1,073,741,823 cycles in a 32-bit project. It needs Xtensa CCOUNT or an accessible RV32IM machine-mode cycle counter. Simulation accounts for cycles without sleeping.

### Mapping bytes to behavior

For example, the constant `scale.gain` with value 2 and no note has this exact 29-byte record.

```text
1d 00 00 00 02 0a 00 00 01 00
73 63 61 6c 65 2e 67 61 69 6e
00 02 00 00 00 00 00 00 00
```

The first ten bytes are the record header. The next ten spell the path. Byte 20 is the integer tag and bytes 21–28 hold its value. In the 755-byte portable meter example the record begins at file offset 460, so the low byte is at 481. Setting bit 0 changes the multiplier to 3. A consistent edit also updates the expected case and recomputes integrity data.

The editor reconstructs ranges from the selected artifact. `sweat context FILE --offset N` uses an absolute file offset. `--pc N` counts bytes from the start of generated text. In MCP, `at(address=A, base=B)` uses the caller's text base to obtain that relative PC. A portable snapshot has no native code offsets. An object section offset is still relative to its file until a linker places it. A physical register address is a separate address space. The [RAM and partition maps](DEVICES.md#reading-an-address) account for their own headers and loader bytes.

`layout` and `at` distinguish record operands, generated instructions, derived data and host regions. A structured `patch` requires expected bytes, an equal-length replacement within one supported span and an unambiguous owning edit. Instruction changes must reproduce the requested bytes through the encoder. Re-query after saving because changes to record sizes, branches, host slots or signatures can move offsets.

### Calling convention and constraints

The logical ABI is `word(a,b,memory,n)`. Word width is per document. The buffer pointer is held separately. `r0` starts as a, `r1` as b, and `n` is the read-only byte length. `r2` through `r5` must be initialized. A call shares the window, returns r0 and invalidates r1–r5. A function ends in a return or an unconditional jump. Calls must be acyclic with depth at most 64. Every register read must be initialized on all incoming paths.

Static fields must be naturally aligned and fit the maximum 8 MiB window. The caller must supply at least the declared span. Indexed operations use element indices. An out-of-bounds indexed load yields zero. An out-of-bounds store is ignored. Branches target steps in the same function. The native entry is first, followed by other functions in declaration order. On-chip instructions can use different physical register bindings, shown in context. A `native` function contains only opaque, ISA-specific bytes and is restricted to freestanding output. Its behavior is outside the simulator's guarantees.

A `case` holds two input words, input bytes, expected result and optional expected final bytes. Its input must cover the declared span. A nonempty final buffer has exactly the input length. The span accounts for declared fields, bus operations, pixel storage, mailboxes and seeds.

### Host memory contracts

**Canvas.** A frame starts with `r0` equal to the one-based frame number and `r1` equal to the held-button mask. The first `4 × width × height` bytes are persistent, tightly packed RGBA pixels in top-left row order. The remaining bytes can hold application state. Each dimension is 1–4096 and the entire window must fit in 8 MiB. A `put32` index is `y × width + x` and the word is `0xAABBGGRR`. Presentation ignores alpha. The native host retains pixels between frames. See [canvas input and capture](CANVAS.md).

**Service.** The interface uses identifier paths and the method is one identifier. Each event is a distinct, positive u32. The mailbox starts at an aligned u32 field. Relative offsets 0 and 4 hold little-endian u32 payload length and response status. Offset 8 begins the payload of at most `count` bytes. Capacity can be zero. Mailboxes can share exactly the same range or be disjoint.

**Seed and turn order.** A seed contains a nonempty byte string at the referenced field offset. Seeds require at least one service and cannot overlap each other. The [interaction host](PROVIDERS.md) zeroes the window, applies seeds once, then calls the entry with both words zero. Returning zero finishes. A declared event requests a service. The host writes the reply, clears unused payload bytes and calls again with the event ID and reply length. Other memory persists. A plain numeric launch bypasses this protocol. The portable document contains the declarations and seed bytes. Operator grants and live replies remain external.

### Revisions

The portable revision is SHA-256 over `raw`, a zero byte and the canonical portable file. Platform fields and signing are absent from this identity. The exact artifact hash covers the complete saved file. The optional local store records portable snapshots and parent events. Application images have no embedded journal.


## SWT4 ABI 1

A desktop program carries a native host and one 32,768-byte portable page. A standalone portable download contains the page alone. The page offset varies across images. Locate the 16-byte magic in the trusted template. All integers are little endian. The semantic map is also the executable's program data. A separate source tree or sidecar is unnecessary.

| Byte offset in page | Size | Field |
|---|---:|---|
| 0 | 16 | `SWT4:PORTABLE:v1` |
| 16 | 4 | Target number, one-based in `sweat api` order |
| 20 | 4 | Byte sum kernel, 0 linear, 1 four-way, 2 packed |
| 24 | 4 | Metal presentation request, 0 or 1 |
| 28 | 4 | Document length in bytes |
| 32 | 32 | SHA-256 of bytes 16 through 31 followed by the document |
| 64 | 16 | Random project identity |
| 80 | 32 | Reserved, zero in snapshot files. Legacy parent digest |
| 112 | 32 | Reserved, zero in snapshot files. Legacy merge digest |
| 144 | 16 | Four u32 fields for width, height, node count and output ID |
| 160 | 64 × count | Current records in increasing ID order |
| After records | Variable | Zero padding in snapshot files. Older files may contain a validated journal |

The document starts at 64. A record is `<IHH6IQ24s` in Python struct notation. The ID is a nonzero u32. The opcode and arity are u16. Six u32 slots carry ordered input IDs, followed by a u64 immediate at record offset 32 and a printable UTF-8 label up to 24 bytes at offset 40. Zero-fill unused space. Only constant and state accept immediates. Labels are data and affect revision identity. Obtain the exact wire order, effects and argument names from `sweat api`. For existing programs, `inspect` returns absolute file offsets and dependency edges. `pick` reports offsets in its local replay image.

### Evaluation

The host evaluates all records once per frame in ascending order. All ordinary dependencies must have smaller IDs. State can reference any existing node. All state reads see the old values until the frame ends, then all state updates take effect together. Frame numbering starts at one. Arithmetic wraps modulo 2^64. Shifts use the low six bits. Division by zero returns zero and remainder by zero returns the dividend. Comparisons return 0 or 1. Only signed_less interprets both arguments as signed for comparison. The select operation chooses the second input for a nonzero test. All operands are evaluated.

The optional command-line number is unsigned decimal, default zero. Use --stdin for up to 8 MiB of binary input. Byte and word indexes are zero-based. Read overrun exits with status 3. Invalid host arguments or layout exit with 2. Output errors may exit with 4. stdout_byte writes the low eight bits in execution order and suppresses normal numeric output. A numeric program normally prints the output node's value at the final frame.

A canvas starts black each frame. Colors are 0xRRGGBB. Coordinates are signed, relative to the top left. Rectangles exclude their right and bottom edges, circles include their boundary, and later drawings cover earlier ones. Centers outside ±65536 and dimensions or radii over 65536 are ignored. Canvas operations return zero. Output is a native Mac window or P6 PPM. Use --frame N for the final image after N frames. Input mask bits 0 through 9 are Left, Right, Up, Down, Space, W, S, A, D and Return. Escape closes interactive windows.

### Current snapshots and external history

New files use ABI 1 with a document length of exactly 96 + 64 × record count. Both former ancestry fields are zero. The remainder of the page is zero padding. File size stays fixed so native offsets and host packs are stable. The page has no path or reference to a history database.

The logical revision is SHA-256 over the ASCII domain `SWT4:logical`, one zero byte and the current document. The document includes the project ID, zero reserved fields, canvas, output, labels and records. An artifact ID hashes the entire executable. Neither digest establishes authorship.

The separate Sweat History store deduplicates canonical documents by logical revision. Events reference parent events, optional merged revisions and timestamps. Local file associations choose a branch. If a file moves, the most recent matching content in the same project supplies a fallback. Identical current content alone cannot distinguish two past timelines on a new machine. The editor uses validated graph data for recovery and rebuilds the native wrapper locally.

### Legacy SWT4 read compatibility

Older revisions include parent and merge digests in their logical hashes. Exact legacy verification retains the old encoding. New saves normalize the current document and archive the previous graphs externally.

Each undo entry begins with the preceding revision's parent and merged digests, followed by its width, height, output and changed-record count as u32 fields. Bit 31 of the count marks compact entries. For each changed ID, store its previous 64-byte record or an ID and u16 0xffff to remove a newly added record. IDs increase strictly within each delta. Older noncompact entries used a zero-filled tail after the ID for deletion. Reconstruction validates each parent digest. A checkpoint ends the journal with the 16 ASCII bytes `SWT4:CHECKPOINT!` and retains the unsupplied parent digest. Older revisions remain in the archived file. A merged parent is a reference only.

### Limits and trust

- 1–256 records. The legacy reader accepts up to 500 embedded revisions within the page size. External history capacity depends on available local storage.
- At most 4,096 pixels per axis and 4,194,304 pixels total. Standalone replay supports 1–100,000 frames. Editor picking limits replays to 10,000 frames, 500 million frame-pixels and ten seconds.
- Readers accept regular files up to 16 MiB. Unsupported operations, bad references, invalid UTF-8, corrupt history and unsupported targets fail closed. A freshly created image uses a trusted local pack and only the validated records from its input. Raw incoming host bytes are never installed by adapt.
- Inspect checks the data page. Verify reconstructs the image from the installed host and compares all bytes, including legacy journals where present and the local ad hoc signature on macOS. This can reject an older legitimate host. Adapt into a fresh file to move to a new pack. Direct OS launch has no editor verification step.

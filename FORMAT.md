# Tears map formats

A `.trs` file starts with a format marker. Existing `.swt` maps use the same bytes. The filename is outside the wire format and the artifact digest. The ordinary editor uses SWT6. [Descriptive recovery maps](#descriptive-recovery-maps) use a separate marker and reader.

## SWT6 binary map, version 1

Each Tears pair has two sibling files. The **native file** contains the complete program for one target. The **`.trs` map** describes its layout, names, relationships and expected behavior. A desktop executable can run without the map. A map alone cannot recover the program.

| Kind | Native file paired with `Probe.trs` | Application offset zero |
| --- | --- | --- |
| `image` | `Probe` for Linux or macOS, `Probe.exe` for Windows | First byte of the OS file, including headers |
| `console`, `canvas` | `Probe` for Linux or macOS, `Probe.exe` for Windows | First supplied byte inside the fixed host |
| `bare` | `Probe.bin` | First byte of the flat image |

The target and kind determine the companion suffix, even when reading on a different OS. The map has no companion path field. Keep the stems identical when renaming. The [file reader](tearskit/pair_io.py) requires single-link regular files and rejects symlinks and Windows reparse points.

- Use a stem matching `[A-Za-z0-9_][A-Za-z0-9_ .-]{0,123}`. Reject `..` anywhere, a trailing space or dot, or a stem already ending in `.trs` or `.swt` in any case.
- Take the part before the first dot and trim trailing spaces. Reject `CON`, `PRN`, `AUX`, `NUL`, `COM0`–`COM9` and `LPT0`–`LPT9` case-insensitively. Append the lowercase suffix `.trs` to the full stem for the map. The legacy suffix `.swt` remains valid. Keep one map per stem. With both present, explicit reads are possible but writes to the pair and automatic map selection for launch are refused.

**Validate in two stages.** Decode the map and verify its payload checksum. Then compare the native file's size and digest and validate the [native layout](#native-layouts) for that target and kind. `inspect --map-only` stops after the first stage. All hashes use SHA-256. They provide no evidence of authorship, safety or correct behavior.

## Wire layout

All offsets and lengths count **bytes**. Integers are unsigned and little-endian. Fields are packed consecutively without implicit padding. `bytes[N]` means exactly N raw bytes. Store digests and project IDs as raw bytes in the order shown by their hex strings.

A `string` is a `u16` byte count followed by that many strict UTF-8 bytes, with no terminator. All text must pass Python's `str.isprintable()`. Reject Unicode general categories beginning with C or Z except for ordinary space (U+0020). Text limits apply to the encoded bytes. Compare strings exactly, without case folding or Unicode normalization, unless specified otherwise.

The map is at most 16 MiB (16,777,216 bytes) including the first 48 bytes. The entire native file is 1 through 8,388,608 bytes (8 MiB). Reject unknown IDs, unknown flag bits, invalid UTF-8, out-of-bounds fields, truncated records and trailing bytes. Check sums and products without wraparound. All intervals exclude their upper endpoint.

### Fixed fields

Offsets are absolute from the beginning of the map. The checksummed payload starts at 48. Its fixed part occupies 124 bytes.

| Offset | Type | Field |
| ---: | --- | --- |
| 0 | `bytes[16]` | ASCII `SWT6:SIDECAR:v1!` |
| 16 | `bytes[32]` | Digest of all map bytes from offset 48 through EOF |
| 48 | `bytes[32]` | Digest of the **entire** native file, including any OS signature |
| 80 | `bytes[16]` | `project` identity, shared across ports and variants |
| 96 | `bytes[32]` | `origin` artifact digest, all zero if absent |
| 128 | `u8` | Target ID |
| 129 | `u8` | Kind ID |
| 130 | `u16` | Flags. Bit 0 includes requirements. Bit 1 includes calibration. |
| 132 | `u32` | Native file size (`binary_bytes`) |
| 136 | `u32` | Application start in the native file (`code_file_offset`) |
| 140 | `u32` | Application length (`native_bytes`), at least 1 |
| 144 | `u64` | `preferred_address` of the first application byte, before any runtime slide |
| 152 | `u32` | Memory `span`, 0 through 8,388,608 |
| 156 | `u32` | Canvas `width` |
| 160 | `u32` | Canvas `height` |
| 164 | `u16` | Dependency count, 0–256 |
| 166 | `u16` | Check count, 0–4,096 |
| 168 | `u32` | Range count, 1–65,535 |

The **artifact** is the digest of the complete map, including its magic and checksum. Compute it separately. It has no field in this map. A port or variant records the source map's artifact in `origin`. A saved measurement records the reviewed baseline's artifact, even when the baseline wins. These are declarations. Validating one pair does not verify its history.

Require `code_file_offset + native_bytes ≤ binary_bytes` and `preferred_address + native_bytes ≤ 2⁶⁴`. For an application offset `r` in `[0, native_bytes)`, the file offset is `code_file_offset + r` and the preferred address is `preferred_address + r`. These formulas do not apply to memory ranges. For `image`, the OS entry is a separate offset within the file.

All map IDs are zero-based, in the order shown.

| IDs | Values in order |
| --- | --- |
| Desktop targets 0–5 | `macos-arm64`, `macos-x86_64`, `linux-arm64`, `linux-x86_64`, `windows-arm64`, `windows-x86_64` |
| Bare targets 6–10 | `thumbv7m`, `rv32im`, `aarch64`, `x86_64`, `xtensa` |
| Kinds 0–3 | `console`, `canvas`, `bare`, `image` |
| Range types 0–4 | `code`, `function`, `data`, `memory`, `feature` |

Desktop targets require `console`, `canvas` or `image`. Device targets require `bare`.

### Variable records

Starting at offset **172**, read these records in order. Counts come from the fixed fields. In particular, range records precede check records.

1. One title string, 0–79 bytes. Always include its length prefix.
2. Dependency strings, each distinct, nonempty and at most 512 bytes. These describe external needs and are never resolved as paths by the reader.
3. Range records.
4. Check records.
5. Requirements if flag bit 0 is set.
6. Calibration if flag bit 1 is set. The map ends immediately after the last present field.

A **named record** consists of a `name` string, a `note` string of 0–1,024 bytes, a `u16` link count and that many `u16` indices. Names match the entire ASCII pattern `[A-Za-z_][A-Za-z0-9_.:-]{0,190}` and are unique across ranges and checks. Each list has 0–256 links, with no duplicates or self-references. An index selects a range in wire order, starting at zero, and must be less than the range count. Forward references are valid. Checks can link to ranges, including features. No link can target a check or a dependency.

A **range** contains `u8 kind` (range type ID), `u32 offset`, `u32 size`, then one named record. The fixed prefix is 9 bytes.

- `code`, `function` and `data` have positive sizes. Each interval must fit the application. They may overlap and occur in any order. Their union must cover every application byte, including any padding within it.
- `memory` has positive size and uses offsets from the start of a separate buffer. Require `offset + size ≤ span`. These intervals can overlap, need not fill the span and contribute nothing to file coverage. Only the fixed hosts supply a buffer. A span in an image or bare map is descriptive.
- `feature` uses zero for both wire fields and omits both fields in the editor's object representation. Each feature needs at least one outgoing link and a directed path to a non-feature range, including `memory`. Cycles are allowed if every feature can reach such a range. To check this, mark all non-features, then follow incoming feature links until no new range is marked. Reject any unmarked feature.

A **check** contains `u32 exit` in 0–255, `bytes[32] stdout_sha256`, a `u16` argument count in 0–16, that many nonempty argument strings of up to 256 bytes each, then one named record. The prefix before the strings and named record is 38 bytes. The digest covers exact standard-output bytes, including any final newline. The exit status is separate. Reading a map never runs a check. [Local execution](#local-checks) applies tighter limits.

## Authoring and normalization

The editor accepts a description object alongside the application bytes. The following are the fields accepted by [`normalize`](tearskit/pair_format.py). Use exact keys and types, arrays for lists, integers for numbers and lowercase hex for digests (64 digits) and project IDs (32 digits). Unknown fields, duplicate JSON keys, booleans in integer fields and floating-point numbers are invalid. Defaults apply to omitted object fields. The wire format always includes the fixed fields, string lengths and counts.

| Field | Rule when creating a pair |
| --- | --- |
| `target`, `kind` | The core requires a concrete target and defaults the kind to `console`. Before normalization, CLI creation resolves an omitted target or `local` to the current machine and defaults a device target to `bare`. |
| `project`, `origin` | A missing project gets 16 random bytes. A missing origin becomes `""`, encoded as 32 zero bytes. An explicit origin digest must be nonzero. For newly authored bytes the CLI and MCP reject a source link on plain creation. Use `port` or `variant` for a source-linked pair. |
| `span`, `width`, `height`, `title` | Numeric fields default to `0`. A canvas requires both dimensions in 1–4,096 and `4 × width × height ≤ span`. Omitting a canvas title defaults to `Tears`. An explicit empty title stays empty. Every other kind requires zero dimensions and an empty title. |
| `load_address` | Defaults to zero. For `bare` it supplies the preferred address. For desktop kinds it must be zero in the description. The reader derives the actual preferred address from the whole file or fixed host. |
| `dependencies`, `checks`, `requires` | Default to `[]`, `[]`, `{}`. An empty requirements object clears bit 0. |
| `ranges` | Required for `image` and for every port or full revision. Otherwise omission creates a single `function` named `entry` at offset zero covering all supplied bytes. An explicit empty array always fails coverage. |

Each range requires `name`, `kind` and, except for features, `offset` and `size`. Each check requires `name` and `stdout_sha256`. Its `args` and `exit` default to `[]` and `0`. Both record types accept `note` (default `""`) and `links` (an array of range names, default `[]` except that features require links). Preserve dependency, range, check, argument and link order. Convert names to range indices only when encoding.

The editor computes the file size, application coordinates, native digest, counts, flags and checksum. `calibration` is read-only evidence added when saving a measurement. It is absent from unmeasured descriptions and cannot be supplied to `normalize`.

## Optional records

### Requirements, bit 0

Offsets are relative to the start of this record. The 14-byte prefix is followed by two strings and two counted lists, in the order shown.

| Relative offset | Type | Field |
| ---: | --- | --- |
| 0 | `u64` | `min_ram_bytes`, at most 2⁶³ − 1 |
| 8 | `u16` | `min_cpus`, at most 65,535 logical CPUs |
| 10 | `u16` | Count of required CPU `features`, at most 64 |
| 12 | `u16` | Count of `exclude_cpu` classes, at most 16 |
| 14 | `string` | `gpu` backend |
| next | `string` | Evidence `note`, at most 512 bytes |
| next | strings | One token per required CPU feature |
| next | raw digests | One `bytes[32]` per excluded CPU class |

On the wire, zero minima, empty strings and zero counts represent omitted keys. At least one field must remain after dropping them. A note alone is valid. In a `requires` object, omit unused keys. Supplied minima must be positive and supplied strings and lists nonempty. The `note` is required with `exclude_cpu`. Each feature and GPU backend must fully match `[a-z0-9][a-z0-9_.+-]{0,62}`. Both lists require unique entries. The editor sorts them in ascending lexicographic order. The reader rejects unsorted wire lists.

Eligibility requires a matching target, all listed CPU tokens, sufficient reported `ram_bytes` and `logical_cpus`, a matching backend on at least one reported GPU if requested, and a `cpu_class` outside the exclusion list. Missing capabilities cannot satisfy a positive requirement. CPU tokens are independent of named `feature` ranges. Dependency strings, notes and a previous calibration's class match do not gate eligibility.

### Calibration, bit 1

A calibration occupies **92 bytes**. It requires a desktop kind, a nonzero origin and 1–8 checks. It can appear with or without requirements.

| Relative offset | Type | Field |
| ---: | --- | --- |
| 0 | `bytes[32]` | `class_id`, hardware class digest |
| 32 | `bytes[32]` | `binary_sha256`, selected native file digest, identical to map bytes 48–79 |
| 64 | `u64` | `baseline_ns`, baseline median in nanoseconds |
| 72 | `u64` | `median_ns`, selected median in nanoseconds |
| 80 | `u64` | `mad_ns`, selected median absolute deviation in nanoseconds |
| 88 | `u8` | `rounds`, 5–31 measured rounds, excluding warmup |
| 89 | `u8` | `wins`, 0 through the round count |
| 90 | `u8` | `candidates`, 2–6 including the baseline |
| 91 | `u8` | `selected`, zero-based index below the candidate count |

Medians are positive. Deviation may be zero. All three are at most 120,000,000,000 ns. Index zero selects the baseline and requires equal medians. For another index, let `n` be rounds, `w` wins and `c` the candidate count. The reader requires all three inequalities.

- `5w ≥ 4n`
- `20 × (c − 1) × sum(binomial(n, k) for k = w…n) ≤ 2ⁿ`
- `20 × median_ns ≤ 19 × baseline_ns + 20`, allowing for rounding

The [measurement policy](tearskit/pair_tune.py) compares complete check suites after one warmup. A sample sums wall time for all cases, including startup, output and supervision. The baseline wins a round if faster than every challenger. A challenger wins if faster than the baseline in that round. Its paired gain is the baseline time minus its own time. The tool compares unrounded samples, then rounds reported medians and deviations to the nearest nanosecond, with ties to even.

An eligible challenger must also have different native bytes, a drop in median time and a median paired gain each at least 5% of the baseline median, and a median paired gain greater than three times the paired gain's median absolute deviation. The tool ranks qualifiers by median, deviation and input order, retaining the baseline if none qualify. **The map contains no raw trials or paired gains.** A reader can check the stored summary for consistency but cannot reproduce the decision or prove that measurements occurred. A variant, full revision or change to native bytes or descriptions drops calibration. A no-op edit preserves it.

### Class digests

Use the [reported hardware fields](tearskit/hardware.py) as inputs to [`classes`](tearskit/pair_profile.py). For each array below, hash the UTF-8 bytes of Python's `json.dumps(array, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)` with no final newline. JSON serves only as hash input.

1. `cpu_class` hashes `[target, processor, cpu_details, sorted_unique_features, translated_probe]`. Sort the distinct feature strings. This digest is used by `exclude_cpu`.
2. `class_id` hashes `[cpu_class_hex, os_version, logical_cpus, ram_bytes, sorted_gpu_pairs]`. Use the 64-character lowercase hex CPU digest. Each GPU contributes `[name, backend]` as strings, sorted by name and then backend, retaining duplicates. This digest is used by calibration.

Missing `cpu_details` defaults to `{}`, missing feature and GPU lists to `[]`, and missing GPU names or backends to `""`. Other missing scalar inputs become JSON `null`. A class match cannot identify a physical unit, manufacturing lot or defects. Remeasure on the destination.

On Linux, CPU details can include counts of cache domains visible to the allowed CPUs. Changing affinity, kernel topology reporting or the probe version can change those digests. Review CPU exclusions and repeat measurements after such a change. Two CPU sets with identical class evidence can still have different performance.

## Native layouts

### Whole image

An `image` supplies the complete desktop file. Start is zero, length equals file size and the preferred address equals the image base. The file must contain exactly one ASCII `SWT6:IMAGE:v1!!!` marker, wholly within the first 4,096 bytes. The marker declares the layout and confers no trust.

The [image reader](tearskit/pair_image.py) accepts a restricted layout. Take nonempty file-backed extents **in header order**, including the PE header extent. The first starts at file offset zero and defines the base by its preferred address. Each subsequent extent starts at the previous end. All must fit, the last ends at EOF and each preferred address equals `base + file_offset`. Zero-fill beyond the file-backed part adds no coverage. A load segment or section cannot be both writable and executable under the platform checks below.

Require a `data` range starting at zero and ending no later than the OS entry. A `function` named `entry` must start exactly at that entry offset, fit wholly in one executable file-backed extent and end no later than the signature start (EOF on Linux and Windows). ARM64 entry offsets must be divisible by four. Only `entry` has a prescribed name. These rules check layout, without validating instructions or proving that an OS will load the file.

#### Linux · ELF64

- Require initial bytes `7f 45 4c 46 02 01 01`, `e_type` 2 or 3, `e_machine` 183 for ARM64 or 62 for x86-64, and `e_version` 1. The ELF header size is 64. The program table starts at `e_phoff ≥ 64` and has 1–256 entries of 56 bytes, all within the file.
- For every `PT_LOAD` (type 1), require `p_filesz ≤ p_memsz` and `p_offset + p_filesz ≤ file_size`. Alignment may be 0 or 1, or a power of two with equal residues of `p_vaddr` and `p_offset` modulo `p_align`. Reject simultaneous write and execute bits (`2` and `1`) in `p_flags`.
- Use `p_offset`, `p_filesz` and `p_vaddr` for the extents. Entry offset is `e_entry − base`.

#### Windows · PE32+

- Require initial ASCII `MZ` and a `u32` at file offset 60 pointing to bytes `50 45 00 00` at offset 64 or later. Machine is `0xaa64` for ARM64 or `0x8664` for x86-64. Require 1–96 sections, executable bit `0x0002` set and DLL bit `0x2000` clear.
- The optional header starts 24 bytes after the signature's start, has at least 112 bytes and magic `0x20b`. Require a nonzero 64 KiB-aligned `ImageBase`. `FileAlignment` is a power of two in 512–65,536. `SectionAlignment` is a power of two at least as large.
- The section table follows the declared optional header, with 40 bytes per section. Require `table_end ≤ SizeOfHeaders ≤ file_size ≤ SizeOfImage`. `SizeOfHeaders` is file-aligned. Count `[0, SizeOfHeaders)` as a non-executable extent at `ImageBase`.
- For every section, require section-aligned `VirtualAddress` (RVA) and `RVA + max(VirtualSize, SizeOfRawData) ≤ SizeOfImage`. Reject simultaneous write and execute bits (`0x80000000` and `0x20000000`). When raw size is nonzero, both it and `PointerToRawData` must be file-aligned. Map those raw bytes at `ImageBase + RVA`. Linearity therefore requires `RVA = PointerToRawData` for each nonempty extent. Entry offset is `AddressOfEntryPoint` directly.

#### macOS · Mach-O

- Require a thin little-endian 64-bit header with magic `0xfeedfacf`, CPU type `0x0100000c` for ARM64 or `0x01000007` for x86-64, and file type 2. Starting at offset 32, read 1–512 commands that exactly consume `sizeofcmds` bytes within the file. Each command is at least 8 bytes and a multiple of 8. Skip other command types by their declared size.
- Each `LC_SEGMENT_64` (`0x19`) has size `72 + 80 × nsects` and `filesize ≤ vmsize`. Reject simultaneous write and execute bits (`2` and `4`) in `initprot`. Use `fileoff`, `filesize` and `vmaddr` for the extents.
- Require exactly one `LC_MAIN` (`0x80000028`, 24 bytes). Its `entryoff` is the entry file offset. Require exactly one `LC_CODE_SIGNATURE` (`0x1d`, 16 bytes). The signature starts at `dataoff`, occupies `datasize ≥ 20` bytes, starts with raw bytes `fa de 0c c0` and ends at EOF. A `data` range must match this exact extent.

### Fixed desktop host

For `console` and `canvas`, the [host reader](tearskit/pair_host.py) checks the [pinned host bank](https://github.com/shokace/tears/blob/v0.9.3/support/README.md) and selects the smallest slot that fits the supplied length. Slot indices 0–3 correspond to 4,096, 16,384, 65,536 and 524,288 bytes. The ZIP member is `<target>-<index>` for console or `<target>-<index>-canvas` for canvas.

Find the unique ASCII markers `SWT6:TEXT:SLOT!!` and `SWT6:HOST:EMPTY!` in the **blank template**. They begin the slot and descriptor respectively. Each marker is 16 bytes and the rest of each reserved area is initially zero. Both areas must end at or before the signature boundary. The final slot starts with the supplied bytes and has zero padding through its capacity, including when the supplied length is below 16. The host calls the function at the start of the slot. Only the supplied bytes need range coverage. An explicit range named `entry` is optional here.

The native size and application start must match the template. Use the template's file-backed region containing the **entire slot** to compute the preferred address. Add the slot's displacement within that region to the executable ELF `PT_LOAD` virtual address, PE `ImageBase + section RVA`, or Mach-O `LC_SEGMENT_64` virtual address. The whole-image linearity rule does not apply to hosts.

The host's packed 160-byte descriptor must match the map exactly. Offsets below are relative to its start in the native file.

| Offset | Contents |
| ---: | --- |
| 0 | ASCII `SWEAT:ABI:00001!`, 16 bytes |
| 16 | Four `u32` fields in order. Desktop target ID **plus one**, application length, zero, then 88 for console or 96 for canvas |
| 32 | 32 zero bytes |
| 64 | `u32` memory span followed by a zero `u32` |
| 72 | UTF-8 title padded with zeros to 80 bytes |
| 152 | `u32` width followed by `u32` height |

All remaining bytes before the OS signature must equal the blank template, with EOF as the boundary on Linux and Windows. The [host](https://github.com/shokace/tears/blob/v0.9.3/host/native.c) calls the supplied function with two unsigned inputs, a buffer pointer and a length. For [canvas](https://github.com/shokace/tears/blob/v0.9.3/host/native_canvas.h) the inputs are frame number and button mask. Row-major RGBA pixels occupy the first `4 × width × height` bytes of the memory span.

### macOS signature handling

For both desktop layouts, the full native digest includes the signature. Parsing an image checks the signature extent and prefix. Parsing a host uses the template's signature boundary and excludes the signature itself from the template comparison. Neither operation authenticates it. On a Mac, `verify` also runs `codesign --verify --strict` for macOS targets. Elsewhere it reports `unchecked-on-this-host` for those targets.

An existing whole image passes through unchanged on creation. Placing bytes in a Mac host or changing Mac executable bytes with a patch requires local ad hoc signing on a Mac. The editor uses 16,384-byte signing pages for ARM64 and 4,096 for x86-64. It verifies the result and requires the file size and all bytes preceding the signature to stay fixed during signing. An image patch cannot move the signature boundary or change the signature directly.

### Bare image

The flat file consists entirely of supplied bytes. Start is zero, length equals file size and the preferred address is the declared load address. For `thumbv7m`, `rv32im` and `xtensa`, require `load_address + length ≤ 2³²`. For `aarch64` and `x86_64`, the general 2⁶⁴ limit applies. The last addressable byte is usable in either case. The reader adds no startup code and requires no particular range name. Device startup and placement remain the author's responsibility.

## Local checks

These are [runner rules](tearskit/pair_checks.py), separate from the wire limits. A map may store checks for any kind. The [local review](tearskit/pair_live.py) requires a matching, eligible desktop target, explicit approval of the exact map artifact, executable permission and successful pair and platform checks. It rejects macOS quarantine or Windows download markers on either sibling where applicable. Execution uses the caller's privileges.

| Kind | Arguments accepted by `test` and `tune` | Standard output to hash |
| --- | --- | --- |
| `image` | None | All output bytes, even when empty |
| `console` | Zero, one or two unsigned decimal inputs | The host prints the unsigned return value in decimal followed by LF |
| `canvas` | Exactly `--frame` and a count in 1–100,000, e.g. `["--frame", "72"]` | The entire final PPM, including the ASCII header `P6\nWIDTH HEIGHT\n255\n` and row-major RGB bytes without alpha |
| `bare` | No local execution | Device-specific |

Numeric arguments must contain 1–20 ASCII digits each and have a value below 2⁶⁴. The capture limit per case is `3 × width × height + 1,024` bytes, hence 1,024 for console and image. `test` runs 1–32 selected cases with a 15-second timeout per case. Use `--case NAME` to select one.

`tune` uses 1–8 cases per pair, a 10-second case limit and a 120-second overall budget. The 2–6 distinct reviewed artifacts must share project, target and kind. Each challenger names the baseline artifact as origin, retains all baseline feature names and matches every check by name, argument list, exit and stdout digest, with no extra checks. The runner uses baseline case order. See the [decision rule](VALIDATION.md#decision-rule).

## Checking an implementation

The [map codec](tearskit/pair_format.py), [profile records](tearskit/pair_profile.py) and [pair reader](tearskit/pair.py) implement these checks. The [bundled examples](https://github.com/shokace/tears/blob/v0.9.3/support/README.md) provide six existing pairs that can be inspected without executing them. In `support/probes-v1.zip`, read `linux-x86_64/Probe.trs` and `linux-x86_64/Probe` as a reference case.

| Value | Expected result |
| --- | --- |
| Map size and artifact | 1,067 bytes, `e8a4c98288653ddfc2ab679b8217fd4932948dfac7ce45ba9c0931824e1c5e57` |
| Payload checksum | `08028a7bd0f86926be4e97d51d4696b2b934e2353229fa7406ff9298206918f7` |
| Native size and digest | 275 bytes, `4ac8b373d980eacba36339d9a197128f028f06ad629f0e5a055ad72311eeec3a` |
| Target ID, kind ID, flags | 3 (`linux-x86_64`), 3 (`image`), 0 |
| Application start, length, preferred address | 0, 275, `0x400000` |
| Variable records | Empty title at map offset 172, two dependencies at 174 and 216, twelve ranges starting at 224, one check at 953 |

Range 6 (`entry`) spans native offsets `[256, 275)`. Range 9 (`math.combine`) spans `[266, 268)` at preferred address `0x40010a`. Range 11 (`result`) is a feature linking to indices 6, 9 and 10. The check `check.result` has no arguments, expects exit 42 and hashes empty stdout. Its single link is `0b 00` at map offset 1,065, pointing to `result`. The map ends there.

For rejection cases, see the tests for [map records and hosts](https://github.com/shokace/tears/blob/v0.9.3/tests/test_pair.py), [whole images](https://github.com/shokace/tears/blob/v0.9.3/tests/test_pair_image.py) and [requirements and calibration](https://github.com/shokace/tears/blob/v0.9.3/tests/test_pair_profile.py).

## Descriptive recovery maps

A program outside the SWT6 layouts can still have a sibling `.trs`. The [SWTR1 reader](tearskit/recover_record.py) uses a distinct envelope. Byte zero is the first file byte. Regions can overlap. No virtual address, ABI, behavior, execution permission or line of descent follows from a description.

| File offset | Length | Contents |
| ---: | ---: | --- |
| 0 | 16 | ASCII `SWTR:SIDECAR:v1!` |
| 16 | 32 | Binary SHA-256 of all bytes from offset 48 through EOF |
| 48 | remainder | One canonical UTF-8 JSON object, with no trailing newline |

The entire record is at most 16 MiB. The canonical encoder sorts object keys, emits non-ASCII characters directly and uses comma and colon separators without spaces. Decoding validates the schema and requires identical bytes on re-encoding. `artifact` is the lowercase SHA-256 of the full record. Checksums detect changes and cannot establish provenance.

- `suffix` is empty or the original spelling of `.exe` or `.bin`. The sibling name is the map stem plus that suffix. No absolute path or directory is stored.
- `size` is a byte count from zero through 2⁶³ − 1. `sha256` is the lowercase hex SHA-256 of the entire companion. The project identifier shown by inspection derives from that digest. An edited copy has a new identifier.
- `format` and optional-value `architecture` name observed file properties. `entry` is a file offset or null. An entry marker need not describe a complete instruction or function. `scope` is `structure`, `opaque` or `limited`. Even a structural description can omit names, sections or symbol details.
- `observations` contains up to 8,192 data or function rows with empty links. For nonempty files, the first row is `file`, spanning the entire file. Empty files have no observed rows. `annotations` contains up to 8,192 user rows. Both arrays are required. Each row has a unique `name`, a printable `note`, a `kind` and `links` using the SWT6 naming and reference limits. A byte row has `offset` and positive `size` inside the file. Annotations may also describe code or a feature. A feature has links instead of a byte extent and must reach a byte row.

Recovery can preserve an exact matching backup, including its annotations. Fresh descriptions use available ELF, PE, Mach-O, WebAssembly or script metadata. Mach-O universal slices have separate observations. Conventional NSIS overlays may expose stored block names. Compressed member contents and signatures remain unverified. Unsupported input still gets a digest and, for nonempty files, a full-file extent. Treat every name, header and annotation as untrusted.

Files up to 8 MiB can be held in memory. Larger files are hashed in full and inspected through a bounded cache of 16 pages of 64 KiB, with at most 64 MiB of page loads per metadata pass. If scanning exceeds its budget, Tears retains the digest and file coverage. Use `read` windows of 1–4,096 bytes for closer inspection. [Recovery](MCP.md#recover-a-missing-map) and ordinary annotation saves never change a companion. A reviewed [binary copy](MCP.md#edit-a-binary-copy) or [label copy](MCP.md#copy-a-display-label) has its own filename, digest, observations and annotations. The new record binds the full edited file, even if the changed spans total only a few bytes.

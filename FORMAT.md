# SWT6 binary map, version 1

A Sweat project has two sibling files. The **native file** contains the complete program. The **`.swt` map** describes its layout, names, relationships and expected behavior. The operating system can run a desktop program without the map. A map alone cannot recover the program.

| Kind | Native file paired with `Probe.swt` | Range offset zero |
| --- | --- | --- |
| `image` | `Probe` or `Probe.exe` on Windows | First byte of the OS file |
| `console`, `canvas` | `Probe` or `Probe.exe` on Windows | First application byte inside the fixed host |
| `bare` | `Probe.bin` | First byte of the flat image |

The map stores no file paths. Keep the two stems identical when renaming. All hashes below use SHA-256. A digest binds bytes together. It provides no evidence of authorship, safety or correct behavior.

## Wire layout

All offsets and lengths count **bytes**. Integers are unsigned and little-endian. Fields are packed consecutively without implicit padding. `bytes[N]` means exactly N raw bytes. A `string` is a `u16` byte count followed by that many UTF-8 bytes, with no terminator. Text must be printable under Python's `str.isprintable()`. All text limits below apply to its UTF-8 encoding.

The map is at most 16 MiB including the first 48 bytes. The entire native file is 1 through 8,388,608 bytes. Reject unknown IDs, unknown flag bits, invalid UTF-8, out-of-bounds fields, integer overflow, truncated records and trailing bytes.

### Fixed fields

Offsets are absolute from the beginning of the map. The checksummed payload starts at 48. Its fixed part occupies 124 bytes.

| Offset | Type | Field |
| ---: | --- | --- |
| 0 | `bytes[16]` | ASCII `SWT6:SIDECAR:v1!` |
| 16 | `bytes[32]` | Digest of all map bytes from offset 48 through EOF |
| 48 | `bytes[32]` | Digest of the **entire** native file, including any OS signature |
| 80 | `bytes[16]` | Project identity, shared across ports |
| 96 | `bytes[32]` | Origin artifact digest, all zero if absent |
| 128 | `u8` | Target ID |
| 129 | `u8` | Kind ID |
| 130 | `u16` | Flags. Bit 0 includes requirements. Bit 1 includes calibration. |
| 132 | `u32` | Native file size |
| 136 | `u32` | Application start offset in the native file |
| 140 | `u32` | Application length, at least 1 |
| 144 | `u64` | Preferred address of the first application byte, before any runtime slide |
| 152 | `u32` | Memory span, 0 through 8,388,608 |
| 156 | `u32` | Canvas width |
| 160 | `u32` | Canvas height |
| 164 | `u16` | Dependency count, 0–256 |
| 166 | `u16` | Check count, 0–4,096 |
| 168 | `u32` | Range count, 1–65,535 |

The **artifact** is the digest of the complete map, including its magic and checksum. It is calculated externally. The editor displays hashes as 64 lowercase hex digits and project identities as 32. An origin can identify a port's source or a measured variant's baseline.

The application interval must fit inside the native file. Its preferred address plus length must be at most 2⁶⁴. For an application-relative offset `r`, the file offset is `start + r` and the preferred address is `address + r`.

All map IDs are zero-based, in the order shown.

| IDs | Values in order |
| --- | --- |
| Desktop targets 0–5 | `macos-arm64`, `macos-x86_64`, `linux-arm64`, `linux-x86_64`, `windows-arm64`, `windows-x86_64` |
| Bare targets 6–10 | `thumbv7m`, `rv32im`, `aarch64`, `x86_64`, `xtensa` |
| Kinds 0–3 | `console`, `canvas`, `bare`, `image` |
| Range types 0–4 | `code`, `function`, `data`, `memory`, `feature` |

### Variable records

Starting at offset **172**, read these records in order. Counts come from the fixed fields. In particular, range records precede check records.

1. One title string, up to 79 bytes.
2. Dependency strings, each distinct, nonempty and at most 512 bytes.
3. Range records.
4. Check records.
5. Requirements if flag bit 0 is set.
6. Calibration if flag bit 1 is set. The map ends immediately after the last present field.

A **named record** consists of a name string, a note string of 0–1,024 bytes, a `u16` link count and that many `u16` zero-based range indices. Names match the entire ASCII pattern `[A-Za-z_][A-Za-z0-9_.:-]{0,190}` and are unique across ranges and checks. Each list has at most 256 links, with no duplicates or self-references. Forward links are valid. Every index must refer to a range.

A **range** contains `u8 type`, `u32 offset`, `u32 size`, then one named record.

- Code, function and data intervals may overlap. Their union must cover every application byte, with no gaps or bytes outside the application.
- Memory offsets refer to the declared memory span. Memory intervals must fit that span and contribute nothing to file coverage.
- All intervals have positive size and an exclusive upper bound. A feature uses zero in both wire fields and omits both fields in the editor's object representation. It must link to at least one range and have a path to a non-feature range. A cycle of features with no such path is invalid.

A **check** contains `u32 exit` in 0–255, `bytes[32] stdout_sha256`, a `u16` argument count, 0–16 nonempty argument strings of up to 256 bytes each, then one named record. The digest covers exact standard-output bytes. The editor reads checks as data. Explicit local execution additionally restricts arguments by kind.

## Optional records

### Requirements, bit 0

| Relative offset | Type | Field |
| ---: | --- | --- |
| 0 | `u64` | Minimum RAM in bytes, at most 2⁶³ − 1 |
| 8 | `u16` | Minimum logical CPUs |
| 10 | `u16` | Required feature count, at most 64 |
| 12 | `u16` | Excluded CPU class count, at most 16 |
| 14 | variable | GPU backend string, evidence note string, feature strings, then one raw 32-byte digest per excluded CPU class |

Zero minima, empty strings and empty lists represent absent fields. At least one field must be present. Each feature and nonempty GPU backend matches `[a-z0-9][a-z0-9_.+-]{0,62}`. Both lists are sorted ascending and unique. The note is at most 512 bytes and is required for exclusions. Eligibility checks the target, available features, memory and CPU minima, GPU backend and exclusions.

### Calibration, bit 1

A calibration occupies **92 bytes**. It requires a desktop kind, a nonzero origin and 1–8 checks.

| Relative offset | Type | Field |
| ---: | --- | --- |
| 0 | `bytes[32]` | Hardware class digest |
| 32 | `bytes[32]` | Selected native file digest, identical to map bytes 48–79 |
| 64 | `u64` | Baseline median in nanoseconds |
| 72 | `u64` | Selected median in nanoseconds |
| 80 | `u64` | Selected median absolute deviation in nanoseconds |
| 88 | `u8` | Measured rounds, 5–31 |
| 89 | `u8` | Wins, 0 through the round count |
| 90 | `u8` | Candidate count including baseline, 2–6 |
| 91 | `u8` | Selected index, zero-based and below the candidate count |

Medians are positive. Deviation may be zero. All three are at most 120,000,000,000 ns. Index zero selects the baseline and requires equal medians. For another index, let `n` be rounds, `w` wins and `c` the candidate count. The reader requires all three inequalities.

- `5w ≥ 4n`
- `20 × (c − 1) × sum(binomial(n, k) for k = w…n) ≤ 2ⁿ`
- `20 × median_ns ≤ 19 × baseline_ns + 20`, allowing for rounding

The [measurement policy](sweatkit/pair_tune.py) applies additional checks to raw samples. The map records the result only. Editing a measured pair invalidates its calibration when the application or its descriptions change.

**Class digests** use compact JSON solely as the hash input, with sorted object keys, ASCII escaping, no spaces between tokens, and UTF-8 encoding. The CPU class hashes the array `[target, processor, cpu_details, sorted_unique_features, translated_probe]`. The hardware class hashes `[cpu_class_hex, os_version, logical_cpus, ram_bytes, sorted_gpu_pairs]` where each GPU pair is `[name, backend]`. These are observed classes. A match cannot identify a physical unit, manufacturing lot or defects. Remeasure on the destination.

On Linux, CPU details can include counts of cache domains visible to the allowed CPUs. Changing affinity, kernel topology reporting or the probe version can change those digests. Review CPU exclusions and repeat measurements after such a change. Two CPU sets with identical class evidence can still have different performance.

## Native layouts

### Whole image

An `image` supplies the complete desktop file. Start is zero and length equals file size. The native file contains exactly one ASCII `SWT6:IMAGE:v1!!!` marker, wholly within the first 4,096 bytes. The marker declares the layout and confers no trust.

File-backed mappings must cover the file from zero to EOF in order, without gaps or overlap, at preferred address `base + file_offset`. Mappings cannot be both writable and executable. Describe the header with a data range at zero ending no later than the entry. A function named `entry` starts at the OS entry offset, lies wholly in one executable mapping and ends before or at the signature boundary. ARM64 entry offsets must be divisible by four.

| System | Layout accepted by the [image reader](sweatkit/pair_image.py) |
| --- | --- |
| Linux | Little-endian ELF64, executable or shared-object type, 64-byte header and 1–256 program headers of 56 bytes each. Use file-backed `PT_LOAD` extents. Entry offset equals `e_entry − base`. |
| Windows | PE32+ executable, DLL flag clear, 1–96 sections, nonzero 64 KiB-aligned image base. File alignment is a power of two from 512 to 65,536. Section alignment is a power of two at least as large. Headers precede mapped sections. Entry offset equals the entry RVA. |
| macOS | Thin 64-bit Mach-O executable, 1–512 load commands, `LC_SEGMENT_64` mappings, one `LC_MAIN` and one `LC_CODE_SIGNATURE`. The latter describes a signature ending at EOF. A data range must cover exactly that signature. The platform manages its bytes. |

### Fixed desktop host

For `console` and `canvas`, the [host reader](sweatkit/pair_host.py) selects the smallest matching slot of 4,096, 16,384, 65,536 or 524,288 bytes in the pinned host bank. The slot begins with the supplied application bytes and uses zero padding. Its first byte is the application entry. The map covers the supplied length. The reader checks the surrounding file against the pinned host, accounting for the descriptor and OS signature.

The host's packed 160-byte descriptor has independent offsets.

| Offset | Contents |
| ---: | --- |
| 0 | ASCII `SWEAT:ABI:00001!`, 16 bytes |
| 16 | Four `u32` fields in order. Desktop target ID **plus one**, application length, zero, then 88 for console or 96 for canvas |
| 32 | 32 zero bytes |
| 64 | `u32` memory span followed by a zero `u32` |
| 72 | UTF-8 title padded with zeros to 80 bytes |
| 152 | `u32` width followed by `u32` height |

Only a canvas has a title or dimensions. Each canvas dimension is 1–4,096. Its RGBA pixels occupy the first `4 × width × height` bytes of the memory span. All other kinds require empty title and zero dimensions.

### Bare image

Only bare targets use `bare`. The flat file consists entirely of supplied bytes. Start is zero, length equals file size and the preferred address is the declared load address. For `thumbv7m`, `rv32im` and `xtensa`, load address plus length must fit within 2³². Device startup and placement remain the author's responsibility.

## Checking an implementation

The [map reader and writer](sweatkit/pair_format.py) and [profile records](sweatkit/pair_profile.py) define the binary encoding. The [whole-image tests](tests/test_pair_image.py) check all six desktop layouts, malformed files, map binding and the local Probe. Verify both file hashes and the native layout before relying on any mapped offset.

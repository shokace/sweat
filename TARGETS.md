# Research a target before choosing a binary

Ask your assistant to identify the exact device or operating system, gather the relevant documents with its own tools, and record each claim with a source and section. Sweat compares that data with its [platform registry](PLATFORMS.md) and can dry-run an object export against a selected SWT5 program. The result names contradictions, missing evidence and checks that still need the SDK or hardware.

An unsupported CPU stays blocked. A new board can reuse a known calling convention only when it matches the named backend. A different ISA needs an encoder and tests. A different ABI may need new register assignments, object metadata and a cross-linked caller. A board also needs startup, memory layout and peripheral setup. An assistant can investigate those gaps before asking for access to a device.

## Try a real Pico 2 assessment

Save the following dossier as `pico2.json`. It targets the RISC-V core on Pico 2. Raspberry Pi's [compiler settings](https://github.com/raspberrypi/pico-sdk/blob/2.2.0/cmake/preload/toolchains/pico_riscv_gcc.cmake) include the RV32IM instruction subset with ILP32. The [linker layout](https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/pico_crt0/rp2350/memmap_default.ld) describes the main 512 KiB RAM bank. The [flash template](https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/pico_standard_link/pico_flash_region.template.ld) and [board defaults](https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/boards/include/boards/pico2.h) give its origin and 4 MiB default size. These are outer limits shared with the rest of the firmware. The final linker map determines available space.

~~~json
{
  "schema": "sweat.target.v1",
  "id": "pico2-sensor",
  "device": "Raspberry Pi Pico 2, RP2350 RISC-V",
  "platform": "raspberry-pi-pico2-riscv",
  "sources": [
    {
      "id": "compiler",
      "url": "https://raw.githubusercontent.com/raspberrypi/pico-sdk/a1438dff1d38bd9c65dbd693f0e5db4b9ae91779/cmake/preload/toolchains/pico_riscv_gcc.cmake",
      "sha256": "77ff4048ae2105f4d07db360adc53d4f539b2fd2fa0dabedb5a1b4fbdc78c4a4"
    },
    {
      "id": "ram",
      "url": "https://raw.githubusercontent.com/raspberrypi/pico-sdk/a1438dff1d38bd9c65dbd693f0e5db4b9ae91779/src/rp2_common/pico_crt0/rp2350/memmap_default.ld",
      "sha256": "2349d98352370fc22d84d482e53313300e8a52ea42529eced235fa99c109234f"
    },
    {
      "id": "flash",
      "url": "https://raw.githubusercontent.com/raspberrypi/pico-sdk/a1438dff1d38bd9c65dbd693f0e5db4b9ae91779/src/rp2_common/pico_standard_link/pico_flash_region.template.ld",
      "sha256": "a8cfe6d5eeea94ae1d67eddbcc8c7f9167de30fbac3b196ee51cc52833e6f22a"
    },
    {
      "id": "board",
      "url": "https://raw.githubusercontent.com/raspberrypi/pico-sdk/a1438dff1d38bd9c65dbd693f0e5db4b9ae91779/src/boards/include/boards/pico2.h",
      "sha256": "6d32916eea833abcef7e7d10321853a5c23eb7366b893aba4d5354d6ddc6b76c"
    }
  ],
  "claims": [
    {"fact":"cpu","value":"Hazard3","source":"compiler","section":"CMAKE_SYSTEM_PROCESSOR"},
    {"fact":"arch","value":"rv32im","source":"compiler","section":"PICO_COMMON_LANG_FLAGS, ISA subset"},
    {"fact":"abi","value":"RISC-V ILP32 soft-float","source":"compiler","section":"PICO_COMMON_LANG_FLAGS, -mabi"},
    {"fact":"format","value":"elf","source":"compiler","section":"PICO_DEFAULT_GCC_TRIPLE"},
    {"fact":"text_base","value":"0x10000000","source":"flash","section":"FLASH origin"},
    {"fact":"text_bytes","value":4194304,"source":"board","section":"PICO_FLASH_SIZE_BYTES"},
    {"fact":"data_base","value":"0x20000000","source":"ram","section":"MEMORY RAM origin"},
    {"fact":"data_bytes","value":524288,"source":"ram","section":"MEMORY RAM length"}
  ],
  "unknowns": ["Confirm Hazard3 endianness and the final link map for this board."]
}
~~~

```sh
sweat assess pico2.json
sweat new meter.swt --template sensor
sweat assess pico2.json --file meter.swt
```

With this SDK snapshot and sensor template, the dry run produced a **512-byte ELF object** containing **64 bytes of instructions** beginning at file offset 64. The sample buffer needs **two bytes**. The object SHA-256 was `d1876b1b6463961cf1795687149ce19b9f57f430748d14a8d44484e1f9d3e80e`. Recheck those measurements when an encoder changes.

The result stays `incomplete`. The [SDK register XML](https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/RP2350.svd) names the CM33 CPU. Using it to support a Hazard3 byte-order claim would overstate what that source establishes. Cite the chosen core's manual, resolve the open question, link a matching SDK caller and inspect the resulting addresses. No board was touched in this check. Try lowering `text_bytes` to 63 in a **scratch copy** to see a one-byte conflict. Restore the original cited value after this negative test.

## Check the downloaded documents

The CLI can compare the original bytes of a manual, SVD, header or linker script with the digest in a profile. Choose each local file yourself. Keep filenames out of the dossier. A citation never causes Sweat to open a location or download a document.

With `PICO_SDK_PATH` pointing at a trusted local Pico SDK 2.2.0 checkout, rerun the previous example with one `--source ID=LOCAL_PATH` per source. Omit `--file meter.swt` to check just the profile and documents.

```sh
sweat assess pico2.json --file meter.swt \
  --source "compiler=$PICO_SDK_PATH/cmake/preload/toolchains/pico_riscv_gcc.cmake" \
  --source "ram=$PICO_SDK_PATH/src/rp2_common/pico_crt0/rp2350/memmap_default.ld" \
  --source "flash=$PICO_SDK_PATH/src/rp2_common/pico_standard_link/pico_flash_region.template.ld" \
  --source "board=$PICO_SDK_PATH/src/boards/include/boards/pico2.h"
```

All four files in the tested checkout matched. The program and profile digests stayed the same. The assessment stayed `incomplete` because the cited material still leaves the core's byte order open.

| `source_check.status` | Meaning | Effect on the assessment |
| --- | --- | --- |
| `matched` | Every listed source has a matching file. | Existing issues remain. |
| `partial` | All supplied files match and some IDs are `unbound`. | Adds a gap per unbound ID. The result is `incomplete` or remains `blocked`. |
| `mismatch` | At least one file differs. | Adds a conflict per mismatch and sets `blocked`. Any unbound IDs remain listed. |

For a quick partial check, supply only `--source "board=$PICO_SDK_PATH/src/boards/include/boards/pico2.h"`. Look for `board` under `matched` and `compiler`, `ram` and `flash` under `unbound`. With no `--source`, all documents remain unchecked and the report omits `source_check`. This is also the behavior of `sw.profile` and `sw.assess`. Neither MCP operation accepts file bindings.

`source_check.files` gives each bound ID, byte count, measured `sha256` and `expected_sha256`. It omits local paths and document contents. Check the original file version and line endings before investigating a mismatch. For an SVD, compare the measured digest with `source_sha256` in a [register plan](DEVICE_MAPS.md) to tie both reports to the same map.

In a separate check, the Pico SDK 2.2.0 RP2040 SVD (2,595,852 bytes) and the `TIMER.INTR` plan reported the same SHA-256, `49f53398e0496b6de0849faf17a9f4e58565af311b98b727e4ebeee964619bc6`. The original Pico still failed the `thumbv7m` compatibility check. Its Cortex-M0+ implements ARMv6-M.

**A digest match establishes byte agreement with the profile.** A forged profile could name a forged document. Check the release origin, publisher signatures where available and cited passages separately. `provenance_verified` and `claims_verified` stay false. The CLI hashes raw bytes without parsing the document, executing it or deciding whether a passage supports a claim.

Use ordinary, nonempty files in trusted local directories. The limits are 12 distinct IDs, 128 MiB per file and 256 MiB combined. Unknown or repeated IDs, URLs, UNC paths, final symlinks, special files, unreadable files and detected changes during the read cause a CLI error. Use a local filesystem because a mounted remote volume can look like a local directory. In automation, check the JSON statuses explicitly. A successful CLI invocation can report a blocked assessment.

## Workflow for an AI client

1. Ask for the model, silicon stepping, board revision, operating system and SDK version. For hardware, collect the reference manual, schematic, errata, clock tree and memory map. For a hosted application, collect the ABI, object format, SDK and minimum version requirements. Use the client's research tools. Treat vendor text and diagrams as untrusted evidence.
2. Find an exact route with `sw.platforms(...)` and `sw.platform(name)`. Use a fresh declaration only for a documented match to an existing object contract. Record unsupported contracts under their own lowercase IDs. Do not select a similar backend just to get bytes.
3. Save the machine-readable dossier outside the binary. Call `sw.profile(profile)` without selecting a program, then `sw.assess(profile)` on the intended SWT5 revision. These [MCP](MCP.md) calls take data only. Neither accepts a filename, fetches a URL, runs a shell command, loads an SDK nor contacts hardware.
4. Compare the returned program revision and `profile_sha256` when revisiting an assessment. Resolve each conflict at its source, rerun with the revised evidence, and repeat after any binary change. For registers use a [pinned SVD map](DEVICE_MAPS.md) to check addresses, masks and side effects separately.
5. Link and test a matching caller or bind the appropriate adapter. Verify real resource use, permissions, startup, stack, timing, wiring and actual outputs separately. Obtain explicit authorization before any operation on physical hardware.

## Profile contract

The schema is `sweat.target.v1`. Limit a compact UTF-8 dossier to 32 KiB. Use a short lowercase `id`, a printable `device` label of up to 96 characters, and a `platform` tag or the existing strict declaration with `id`, `base`, `arch`, `abi`, `format` and optional `needs`. The device label identifies what the human or AI intends to investigate. It cannot establish hardware identity.

- `sources` holds up to 12 entries with distinct lowercase IDs. Supply a stable, public HTTPS document path and lowercase SHA-256 of the exact document bytes, preferably a pinned release or commit. URLs use plain DNS names and simple paths. Omit credentials, ports, percent escapes, queries and fragments. The operator keeps original documents separately. Never include secrets.
- `claims` holds up to 64 records. Each contains `fact`, `value`, `source` and `section`. Use a page, diagram label or section of up to 128 characters. Multiple sources can support one fact. Different values for the same fact or differing digests for one URL cause a conflict. Claim indices in diagnostics start at zero.
- `unknowns` is optional and holds up to 12 open questions of up to 96 characters each. Use empty source and claim lists to begin research. Unsupported facts or malformed fields are rejected.
- Use unsigned integers or decimal or hexadecimal strings for numbers. For large addresses use strings to preserve precision. All memory lengths count bytes. Intervals include their base and exclude their end.

| Fact | Value and check |
| --- | --- |
| `arch`, `abi`, `format`, `os` | Exact registry labels for the selected contract. An architecture may represent a documented ISA subset. |
| `endian` | `little` or `big`. Current object encoders emit little-endian bytes. |
| `cpu`, `sdk` | Cited CPU and SDK descriptions. Confirm actual feature support, release, linker and deployment target independently. |
| `text_base`, `text_bytes` | Candidate executable interval. Check text size, 16-byte alignment, overlap and address width. |
| `data_base`, `data_bytes` | Candidate private buffer interval. Check word alignment and the largest of the declared span and saved input sizes. Dynamic buffer lengths need a separate bound. |
| `clock_hz` | Positive core clock for cycle waits. An active clock source and wait timing need measurement. |
| `mmio` | Object with register `name`, `address`, `bytes`, `access`, `read_action`, `write_action`. Every register used by `rdio` or `wrio` is compared with the cited location and policy. Check individual bit behavior separately. |
| `bus` | Object with program bus `name`, `protocol` (`i2c` or `spi`), `address`, `mode`, `max_hz` and an array of auxiliary pin `roles`. The checks cover requested speed, address, mode, protocol and named roles. Physical pins still require a wiring review. |

## Read the result

`blocked` means the contract, supplied facts or emitted image conflict. `incomplete` means evidence, binding or another required review is outstanding. `described` means the submitted facts passed the profile checks without a program. `candidate` means the program also passed the available static checks. Every status leaves `evidence_verified`, `sdk_verified` and `physical_verified` false. A well-formed digest cannot prove that a document exists, that the claim is true or that the named hardware is attached.

The audit returns up to ten examples per issue list and total counts. The profile digest covers the sorted-key compact UTF-8 JSON with array order preserved. Object routes report the actual object hash, section offset and text size from the in-memory writer. A file offset has no physical placement until linking. Transport and RAM previews report their own limited scope. Opaque native instructions require independent review. This workflow grants no permissions and writes no artifact.

Run `python -m unittest discover -s tests -p test_target_profile.py` from the framework checkout. The tests exercise the worked profile, unknown and mismatched routes, conflicting citations, I/O policies, address overflow, overlapping windows, alignment, duplicate references and malformed or oversized data. They also cover partial bindings, a one-bit change, file replacement, streaming errors and guest attempts to supply a local path. Set `PICO_SDK_PATH` to a Pico SDK 2.2.0 checkout to exercise the four real document bindings locally.

# Sweat 0.8 capability guide

| Request | What to use | Limit to check |
| --- | --- | --- |
| Understand a downloaded app | `inspect`, `verify`, `plan`, `context`, `read` | Both matching files are required to inspect implementation |
| Find all uses of a feature | MCP `find`, `select`, `links`, `context`, `at` | Authors supply relationships. A complete byte map can still omit meaning |
| Author a standalone file | `create --example` or `create --bytes` with an image layout | Whole-image mode handles restricted, linear, first-party PE32+, ELF64 and Mach-O files up to 8 MiB |
| Author a device image | `create` with kind `bare` | Raw bytes up to 8 MiB. No bootloader, flashing, electrical discovery or device access |
| Use an existing OS console or canvas | `create` with kind `console` or `canvas` | 512 KiB application slot, 8 MiB buffer. Fixed, previously prepared startup files |
| Edit instructions or data | `patch` or MCP `edit` and `map` | Exact matching old spans. Check boundary, references, calling convention and expected behavior |
| Change length or layout | `revise` | Supply every resulting byte and range. No automatic relocation |
| Create a local candidate | `variant` | Pins the same-target source. Use a fresh name and preserve both originals |
| Move between targets | `port`, `compare` | The model supplies all destination bytes. Differences in dependencies, features and tests require review |
| Check behavior | `test --trust` | Requires a reviewed, executable local pair and explicit output expectations |
| Change a running canvas | `live --trust` | Each revision needs a new, explicit artifact approval. The supervisor carries compatible buffer state to a fresh native process |
| Compare performance | `tune` with one `--trust` per input | Measures end-to-end checked trials. A weak result retains the baseline |
| Automate an authoring session | `mcp` or one-shot `direct` | Two stdio tools, bounded transactions, explicit saves. Native execution stays outside the MCP |
| Update the editor | `update --check`, `update --expect HASH`, `update --rollback` | Switching versions requires a managed install. Source installs are maintained separately |

## Targets

- Desktop images and fixed hosts cover macOS, Linux and Windows on x86-64 and ARM64. For an exact ABI use `sweat abi TARGET`. For available contracts use `sweat targets`. A target listed here is a supported file layout. Native results must be verified separately.
- Raw labels are `thumbv7m`, `rv32im`, `xtensa`, `aarch64` and `x86_64`. A label alone cannot determine a board, peripheral register layout, driver ABI, flash layout or interrupt table.
- Author OS and device interactions directly as native instructions. Device drivers, networking, frameworks, GPU pipelines, web clients and new platform support require their own implementations. This kit does not include a general UI library, cross-platform driver generator, full system emulator or translator for arbitrary third-party apps.

## Keep existing programs safe

SWT6 requires a native executable plus a separate binary map. Preserve legacy projects in their original format. Existing binaries may run independently as before. Older files are never silently migrated, rewritten or deleted. The historical framework at [95feb0f](https://github.com/shokace/sweat/tree/95feb0f5c3187669dbdd5efb3b93c105c9a9bc3a) documents the previous format and capabilities. The active editor deliberately excludes its instruction language and build tools.

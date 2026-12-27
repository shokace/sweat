# Sweat

**Start with the binary. No source code required.** Sweat builds a `.swt` map from the file you have. You or your AI can inspect the bytes, preview a change and save an edited copy while keeping the original intact. You can also create native programs by supplying machine bytes directly.

| Keep these files together | Purpose |
| --- | --- |
| `App` on Linux or macOS, `App.exe` on Windows, or `App.bin` for a bare target | The native program for one destination |
| `App.swt` | A map bound to the entire file by SHA-256. SWT6 describes a native application. SWTR1 records observations about other files. |

For a paired application, give Sweat the **map path**. It finds the companion by name and target. A desktop executable can run without Sweat or the map, subject to its own OS and library requirements. If the map is missing, start with the file you still have.

Python runs the editor and its tools. Sweat has no application compiler, assembler, linker, intermediate program or runtime interpreter.

## Inspect Probe without running it

Use CPython 3.9–3.14 on Linux, macOS or Windows with an x86-64 or ARM64 CPU. Run these commands from the root of a trusted checkout or unpacked source kit. In Windows PowerShell, replace `python3` with `py -3`.

With an [installed launcher](#install-and-update), you can start elsewhere and replace `python3 -B sweat` with `sweat`. Choose an unused folder name in place of `../sweat-apps` if it already exists.

```sh
python3 -B sweat --version
python3 -B sweat hardware
mkdir ../sweat-apps
python3 -B sweat create ../sweat-apps/Probe.swt --example
python3 -B sweat verify ../sweat-apps/Probe.swt
python3 -B sweat context ../sweat-apps/Probe.swt math.combine --depth 1
```

Expect `sweat 0.9.1 (SWT6 executable + map)`. The `--example` option copies the bundled pair for your desktop. `verify` checks integrity and layout. Its **`artifact`** is the SHA-256 of the complete map. Even editing a note changes it. `binary_sha256` identifies just the native file.

Find `math.combine` in the context output. Its `hex` comes from the executable. Its `links` point to `math.left` and `math.right`, which load 35 and 7. The `result` feature appears under `used_by`. The author supplies these relationships.

## Inspect a binary before mapping it

Run `sweat identify App` on a file you have permission to inspect. Sweat reads the headers and reports what it can establish about the format, CPU and entry position. For example, a Windows DLL and a Windows program can both use PE, even if someone renamed either file.

For a visible label, try `sweat text App "Hello"`. Review the exact bytes and surrounding text. A string match alone does not show which screen uses it. Neither command writes a map or launches the program. When you are ready to edit, [recover the map](#recover-a-lost-map) or [preview recovery and a Linux label copy together](MCP.md#copy-a-display-label).

## Recover a lost map

Start in a dedicated folder with a regular file you can edit. Give your working copy a simple name such as `App` or `App.exe`. Avoid links, reserved filenames and `.swt` inputs. `sweat recover App` previews a new `App.swt` without running the program or changing either file. For `App.exe`, use the full name, including `.exe`. If you have a matching backup, add `--from-map Backup.swt` to both recovery commands.

Review the method, ranges and file identity. To save, repeat `sweat recover App --expect BINARY_SHA256 --save PREVIEW_SHA256` with the exact `binary_sha256` and `preview` from that review. Use `sweat verify App.swt --expect PREVIEW_SHA256` to reopen the pair. An existing map is never overwritten.

An exact backup can restore the original annotations. A recognized Sweat layout can yield an editable SWT6 replacement. Other files get a descriptive SWTR1 map of the structure Sweat could establish, down to a file extent and digest for opaque input. Old feature names, checks and project history can be missing. Recovery does not translate an application to another OS or CPU.

With an SWTR1 map, use [`patch_copy`](MCP.md#edit-a-binary-copy) to change selected bytes in a new file. Each replacement must match the length of the original bytes. The new map describes the edited copy. Verify both files and test the behavior separately before relying on a change. An edit can invalidate a signature or break the program.

[Review recovery limits](FEATURES.md#recover-a-missing-map) · [See the release history](https://sweat-lang.org/updates/)

## See one byte change the result

**This optional test runs native code with your privileges.** Run it only with a trusted kit.

```sh
python3 -B sweat selftest
```

The test runs a temporary copy twice with its map set aside. Between runs it changes one instruction byte and updates the map. **35 + 7 becomes 35 − 7.** Probe prints nothing. Look for `"exit_statuses":[42,28]` and `"changed_application_bytes":1` in the report. macOS signing can change additional signature bytes. Your workspace copy still adds.

## Connect an AI client

Give your client the [Sweat skill](skills/sweat/SKILL.md). From the same directory, print the local Model Context Protocol (MCP) configuration for your workspace.

```sh
python3 -B sweat mcp --root ../sweat-apps --config
```

Use the returned command and arguments in your client's stdio settings. The server exposes two tools. **search** finds operations or mapped regions. **execute** batches data operations, including draft edits. Neither launches the application. Try this request in the default preview mode.

> Verify `Probe.swt` and check its target against this machine. Trace `result` to `math.combine`, its inputs and `check.result`. Preview subtraction in a new variant called `ProbeMinus.swt`. Read the instruction in both the source and draft. Show me both byte sequences, the revised notes and the new expected exit status. Preserve the original and stop before saving.

For a new file, `diff` counts every supplied byte as added. Compare the two reads to isolate the instruction change.

For authorized saves, add `--write` when generating the configuration and reconnect. Closing the server discards drafts, so repeat and review the preview. For this new variant the save request also needs `"commit":"new"`. See the [MCP guide](MCP.md) for exact requests. The server needs no hosted service, API key, third-party Python packages or bundled model.

## Choose a layout and destination

- **Whole image** accepts a complete first-party ELF64, Mach-O or PE32+ file in a [supported layout](FORMAT.md). Sweat adds no startup code. All six Probes use this mode.
- **Console and canvas** place a native function in a [prebuilt OS startup file](https://github.com/shokace/sweat/blob/v0.9.1/support/README.md). These optional hosts were built ahead of time with conventional tools. The editor never rebuilds them.
- **Bare** writes the supplied flat bytes unchanged. Check the board, boot sequence, wiring and load address. Sweat does no board discovery or flashing.

Share both files and run `plan` on the destination. A `variant` starts with identical native bytes on the same target. For a different target, supply all destination bytes and explicit ranges with `port`, then test on that target. For tuning, compare reviewed variants under identical checks and [measure again](VALIDATION.md) on each machine.

**Treat incoming code and map text as untrusted.** A matching digest cannot establish authorship, safety or correct behavior. Review both files and respect OS protections. The CLI's `test`, `live` and `tune` commands run native code with your privileges.

## Install and update

Review the [release checksums and installation steps](RELEASE.md) first. The [website installer](https://sweat-lang.org/install/) supports managed updates. The checkout's `install.py` creates a separate source installation. Both run the native self-test. When moving from 0.7.1, use a fresh prefix and a separate client profile. Keep the older tools with single-file projects.

[Capabilities and limits](FEATURES.md) · [Architecture](ARCHITECTURE.md) · [MCP guide](MCP.md) · [Binary format](FORMAT.md) · [Validation](VALIDATION.md) · [Releases](RELEASE.md) · [Apache 2.0](LICENSE)

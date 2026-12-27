# Sweat

**Straight to binary.** Describe the software you want to your AI. Sweat gives it a way to create the file you run, inspect how that file works and change it again.

The application project is a `.swt` file. There is no separate application source tree to maintain. A native desktop file carries CPU instructions and a map of the records behind them. Your next request can follow a feature to the tests that describe it, the instructions that use it and the exact bytes that need to change.

> I have the Mac app and nothing else. Find how it draws the terrain, change the way the ridges light up, then make a Windows copy. Keep the original file.

Your AI client handles the conversation. Sweat handles binary editing, validation and target encoding locally. You can use the same tools from the command line. See the [workflow](https://sweat-lang.org/), [try the Summit handoff](https://sweat-lang.org/summit/) or [install Sweat](https://sweat-lang.org/install/).

[Complete feature guide](FEATURES.md) · [Architecture and hosting](ARCHITECTURE.md) · [Code Mode MCP](MCP.md) · [Agent skill](skills/sweat/SKILL.md) · [Binary format](FORMAT.md) · [Validation](VALIDATION.md) · [Native comparisons](bench/NATIVE.md) · [Token measurements](bench/CODE_MODE.md)

## Architecture in a minute

Sweat 0.7.1 exposes two MCP tools. `search` finds the few operations needed for the current request. `execute` handles a group of reads, edits and checks as one transaction. Typed operations work in the standard installation. An optional local interpreter lets the agent calculate a batch of changes without sending every intermediate value through the model.

```text
Your request → AI client → local MCP search / execute ─┐
Your terminal → Sweat CLI ────────────────────────────┤
                                                      ↓
                      named records → validation and simulation
                              ↓                       ↓
                   local history           target-specific encoder
                   (optional)                         ↓
                                         .swt on your computer
                                      ↙                       ↘
                           live supervisor               standalone launch
```

* **SWT5** maps paths such as `scale.gain` to binary records and connects them to functions, register inputs, consumers and machine-code offsets. The editor generates CPU instructions during an edit or adaptation. A desktop image calls those instructions directly. Up to 65,535 records fit within the document limit.
* **SWT4** keeps the canvas and graph format for games and existing programs. A native host evaluates up to 256 records in ID order. Picking a pixel can lead an agent to the drawing operation and the records that control it.
* **One logical project, many machine images.** The project ID and portable revision travel with the content. The artifact digest identifies the exact file on one target. Earlier drafts stay in an optional separate local store.
* **No application build command.** The kit includes blank platform hosts. An editor save validates the draft, encodes the new image, signs it where needed and publishes it atomically. A direct launch keeps the image it loaded. `sweat live` watches for compatible changes.

**No hosted virtual environments are required.** The MCP server runs locally over standard input and output. Direct mode uses the standard kit. Optional Code Mode reuses a local Python environment and gives each request a fresh interpreter session. Direct desktop applications run without the editor or Python. A separate [proposal for paid services](ARCHITECTURE.md#open-source-and-paid-services) covers metered cross-platform testing, managed revision storage, device labs and support. The kit is open source under [Apache-2.0](LICENSE). No Sweat account or subscription is required.

| What the AI needs to do | Guide |
| --- | --- |
| Find a record, inspect its exact bytes or change a mapped instruction | [Format](FORMAT.md) and [two-tool authoring](MCP.md) |
| Draw a pixel window, handle keys, capture frames and preserve state | [Native canvas](CANVAS.md) |
| Store a document, access SQLite or call an approved native library | [Operating system services](PROVIDERS.md) |
| Move a function into a desktop, mobile, RTOS or bare-metal project | [Platform contracts](PLATFORMS.md) |
| Investigate unfamiliar hardware, check source files and assess fit | [Target profiles](TARGETS.md) and [register maps](DEVICE_MAPS.md) |
| Trace device I/O, prepare a firmware handoff or run a supported RAM test | [Devices](DEVICES.md) |

## Get started

**[Get the desktop kit](https://sweat-lang.org/install/).** You can [copy a setup prompt for your AI](https://sweat-lang.org/#install) or review and run the [installer](https://sweat-lang.org/install.py) in a fresh directory. The 3.37 MB [first public preview](https://github.com/shokace/sweat/releases/tag/v0.7.1) includes the editor, two MCP tools, the skill and blank hosts for macOS, Linux and Windows on x86-64 and ARM64. Start with `sweat hardware`, `sweat targets` and `sweat templates`. The [release guide](RELEASE.md) lists the checksums and explains how to rebuild the distribution.

Installation and updates are explicit. Run `sweat update --check` to see the latest version and digest. Use `sweat update` to apply it or `sweat update --expect SHA256` to pin the digest you reviewed. If necessary, use `sweat update --rollback` to return to the previous compatible kit offline. Restart an open MCP session and refresh separately copied skills after switching. Your application files and their history stay separate.

### From source

To work on Sweat itself, prepare the blank hosts and install the editor once from this checkout. Source installs follow your checkout. Reinstall after updating it. Use CPython 3.9–3.14 for the CLI and 3.11–3.14 for optional Code Mode. Use `py -3` on Windows and give native Windows files the suffix `.swt.exe`.

```sh
python3 sweat hardware
python3 build_hosts.py
python3 build_native.py
python3 install.py
```

macOS needs the Apple command line tools. Linux needs Clang and LLD. Windows host preparation needs Clang, lld-link and llvm-dlltool. A kit with trusted blank hosts can skip both host preparation commands. The installer tests both formats and puts `sweat` in `~/.local/bin` by default. Change the destination with `--prefix PATH`. The optional live desktop viewer needs Tk.

### Your first native program

```sh
mkdir -p ~/Sweat-Programs
cd ~/Sweat-Programs
sweat new meter.swt --template sensor
sweat context meter.swt scale.gain
sweat test meter.swt
sweat verify meter.swt
printf '\001\054' | ./meter.swt --stdin
```

The result is **600**. The first two bytes encode 300 in network order. The `meter` module decodes them and calls the `scale` module with a gain of two. Try `sweat disasm meter.swt scale.convert` for generated instruction bytes, or `sweat simulate meter.swt --hex 012c --trace 10` for a step-by-step explanation.

### Ask an agent to make a change

Install the complete [Sweat skill](skills/sweat/SKILL.md) folder in your client's skills directory. From a dedicated program directory, print the following local configuration and add it to your client.

```sh
sweat mcp --direct --root "$PWD" --config
```

Try asking the agent to find the meter's calibration factor, raise it to three, check every test vector and report the new reading. The agent can discover operations with `search` and perform the whole preview with `execute`. The default configuration cannot save. A dedicated write-enabled directory and a separate commit guard allow a checked save. [See the complete request, permissions and rollback examples](MCP.md).

For large calculations, run `sweat mcp --setup` once on a supported platform and generate a configuration without `--direct`. The same two tools then accept optional bounded plans in addition to the data form.

### Pick a starting point

| Goal | Start here | What you get |
| --- | --- | --- |
| New module | `sweat new tool.swt --template blank` | Identity function with a named entry, ready for replacement |
| Native UI | `sweat new calc.swt --template panel` | Standalone AppKit panel on macOS, editor panel via `sweat live calc.swt` with Tk |
| Browser UI | `sweat serve calc.swt --panel` | The same controls and native function through a loopback HTTP adapter |
| Service | `sweat serve meter.swt --protocol ws` | Local binary messages over WebSocket. TCP, HTTP and UDP also available |
| Client | `sweat request total.swt --protocol ws --port PORT --hex 012c` | A client program such as `sweat new total.swt --template sum` processes the reply |
| Sensor and register I/O | `sweat new port.swt --template driver --target thumbv7m` | A bit-preserving read, modify and write against a caller-supplied memory window |
| Device routine | `sweat new uart.swt --template uart16550 --target rv32im` | A simulated peripheral and exportable code. Run `sweat simulate uart.swt --hex 000000000020` |
| Integration | `sweat export meter.swt meter.o --format obj` | A linkable object. Header, symbol map, raw machine bytes, portable snapshot and device exports are also available |
| Native graphics | [Ask for a canvas](CANVAS.md#ask-for-a-visual-application) | A desktop executable with editable pixel logic, key input and a capture mode |
| Scene graph | `sweat init scene.swt --canvas 640x360 --op constant --value 0x142235 --label sky` | A starting graph. Add drawing operations and inspect pixels with `sweat pick` |

`sweat link` imports a module and its dependencies. `sweat edit` accepts an atomic set of record insertions, replacements, renames and removals. `sweat bits` changes a bit range within an operand. `sweat api` lists both record formats. See the [skill references](skills/sweat/SKILL.md) for worked examples.

## Edit a running program

Start `sweat new counter.swt --template counter`, then `sweat live counter.swt --headless --fps 2` in one terminal. In a second terminal in the same directory, update both the increment and its expected test result.

```sh
base=$(sweat inspect counter.swt | python3 -c 'import json,sys; print(json.load(sys.stdin)["revision"])')
sweat edit counter.swt --base "$base" --test --json \
  '{"put":[["app.tick.step","addi","r0","r0",4],["app.step","case",0,0,"29000000",45,"2d000000"]]}'
sweat history counter.swt
```

The count advances by four from its current value on the next compatible update. Stop the live session with Ctrl+C. A different project, changed field layout or incompatible panel is rejected. A new standalone launch starts fresh.

### Editing a scene with an AI agent

For a canvas, use `sweat live scene.swt`. Reproduce the desired frame with `sweat pick scene.swt 84 180 --frame 20`. Follow `sweat trace scene.swt ID` to see which records feed an object and whether they are shared. Use `sweat set`, `sweat node` or a guarded `sweat batch`. Preserve state IDs and labels. Compare deterministic rendering with `sweat run scene.swt --frame 20 > frame.ppm`. Live canvas resizing or state layout changes require a restart.

## Move a program between machines

A downloaded executable can contain arbitrary machine code. **Inspect it as data first.** Use your own trusted installation and choose a fresh destination.

```sh
sweat inspect incoming.swt
sweat plan incoming.swt
sweat adapt incoming.swt local.swt
sweat diff incoming.swt local.swt
sweat verify local.swt
```

Adapt validates the portable page, discards the sender’s native host and creates a new executable using a local host pack. When given an older file with an embedded journal, it saves the old snapshots locally and writes only the current program to the new file. The original stays untouched. Verification reconstructs the entire image and compares its bytes. The checks establish consistency with your local tools. They cannot authenticate the author or rule out excessive resource use. Review the operation list before running and redirect unfamiliar binary output to a file.

For a temporary local image, `sweat run incoming.swt 42` performs the same reconstruction before execution. A direct OS launch skips these checks. Files without a supported portable page cannot be adapted.

| Target | CPU options | Standalone output | Verified on |
| --- | --- | --- | --- |
| macOS | ARM64, x86-64 | Console, AppKit panel, canvas, PPM | Apple Silicon and x86-64 via Rosetta |
| Linux | ARM64, x86-64 | Console, X11 canvas, PPM | x86-64 GitHub runner and ARM64 CPU emulation |
| Windows | ARM64, x86-64 | Console, Win32 canvas, PPM | x86-64 GitHub runner and ARM64 CPU emulation |

Use `sweat targets` to list installed packs. With the cross-platform tools above, `python3 build_hosts.py all` and `python3 build_native.py all` produce Linux and Windows hosts for both CPUs. On a Mac it also produces both macOS hosts. Creating macOS images requires local signing on a Mac. Drawing uses the CPU. On supported Macs Metal can present the finished frames.

## Separate local history

Sweat saves the current program in the executable. No earlier records, parent hashes or merge history travel with a new .swt file. You can run, inspect or verify a clean file without the library. Your application needs no database at runtime.

The editor records hardware-independent snapshots in **Sweat History**, a local SQLite store under `~/.local/share/sweat-history`. Override the location with `SWEAT_HISTORY_DIR`. The library is unencrypted and may contain private previous values. Back up the entire directory while no commands are running. Share it only if you intend to share every project it contains. The standalone history tool and the editor use the same storage library. Git is only used to develop the tools.

Set `SWEAT_HISTORY=off` in the editor environment to skip recording and ignore the local library. For example, run `SWEAT_HISTORY=off sweat init scratch.swt` on macOS or Linux. This does not erase existing snapshots. With recording off, adapt older files to a new path before editing so their embedded journals survive in the originals. Checkpoint requires recording.

| Command | Effect |
| --- | --- |
| `sweat history FILE` | List local events reachable from this file, or the validated journal of a legacy file |
| `sweat adapt A.swt B.swt --target linux-arm64` | Write a clean native copy. A matching local timeline stays available on the same machine |
| `sweat diff A.swt B.swt` | Compare current records and native images independently of the library |
| `sweat merge A.swt B.swt --base HEAD_A` | Merge independent changes when a shared base is available locally |
| `sweat restore FILE REV --base HEAD` | Recover previous content as another local event |
| `sweat checkpoint FILE OUT` | Create a clean copy starting a separate local timeline |
| `sweat fork FILE OUT` | Create a new project with independent history |

The project ID stays with the program. The revision identifies its current portable content, and the artifact hash identifies the exact native executable. A restore can return to the same content hash. Local event IDs distinguish repeated saves of that content. Guard edits with `--base` and optionally `--artifact HASH`. The editor checks the original under a writer lock and records the snapshot before replacing the file. A store failure stops the edit. A filesystem failure after the database commit can leave a recoverable extra event.

Existing SWT4 files stay readable. Use `sweat adapt original.swt clean.swt` to migrate a copy and keep the original. Older revision IDs included ancestry and can change on migration. Imported events retain their legacy IDs for restore. Editing a verified legacy file in place archives the validated old chain before replacing the file. On a different machine, earlier versions are available only if you separately transfer the library.

## Hardware and optimization

Sweat probes the CPU, memory and available graphics devices before creation, adaptation, editing and preview. The working buffer budget is the smaller of half the estimated available RAM and a quarter of physical RAM. GPU memory on supported Macs shares this budget. Estimates exclude OS and GUI overhead. Foreign targets start with conservative defaults.

For SWT5, `sweat tune --native --trials 11` compares the supported byte-sum implementations and sets a machine preference. It tests a trusted fixture with a 1 MiB buffer by default. Use `--sample-bytes 1024` for 1 KiB packets or any size from 1 byte to 8 MiB. `sweat tune --trials 11` covers the separate SWT4 graph kernels.

For a specific native program use `sweat optimize FILE --base REV --artifact HASH --sample-bytes 1024`. Its per-project preference on this machine takes precedence over the machine default. The cache expires after seven days and depends on the processor, CPU features, OS, host and generated code. Add `--watch 300` for foreground measurements every five minutes. The watcher stops on external edits. A change to a supported variant requires a 3% median improvement, keeps the logical revision and can replace a live worker at its next input. Check the actual workload separately. See [measurements and limitations](VALIDATION.md).

## Current limits and development

SWT5 uses a maximum 8 MiB document and an 8 MiB input window. Desktop images have fixed host slots up to 512 KiB of code and 4 MiB of map data. Larger portable documents can be split into modules or exported for use with another host. Network adapters are loopback development tools.

Our goal is a workflow for any software on any platform. Today, native execution depends on a supported encoder and ABI. An AI client can research a new target and use `sweat assess` to check evidence against the program. A new ISA needs a tested backend. An SDK object still needs linkage, startup and integration. A recorded physical test covers only the specific board and operation tested. See the [verification report](VALIDATION.md) for what has run where.

The [cross-platform test suite](https://github.com/shokace/sweat/actions/workflows/check.yml) covers macOS, Linux and Windows. Run `python3 -m unittest discover -v tests` after preparing the hosts. See [validation](VALIDATION.md) for optional SDK and CPU emulation checks. `python3 package.py` produces a source kit and checksum using an explicit list of tools and empty hosts. Application images, local caches and generated host packs stay out of Git.

## License

The framework, native hosts and skill are distributed under [Apache-2.0](LICENSE). Keep the [notice](NOTICE) and license with redistributed copies, including the Sweat runtime embedded in desktop applications. Third-party dependencies and your own application content retain their respective terms.

# Everything Sweat can do today

**Sweat 0.7.1 · 27 December 2026**

Tell your AI what the software should do. It can use Sweat to create a binary, run checks, locate the bytes responsible for a feature, and change that same file later. A different AI can open the file and recover its structure without your original conversation.

We tried this with a Mac app that draws a mountain range. A fresh AI session received the app without the original chat or project folder. It added luminous ice to the highest ridges. We ran the edited program on macOS, Windows and Linux. [All 921,600 pixels matched in the frame we checked.](VALIDATION.md#summit)

## At a glance

| Capability | What ships today |
| --- | --- |
| AI connection | Two local MCP tools, 44 distinct method names in the catalog, plus a separately authorized one-use hardware action |
| Binary vocabulary | 87 SWT5 record types and 33 SWT4 graph operations |
| Command line | 55 commands and 11 starting templates |
| Direct desktop output | macOS, Linux and Windows on ARM64 and x86-64, six target combinations |
| Native instruction families | AArch64, x86-64, Thumb-2, RV32IM and Xtensa CALL0, each with a defined subset |
| Platform registry | 50 named routes, including 45 object handoffs and five device adapters. Several share a backend |
| Host kit | Six SWT4 hosts plus 36 SWT5 hosts covering three size tiers with and without a pixel canvas |
| Local services | HTTP, WebSocket, TCP and UDP adapters, a browser control panel, document access, SQLite, clocks and custom native providers |
| Devices | Driver transactions, MMIO, register descriptions, object and firmware exports, ESP32 RAM trials, separate onboard runner |
| Development model | AI client of your choice, local tools, optional history outside the binary, no required hosted development environment |

The counts describe the interfaces. A record can declare a function, describe a control or name a register. It need not correspond to a single CPU instruction. The platform count includes SDK targets and adapters. It is not a count of complete operating systems.

**Detailed inventories** · [Every command and flag](docs/COMMANDS.md) · [Every MCP method and binary operation](docs/OPERATIONS.md) · [Every platform and output](docs/PLATFORM-INDEX.md)

## 1. Create software without an application source tree

- Start from an empty binary project or an editable example. Choose a portable document, a desktop executable or a freestanding target. Windows executable names end in `.swt.exe`.
- Describe behavior to an MCP-capable AI. Use the same binary tools by hand, in a terminal, or in a local integration. No model is embedded in an application.
- Save the current program, tests, labels, structured assets and machine-readable map together. A native desktop image adds its generated instructions and a platform host. Portable pages need an adapter or host to run.
- Run a compatible desktop file directly. Its normal launch needs neither the editor nor Python. A normal launch keeps the image it loaded. Supervised execution enables live changes.
- On save or adaptation, Sweat validates records, generates the target instructions where applicable, selects a host, signs where required and replaces the file atomically. There is no separate application build command. Instruction encoding is real work and happens before launch. The framework, platform hosts and external SDKs have their own preparation steps.

## 2. Give an AI a compact, local development interface

- `search` finds methods, record signatures, templates and workflow guidance by keyword. It supports paging. Optional Code Mode also lets the agent filter the catalog locally.
- `execute` handles one selected file and one request. A data-only list can inspect, combine, edit, simulate, check and summarize. Named results and key paths pass selected data between calls.
- Optional Code Mode runs bounded calculations and loops in an isolated Monty interpreter. It can process a large set of records and send only a short result back to the model. The plan ends with the request.
- Preview without writing. To save, use a write-enabled workspace plus the last exact file digest, or the creation guard for a fresh file. Stale edits fail. A failed operation cancels the draft.
- Generate client configuration, list workspace programs and inspect local hardware. The agent skill includes five guides for MCP, native modules, platform workflows, devices and graphs.
- Run over local standard input and output. Direct mode uses the standard installation. The optional sandbox and serial adapter have separate local environments. An external AI service keeps its own pricing and data rules.
- A direct request can contain up to 512 operations in 256 KiB. Optional code has a 16 KiB limit. Final JSON is bounded to 12 KiB. Large files remain local while the agent asks for slices. [MCP guide](MCP.md)

## 3. Understand a growing binary

Teams often use `.md` files to explain a project's purpose, rules and decisions to AI. A `.swt` file carries a finer map of the program itself. Every structured record has an identity. An AI can ask which records use a value and, in a verified native SWT5 file, locate the instructions and bytes involved. The map describes the Sweat program. Host libraries, outside services and the internals of opaque machine blocks need their own context.

- Organize a project into named modules, functions, steps, constants, fields, UI controls, tests and device declarations. Add notes. Choose an entry point.
- Search by name, operation, note or effect. See what reads or writes a field, which records use a value, where a register came from, which functions call another function and which instruction ranges a record produced.
- Follow the same feature through a file offset, bit position, program-relative instruction offset, supplied text address, object map, supported RAM transfer or flash partition. Recalculate locations after each encoding or link.
- Inspect one record as bytes, receive a digest for a large blob and page through its contents. Inspect whole layouts or filter to individual owners. Ask for validation constraints, operand roles, units, widths, permitted effects and supported architectures.
- Combine modules from another Sweat file with their transitive dependencies. Alias a module, rename paths, insert or remove records, reorder steps, change the entry, replace a section or submit a complete transaction.
- SWT5 supports up to 65,535 records in an 8 MiB document with an 8 MiB data window. Desktop slots top out at 512 KiB of generated code and 4 MiB of program map. Split work across modules or use another host when a slot is too small.
- Named dependencies survive a change of CPU. Opaque native bodies and arbitrary external executables cannot supply this structured information automatically. Dynamic indexing can obscure which memory field a step will touch. [Format and mapping](FORMAT.md)

## 4. Work directly with bits, bytes and instructions

- Encode and decode individual records. Import concatenated canonical records. Read and replace integer operands or individual bit ranges with the least significant bit numbered zero.
- Compare expected bytes before a patch. Use a mask to change selected bits. Inspect document, instruction or file deltas in pages.
- A mapped machine edit must resolve to a structured record and reproduce the proposed bytes when encoded again. Supply a specific replacement record when needed. Ambiguous or unrepresentable changes fail.
- Generate a function for another supported CPU, inspect actual instruction bytes, register bindings and offsets, then compare encodings without executing them.
- Use architecture-specific opaque instruction bytes in a freestanding function when the structured subset cannot express it. MCP needs an explicit matching device target. The author supplies the calling convention, validity and return behavior. This route needs its own target harness and gives up structured simulation and automatic portability for that body.
- These tools edit an owned program image. A supplied load address is interpreted relative to that image. Live reads of arbitrary processes, kernel memory and third-party executables are outside this interface.

## 5. Compute and control program flow

- Choose 32-bit or 64-bit words where supported. Use six working registers, two entry arguments, a read-only buffer length and a shared byte window.
- Load literals, copy registers, reference constants, add, subtract, multiply, multiply-add, divide unsigned values and compute unsigned remainders. Use immediate arithmetic, negation, masks, logical and arithmetic shifts, rotation, extraction, byte reversal, sign extension and zero extension.
- Add, subtract, multiply and divide IEEE floating-point values on supported desktop-class backends. Availability depends on word size and target.
- Declare naturally aligned unsigned 8-, 16-, 32- and 64-bit fields within the project width. Read and write indexed elements, manipulate packets and pixel data, or sum a complete byte window.
- Branch on zero, nonzero, equality, inequality and signed or unsigned order. Jump, loop, call a named function, return a word, insert a no-op, order memory with a fence or wait on a supported device cycle counter.
- Validate reachable code, register initialization, field bounds, branch targets and call structure. Acyclic calls support up to 64 functions on a path. Explicit loops are available. [Operation index](docs/OPERATIONS.md)

## 6. Build windows, interfaces, graphics and games

- **Native pixel windows** work on all six desktop targets. Update an RGBA surface every frame. Read the frame number and held keys. Retain prior pixels and other state. Implement custom drawing, movement, animation, physics, visualizations and input logic.
- Native presenters use AppKit with Metal upload or fallback on macOS, X11 or XWayland on Linux, and Win32 GDI on Windows. The CPU produces the pixels. Metal presentation does not imply a general GPU computing API.
- Keyboard controls include the four arrows, Space, W, A, S, D and Enter. Capture a specific frame or a sequence of PPM images with deterministic held-key input. Run a bounded window preview. Each axis allows 1–4,096 pixels within the shared memory budget.
- **Control panels** support a title, buttons, sliders, toggles, editable numbers, read-only values and progress indicators. Bind controls to fields and events. Use standalone AppKit panels on macOS, the Tk supervisor or a local browser panel. A native pixel canvas and a declared controls panel are distinct modes.
- **SWT4 graphs** support up to 256 numbered records. They can draw a background, pixels, rectangles and circles, respond to input, store state between frames, select values, perform arithmetic, unpack endian-specific input, sum bytes and emit bytes. The native host evaluates the graph.
- For a graph, pick a visible pixel in a reproducible frame, trace the drawing operation back to its inputs and change the responsible records. A custom SWT5 pixel loop requires following its named drawing logic and output checks. Automatic object recognition in an arbitrary framebuffer is unavailable. [Native canvas](CANVAS.md)

## 7. Edit a running program

- Start a supervised session. Change a compatible file while it runs. The supervisor validates the new image, swaps the active worker at a safe boundary and preserves compatible state.
- Keep a counter, input, active frame, compatible fields or pixel data as the logic changes. Use a headless session to automate replay and compare outputs.
- Keep state identifiers and layout stable. A new project, incompatible memory layout, surface dimensions, title or control contract can require a restart. A bare desktop launch does not watch the file.
- A physical RAM trial loads a new image. Editing the Mac copy alone never rewrites an active device.

## 8. Build local websites, servers and clients

- Serve static HTTP assets stored as binary records with routes and media types. Process requests using a native function. Serve a control panel with current bindings, JSON state and event updates.
- Send and receive local HTTP, WebSocket, TCP and UDP traffic. Use binary messages, a length prefix for TCP, unfragmented WebSocket frames, and datagrams for UDP.
- Choose a numeric response or the modified memory window where supported. Make a client process the reply through its own Sweat entry. Retain server state between requests or process independent inputs. Bound the number of requests for tests.
- The shipped network adapters bind to loopback. The server window is limited to 1 MiB. The adapters supply networking around the binary. Public hosting, authentication, TLS termination and arbitrary remote clients require further integration. [Platform workflows](skills/sweat/references/platforms.md)

## 9. Request operating system services

- Declare named events and a shared buffer with optional initial bytes. Ask for one operation, inspect the reply status and payload, then request the next operation or finish.
- Rehearse a sequence using mock replies, pause at an unanswered event and replay supported sequences through a native worker.
- With explicit local grants, read a designated document, create a fresh document, get, put or delete binary SQLite values and read Unix or monotonic nanosecond clocks.
- Call an approved native library through a versioned service interface. Pin the primary library by its SHA-256 digest. Additional SDK behavior needs a corresponding provider. Native providers run with the host's privileges.
- Review a receipt bound to the file, local grants and invocation before a real run. The AI editing session has no ambient filesystem, database or library access. Real external effects are separate from binary rollback. [Service contracts](PROVIDERS.md)

## 10. Research a new platform and adapt a file

- Ask either MCP mode to create a fresh SWT5 desktop file for a specific machine, including a Windows or Linux executable while working on a Mac. The two files share a portable revision. A compatible pack is required, and Mac files need signing on a Mac. Verify the new file and test actual behavior on its target.

- Inspect the development machine's OS, CPU architecture, instruction features, memory budget and reported graphics hardware. List installed target packs. Inspect passive board, USB, serial and Linux bus metadata where available.
- Use the AI client's research tools to obtain the exact vendor manuals, operating system ABI, silicon revision, SDK, schematics, errata, pin assignments and electrical constraints. Sweat accepts a structured evidence profile with document links, hashes, sections, claims and unknowns.
- Verify local document bytes against the named evidence using `--source`. Report matched, mismatched and unbound sources. A hash binds bytes. It cannot verify the publisher or the correctness of a claim.
- Compare a profile against available encoders and a particular program. Inspect word width, calling convention, object format, endianness, instruction size, data needs, memory placement, bus and register requirements. Report conflicts, missing evidence and candidate status.
- Check compatibility before export. A custom descriptor can reuse a matching existing ABI and encoder. An unfamiliar instruction set still needs implementation and testing. Sweat itself does not crawl the internet or infer wiring from a USB adapter.
- Adapt a downloaded structured program to a fresh local image using trusted local hosts. Preserve the portable content and identity. Compare old and new artifacts. Verify reconstruction before launch. Verification checks consistency and does not establish trust in the sender. [Target research](TARGETS.md)

## 11. Export to operating systems, SDKs and bare metal

- Produce native desktop executables on matching hosts. Generate a portable document, raw instruction bytes, an Intel HEX file, a relocatable object, a calling header, a machine map or a supported minimal firmware image.
- Prepare an SDK handoff with the program, object, calling header, map and manifest. Supported object containers are ELF, Mach-O and COFF. A linker chooses the final address.
- Target the listed Apple device, simulator and Catalyst environments, Android NDK, BSD variants, Fuchsia, UEFI, Zephyr, FreeRTOS and an ESP-IDF route. The destination project supplies UI integration, startup, linkage, permissions, signing and packaging as appropriate.
- Use Raspberry Pi OS ARM64, bare-metal AArch64 or Pico 2 Arm and RISC-V mappings. The original Cortex-M0+ Pico requires an instruction subset the existing Thumb-2 backend cannot produce.
- Choose freestanding AArch64, x86-64, Thumb-2, RV32IM or Xtensa CALL0. Respect register conventions, stack alignment, memory layout, supported operations and the caller's responsibilities. [50 platform routes](docs/PLATFORM-INDEX.md)

## 12. Develop low-level drivers and IoT behavior

- Define a named I²C or SPI endpoint. Set address, clock and mode. Drive auxiliary GPIO roles, introduce pauses, transmit bytes, send repeated patterns, capture replies, check masked bits and send a slice of the current data buffer.
- Invoke program logic between transactions, so a response can change the next payload. Simulate a stream with supplied replies and stop if a requested reply is missing. Inspect byte counts and transaction order.
- Bind a reviewed stream to Linux userspace I²C, SPI and GPIO interfaces or a prepared ESP32 serial bridge. An explicit grant is required for physical action. A one-use MCP configuration can authorize one reviewed transaction.
- In supported freestanding images, bind named registers to absolute addresses and separate simulated shadow fields. Describe bitfields and access policies. Perform aligned reads and writes, including explicit barriers where needed. Rehearse selected clear, set, toggle and write-one or write-zero behaviors in shadow memory.
- Read a local CMSIS-SVD register description. Search by address, path or text, decode a supplied value, propose register declarations and report ambiguity, incompatible addressing or unsupported side effects. An SVD lookup reads metadata. It does not probe the peripheral.
- This is enough to express selected device protocols and controller logic. Real pinouts, timing, power, reset, interrupts and board support need independent verification. Linux userspace access uses existing kernel interfaces. There is no general kernel-driver generator. [Device guide](DEVICES.md) · [Register maps](DEVICE_MAPS.md)

## 13. Work with ESP32 hardware

- Prepare RAM-only native trials for supported ESP32, ESP32-S3 and ESP32-C3 configurations. Inspect segments, expected memory, checksums and entry addresses. Trace a portable record to a transferred byte or RAM address and back.
- On a separately authorized device, identify the chip, load a supported temporary image through its ROM, run it, collect the result and cycle counter and compare it with an offline report. The temporary route has no flash or eFuse writes.
- On the tested classic ESP32 GPIO route, audit a selected pad and waveform, sample levels, measure two periods and optionally leave a checked loop running in volatile RAM. Reset or power loss ends it.
- Separately, prepare a data partition or full flash image for a matching prebuilt runner. It interprets a bounded bus and compute subset. Recover the embedded portable file, check its derived contents and map partition or flash offsets to records. A full image can overwrite installed firmware when flashed.
- **Physical evidence** includes a classic ESP32 RAM calculation that produced two 16-character rows and a matching full-window checksum, and GPIO2 output measurements with two timing settings. The screen bytes were prepared without an attached LCD. Other chip variants have offline or emulated evidence. The serial transport and runner setup are separate tools. [Recorded checks](DEVICES.md#a-volatile-hardware-test)

## 14. Test, inspect and optimize

- Store examples with input words, memory, expected result and optional exact output bytes inside the program. Simulate individual entries with bounded instruction traces. Compare supported cases with actual local CPU execution.
- Reconstruct an executable and compare the bytes. Check canonical record encoding, initial state, layout, references, target compatibility, asset bounds and message sizes. Test service sequences, peripheral replies, board partitions, register plans and report replay separately.
- Exercise other instruction sets through CPU emulation, link selected objects against SDK fixtures, and run desktop checks on macOS, Linux and Windows. Each kind of evidence has a different scope.
- Measure supported byte-sum implementations using a trusted fixture and packet size. Choose from baseline, ARM dot-product or pairwise paths and x86 AVX2 variants where available. Cache a machine preference, tune a project or run a foreground watcher. A supported variant change preserves the logical revision.
- Benchmark selected kernels against independently assembled functions, optimized C and Rust, including explicit vector implementations. Some tested machine functions match the hand-written instruction bytes exactly. The fastest implementation depends on workload and CPU.
- Count actual MCP requests, returns, UTF-8 bytes and tokens for cold and warm tasks. On the recorded 16-reading edit, optional Code Mode used 244 warm tokens in one request. Data-only discovery and editing used 1,022 warm tokens across two requests. Precomputed rows give different results. [Native measurements](bench/NATIVE.md) · [Tool measurements](bench/CODE_MODE.md)

## 15. Keep projects portable and revisions separate

- Identify a project, its portable content revision, its exact machine artifact and its separate local history events. Two targets can run different bytes while sharing a logical revision.
- List history, inspect differences, restore previous content, fork a new project, checkpoint a clean copy and merge compatible independent edits using a known base. Guard writes against both stale content and a different machine artifact.
- Store earlier versions in a separate local SQLite library. Disable recording or relocate it. The library is unencrypted. A new binary contains its current program, not the history of earlier edits. Legacy embedded histories have a migration path.
- No Git repository is required for a Sweat application. Back up or transfer the separate library if you want the earlier timeline on another machine. [Architecture and history](ARCHITECTURE.md#one-project-many-machines)

## 16. Use the website and distribution

- Watch the 32-second launch film with on-screen text, chapters, a transcript, captions and a download. The player loads on demand.
- Follow a native recording and see what came from the binary. The public introduction explains the workflow. Technical details live separately.
- The archived labs cover native byte changes on several CPUs, a simulated two-line display, recorded hardware results, the graph editor, two state workflows, benchmark charts, host sizes and local history. They operate on supplied examples. No browser LLM or server inference runs in them.
- Inspect a graph's heat map, edit values or individual bits, change the structure, stage raw bytes, apply, undo, reset and export. The browser keeps temporary state separate from the downloaded program.
- Copy an installation or research prompt. The desktop kit includes CPython bytecode for 3.9 through 3.14, 42 blank hosts and the agent skill. The installer checks the archive and runs two small native tests before switching the launcher. Specialized SDKs, board packs and optional dependencies have separate setup.
- Request a version check with `sweat update --check`. Install a verified release with `sweat update` and return to the previous compatible kit offline with `sweat update --rollback`. Updates leave your programs and revision store untouched.

## The current boundary

You can create real desktop software, visual applications, local services, portable functions and selected device routines today. The strongest advantage is that the runnable program keeps enough structure for an AI to make the next change precisely. A supported native desktop binary can run directly after saving.

Sweat does not yet replace every language, operating system API, device SDK or assembler. It has no universal arbitrary-binary translator, complete per-ISA instruction coverage, general GPU compute backend, automatic hardware bring-up, full driver stack or production internet server. Broad speed superiority has not been established. The [verification report](VALIDATION.md) records what has actually been exercised.

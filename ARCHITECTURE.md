# How Sweat works

**The file you run is the file you edit.** A Sweat desktop executable carries the current program and its machine-readable map. Hand that file to someone else and they can trace a visible behavior back to the records that control it. They can make the next change with their own AI client or the local tools, without finding your source project, conversation or revision library.

In Sweat 0.7.1, **direct to binary** describes the workflow. Your agent turns a request into edits. Sweat validates the records and generates the target instructions when it saves a native SWT5 image. You can run that image without a separate build command. Other forms have different requirements. A portable snapshot needs a host, a linked object needs a caller, and an ordinary executable made elsewhere lacks Sweat’s map.

[What runs where](#what-runs-where) · [One edit](#one-edit-from-request-to-cpu) · [AI and MCP](#the-two-tool-interface) · [A new platform](#working-with-a-new-platform) · [Deployment](#what-each-route-proves) · [Moving between machines](#one-project-many-machines) · [Open source and paid services](#open-source-and-paid-services)

## What runs where

```mermaid
flowchart TD
    person["You"] --> agent["Your choice of AI client"]
    refs["Manuals · SDK docs · schematic"] --> agent
    person --> cli["Sweat CLI"]
    subgraph machine["Your workstation"]
        server["Optional MCP server · local stdio"]
        calls["Direct requests · typed operations"]
        plan["Optional Monty session · Python subset"]
        evidence["Offline target assessment · optional pinned register map"]
        editor["Editor · named records and validation"]
        inspect["Simulator · cases and traces"]
        cpu["Target encoder · desktop host when needed"]
        binary["The current .swt file"]
        vault["Optional local revision store"]
        live["Live supervisor · state in memory"]
        device["Object handoff · board image · RAM test"]
        server --> calls
        server --> plan
        calls --> editor
        plan -->|"bounded sw calls"| editor
        cli --> editor
        editor <--> evidence
        editor <--> inspect
        editor --> cpu
        cpu --> binary
        cpu --> device
        editor --> vault
        binary --> live
        binary --> adapter["Optional local panel, network, service or device adapter"]
    end
    agent -->|"search or execute"| server
    binary -->|"desktop executable"| app["Standalone program on matching hardware"]
```

| Component | Lifetime | Who runs it | Needs a Sweat server |
| --- | --- | --- | --- |
| Editor and target encoders | While you edit | Your computer, CPython 3.9–3.14 | No |
| Direct MCP server | While a connected client uses it | Your computer, standard kit with `sweat mcp --direct` | No |
| Optional Code Mode virtual environment | A reusable folder until removed | Your computer, `sweat mcp --setup` on CPython 3.11–3.14 with supported wheels | No |
| Monty session | One request | Local interpreter worker with a fresh session | No |
| AI model | Chosen by the user | The user's own application or provider | No. A provider can still charge for inference |
| Desktop executable | Whenever launched | The destination CPU and operating system | No, including after uninstalling the editor |
| Live preview, HTTP, socket or service adapter | Until stopped or the interaction ends | An explicit local editor process | No |
| Optional ESP adapter environment | Reusable after `sweat esp --setup` | Local pinned transport tools for an authorized physical trial | No |
| History | Optional, persistent | A separate local SQLite store | No |
| Site and downloads | When someone visits or installs | Static files and ordinary distribution infrastructure | No application backend required |

**No virtual environments need hosting.** A [Python virtual environment](https://docs.python.org/3/library/venv.html) keeps optional packages separate on a computer. The CLI, direct MCP and shipped desktop application work without Monty. Code Mode setup fetches pinned, hash-checked wheels locally. Later launches reuse that environment. After setup the Sweat editing path works offline. A cloud AI client may still transmit prompts, filenames and returned values to its provider. Choose a local model and client for a fully offline session.

The [website](https://sweat-lang.org/) simulates selected SWT5 examples in JavaScript and evaluates SWT4 graphs in WebAssembly. Its ESP32 replay shows previously measured results. There is no browser LLM, device connection or inference endpoint. The browser never executes the downloaded native instructions.

## One edit from request to CPU

Imagine a device sends the two bytes `01 2c`. In network order that is 300. The current gain is 2. You ask for a gain of 3.

1. **Find the meaning.** The agent asks for `scale.gain`, a constant. Its consumer is `scale.convert.factor`. The meter's decode function swaps byte order and calls `scale.convert`. A targeted context lookup also identifies registers, record offsets and generated CPU bytes where available.
2. **Change the draft.** The agent sets the gain to 3 and updates the expected reading from 600 to 900. These are two named record changes in one transaction. Other records retain their order.
3. **Check the behavior.** The bounded simulator evaluates the draft. The zero case stays zero and the measurement becomes 900. It can return just the two numbers the agent needs.
4. **Save once.** For a desktop image the editor validates the program and writes the machine instructions and current record directory into a trusted local host. macOS images get a local ad hoc signature. The editor checks the original artifact under a writer lock. When local history is on, it records the revision before replacing the file.
5. **Use the result.** A direct executable launch calls the generated function. In a live session the next input goes to a replacement worker if its project, word size, memory fields and control layout are compatible. The supervisor owns the state window. A process started by double-clicking a file continues using the image it loaded.

This example was exercised through the MCP server with real clients and a native macOS executable. The simulator, the file's own test cases and a separate launch with `01 2c` agreed on **900**.

### Why there is still an encoder

The application has no separate source project and no manual build command. Portable instructions still need to become CPU instructions. Sweat performs that translation during editing or adaptation. Technically that is code generation. Its platform hosts are built ahead of time. A saved SWT5 desktop application does not invoke a compiler, Python, an LLM or a record interpreter when launched.

A small record edit can affect instruction length, branch offsets and the OS signature. Sweat can reconstruct the whole affected image and atomically replace the file. A process that already loaded it keeps its original image unless a supervisor coordinates the change.

On a physical ESP32, the two waits in a blink loop shared one constant, `led.halfPeriod`. Changing it from 20 million to 10 million cycles reduced the native function from [340 bytes](bench/results/esp32-loop.json) to [336 bytes](bench/results/esp32-loop-fast.json). We loaded each version into RAM separately. The measured period went from 40,002,172 to 20,002,172 cycles, including deliberate waits and harness overhead, excluding USB transfer. The shorter waits explain the faster blink. A conventional compiler can generate equally fast instructions. The useful difference here is following one named setting through both delays, the new bytes and the measurements.

## The two kinds of program

| | SWT5 modules | SWT4 visual graphs |
| --- | --- | --- |
| Use | Native functions, device logic, panels, pixel canvases, tools and services | Visual scenes, keyboard interaction, games and older utilities |
| Identity of a part | Stable path such as `meter.decode.read` | Numeric ID plus optional label |
| Where the work runs | Desktop and freestanding functions execute CPU instructions. Separate hosts handle services, network or bus operations. | A native host evaluates the graph in ID order, or the site evaluates the supported page in WebAssembly |
| Map | Up to 65,535 variable-length records in an 8 MiB document | Up to 256 fixed 64-byte records within a 32 KiB page |
| Discoverability | `context`, `disasm`, `simulate`, `layout` and `trace` | `pick` identifies a drawing at a pixel, `trace` follows data flow |
| Creation | `sweat new` | `sweat init` |

A `.swt` suffix alone does not tell you which form you have. `sweat inspect FILE` reads it. A portable page is data. Adapt it to a new executable with the trusted local kit. A freestanding export needs its intended board or calling environment.

### Where the state lives

A **project** carries only the current instructions, data and tests. The **running session** owns transient memory such as a score, slider value or a connection counter. The **history store** holds prior portable snapshots. You can hand someone a file without handing over your session or previous versions.

For a control panel, the same fields can drive macOS AppKit controls, the editor's Tk view or a local browser view. A [standalone SWT5 canvas](CANVAS.md) instead calls its native function once per frame. The function gets the frame number, held keys and a persistent window beginning with RGBA pixels. The desktop host presents the pixels using AppKit, X11 or Win32. The CPU does the drawing. You can also capture a frame without opening a window. A changed canvas size, title or incompatible state layout needs a new session.

The HTTP adapter has a serial number for changes to live values and a separate revision for changes to the binary. Two tabs can follow a shared total even when the file stays the same. HTTP, WebSocket and TCP allow up to 16 simultaneous loopback connections. Reading from clients can overlap. Calls into the single native state are serialized. UDP processes one packet at a time. This is a local development adapter with no multi-user authentication or TLS.

### A conversation with the operating system

An SWT5 `service` record names an interface, method, event ID and a buffer for the request and reply. A `seed` can initialize bytes once at the start of an interaction. The entry returns an event ID, the host responds and the entry runs again. Zero ends the interaction. The binary can ask for a document without knowing its local path. Permissions and paths stay in a separate operator-supplied grant table.

`sw.services()` lists declarations. `sw.scenario(replies)` and `sweat interact FILE --replies replies.json` rehearse ordered mock answers. Add `--native` to the CLI rehearsal to compare each CPU result and memory window with simulation. A direct executable launch alone does not apply seeds or dispatch requests.

For actual document, SQLite, clock or SDK calls, the operator previews `sweat interact FILE --grants grants.json` and reviews the requested access. Only the matching CLI `--apply` receipt enables these providers in this workflow. Each native turn is checked against simulation before dispatch. A failed later turn cannot undo a completed external action. See [provider contracts and limits](PROVIDERS.md).

### How an agent handles a big binary

The record format is the machine-readable program. It contains paths or IDs, operations, typed operands, references, optional notes, assets and test vectors. An in-memory index maps paths to members, callers, consumers and byte ranges. For a selected instruction, the editor can trace definitions of its input registers across branches and loops.

| Start with | Follow the map |
| --- | --- |
| Visible object in an SWT4 frame | `sweat pick FILE X Y --frame N`, then `sweat trace FILE ID` to find shared inputs |
| SWT5 name or effect | `sw.effects(query)`, `sw.context(name)` and `sw.explain(name)` for the owning operation, arguments, references and consumers |
| A byte or bit | `sw.at(offset, bit=0)` locates a file byte. `sw.at(pc=N)` uses an offset into matched generated text. `sw.at(address=A, base=B)` uses the caller-supplied text load base to compute `A − B`. All three inspect the image offline. |
| A proposed change | `sw.layout(name)` locates owned spans. `sw.delta(section="document")` or `sw.delta(section="code")` compares the original to the draft before signing. |

`sw.patch` compares expected bytes and changes one supported payload or instruction with an equal-length replacement and optional mask. A structured instruction edit must translate back to a record and produce the requested bytes on re-encoding. An ambiguous instruction needs an explicit matching replacement record or a different edit. Checksums, wrappers and padding are derived. Use stable names when possible and look up addresses again after saving. See [file offsets and target addresses](FORMAT.md#mapping-bytes-to-behavior).

A request still pays the local cost of decoding and indexing the file. The model can ask for five paths and return one aggregate. The whole program stays off the tool wire. Bulk replacements are batched. The current implementation has explicit limits on program size, recursion, memory, simulator work and response size. Arbitrary opaque machine instructions cannot be automatically explained or retargeted.

### How close this gets to assembly

SWT5 exposes six word registers and a read-only window length, aligned fields, indexed loads and stores, calls, conditional branches, integer and floating-point operations, bit extraction and memory barriers. A caller supplies the memory window. A board-specific caller can bind it to a peripheral's register block. The hosted editor never grants a model an arbitrary host pointer.

The CLI can also place architecture-specific instruction bytes in a freestanding function. An MCP operator may enable such edits for a single matching freestanding target with `--device`. The caller owns the ABI, instruction validity and safety. Opaque functions need a target-specific harness. The structured simulator cannot predict their behavior and the desktop runner does not launch them. The structured operations cover a subset of each ISA. GPU compute, a complete kernel driver stack and interrupts for arbitrary boards remain outside tested coverage. [Native benchmarks](bench/NATIVE.md) compare specific workloads on specific CPUs.

## The two-tool interface

The approach follows [Cloudflare's Code Mode design](https://developers.cloudflare.com/agents/model-context-protocol/guides/build-codemode-mcp-server/) and [programmatic filtering with MCP](https://www.anthropic.com/research/code-execution-with-mcp). The client sees two definitions regardless of application size.

| Tool | What the agent gets |
| --- | --- |
| `search` | Matching operation signatures, templates or, in Code Mode, a projection of the API catalog. No workspace access. |
| `execute` | A typed batch in `ops` or, in Code Mode, a short Python-subset plan in `code`. Both use the same local capabilities to inspect, edit and test a draft. |

Start with `sweat mcp --direct --root PATH --config` to print a preview-only client entry using the standard kit. A direct request such as `{"file":"meter.swt","ops":[["context","scale.gain"]]}` returns just the requested neighborhood. A batch can select and reuse earlier results. The same array works on stdin to `sweat direct --root PATH --file meter.swt`.

For branching, loops or custom filtering, run `sweat mcp --setup` once and generate the configuration without `--direct`. Code Mode binds the same methods as `sw` in a fresh Monty session. Calls shown as `sw.method(...)` in this guide are also available by name in direct batches. Neither form stores orchestration in the application. See [MCP](MCP.md) and [measured tool traffic](bench/CODE_MODE.md).

* The MCP server communicates over standard input and output. It does not listen on a public port. It accepts a dedicated directory of regular `.swt` files, including `.swt.exe` on Windows. The whole directory is a read scope. Use a separate one for each trust boundary.
* Direct requests contain data. In Code Mode the [Monty interpreter](https://pydantic.dev/docs/monty/concepts/security/architecture/) supplies language isolation. There are no guest filesystem mounts, shell, network or arbitrary native-launch callbacks. Host code performs approved operations and local signing. A virtual environment provides dependency isolation only.
* Optional startup settings have distinct roles. `--svd` pins a register map, `--device` enables opaque edits for one freestanding target, and `--io-once` authorizes one reviewed physical bus operation. Ordinary MCP methods simulate hardware and service calls. Keep these grants separate from permission to write a file.
* Preview is the default. Saving needs an explicitly write-enabled server and a separate `commit` field containing the last exact artifact hash, or `new` for a fresh file. The script cannot publish mid-request. A write-enabled model can choose to send that field. Use client approval controls where a human must authorize every save.
* Errors in a host call, rejected tests, oversized results and cancellation observed before the publication boundary abort the transaction. A timeout alone does not mean a client sent cancellation. Read the file's artifact again after a lost response. Use a workspace with trusted local writers. This single-user server has no multi-tenant isolation.

## Working with a new platform

The client does the research. Sweat compares what it supplies with the encoders and adapters available locally. This keeps the same workflow usable with different models or a person at the CLI.

1. **Identify the target.** Collect the exact CPU, board revision, operating system, ABI, SDK and relevant manuals. Check memory, clock, pin and peripheral requirements. `sweat hardware` describes the editing machine. Passive USB metadata from `sweat devices` cannot establish the identity or wiring of a board behind a bridge.
2. **Choose a route.** `sw.platforms(query)` searches the [platform registry](PLATFORMS.md). `sw.platform(name)` describes a contract and `sw.fit(name)` checks the current SWT5 draft. The 50 routes in 0.7 include 45 object handoffs and five adapters. Several share the same instruction set. A new description can reuse a compatible backend. An unsupported CPU or ABI needs implementation work.
3. **Check the evidence.** Keep a [target profile](TARGETS.md) outside the application. Include document digests, sections, claims and unknowns. `sw.profile(profile)` audits that data without a program. `sw.assess(profile)` compares the selected program's word width, generated text, memory and peripheral requirements. The CLI equivalents are `sweat assess profile.json` and `sweat assess profile.json --file FILE`. Neither fetches sources, verifies their truth or touches a board. Resolve conflicts and repeat for each revision. A `candidate` still needs integration and testing.
4. **Map the hardware.** For memory-mapped peripherals, the operator can pin a local [CMSIS-SVD file](DEVICE_MAPS.md) with `--svd`. `sw.svd(...)` resolves names and bit ranges. `sw.register_plan(...)` proposes declarations or explains blockers. Review aliases, side effects, reserved bits and board-specific setup before applying any rows. A lookup alone changes nothing.
5. **Edit, measure and hand off.** Change the smallest relevant set of records, include tests and inspect the resulting byte differences. Keep the profile digest, program revision, artifact identity and test scope together in the report. An edited program or changed target can invalidate an earlier assessment.

For example, the [Pico 2 assessment](TARGETS.md#try-a-real-pico-2-assessment) can produce an object while reporting `incomplete`. Its RISC-V function fits the declared size budget. A register document naming the Arm core cannot settle a claim about the RISC-V core. The unresolved evidence stays visible.

## What each route proves

| Route | What you can check here | What remains |
| --- | --- | --- |
| Portable SWT5 | `sweat simulate`, cases and traces exercise structured operations against supplied inputs | Actual CPU execution, external effects and timing |
| Desktop executable | `sweat verify` checks reconstruction. `sweat test` compares supported native cases with simulation. A canvas capture exercises the drawing function. | Test the target OS, real UI and inputs explicitly. A headless image cannot verify an interactive window. |
| SDK or freestanding function | `sweat handoff` writes an object, declarations, portable program, byte map and manifest. `sweat export` also supports device outputs. | A destination caller supplies memory, startup, linking, permissions, presentation, packaging and signing as required. An object alone cannot launch a phone app or boot a board. |
| Service or bus | Mock replies exercise the transaction sequence. A reviewed local grant or device binding selects the real destination. | Verify actual responses and side effects. An OS provider, Linux peripheral driver or board bridge is still required. |
| ESP32 RAM trial | `sweat ram` without a port prepares a native test. A separately authorized load can measure CPU output or a supported GPIO program. | RAM is volatile. Each new image is reloaded. A computation that prepares display bytes does not test the physical display. |
| ESP32 standalone bus runner | `sweat onboard` builds a partition or full image for the matching host. `sweat recover` checks the derived partition and extracts its portable program. | The host interprets a bounded subset. Confirm the layout, boot chain, wiring and physical behavior before relying on the result. |

[Device workflows](DEVICES.md) separate simulation, off-device encoding, emulation and measured physical runs. A result from one route should be labeled with that route.

## One project, many machines

| Identifier | Answers | Changes when |
| --- | --- | --- |
| Project ID | Which program is this? | Creating or forking a project |
| Logical revision | Which portable content is this? | Its records, entry point or word size change |
| Artifact hash | Which exact file is on disk? | Any byte changes, including target code, host or signature |
| Local event ID | When in my timeline did this happen? | Another event is recorded, even if an old revision is restored |

A Mac executable and a Linux executable can have the same project and revision with different artifact hashes. Use the revision for collaboration and the artifact hash to protect byte-specific edits. Share a portable snapshot to let another machine regenerate a local host. Importing data from an unfamiliar file never requires running the supplied executable. Verification checks reconstruction. It cannot certify who wrote the program or whether its behavior is desirable.

The editor probes CPU, OS, memory and available graphics support. A compatible native host is required for a desktop target. Feature selection is conservative across machines. The native tuner currently measures byte summation, with optional ARM dot-product or x86 AVX2 variants. The tuner measures a trusted fixture, with a selectable input size from one byte to 8 MiB. Results are cached locally. A project can override the machine default. A foreground watcher can recheck performance and update the artifact while preserving the logical revision. A compatible live session rebuilds a worker from the same records with the selected variant at its next input. There is no always-on optimizer service.

## Open source and paid services

The format, CLI, local MCP server, encoders, runtime hosts, simulator, skills, tests and local history are available under [Apache-2.0](LICENSE). The [installation guide](https://sweat-lang.org/install/) delivers a prebuilt desktop kit. The [release builder](web_release.py) and [release process](RELEASE.md) live with the framework. A desktop app contains a copy of the Sweat runtime. Include its license and [notice](NOTICE) when redistributing it. Developers choose the terms for their own application content.

The installer and `sweat update` share [one implementation](sweatkit/updates.py). No service polls for updates. An explicit check reads a small HTTPS manifest. Applying a release verifies its size and digest, installs it in a fresh directory, runs native SWT4 and SWT5 tests, then atomically switches the active installation record. A stable CLI and MCP entry point follows that record. The previous compatible tree can be checked and selected offline. The release channel is separate from application revisions. Updating the kit does not adapt, run or rewrite the user's programs.

The offers below are proposals. There is no hosted Sweat account requirement.

The [Open Source Definition](https://opensource.org/osd) permits commercial use, including competing hosting. The [OSI FAQ](https://opensource.org/faq) explains selling open-source software. Keep the product name and official service identity clear through a trademark policy. Make local development useful without account creation, metering, telemetry or subscriptions.

| Proposed offer | What customers would pay for | What covers the cost |
| --- | --- | --- |
| Local and self-hosted | Free development, simulation, testing, revision history and MCP | User supplies compute, storage and any AI provider |
| Managed checks | Send one chosen portable revision to a matrix of real OS and CPU runners. Receive test reports, timing and artifacts | Meter runner seconds by platform and hardware class. Allow quotas and hard spending limits |
| Team workspace | Shared snapshots, review links, conflict checks, retention, backups and access policies | Workspace subscription with included storage and optional GB-month overage |
| Device lab | Reserved boards, reset, serial logs and hardware regressions | Per-device minutes or reserved capacity |
| Enterprise | Private network installation, customer-owned runners, long-term support and integration work | Support contracts and reserved engineering time |

### A practical release split

1. **Keep local builds reproducible.** Publish the kit source, host build instructions, binary specification and tests with each version. Ship the corresponding license, notices and checksums.
2. **Make the verification interface portable.** A self-hosted team should be able to replay exactly the same requested checks. Document versioned inputs and results. Label native runs, CPU emulation, simulation and linking separately. A job that ran only a simulator must never count as a physical board pass.
3. **Run an optional managed service.** Put accounts, scheduling, billing, quotas and fleet management in a separate deployment. Make network submission explicit. Keep the local kit usable if a subscription lapses, the hosted service is offline or the user chooses a different provider. Offer export of snapshots and reports.

### What we would actually host

```mermaid
flowchart LR
    local["Local Sweat project"] -->|"explicit submission of one portable snapshot"| jobs["Authenticated jobs API"]
    jobs --> queue["Quota check and job queue"]
    queue --> runner["Disposable isolated runner for selected OS and CPU"]
    runner --> result["Test report and selected artifacts"]
    result -->|"download with digest and expiry"| local
    jobs --> usage["Usage ledger and billing"]
    jobs -.->|"only if enabled"| store["Private revision storage"]
```

This second diagram is a proposal. None of those endpoints are needed by the local MCP server.

**Start with managed verification.** The value is immediate for someone with one Mac who wants evidence from Linux and Windows. A customer submits the selected portable revision, test cases and targets. The service reconstructs from pinned trusted hosts, runs only approved workloads in isolated disposable machines, and returns a report tied to the revision, artifact hashes, tool version, hardware model and test results. Keep signing keys with the customer. Do not copy their checkout, environment, credentials, conversation or history by default.

Meter real infrastructure. For each job record worker class, reserved time, storage duration, transfer and any device time. Count minimum provider billing increments and failed work in internal costs. Give an estimate before submission, cap concurrency and stop at a customer-defined budget. A hosted failure should release the reservation. Pick final rates after pilot measurements.

```text
direct job cost = runner time × platform rate
                + storage × retention × storage rate
                + data transfer + request and logging costs
                + allocated idle capacity, retries and support

price for a target gross margin = direct job cost / (1 − target margin)
```

A hypothetical $0.20 direct cost at a target gross margin of 60% gives a price of $0.50. With $150 per month of separate fixed infrastructure, each job contributes $0.30 toward it. At those assumptions, 500 paid jobs cover the fixed infrastructure. Count each cost only once. This example excludes taxes and any fees outside that $0.20. The numbers are illustrative, with no commitments on pricing or actual provider cost.

Provider examples include [GitHub runner billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [Cloudflare container pricing](https://developers.cloudflare.com/containers/pricing/) and [object storage billing](https://developers.cloudflare.com/r2/pricing/). A generic Linux container cannot establish native macOS, Windows or board compatibility.

Separate a future billing, scheduling and account service from the local editor. Publish the job request and result format so customers can use their own runners. Run untrusted native workloads in disposable isolation with no inherited secrets, restricted networking, resource limits, tenant-specific storage and short retention. The current local MCP process and Python environment alone are insufficient for hosting strangers' binaries.

## Where the implementation lives

| Responsibility | Files |
| --- | --- |
| CLI and discovery | `sweat`, `sweatkit/cli.py`, `native_cli.py` |
| Binary model and edits | `modules.py`, `author.py`, `model.py`, `wire.py` |
| Address map and instruction editing | `address.py`, `translate.py`, `semantics.py`, `inverse.py`, `xtensa_inverse.py` |
| Platforms and evidence | `platforms.py`, `portable_abi.py`, `target_profile.py`, `svd.py`, `register_maps.py`, `svd_bind.py` |
| CPU and object emission | `machine.py`, `micro.py`, `xtensa.py`, `objects.py` |
| Registers, buses, RAM and board images | `mmio.py`, `bus.py`, `device.py`, `esp_ram.py`, `esp_map.py`, `onboard.py` |
| Hosts, assembly and hardware | `host/`, `native.py`, `images.py`, `hardware.py`, `tuning.py` |
| Live workers, views and transports | `runtime.py`, `session.py`, `network.py`, `web_panel.py` |
| Operator-granted services | `reactor.py`, `providers.py`, `host/sweat_service.h` |
| Simulator and local history | `sim.py`, `history.py`, `vault.py` |
| MCP, discovery and transaction boundary | `mcp_env.py`, `mcp_stdio.py`, `mcp_catalog.py`, `direct.py`, `code_mode.py`, `mcp_binary.py`, `mcp_graph.py` |
| Detailed evidence | [Format](FORMAT.md), [tests](VALIDATION.md), [tool traffic](bench/CODE_MODE.md), [native benchmark](bench/NATIVE.md) |

Python module names in the table are relative to `sweatkit/`. The [website](https://sweat-lang.org/) is deployed independently.

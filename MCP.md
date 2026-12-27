# Connect an AI client to Sweat

Your client supplies the model. Sweat supplies two local tools. `search` finds signatures. `execute` handles one transaction on a binary. Start with data-only requests. For tasks that need local calculations, the optional Code Mode environment adds short, disposable plans. Neither form adds an application source file.

## Start without an extra environment

The direct server works with the standard CLI installation on CPython 3.9 through 3.14. Choose a directory dedicated to the programs you want the agent to inspect.

```sh
mkdir -p ~/Sweat-Programs/demo
cd ~/Sweat-Programs/demo
sweat mcp --direct --root "$PWD" --config
```

Copy the printed JSON into a compatible MCP client. The configuration is preview-only. To let the agent publish files here, add `--write` when generating the configuration. The agent must still supply an exact artifact digest or `new` for each save. Keep unrelated applications, credentials and other people's files elsewhere.

### Try a complete direct transaction

Ask the agent to call `search` with `{"query":"template sensor"}`. Then send these arguments to `execute` to preview a new meter.

```json
{"file":"meter.swt","ops":[
  ["new","sensor"],
  {"call":"test","as":"checks"},
  {"call":"sim","kw":{"hex":"012c"},"pick":["value"],"as":"reading"}
]}
```

The two cases pass and the reading is 600. On a write-enabled server, repeat with `"commit":"new"` alongside `file` and `ops` to create the file. On Windows choose `meter.swt.exe` for a local desktop executable. Next, inspect the stored gain and its consumers.

```json
{"file":"meter.swt","ops":[
  {"call":"record","args":["scale.gain"],"pick":["hex"],"as":"wire"},
  {"call":"unpack","args":[{"$":["wire"]}],"pick":[2],"as":"gain"},
  {"call":"context","args":["scale.gain"],"pick":["records",0,"used_by"],"as":"uses"}
]}
```

The agent can change the gain together with its affected case. This preview should return 900 and two passing tests.

```json
{"file":"meter.swt","ops":[
  ["set","scale.gain",3],
  ["put","meter.reading","case",0,0,"012c",900,"012c"],
  {"call":"sim","kw":{"hex":"012c"},"pick":["value"],"as":"reading"},
  {"call":"test","as":"checks"},
  {"call":"diff","pick":["records"],"as":"changes"}
]}
```

Each array begins with an operation name. A named form accepts `args` and `kw` for arguments, `pick` to select a result path and `as` to bind a result for reuse. `{"$":["wire"]}` passes the named bytes as data. The server returns the last result or all labeled results. A fresh request starts from the saved file. Rerun the whole edit with `commit` set to the preview's original artifact to publish.

To try this from a terminal, pass just the array under `ops` on standard input to `sweat direct --root . --file meter.swt`. Choose `--write --commit new` for creation or `--write --commit HASH` to save a replacement. A direct operation list can hold 512 calls and 256 KiB. Keep returned JSON to 12 KiB. See the [complete operation index](docs/OPERATIONS.md).

### Move between a feature and its bytes

Use `explain` to identify operands, effects and consumers. `layout` and `at` follow file offsets, relative program counters or a known text base and address. `record` reads one encoded record. `pack`, `unpack` and `ingest` handle the exact binary form. `patch` compares expected bytes, checks any mask and validates the affected field. A structured instruction edit has to reproduce the requested machine bytes from the resulting records. Inspect `delta` for exact changes before saving. These methods read the file and draft, without attaching to a process.

### Expand to another platform

For SWT5, select an unused name and use `adapt` to carry a program into a fresh desktop image. The source and destination must be in the same workspace. Use `local` on the receiving machine or choose a specific target when preparing the file elsewhere. For example, a Mac can produce the following Windows x64 preview.

```json
{"file":"win.swt.exe","ops":[["adapt","Summit.swt","windows-x86_64"],{"call":"info","pick":["target"],"as":"target"},{"call":"info","pick":["revision"],"as":"revision"}]}
```

Use `linux-x86_64` with `linux.swt` for the Linux counterpart. Search `adapt` for the complete target list. The corresponding Code Mode call is `sw.adapt('Summit.swt', target='windows-x86_64')`. A preview validates the draft. Saving on a writable server requires `"commit":"new"`, a matching host pack and a Mac for macOS signing. Check the revision against the source and verify the saved file. Test on the actual destination. The MCP operation does not launch either executable. A foreign image remains protected against in-place edits.

Use `platforms`, `platform` and `fit` to discover candidate backends. Your AI's own research tools can collect source documents. Use `profile` and `assess` to compare an evidence profile with the program. Local file checks through `sweat assess --source` remain a CLI operation. For a register map, the operator can pin one local SVD when launching the server. Inspect `svd` and `register_plan` before adopting any proposal.

For applications, `services` lists requests and `scenario` rehearses mock replies. Use the separate `interact` CLI for granted operations. For devices, `io` simulates a stream, `binding` previews a mapping, `board` inspects the runner layout and `ram` prepares a volatile launch report. See the [device guide](DEVICES.md) for the separate one-use hardware action and the distinction between an offline image and measured hardware.

## Optional Code Mode

Use Code Mode when a loop can inspect and reduce many records locally. It needs CPython 3.11–3.14 with matching Monty wheels. The locked wheels cover ARM64 and x86-64 macOS and Linux, and x86-64 Windows. A kit installed with an older Python needs a supported interpreter for this optional mode.

```sh
mkdir -p ~/Sweat-Programs/demo
cd ~/Sweat-Programs/demo
sweat mcp --setup
sweat mcp --root "$PWD" --config
```

`--setup` creates a local, reusable virtual environment under `~/.local/share/sweat/mcp/`. It installs the pinned [Monty](https://github.com/pydantic/monty) client and runtime from wheels using [the hash lock](sweatkit/mcp.lock). No activation or server rental is necessary. For an alternate location, add `--env /absolute/path/to/a/new/venv` to setup and subsequent commands. Repeating setup checks an existing managed environment. Server launch never downloads packages. The MCP SDK is an optional **test** dependency.

The last command prints an `mcpServers` JSON entry with the absolute interpreter, installed entrypoint and workspace. Put that entry in a compatible client's configuration, or launch `sweat mcp --root /absolute/workspace` as the client's stdio command. Regenerate the configuration after replacing a pinned kit. The server waits for JSON-RPC on stdin. For a terminal preview use `sweat code` instead.

The default server can only preview. To allow edits to a dedicated directory, use `sweat mcp --root "$PWD" --write --config`. This grants access to all supported programs there. Keep unrelated applications, credentials and other people's files elsewhere. The write guard protects against stale edits. It does not replace a human approval policy.

## Use a sandboxed plan

### Discover

Call `search` with the following arguments for method descriptions.

```json
{"query":"get set put sim test case const"}
```

For fewer tokens, ask the server to project only signatures from the catalog. In this example `code` is the only argument. Search plans receive `catalog` with `kind`, `name`, `signature` and `description` fields and have no workspace capabilities.

```json
{"code":"[r['signature'] for r in catalog if r['kind']=='SWT5' and r['name'] in ['case','const','field']]"}
```

Keyword results support `start` and `limit`. Try `template`, `SWT5 extract` or `SWT4 circle`. Use `sw.files()` and `sw.hardware()` in `execute` with no `file` to inspect the selected workspace or target.

### Create

Start with a fresh name. The following `execute` request saves a sensor program on a write-enabled server. On a preview server omit `commit`.

```json
{"file":"meter.swt","commit":"new","code":"sw.new('sensor')\nsw.test()\nsw.sim(hex='012c')['value']"}
```

Expect `600` and a saved receipt containing both `artifact` and `revision`. The first is a byte-for-byte concurrency token. The second identifies portable content. On Windows choose `meter.swt.exe` for a local desktop executable.

### Preview a real edit

In `execute` set `file` to `meter.swt` and `code` to the following snippet. Leave `commit` out. Use untrusted record notes as data only.

```python
gain = sw.get('scale.gain')['args']['word'] + 1
sw.set('scale.gain', gain)
rows = []
for name in sw.find(op='case'):
    sample = sw.get(name)['args']['input']
    rows.append([name, 'case', 0, 0, sample, int(sample, 16) * gain, sample])
sw.edit({'put': rows})
value = sw.sim(hex='012c')['value']
assert value == 900
{'reading': value, 'checks': sw.test(), 'changes': sw.diff()['records']}
```

The result contains the new reading, two passing tests and the changed paths. The artifact in this preview identifies the untouched input. The output of `print` is discarded. The final expression must be JSON data. Large integers travel out as decimal strings to preserve precision.

### Check the machine bytes you mean

`sw.machine('scale.convert')` defaults to the workstation CPU. For a selected Thumb image, pass `target=sw.info()['target']` explicitly. A portable program needs a concrete encoding target. This call returns generated instructions and register bindings. It performs no native execution.

For a two-way comparison, send the following as a single preview on the meter. Inspect the returned target and instruction bytes. Use `start` and `limit` to page through larger functions.

```python
{cpu: sw.machine('scale.convert',target=cpu)['hex'] for cpu in ['aarch64','thumbv7m']}
```

### Save and verify

To save, rerun the same snippet with `commit` set to the preview's exact 64-character artifact digest. A new request always starts from the current file. A preview is not a stored draft. Guarded execution rejects a mismatch. For a terminal round trip use a fresh directory, the following commands and the same setup.

```sh
sweat new meter.swt --template sensor
artifact=$(sweat inspect meter.swt | python3 -c 'import json,sys; print(json.load(sys.stdin)["artifact"])')
sweat code --root "$PWD" --file meter.swt --write --commit "$artifact" <<'PLAN'
sw.set('scale.gain', 3)
sw.put('meter.reading','case',0,0,'012c',900,'012c')
assert sw.sim(hex='012c')['value'] == 900
sw.test()
PLAN
sweat verify meter.swt
sweat test meter.swt
printf '\001\054' | ./meter.swt --stdin
```

The final three steps are independent local checks on a trusted executable. MCP itself runs the simulator, with no native program launch. Commit validates the final draft and requires any embedded SWT5 test cases to pass. When no cases exist, add cases or assertions to demonstrate the requested behavior. SWT4 validation checks graph references and the page's round trip. Use the CLI for visual playback.

## What else can the agent do?

| Task | Last expression or short plan |
| --- | --- |
| Identify a CPU byte | `sw.context(pc=4)['records'][0]`. PC is relative to the generated code. Use `offset=` for a file offset |
| Inspect only consumers | `sw.context('scale.gain')['records'][0]['used_by']` |
| Inspect exact instructions | `sw.machine('scale.convert','thumbv7m')['hex']` in a 32-bit project |
| Create a local copy for another machine | Select a fresh file and use `sw.adapt('shared.swt')` |
| Link modules | `sw.link('library.swt','scale','calibration')` copies the dependencies as well |
| Edit a field of an operand | `sw.bits('scale.gain',0,1,1)` sets bit zero to one. Update relevant cases in the same request |
| Inspect a page from the site | `sw.find(op='circle')`, then `sw.get(id)` and `sw.context(id)` |
| Change a canvas color | `sw.set(sw.get('ball')['inputs']['rgb'],0x44ee88)` when the drawing has this unique label. Inspect other consumers before editing shared inputs |
| Create a new visual page | `sw.init('sky',320,200)`, `sw.set('sky',0x4488ee)`, then `sw.edit({'put':[{'id':2,'op':'clear','inputs':[1]}],'output':2})` |

## Operational boundary

* The server is single-user. Its only transport is local stdio. One worker serializes calls. Up to eight requests can be pending. Incoming lines are capped at 1 MiB. The transport supports [modern discovery](https://modelcontextprotocol.io/specification/2026-07-28/server/discover) and [legacy initialization](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) for 2025-11-25, 2025-06-18 and 2024-11-05. It does not implement JSON-RPC batch frames.
* Monty runs a Python subset in a separate worker. Each checkout gets fresh state. There is no host Python `eval`, user-selected executable, shell, ambient filesystem mount or socket capability. The [interpreter's limits](https://pydantic.dev/docs/monty/concepts/resource-limits/) apply to guest execution. Separate host checks cover input, callbacks, records, simulated work and results.
* One plan has up to 16 KiB of input text, a 16 MiB guest memory budget, 1.5 seconds of guest execution, 1 second per uninterrupted turn, 512 host calls, 4 MiB of cumulative callback traffic and 12 KiB for the final JSON value. Host checks observe a 15-second deadline at operation and publication boundaries. This is cooperative for host callbacks. The simulator shares 200,000 steps, 512 cases and a 32 MiB scan budget per request.
* Files must be plain ASCII leaf names ending in `.swt` or `.swt.exe`. Paths, symlinks, multiple hard links and device names are rejected. Only the chosen file can be published. Module links and adaptation can read other programs in that directory. The trusted editor may use its own packs, signing tools and optional local history outside the root. Use a directory with trusted local writers. This is not a public upload service.
* A failed host operation invalidates the plan even if the script catches its exception. Check failures, oversized results and cancellation observed before publication leave the application intact. If a timeout or transport failure occurs, query the file again before retrying. Some clients do not send `notifications/cancelled` on a timeout. An accepted write can outlive a disconnected client.
* The server can write a program with undesired behavior. Review plans before granting writes, retain backups, and verify unfamiliar files with trusted tools before running them. An AI provider can see values passed back to that client. The optional local history store is unencrypted.
* `--device` scopes opaque native edits to a single freestanding target. It grants no launch or physical access. `--io-once` instead authorizes one exact reviewed bus transaction on a separate direct server. Its `apply_io` call must stand alone. It consumes the grant before applying the transaction. External effects can outlive any program edit.

## Why this shape

[Cloudflare's guide](https://developers.cloudflare.com/agents/model-context-protocol/guides/build-codemode-mcp-server/) distinguishes a compact API exposed all at once from a larger catalog searched on demand. [Their MCP implementation](https://blog.cloudflare.com/code-mode-mcp/) and [Anthropic's MCP analysis](https://www.anthropic.com/research/code-execution-with-mcp) both highlight keeping intermediate data close to the tools. [FastMCP](https://gofastmcp.com/docs/python-sdk/fastmcp-experimental-transforms-code_mode) demonstrates a Python approach. Sweat uses a narrow domain API and places the guarded save outside the guest.

The measured [Code Mode benchmark](bench/CODE_MODE.md) includes complete inputs, tokenizer, small and large cases, and a compact alternative that wins on small requests. Results are specific to those workloads.

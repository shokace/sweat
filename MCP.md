# Tears MCP · SWT6 and SWTR1

Keep the native file and its sibling `.trs` map together. The map describes byte ranges, memory, relationships and expected behavior. It cannot recreate a missing executable.

The two stdio tools are **search** and **execute**. The client supplies exact native bytes. Tears validates the pair, previews changes and saves on request. It never evaluates client code, launches the application, runs described checks, connects to devices or downloads software. Treat map contents as untrusted data.

## Connect

Choose an existing, dedicated directory for applications you have permission to edit. Use the installed command or substitute `python3 -B /path/to/checkout/tears`.

```sh
tears mcp --root /absolute/path/to/apps --config
```

`--config` prints `mcpServers` JSON and exits. When switching installations, regenerate these settings with the new launcher and copy the complete [Tears skill directory](skills/tears/) into the intended client profile. Add or replace the `tears` entry in that profile and reconnect.

Omit `--config` to serve. The default permits reads and previews. For authorized saves include `--write` when generating the configuration or starting the server. Only then does `execute` expose `commit`. Start that session **before** staging a draft you intend to save.

Tears uses its default managed environment if present, otherwise the current Python. `--direct` forces the current interpreter. For optional import isolation, run `tears mcp --setup` separately. If you specify `--env PATH` at setup, repeat it for configuration or serving. `--env` and `--direct` are mutually exclusive. Setup downloads no packages and provides no OS sandbox. Generated settings pin either `--direct` or `--env PATH`. After setup, generate the configuration again, replace the entry and reconnect.

### Wire format

Send one UTF-8 JSON-RPC 2.0 object per line with distinct keys. Give requests unique IDs. For `2026-07-28` include both metadata keys on each request. Use `server/discover` for discovery. This protocol path has no `initialize` or `ping` method. This complete request searches the catalog.

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}},"name":"search","arguments":{"query":"read patch"}}}
```

Legacy clients (`2025-11-25`, `2025-06-18`, `2024-11-05`) send `initialize` with `protocolVersion`, `capabilities` and `clientInfo` (name and version), then `notifications/initialized`. Check the negotiated version first. A request for an unsupported legacy version receives `2025-11-25` as the server’s offer.

With either protocol path, use `tools/list` for schemas. Check for a JSON-RPC `error`, then check `result.isError` and parse `result.content[0].text` as JSON. The remaining examples show tool arguments and decoded payloads.

## Requests and results

**search** without `file` accepts `query` (default `""`, up to 256 characters), `start` and `limit`. It returns `matches`, `total` and `next`. Exact method or guide names take priority. Try `layout`, `selection` or `stage` for guides. Only methods can appear in a batch.

With `file`, **search** reads the saved pair. Supply at most one of `query` (as in `find`), `offset` or `address` (as in `context`). Results are in `result.ranges`. Use **execute** to inspect a draft.

**execute** requires `ops`, a nonempty array of steps. Its only other fields are `file`, `stage`, `draft` and, with write access, `commit`. Omit `file` for `{"ops":[["files"]]}`, `hardware()`, `targets()` or `abi("linux-x86_64")`.

`files(query="",limit=64,start=0)` returns a sorted list of matching map names without checking companions. Advance `start` by the count returned. The maximum limit is 128 and the directory scan allows 50,000 entries.

Set `file` to a map name such as `Count.trs`. Its sibling is `Count` for Linux and macOS targets, `Count.exe` for Windows or `Count.bin` for bare targets. Existing pairs must be matching, single-link regular files. A fresh destination needs both names free. The standalone `recover` operation requires the binary to exist and the map name to be free.

Names must match `[A-Za-z0-9_][A-Za-z0-9_ .-]{0,123}\.(trs|swt)`. Avoid reserved device names, `..` and stems ending in a space, dot or either map suffix. Use `.trs` for new maps. The `files` operation lists both extensions. Pass an existing `.swt` name exactly, including on draft continuations. Recovery honors the requested extension and refuses to add a second map with the same stem. Paths and symlinks are rejected.

* A step is `[method,...args]` or `{call,args?,kw?,pick?,as?}`. `args` defaults to `[]` and `kw` to `{}`. Use `kw` for named arguments.
* `pick` follows **one path** of object keys or zero-based list indices. `["items",0,"name"]` selects one name. An empty path (default) keeps the whole value.
* `as` saves the selected value under a unique label matching `[A-Za-z_][A-Za-z_0-9]{0,47}`. The payload's `result` is the last selected value, or **only** the labeled values if any step uses `as`.
* In later argument values, `{"$":["label",...keys]}` selects earlier data. The reference object must contain only `$`. Both paths allow up to 32 elements, including the label for `$`. References work only inside `args` and `kw` values. Always supply `expect` and native `hex` as literal, nonempty, contiguous hex byte pairs.

## Find text before mapping

Use **search** with `{"binary":"Demo"}` to inspect the file layout or `{"binary":"Demo","text":"Hello"}` for literal spans. Both work with or without a map. Give a plain workspace name. Omit `file` and `query`. File format, architecture and entry position come from the file. An unrecognized format remains unknown. UI markers are byte matches with offsets. They can suggest Qt, GTK or another toolkit, but cannot establish which code uses a string.

Text is case sensitive, 1–256 printable UTF-8 bytes. Set `encoding` to `utf-8`, `utf-16le`, `utf-16be` or `auto` (default). `items` includes file offsets, byte sizes, hex and surrounding printable text. Auto reports one row per start in the encoding order above, with any other matches at that position in `alternatives`. A match proves only that those bytes occur. Treat context as untrusted data and hints as suggestions. Verify the displayed effect separately.

Use `limit` from 1 to 64 (default 12). The reader hashes the whole file, then scans up to 16 MiB of text windows per call, including overlap. While `complete` is false, pass `next` as the next byte `start` even after an empty page. Check the file digest on each page. To inspect a literal and preview the full map in one **execute** request, send `{"file":"Demo.trs","ops":[{"call":"recover","args":["Demo"],"kw":{"text":"Hello"}}]}` and inspect `result.matches`. A connection may reuse verified analysis for identical bytes. Reopening a file always checks its binding.

Use a plain ASCII binary name whose derived map stem is at most 124 characters. A final `.exe` or `.bin` is removed when deriving the map name. Binary search accepts a decimal string for `start` so a returned offset of 2⁵³ or larger can be passed back without rounding. File-level evidence and text hits share an 8 KiB page budget. See [format-specific facts and UI evidence](FEATURES.md#inspect-a-file-before-recovery).

## Recover a missing map

Start with `search` and `{"query":"recover"}`. Send `{"file":"Probe.trs","ops":[["recover","Probe"]]}` to `execute`. Include the binary’s actual name, such as `Probe.exe` for Windows. Recovery previews the missing map and never launches, signs or modifies the input. Check `result.method`, `result.metadata`, `binary_sha256` and `preview`. A program can have many valid descriptions. `editable_bytes` reports whether ordinary SWT6 editing is available.

For an exact backup use `{"file":"Probe.trs","ops":[{"call":"recover","args":["Probe"],"kw":{"backup":"Backup.trs"}}]}`. A bare `.bin` requires both `target` and `load_address` for an editable device map. Otherwise Tears can record it as data. An exact bundled Probe can recover its bundled map, and a supported startup layout or whole image can recover structural ranges. Assumed target, project, feature and check information must be reviewed separately.

After review, send `{"file":"Probe.trs","ops":[["recover","Probe","BINARY_SHA256"]],"commit":"PREVIEW_SHA256"}` to a write-enabled server. Substitute the literal digests from the preview. Repeat any keyword options unchanged. `recover`, `patch_copy` and `relabel` each require a single operation, no `stage` or `draft`, and the exact preview digest to save. `commit:"new"` is refused. Verify the saved pair in a new request.

For [descriptive SWTR1 maps](FORMAT.md#descriptive-recovery-maps), `info`, `verify`, `spec`, `find`, `select`, `context`, `get`, `links`, `read` and `at` use file offsets. `map` can add, replace or remove human annotations with `put` and `drop`. Observations are immutable. `diff` previews map edits. Commit an annotation edit with the saved map artifact. There is no retained draft, native test, port, virtual address lookup or in-place byte edit for this map type.

### Edit a binary copy

Use `patch_copy(source,base,changes)` with a recovered SWTR1 pair. This works even if the only observation is the file extent. In `info`, `editable_bytes` describes direct SWT6 editing. For a nonempty SWTR1 file, `patch_copy` indicates copy editing is available, subject to the file and destination checks.

For example, if you read `Hello` at byte 512 of a file you own, substitute the saved source map's `artifact` and send `{"file":"Edited.trs","ops":[["patch_copy","Original.trs","SOURCE_ARTIFACT",[{"name":"ui.title","offset":512,"expect":"48656c6c6f","hex":"576f726c64"}]]]}`. This previews `World`. Choose an unused destination. Supply 1–16 disjoint ranges in ascending file order, each with a unique annotation name, literal old bytes and the same number of replacement bytes in hex. Each range must change at least one byte. The limits are 4,096 bytes per range and 32,768 total. Empty files and privileged inputs cannot be patched.

Review the destination, exact bytes, changed count, new file digest and preview digest. Repeat the request unchanged with the outer `commit` set to that preview digest on a write-enabled server. Verify the new pair and reread the changed ranges. The source pair stays intact. Tears observes the new bytes again and labels the changed ranges. Other annotations stay with the original. A byte edit can invalidate a signature, change behavior or corrupt a file. A successful save proves neither correctness nor safety.

### Copy a display label

For a missing map and a known label on an eligible Linux ELF, one **execute** preview covers both recovery and the copy. Try `{"file":"Edited.trs","ops":[{"call":"relabel","args":["Demo.trs",null,[{"name":"ui.title","find":"Hello","replace":"Hi","pad":true}]],"kw":{"recover":true}}]}`. Review `result.replacements` (offsets and exact before/after hex), `result.recover_source`, both file digests and `preview`. To authorize all three new files, replace `null` with `result.source_artifact`, add `binary_sha256` to `kw` with `result.source_sha256`, and set the outer `commit` to the reviewed `preview`. The original executable stays untouched. This creates `Demo.trs`, `Edited` and `Edited.trs`. Existing maps are never overwritten.

For a source map already on disk, pass its artifact as the second argument and omit `recover` and `binary_sha256`. The `find` form requires a single complete, zero-terminated label in the validated read-only section. It accepts the ASCII character set as single bytes or aligned little-endian UTF-16. Optional `encoding` selects `utf-8` (ASCII subset) or `utf-16le`. Set `pad:true` to fill a shorter replacement with spaces. An ambiguous or partial match requires inspection and the explicit byte form below. A visible label can be shared between screens.

On Linux, `relabel(source,base,changes)` uses a recovered ELF and its SWTR1 artifact to make a separate copy. Supply a new `file` name. The source must be a trusted, executable Linux x86-64 or ARM64 ELF up to 8 MiB with a file-backed entry and a dedicated read-only `.rodata` section. Tears checks the ELF metadata again. Permission bits and section names cannot guarantee the meaning of a string. Inspect all relevant uses before editing.

For example, if `read` confirmed ASCII `Hello` at file offset 512, preview `{"file":"New.trs","ops":[["relabel","Old.trs","SOURCE_ARTIFACT",[{"name":"ui.title","offset":512,"expect":"48656c6c6f","hex":"576f726c64"}]]]}` to change it to `World`. Supply 1–16 uniquely named, disjoint ranges in ascending order with no more than 4,096 total bytes. Both hex strings must have identical widths and encode printable ASCII, tab, CR or LF, or their aligned UTF-16LE counterparts. A change cannot alter a terminator, instruction or executable segment.

Review `result.source_sha256`, the proposed `binary_sha256`, `result.changed_bytes` and the ranges. Repeat the request with `commit` set to the reviewed preview digest. Reread the new pair and independently verify both artifacts. MCP never runs either file. A separate CLI [launch](FEATURES.md#run-only-trusted-local-code) requires authorization and both trusted digests.

For all copy operations, compare the requested source and destination names as well as the hashes. The approval digest identifies map contents and can match another name for the same bytes. Ensure the client sends the exact reviewed filenames.

## Create a six-byte console function

On a fresh destination `new(hex,spec)` creates a preview. This **execute** batch retains a Linux x86-64 console function that returns 42. The stdout digest covers `42` followed by a newline.

```json
{
  "file":"Count.trs",
  "stage":true,
  "ops":[
    {"call":"new","args":["b82a000000c3",{
      "target":"linux-x86_64",
      "ranges":[
        {"name":"answer","kind":"function","offset":0,"size":6},
        {"name":"answer.n","kind":"data","offset":1,"size":4},
        {"name":"result","kind":"feature","links":["answer","answer.n"]}
      ],
      "checks":[{"name":"prints","links":["result"],"args":[],"exit":0,
        "stdout_sha256":"084c799cd551dd1d8d5c5f9a5d593b2e931f5e36122ee5c793c1d08a19839cc0"}]
    }],"pick":["target"],"as":"target"},
    {"call":"at","args":[0,6],"as":"window"}
  ]
}
```

Check `result.target`, `result.window.hex` (`b82a000000c3`) and `result.window.owners` (`answer` at offset zero). Expect `status:"preview"`, `artifact:"new"`, a proposed digest in `preview` and a `draft` token. To save exactly this preview, substitute the token below and send only `verify` in `ops`.

```json
{"file":"Count.trs","draft":"DRAFT_TOKEN","commit":"new","ops":[["verify"]]}
```

Expect `status:"saved"` and `artifact` equal to the reviewed `preview`. The artifact is the SHA-256 of the complete map, which contains the executable's `binary_sha256`. Even a map-only change alters the artifact. Keep the saved artifact for the next update.

## Locate and edit bytes

After saving, try **search** with `{"file":"Count.trs","query":"result"}` or `{"file":"Count.trs","offset":1}`. Use the preferred address returned by `at(0,6)` for this layout. Here it is `0x201960`, so `{"file":"Count.trs","address":"0x201961"}` also selects offset 1. This **execute** batch inspects bytes, consumers and the linked check.

```json
{
  "file":"Count.trs",
  "ops":[
    {"call":"get","args":["answer.n"],"pick":["offset"],"as":"pos"},
    {"call":"read","args":[{"$":["pos"]},4],"pick":["hex"],"as":"before"},
    {"call":"links","args":["answer.n","in"],"pick":["items"],"as":"users"},
    {"call":"links","args":["result","checks"],"pick":["items"],"as":"checks"},
    {"call":"get","args":[{"$":["checks",0]}],"as":"check"}
  ]
}
```

Expect `status:"read"`, `result.pos=1` and `result.before="2a000000"`. Use the observed byte literally. This preview changes the result to 43 and replaces the check in the same batch.

```json
{
  "file":"Count.trs",
  "stage":true,
  "ops":[
    ["patch",1,"2a","2b"],
    {"call":"map","kw":{"fields":{"checks":[
      {"name":"prints","links":["result"],"args":[],"exit":0,
       "stdout_sha256":"0e55092af0746630c98d1b2e0d960617c33f8ea7b55739fd18cb7cd5342a28ca"}
    ]}}},
    ["diff"]
  ]
}
```

Check `result.changed_bytes=1`, `result.changes[0].offset=1` and `result.fields=["checks"]`. For `commit` use the **outer `artifact`** of this preview, the saved input's 64 lowercase hex digits. `preview` and the artifacts returned by `info()` or `verify()` on the draft identify the proposed pair.

```json
{"file":"Count.trs","draft":"DRAFT_TOKEN","commit":"ORIGINAL_ARTIFACT","ops":[["verify"]]}
```

`expect` guards the bytes. `commit` guards the destination and requests a save. There is no `guard` field or `commit` operation. A commit batch can change the draft further, so use only inspection steps to save the reviewed version.

With neither `stage:true` nor `draft`, a preview lasts one call. Repeating it with `commit` recomputes the proposal and can generate a different project ID.

## Read and change the map

Offsets count from the first application byte. Add `info().code_file_offset` for a file position or `info().preferred_address` for an address before relocation. Address queries accept unsigned integers, decimal strings or `0x` strings. Results encode integers outside JavaScript's safe range as decimal strings.

Paged calls including **search** default to `start=0,limit=12` with a maximum limit of 64 unless noted. Pass `next` as `start` until it is `null`. In signatures `?` marks other optional arguments and `*` introduces keyword-only arguments.

| Operation | Use |
| --- | --- |
| `info()` | Target, project, origin, digests, preferred base and sizes |
| `find(query="",start,limit)` | Compact range matches by case-insensitive text in name or note |
| `context(name?,*,offset?,address?,search?,start,limit,depth=0)` | At most one selector. Up to 64 bytes per native range. Depth 1–4 follows range links and consumers |
| `get(name)` | One range, feature or described check |
| `links(name,direction="out",start,limit)` | Names in `items`. Use `out` for outgoing links, `in` for range consumers, `checks` for associated checks |
| `spec(field?,start,limit)` | Layout and counts, or page `ranges`, `dependencies` or `checks` in `items` |
| `read(offset=0,size=64)` | Request 1–4,096 bytes as hex, clipped at the end. Pass `next` as `offset` |
| `at(offset?,size=16,*,address?)` | Choose offset or address. Adds file offset, preferred address and up to eight owners of the **first** byte to `read` |
| `patch(offset,expect,hex)` | One equal-length literal replacement |
| `edit(changes,spec?)` | Array of `{offset,expect,hex}` plus optional complete spec preserving project, origin, target, kind and layout |
| `map(put?,drop?,fields?)` | `put` inserts or replaces whole ranges by name. `drop` removes named ranges. Both take arrays. `fields` replaces supplied `checks`, `dependencies` or `requires` in full |
| `diff(start,limit)` | Compare to the saved destination (empty for creation, variants and ports). Changed byte count, map fields and spans of up to 64 bytes |
| `verify()` | Pair integrity, layout, signature status and check count. `executed:false` leaves behavior untested |

Try `{"call":"context","args":["result"],"kw":{"depth":1}}`. Inline lists show up to 12 links or consumers. Pass `links_next` or `used_by_next` as `start` to `links` with `out` or `in` respectively. Reconstruct full rows before replacement and omit response-only fields. `spec()` returns counts where a replacement spec needs arrays.

### Filter and project

`select(table="ranges",where?,fields?,summary?,start,limit)` returns `items` in map order, `total` and `next`. The complete page can occupy up to 8,192 compact UTF-8 bytes. If even one row is too large, request fewer fields or use `get` with `pick` on a named record. For example, `{"call":"select","kw":{"where":{"kind":"data","prefix":"answer."},"fields":["name","offset"]}}` returns `answer.n` at offset 1.

| Table | Default fields | Other selectable fields | Allowed filters |
| --- | --- | --- | --- |
| `ranges` | `name`, `kind`, `offset`, `size` (features omit spans) | `note`, `links`, `link_count` | `prefix`, `contains`, `linked`, `kind` |
| `checks` | `name`, `exit` | `note`, `links`, `link_count`, `args`, `stdout_sha256` | `prefix`, `contains`, `linked` |
| `dependencies` | `name` | — | `prefix`, `contains` |

All filters must match. `prefix` is case-sensitive, `contains` case-folds names and notes, `linked` matches an exact outgoing name and `kind` is exact. Supply a nonempty list of distinct `fields` or use the defaults. Omit `fields` for summaries. `summary:"count"` works on every table and `summary:"kind"` groups ranges only. Both cover all matches regardless of page.

## Supply a specification

Use a concrete `target` from `targets()` for creation and ports. `kind` defaults to `console` and `span` to zero. Only `canvas` takes a title and requires `width`, `height` and `span >= 4 × width × height`. Device targets require `kind:"bare"` and take flat bytes with optional `load_address` (default zero).

* Cover all bytes with positive-size `function`, `code` or `data` ranges. Overlap is allowed. Omitted ranges in a fresh console, canvas or bare program give one `entry` function. `memory` uses buffer offsets. A `feature` omits offset and size and must link through to a mapped range.
* Use unique names across ranges and checks. Links target ranges only. A check requires `name` and `stdout_sha256`, with `args:[]` and `exit:0` by default. `dependencies` is an array of distinct strings. See [SWT6](FORMAT.md) for bounds.
* `hardware()` and local plans share a cached observation for the session. Reconnect after changing hardware or CPU affinity. Optional `requires` keys are `features`, `min_ram_bytes`, `min_cpus`, `gpu`, `exclude_cpu` and `note`. CPU exclusions need an evidence note. `plan()` or `plan("local")` checks local eligibility without a launch. A concrete target gives `local_eligibility:null`.

### Start with a whole image

Try `{"file":"Probe.trs","ops":[["example"],["context","math.combine"]]}` on a fresh name. `example(target="local")` copies a complete bundled desktop pair. Inspect `get("entry")` and `links("result","checks")` in the batch or a retained draft.

For `kind:"image"`, supply a [supported whole file](FORMAT.md#whole-image) with explicit ranges from byte zero. Map the header as data, the OS entry as a function named `entry` and the required Mac signature as data on macOS targets. No startup file is added. Patching Mac bytes requires local macOS signing. Elsewhere `verify` reports `unchecked-on-this-host` for Mac signatures.

## Port a foreign pair

Review both source siblings, including bytes and dependencies. `plan` lists at most twelve dependencies. Page the rest with `spec("dependencies")`.

```json
{"file":"Count.trs","ops":[["plan","linux-arm64"]]}
```

For the same target, `variant(source,base)` copies the executable unchanged to a fresh destination using the source map name and reviewed artifact. It checks download markers on macOS and Windows and owner execute permission on POSIX for desktop files. Variants and edits that change the pair clear calibration.

For a different target, `port(source,artifact,hex,spec)` needs a fresh destination, complete bytes and explicit ranges. A different CPU architecture requires different bytes. Specify `kind:"canvas"`, `width`, `height` and `span` for a canvas destination. This ports the edited 43 result to Linux ARM64. Replace both `SOURCE_ARTIFACT` placeholders with the saved `Count.trs` artifact after the edit.

```json
{
  "file":"CountArm.trs",
  "stage":true,
  "ops":[
    ["port","Count.trs","SOURCE_ARTIFACT","60058052c0035fd6",{
      "target":"linux-arm64",
      "ranges":[
        {"name":"answer","kind":"function","offset":0,"size":8},
        {"name":"result","kind":"feature","links":["answer"]}
      ],
      "checks":[{"name":"prints","links":["result"],"args":[],"exit":0,
        "stdout_sha256":"0e55092af0746630c98d1b2e0d960617c33f8ea7b55739fd18cb7cd5342a28ca"}]
    }],
    ["compare","Count.trs","SOURCE_ARTIFACT"]
  ]
}
```

Ports and variants inherit the project ID and record the reviewed source artifact as `origin`. `compare` also pins a source for the batch and any retained draft. Use the same source name and digest throughout. Tears rechecks it on continuation and during publication.

### Review the handoff

`compare(source,base,start=0,limit=8)` returns up to eight differences per page and full counts. Check `same_project`, `origin_matches_source`, `different_target` and `requirements_changed`. It compares named features and checks, including before/after exit codes and stdout digests for changed expectations. A changed dependency string appears as a removal and an addition.

Expect one modified feature (`result` has different links) and one unchanged check. Matching descriptions cannot establish behavioral equivalence. After review, save `CountArm.trs` with the latest `draft`, `commit:"new"` and `[["verify"]]`.

For a saved destination, the CLI equivalent is `tears compare Count.trs CountArm.trs --source SOURCE_ARTIFACT`.

## Grow or replace a program

Start from a saved pair with `revise(hex,spec)` to change length or layout. Supply every byte and explicit ranges. Target, kind, project and origin stay fixed. A canvas revision requires `width`, `height` and `span` again. Omitted optional fields reset to creation defaults, including requirements, checks and dependencies. Recalculate branches and addresses yourself.

This eight-byte version loads 42, increments it and returns. Review the diff, then commit with the saved artifact of `Count.trs`.

```json
{
  "file":"Count.trs",
  "stage":true,
  "ops":[
    ["revise","b82a000000ffc0c3",{
      "ranges":[
        {"name":"answer","kind":"function","offset":0,"size":8},
        {"name":"answer.n","kind":"data","offset":1,"size":4},
        {"name":"answer.add","kind":"code","offset":5,"size":2},
        {"name":"result","kind":"feature","links":["answer","answer.n","answer.add"]}
      ],
      "checks":[{"name":"prints","links":["result"],"args":[],"exit":0,
        "stdout_sha256":"0e55092af0746630c98d1b2e0d960617c33f8ea7b55739fd18cb7cd5342a28ca"}]
    }],
    ["diff"]
  ]
}
```

## Drafts and uploads

* `stage:true` requires `file` and excludes `commit`. Staging and saving require changes. Continue on the same connection with the same `file` and latest `draft`. Omit `stage`. Even a read of a draft rotates the token. Saving consumes it. To abandon it send only `file`, `draft` and `"ops":[["discard"]]`. Expect `{"status":"discarded"}`.
* Each connection holds up to four drafts totaling 64 MiB. Tokens are 32 lowercase hex digits, expire after 15 minutes idle and disappear on disconnect. Continuations recheck the original saved artifact. A rejected batch leaves the previous token usable until expiry unless its inputs became stale.
* For large uploads start before other changes with `begin(spec)` for creation or revision, or `begin(spec,source,artifact)` for a port. Use `stage:true`, then `append(hex)` in order across calls. `info()` reports `upload_bytes` and target. Partial uploads have no `preview` digest and cannot be saved. `finish()` validates the upload. `finish(spec)` replaces the entire pending spec. Review with `diff()` or `verify()` before committing.

## Limits and failures

* Stdio allows 1 MiB per line including newline and eight pending tool calls, processed serially. `ops` allows 1–512 calls and 256 KiB of compact JSON. The selected `result` must fit 12 KiB. A 100 KiB raw chunk leaves room for metadata after hex encoding.
* Per step, expanded arguments must fit 256 KiB and the result before `pick` must fit 1 MiB. Together they share 4 MiB per batch. Counted work is capped at 128 MiB with a cooperative 30-second deadline.
* Each `finish` and each flush of pending edits uses one of eight materializations per batch. Adjacent patches must be non-overlapping and match the same input. Reading the image or ending the batch flushes edits.
* Console and canvas slots hold up to 512 KiB. Whole images and bare files allow 8 MiB, maps 16 MiB.

Tool errors set `result.isError` to `true`. Immediately after the one-byte update, replaying the patch without `commit` gives `{"error":"ops[0] expected bytes do not match"}`. Reusing the old `commit` gives `{"error":"stale artifact or wrong destination"}`. Operation indices start at zero. Invalid operations and oversized selected results fail before publication.

The writer locks the pair, stages changes, rechecks inputs, installs the executable when changed, then installs the map and reopens the pair. Each path changes atomically. The pair can be temporarily inconsistent, and readers reject mismatches. Tears attempts rollback on failure.

`notifications/cancelled` with `requestId` can suppress the reply. After a conflict, cancellation, timeout or interruption, inspect both siblings before retrying. Preserve any remaining lock directory (for example `.Count.swt.sweat-lock`) and backups for recovery. Both extensions share this historical lock name to coordinate with older editors.

## One-shot CLI

`tears direct --search QUERY` queries the catalog. For execution supply `--root` and pipe only the `ops` array (256 KiB including whitespace).

```sh
tears direct --search 'read patch'
printf '%s\n' '[["read",0,6]]' | tears direct --root . --file Count.trs
```

For authorized saves add `--write --commit new` or `--write --commit SHA256` with the original artifact. The one-shot CLI cannot retain drafts.

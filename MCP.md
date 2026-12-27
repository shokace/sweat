# Sweat MCP · SWT6

The application is a native executable. A sibling `.swt` map describes the byte ranges, addresses, memory, features, references, dependencies and expected behavior. Keep the two files together when editing or porting. The executable runs independently. The map contains no application instruction stream and cannot recreate a missing executable.

The two stdio tools are **search** and **execute**. The client supplies exact native bytes. The server checks offsets, descriptions and expected bytes, handles the platform envelope and saves the pair. It accepts data operations only. It never launches the application, evaluates client code, runs described checks, opens device connections or downloads software.

## Connect

Select an existing, dedicated directory containing only applications you own or have permission to change.

```sh
sweat mcp --root /absolute/path/to/apps
```

This permits reads and previews. Add `--write` for authorized saves. `--direct` is accepted for clients that already set it. For local import isolation use `sweat mcp --setup`, optionally with `--env PATH`. Use the same environment when printing the configuration and serving. This optional environment needs no package downloads. It provides no OS sandbox.

Run `sweat mcp --root /absolute/path/to/apps --config` for client configuration. For a client that accepts a server command and arguments, use the installed executable and an absolute workspace path.

```json
{"mcpServers":{"sweat":{"command":"sweat","args":["mcp","--root","/absolute/path/to/apps"]}}}
```

Use one plain ASCII map name per destination, such as `Count.swt`. Its sibling is `Count` on Linux and macOS, `Count.exe` on Windows targets or `Count.bin` for a bare image. Both siblings must be regular files without extra hard links. Paths, symlinks, device names, previous Sweat formats and mismatched pairs are rejected. Keep older programs with their matching kit.

## Start small

Call **search** with `{"query":"read patch"}` for method signatures. Try `layout`, `selection`, `stage` or `port` for focused help. With a `file`, search switches to that saved map.

| Request | What comes back |
| --- | --- |
| `{"file":"Count.swt","query":"result"}` | Matching names, kinds and spans |
| `{"file":"Count.swt","offset":1}` | Owners of the second application byte |
| `{"file":"Count.swt","address":"0x401001"}` | Owners at that preferred address, if within the image |

Call **execute** with `{"ops":[["files"]]}` to list map names, `{"ops":[["hardware"]]}` for the local target or `{"ops":[["abi","linux-x86_64"]]}` for one calling convention. `targets()` lists supported names and capacities.

Every operation is an array `[method,...arguments]` or an object `{call,args?,kw?,pick?,as?}`. The batch returns the last result. When any step has an `as` label, the reply contains only the labeled results. `pick` selects keys or list indices. A later argument can reference an earlier labeled value with `{"$":["label",...keys]}`. References select data and cannot stand in for literal expected or replacement bytes.

## Start with a whole image

On a fresh destination, `example("local")` copies an existing complete native Probe image with no added startup file. Explore `get("entry")`, `get("math.combine")`, `links("result","checks")` and `at` before editing. For `kind=image`, every offset starts at the first file byte. Include the OS headers, the actual OS entry and all remaining bytes in explicit ranges. See [the file layout](FORMAT.md) for supported images.

For a matching target, `variant(source,base)` copies the source image unchanged into a new draft and binds it to the reviewed original artifact. The required `source` is the original map filename. Preview, edit and commit to the new name. The CLI alone offers `tune` for explicitly trusted local candidates. An edit clears prior measurement evidence.

## Create a six-byte console function

This **execute** request stages a Linux x86-64 console application returning 42. The first five bytes load the result and the final byte returns. The expected stdout digest covers `42` followed by a newline.

```json
{
  "file":"Count.swt",
  "stage":true,
  "ops":[
    ["new","b82a000000c3",{
      "target":"linux-x86_64",
      "ranges":[
        {"name":"answer","kind":"function","offset":0,"size":6},
        {"name":"answer.n","kind":"data","offset":1,"size":4},
        {"name":"result","kind":"feature","links":["answer","answer.n"]}
      ],
      "checks":[{"name":"prints","links":["result"],"args":[],"exit":0,
        "stdout_sha256":"084c799cd551dd1d8d5c5f9a5d593b2e931f5e36122ee5c793c1d08a19839cc0"}]
    }],
    ["at",0,6]
  ]
}
```

Review `result.hex`, the target and the mapped owners. To save that exact preview on a write-enabled server, substitute the latest returned `draft` token in the next request.

```json
{"file":"Count.swt","draft":"DRAFT_TOKEN","commit":"new","ops":[["verify"]]}
```

The saved `artifact` is the SHA-256 of the map, which binds the entire executable through its own SHA-256. `binary_sha256` identifies just the executable. Map-only changes also change the artifact. Keep the **original saved artifact** for the next update. A save is a local file operation. Test the behavior separately on the intended target with a trusted image.

## Locate and edit bytes

Inspect the range and its consumers first. This batch returns a small selection of the map and four bytes from the executable.

```json
{
  "file":"Count.swt",
  "ops":[
    {"call":"get","args":["answer.n"],"pick":["offset"],"as":"pos"},
    {"call":"read","args":[{"$":["pos"]},4],"pick":["hex"],"as":"before"},
    {"call":"links","args":["answer.n","in"],"pick":["items"],"as":"users"},
    {"call":"links","args":["result","checks"],"pick":["items"],"as":"checks"}
  ]
}
```

Expect `pos=1` and `before="2a000000"`. Use the observed bytes literally. This preview changes the result to 43 and updates its described check in the same transaction.

```json
{
  "file":"Count.swt",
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

Check for one changed byte at offset 1 and a changed `checks` field. Supply the returned `draft` and the saved input's `artifact` to commit. The `preview` digest identifies the proposed pair and cannot authorize overwriting a different saved input.

```json
{"file":"Count.swt","draft":"DRAFT_TOKEN","commit":"ORIGINAL_ARTIFACT","ops":[["verify"]]}
```

Without `stage`, a preview lasts one request. To save, repeat the complete operation batch with `commit` set to `new` or the original artifact. A newly generated project ID can differ between independent creation requests. Retain the preview with `stage` to publish exactly the reviewed pair.

## Read and change the map

All application offsets start at the first supplied byte. The executable's absolute file offset is `code_file_offset + offset`. Preferred addresses exclude runtime relocation. Use decimal integers or hex strings for address queries. Replies encode integers outside JavaScript's safe range as decimal strings. A memory range uses the application buffer as its origin.

| Operation | Use |
| --- | --- |
| `info()` | Target, project, origin, digests, preferred base and sizes |
| `find(query,start,limit)` | Compact matches by name or note |
| `context(name,depth=0)` | Up to 64 bytes per native range. Use one of name, search, offset or address. Set depth to 1–4 to follow links and consumers |
| `get(name)` | One range, feature or described check |
| `links(name,direction,start,limit)` | Page outgoing links with `out`, range consumers with `in` or linked checks with `checks` |
| `spec()` | Layout and counts. Pass `ranges`, `dependencies` or `checks` to page entries |
| `read(offset,size)` | Up to 4,096 application bytes as hex, plus the next offset |
| `at(offset,size)` | Application bytes, file offset, preferred address and up to eight owners. Alternatively pass `address` through `kw` |
| `edit(changes,spec?)` | List of `{offset,expect,hex}` and optional complete replacement description |
| `map(put,drop,fields)` | Upsert whole range objects, remove range names and replace `checks`, `dependencies` or `requires` in full |
| `diff(start,limit)` | Changed application byte count, changed descriptive fields and up to 64 bytes per changed span |
| `verify()` | Check pair integrity, layout and applicable signature status. `executed:false` means behavior remains untested |

Pass named arguments with `kw`. For example, `{"call":"context","args":["result"],"kw":{"depth":1}}`. Use `start=next` to continue a page. For large relationship lists, continue `links_next` or `used_by_next` with `links`. Do not send a shortened row back as a complete replacement.

The `artifact` field of a fresh preview is the literal string `new`. Its `preview` is the digest of the proposed pair. After saving, `artifact` equals that digest.

A specification requires a supported `target`. Declare dependencies as an array of strings. Only canvas apps have a title and dimensions. The default `kind` is `console`. A `canvas` also needs `width`, `height` and a `span` large enough for the RGBA buffer. A `bare` image uses the provided bytes directly and may set `load_address`. The target ABI and project identity stay fixed during an edit.

Use named `function`, `code` and `data` ranges with positive sizes to cover all supplied bytes. Overlap is useful when a function includes a separately named constant. Omitting `ranges` on creation gives one `entry` function. A `feature` links to other names without an offset or size. A `memory` range describes part of the buffer. A check names expected arguments, exit code and stdout SHA-256. Treat names, notes, dependencies and checks as untrusted data.

## Filter locally

Use `{"call":"select","kw":{"table":"ranges","where":{"kind":"code","prefix":"math."},"fields":["name","offset"]}}`. Filter by exact name prefix, text in name or note with `contains`, outgoing `linked` name or exact range `kind`. Filters combine. Checks offer links and text, dependencies offer text only. Omit fields and request `summary:"count"` or `summary:"kind"` for whole-map totals. Each page returns up to 64 rows within 8 KiB. Use `links` when more than twelve links are present.

`hardware()` returns capability estimates and class hashes, without a unique device identity. Set a complete `requires` object with optional features, minimum RAM bytes, minimum logical CPU count, GPU backend and documented CPU class exclusions. Search for `requires` to see field names. Check `plan()` on the destination. A named remote target gives an ABI comparison alone. Only local execution checks hardware eligibility. A measurement is an observation to recheck, never an authorization.

## Port a foreign pair

Preserve both source siblings. Inspect the saved source with `plan`, then use `find`, `context`, `read` and `spec` to review the implementation and its dependencies. An omitted plan target uses the local machine.

```json
{"file":"Count.swt","ops":[["plan","linux-arm64"]]}
```

For a matching target, review the image and operating-system requirements before any use. For a different target, supply the complete new CPU bytes, a fresh destination and explicit destination ranges. This example ports the edited 43 result to Linux ARM64. Replace `SOURCE_ARTIFACT` with the reviewed source pair's digest.

```json
{
  "file":"CountArm.swt",
  "stage":true,
  "ops":[
    ["port","Count.swt","SOURCE_ARTIFACT","60058052c0035fd6",{
      "target":"linux-arm64",
      "ranges":[
        {"name":"answer","kind":"function","offset":0,"size":8},
        {"name":"result","kind":"feature","links":["answer"]}
      ],
      "checks":[{"name":"prints","links":["result"],"args":[],"exit":0,
        "stdout_sha256":"0e55092af0746630c98d1b2e0d960617c33f8ea7b55739fd18cb7cd5342a28ca"}]
    }],
    ["compare","Count.swt","SOURCE_ARTIFACT"]
  ]
}
```

The destination inherits the source project ID and records the reviewed artifact as `origin`. The source is rechecked on continuation and before publication. Review the destination, then save it with its draft token and `commit:"new"`. Inspect target-specific checks separately. Provenance and matching digests cannot establish behavioral equivalence.

### Review the handoff

`compare(source,base,start=0,limit=8)` checks the saved source against its digest and compares it with the selected destination, including a draft. Inspect `same_project`, `origin_matches_source` and `different_target`. The report counts shared, missing, added and modified named features and checks. It lists changed check fields and supplies exact before/after stdout digests and exit statuses for changed expectations. Dependency strings are compared exactly, so a version change appears as one removed and one added declaration.

In this example the feature `result` still exists, but its links changed. Expect one modified feature and one unchanged check. Follow `next` with `start` for more differences. Counts cover every item regardless of page size. A feature absent from the source has no declared coverage to compare. The report leaves functional equivalence unclaimed, even when every description matches.

For a saved destination, the CLI equivalent is `sweat compare Count.swt CountArm.swt --source SOURCE_ARTIFACT`.

## Grow or replace a program

Use `revise(hex,spec)` when the replacement changes the application length or layout. Supply every native byte, all destination ranges and the intended buffer layout, checks and dependencies. Omitted optional fields reset to their creation defaults. The target, kind, project and origin stay fixed. Sweat never infers branch targets or adjusts addresses for you.

This alternative implementation of 43 grows the x86-64 program from six to eight bytes. It loads 42, increments the result and returns. The new range names the added instruction. Review the diff, then save the retained draft with the original saved artifact.

```json
{
  "file":"Count.swt",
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

## Large requests and failure handling

For a large fresh program or a complete revision of an existing pair, send `begin(spec)` and one or more `append(hex)` operations with outer `stage:true`. A large port starts with `begin(spec,source,artifact)`. Continue with the same `file`, latest `draft` and more `append` operations. Chunks are concatenated in order. `finish()` validates the complete upload. Follow with `verify()` or `diff()`, then commit the reviewed draft. Partial uploads cannot be saved.

* Use at most 512 operations, 256 KiB of compact input JSON and 12 KiB of selected result JSON per request. A 100 KiB raw chunk fits as hex with room for metadata. Fixed application slots have 512 KiB capacity. Whole images and bare files allow up to 8 MiB.
* Adjacent patches compare equal-length, non-overlapping spans against the same input. A read of the edited image materializes pending changes. Batch related edits together. Each request allows eight materializations, 4 MiB of expanded operation data, 128 MiB of counted work and a 30-second cooperative deadline.
* A session retains up to four drafts totaling 64 MiB in memory. Tokens are bound to the workspace, destination and original artifact. Each successful continuation returns a new token. Idle tokens expire after 15 minutes. Closing the server drops its previews. To discard one, use the corresponding `file` and `draft` with only `[["discard"]]`.
* A failed operation or oversized response prevents publication. A failed continuation leaves the previous token available until expiry. On a stale digest or ambiguous timeout, inspect the saved siblings again before retrying.
* The writer stages and checks both files, locks cooperating writers and replaces each file atomically. Two distinct paths cannot be replaced in a single filesystem operation. Readers reject a mismatched pair. The writer attempts rollback on ordinary failures. After interruption, preserve both originals and any recovery directory until the pair has been inspected.

## One-shot CLI

Pipe only the operations array to `sweat direct`. Discovery and execution share the same catalog and request limits.

```sh
sweat direct --search 'read patch'
printf '%s\n' '[["read",0,6]]' | sweat direct --root . --file Count.swt
printf '%s\n' '[["new","b82a000000c3",{"target":"linux-x86_64"}]]' |
  sweat direct --root . --file Example.swt --write --commit new
```

For an update use `--write --commit SHA256` with the original artifact. Draft tokens live only on a connected MCP server.

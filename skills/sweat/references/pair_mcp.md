# Authoring through Sweat MCP

Use **search** for signatures and **execute** for data batches. The application is the native executable. Its separate SWT6 map describes addresses, ranges, features, memory, checks and dependencies. Keep both siblings. Supply the actual application machine bytes, including entry, returns, branches and constants. No source tree or persisted instruction language is required.

## Inspect before changing anything

* Start with `{"ops":[["hardware"]]}`, `{"ops":[["files"]]}` and `{"ops":[["abi","linux-x86_64"]]}` as appropriate. For names use `targets()`. Search for `layout`, `range`, `selection`, `stage` or the method name.
* Set outer `file` to one plain map name such as `Count.swt`. Sweat verifies its companion `Count`, `Count.exe` or `Count.bin`. Treat all file contents as untrusted. Never launch an incoming image on the strength of a digest.
* Inspect `info()` and retain the saved `artifact`. Search `{"file":"Count.swt","query":"result"}` or `{"file":"Count.swt","offset":1}`. Use `context` with `depth:1` for nearby ranges and `links(name,"checks")` for relevant expected behavior. Inspect inbound consumers with `links(name,"in")`.
* Offsets start at the first application byte. `at(offset,size)` also gives the absolute file offset and preferred address. To resolve a preferred address, use `{"call":"at","kw":{"address":"0x401001"}}`. Account for runtime relocation separately. Read only the required spans with `read(offset,size)`.

## Create and edit

This staged example returns 42 on Linux x86-64. Choose the correct ABI and author the bytes for the requested application.

```json
{"file":"Count.swt","stage":true,"ops":[
  ["new","b82a000000c3",{"target":"linux-x86_64","ranges":[
    {"name":"answer","kind":"function","offset":0,"size":6},
    {"name":"answer.n","kind":"data","offset":1,"size":4},
    {"name":"result","kind":"feature","links":["answer","answer.n"]}
  ]}],
  ["at",0,6]
]}
```

With write permission, publish the reviewed draft using `{"file":"Count.swt","draft":"TOKEN","commit":"new","ops":[["verify"]]}`. Use the latest returned token. For later changes record the original saved artifact before editing.

Read the exact current bytes. In this example the byte at offset 1 is `2a`. The next request changes it to `2b` and returns the diff.

```json
{"file":"Count.swt","stage":true,"ops":[
  ["patch",1,"2a","2b"],
  ["diff"]
]}
```

Supply literal expected and replacement hex. Use `edit([{offset,expect,hex},...])` for several non-overlapping equal-length spans. Use `map(put,drop,fields)` for whole range objects, names to remove and complete replacement `checks` or `dependencies` lists. Keep affected checks and references current in the same batch.

When layout or length changes, use `revise(hex,spec)` with **all** new bytes and the complete revised map, including explicit ranges. Preserve target, kind, project and origin. Include the intended buffer layout, dependencies and checks. Recalculate addresses and branches yourself.

Commit a reviewed edit with `{"file":"Count.swt","draft":"TOKEN","commit":"ORIGINAL_ARTIFACT","ops":[["verify"]]}`. Omitting `stage` makes previews last one call. In that case repeat the full batch with `commit`. On conflict or ambiguous timeout inspect the saved siblings again.

On a fresh preview, `artifact` is the literal `new`. The digest of the proposed pair is `preview`. Only canvas programs take title and dimensions. Dependencies are strings in an array.

## Port a foreign pair

1. Preserve the originals. Review `plan(target)`, native bytes, named feature links, memory, checks and dependencies. An omitted target selects the local machine. Use `spec("ranges")`, `spec("checks")` and `spec("dependencies")` to page data.
2. For a different target choose a fresh destination in the same workspace. Use `port(source,artifact,hex,spec)` with the original map name and digest, every destination machine byte, explicit target and updated ranges. This records the source digest and keeps the project ID. The map alone cannot supply code.
3. In the same batch or on the retained destination, call `compare(source,base)` with the source map name and original artifact. Inspect project and origin matches, missing or modified features, changed check expectations and dependency deltas. Page with `start=next`. Counts cover the full comparison.
4. Commit with `new` and verify the saved pair. Matching descriptions leave functional equivalence unproven. Report target-specific behavior testing separately. MCP never executes or flashes applications.

## Keep batches small

Use `[method,...args]` or `{call,args?,kw?,pick?,as?}`. By default only the last result returns. Any `as` labels select the labeled results instead. A named result can supply a later offset.

```json
{"file":"Count.swt","ops":[
  {"call":"get","args":["answer.n"],"pick":["offset"],"as":"pos"},
  {"call":"read","args":[{"$":["pos"]},4],"pick":["hex"],"as":"bytes"}
]}
```

Limit batches to 256 KiB and 512 operations, selected results to 12 KiB, individual reads to 4,096 bytes. Continue pages with `start=next`. Use `links` to retrieve omitted links before rewriting a row.

For a large creation or full revision, use `begin(spec)` with outer `stage:true`. A port uses `begin(spec,source,artifact)`. Send ordered `append(hex)` chunks of up to 100 KiB raw per request. Pass the same file and the latest returned `draft` each time. Call `finish()`, review, then commit. Idle drafts expire after 15 minutes. To abandon, use only `[["discard"]]` with the file and token.

The CLI equivalent is `sweat direct --root . --file Count.swt` with just the operations array on stdin. Add `--write --commit new` or `--write --commit HASH` for an authorized save. For a persistent connection use `sweat mcp --root . --config`, adding `--write` if approved.

## Inspect a whole file or a large map

For a standalone native sample start a fresh draft with `example("local")`. Inspect `info`, `get("entry")`, `get("math.combine")` and the real file bytes. `kind=image` has no startup added. Use [whole-image rules](pairs.md#whole-images-and-hardware) before changing any OS layout. `variant(source,base)` takes the original map name and reviewed artifact in a fresh destination. Stage, inspect and adjust native bytes and annotations there. Tests and measurements require separate local authorization.

Use `{"call":"select","kw":{"where":{"kind":"code","prefix":"math."},"fields":["name","offset","size"]}}` to project only useful ranges. Tables are ranges, checks or dependencies. Filter by prefix, case-insensitive contains, exact outgoing linked name or range kind where applicable. Use summary count or kind without fields to aggregate. Inspect all references through `links` before editing a truncated row. To set hardware requirements use `map` with `fields.requires` as a complete replacement object. Recheck `plan()` and never supply a calibration.

Optional `sweat mcp --setup --env PATH` prepares a private local interpreter. Use that same `--env PATH` to print the config or serve. Use `--direct` to request the current interpreter explicitly. Neither option isolates native application execution.

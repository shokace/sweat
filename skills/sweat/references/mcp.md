# Two-tool authoring

Use the attached `search` and `execute` tools. Start with `execute.ops`. This form needs only the local Sweat kit. No remote compute or sandbox installation is required.

## Discover and select

Use `search` with `{"query":"template sensor"}`, `{"query":"SWT5 service"}` or `{"query":"SWT4 circle"}`. Page results with `start` and `limit`. The catalog shows `sw.method(...)` signatures. In an operation array, omit `sw.` and pass the name followed by positional arguments. Use `{"call":"method","args":[],"kw":{}}` for named arguments.

List the available programs with `{"ops":[["files"]]}`. Set the outer `file` to a single regular ASCII leaf name in the workspace. Symlinks, extra hard links, paths and device names are rejected. Only the selected file can be saved.

## Create and edit

This `execute` request previews a native starter. Expect two passing cases and a reading of 600.

```json
{"file":"meter.swt","ops":[
  ["new","sensor"],
  {"call":"test","as":"checks"},
  {"call":"sim","kw":{"hex":"012c"},"pick":["value"],"as":"reading"}
]}
```

For an authorized new file on a write-enabled server, repeat with outer `"commit":"new"`. To preview a change to the saved file, send a fresh request.

```json
{"file":"meter.swt","ops":[
  ["set","scale.gain",3],
  ["put","meter.reading","case",0,0,"012c",900,"012c"],
  {"call":"test","as":"checks"},
  {"call":"sim","kw":{"hex":"012c"},"pick":["value"],"as":"reading"},
  {"call":"diff","pick":["records"],"as":"changed"}
]}
```

Verify 900 and the changed paths. To publish, repeat the complete edit with outer `commit` set to the preview's original `artifact` digest. Preview state lasts one request. A failed operation invalidates the batch. If a timeout leaves publication uncertain, inspect the artifact before trying again. A save checks embedded cases. Test real host behavior separately.

Use `pick` to select an object key or list index path. Use `as` to retain that value. Reference it as data with `{"$":["label",...keys]}` in later arguments. The last result is returned unless there are labels, in which case only labeled results return. For example, decode an exact record and select its numeric operand.

```json
{"file":"meter.swt","ops":[
  {"call":"record","args":["scale.gain"],"pick":["hex"],"as":"wire"},
  {"call":"unpack","args":[{"$":["wire"]}],"pick":[2],"as":"gain"}
]}
```

For a large edit prefer one `edit` transaction. Keep batches within 256 KiB and 512 calls. The simulated work shares 200,000 steps and a 32 MiB scan budget. Return at most 12 KiB of JSON. Filter before returning data to the AI client, especially for private content.

## Move an SWT5 file between machines

Read the source with `info` and record its project, revision and target. Choose a **fresh destination** in the outer `file`. Call `adapt` with the source leaf in the same workspace and an optional target. Use `local` on the receiving machine. Search for `adapt` for exact names, including the six desktop targets. The same names work with `new`. For a Windows x64 copy, preview this request.

```json
{"file":"win.swt.exe","ops":[
  ["adapt","Summit.swt","windows-x86_64"],
  {"call":"info","pick":["target"],"as":"target"},
  {"call":"info","pick":["revision"],"as":"revision"}
]}
```

Compare the preview revision to the intended source revision. To save with permission, repeat the complete request with `"commit":"new"`. Verify the destination, confirm the portable revision and test on the receiving machine. The exact artifact digest can change. Keep the original file intact. Use `.swt.exe` for Windows and `.swt` elsewhere. Publishing a Mac executable requires a Mac for signing. The kit needs matching trusted host packs. A foreign file cannot be edited in place. If a target is missing, test the portable form and report the gap. This operation never launches the program.

## CLI equivalent

From a dedicated directory, `sweat mcp --root . --direct --config` prints a preview-only client configuration. Add `--write` for an authorized writable workspace. Use `sweat direct --search 'SWT5 service'` for local discovery. Send only the `ops` array on stdin to `sweat direct --root . --file meter.swt`. Add `--write --commit new` or `--write --commit HASH` to save. Keep grants and actual device actions outside ordinary editing sessions.

## Optional Code Mode

When the server advertises `code`, use it instead of `ops` for calculations or loops. The optional local Monty runtime needs a supported CPython 3.11–3.14 environment and the separate MCP setup step. Check `sweat mcp --help` before installing anything. Only search plans receive `catalog`. Only execute plans receive `sw`. A plan uses a bounded Python subset, has no shell, arbitrary imports, sockets or filesystem handles, and returns the last expression. No plan survives its request.

The equivalent calibration preview uses `file` equal to `meter.swt` and this text as `code`. In a terminal pipe it to `sweat code --root . --file meter.swt`.

```python
sw.set('scale.gain', 3)
sw.put('meter.reading', 'case', 0, 0, '012c', 900, '012c')
value = sw.sim(hex='012c')['value']
assert value == 900
{'reading': value, 'checks': sw.test(), 'changed': sw.diff()['records']}
```

Keep plans within 16 KiB. For binary values use contiguous hex. A little-endian u32 can be encoded with `''.join(f'{(word >> s) & 255:02x}' for s in [0,8,16,24])`. Large JSON integers travel as decimal strings.

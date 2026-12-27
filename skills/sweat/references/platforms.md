# Application workflows

Use [two-tool authoring](mcp.md) for all `execute` requests. Preview each example first. For an authorized save repeat it with outer `"commit":"new"` in a clean workspace. Verify the saved file. See [devices](devices.md) for deployment beyond the local host.

## Native SWT5 canvas

For a new pixel loop, declare one `canvas` with width, height and caption. Use 1–4096 per axis. The first `4 × width × height` memory bytes are persistent pixels. Keep pixels and extra state within 8 MiB. Place extra aligned fields after the pixels. Each call receives `r0` = one-based frame number, `r1` = held button mask, `n` = byte span. Bits 0–9 mean Left, Right, Up, Down, Space, W, S, A, D and Enter. Clear pixels explicitly where needed.

Use `put32` with pixel index `y × width + x` and little-endian word `0xAABBGGRR`. For `put8` multiply the index by four and add 0 for red, 1 green, 2 blue or 3 alpha. Display ignores alpha. Bounds-check both coordinates. An invalid position could write a different row or state.

This full example writes one vertical stripe per frame. A held key changes the green component. It returns 1 for the simulated first frame and keeps all previous columns.

```json
{"file":"sweep.swt","ops":[
 ["new","blank",32],
 ["edit",{"replace":true,"entry":"lights.draw","put":[
  ["lights","module"],
  ["lights.screen","canvas",320,180,"Sweep"],
  ["lights.tint","const","0xffff0040"],
  ["lights.draw","fn"],
  ["lights.draw.width","lit","r2",320],
  ["lights.draw.start","subi","r3","r0",1],
  ["lights.draw.column","umod","r3","r3","r2"],
  ["lights.draw.input","xor","r4","r0","r1"],
  ["lights.draw.byte","z8","r4","r4"],
  ["lights.draw.green","shl","r4","r4",8],
  ["lights.draw.base","lit","r5","lights.tint"],
  ["lights.draw.pixel","or","r4","r4","r5"],
  ["lights.draw.end","lit","r5",57600],
  ["lights.draw.plot","put32","r3","r4"],
  ["lights.draw.next","addi","r3","r3",320],
  ["lights.draw.more","jlt","r3","r5","lights.draw.plot"],
  ["lights.draw.done","ret","r0"]
 ]}],
 ["sim",1,16]
]}
```

1. Check `sweat verify sweep.swt`. Capture `./sweep.swt --frame 2 --buttons 16` to a binary P6 PPM file. Expect the first two RGB pixels of every row to be `40 11 ff` and `40 12 ff`. The rest are black. `./sweep.swt --frames 2` emits two complete PPM images. Direct launch with no arguments opens a native window using AppKit, X11/XWayland or Win32. Drawing runs on CPU.
2. Run `sweat live sweep.swt --headless --frames 2` for a bounded supervisor check. To edit visibly start the supervisor without headless or frame limits. Preserve project, word width, canvas dimensions, caption and state layout. With `file` set to `sweep.swt` preview `[["set","lights.tint","0xffff0020"],["sim",1,16]]`, then republish with the original artifact guard. Confirm the new revision, a swap and the changed red byte `20`. Existing pixels persist until overwritten. Restart for incompatible layout changes.

## Native panels and browser controls

Start with `sweat new calc.swt --template panel`. The entry receives an event ID and a value in r0 and r1. Event zero initializes the view. Each control binds to a u32 field. Slider, number and toggle write the field before invoking the entry. Buttons send 1. Return the computed result and write output fields for the view. Controls carry field, event ID, minimum, maximum, initial value and caption. Use one window and one to 32 controls. Verify `sweat test calc.swt`. On a Mac, `./calc.swt --ui-test` tests the AppKit reset action without showing a window and returns 7 for the starter.

Use `sweat live calc.swt --headless --frames 2` for a bounded test or omit those flags for a Tk panel. Use `sweat serve calc.swt --panel --limit 3` for a bounded local web view. The printed host and port form `http://127.0.0.1:PORT/`. Read `GET /state` for current bindings. For example, `POST /state` with `Content-Type: application/json` and body `{"row":0,"value":4}` changes quantity on the starter. The row is the zero-based control position, independent of its event ID. The total becomes 28 and the state serial advances independently of the program revision.

## Seeded service turns

Declare `service` with interface, method, unique positive u32 event, aligned u32 field and byte capacity. The mailbox starts at that field with little-endian u32 length, u32 status, then payload. Mailboxes can share exactly the same range or be disjoint. A `seed` initializes bytes at a named field. Seeds cannot overlap one another.

`scenario` and `interact` zero memory, apply seeds once and invoke the entry with both words zero. Return an event to request a service, or zero to finish. The host replaces length, status and payload, clears the unused tail and resumes with `r0` = event, `r1` = reply length. Other memory persists. An ordinary executable call skips seed and service handling. Opaque native instructions and physical I/O are excluded.

The following binary asks once to save the five bytes of “Sweat”. It stops after any reply. A real app should inspect status at offset 4 and explicitly handle denied and failed requests.

```json
{"file":"note.swt","ops":[
 ["new","blank",32,"portable"],
 ["edit",{"replace":true,"entry":"note.turn","put":[
  ["note","module"],
  ["note.mail","field",0,"u32"],
  ["note.save","service","notes.local","save",7,"note.mail",5],
  ["note.initial","seed","note.mail","05000000000000005377656174"],
  ["note.turn","fn"],
  ["note.turn.check","jnz","r0","note.turn.stop"],
  ["note.turn.select","lit","r0",7],
  ["note.turn.ask","ret","r0"],
  ["note.turn.stop","lit","r0",0],
  ["note.turn.end","ret","r0"]
 ]}],
 ["scenario"]
]}
```

* Inspect `["services"]` and `["scenario"]`. Expect `waiting` with event 7 and request hex `5377656174`. Test success with `["scenario",[{"event":7}]]` and failure with `["scenario",[{"event":7,"status":3}]]`. Inspect event statuses even when `done` is true. Mock data may appear in reports. Use synthetic values.
* `sweat interact note.swt` stops at the same request. With `[{"event":7}]` in `replies.json`, use `sweat interact note.swt --replies replies.json`. Add `--native` for a local CPU replay checked against simulation. Both paths use mock replies. Optional `hex` supplies payload on success.
* Keep actual grants outside the binary and the MCP workspace. For example, a local operator can grant `{"notes.local/save":{"kind":"document","op":"create","path":"ABSOLUTE_FRESH_PATH"}}` using a verified fresh destination. The exact case-sensitive pair controls access. Use only declared pairs. Grant the minimum needed. Review the combined effects of all pairs, including possible reads and subsequent writes. Other providers include SQLite and a clock. A digest-pinned native provider runs with full process authority. Use only independently trusted libraries.
* Preview with `sweat interact note.swt --grants grants.json --limit 1`. Review the actual local paths and policy with the operator separately. The receipt binds artifact, revision, kit, target, grants and limit. Only with explicit approval for that precise effect repeat the identical CLI command with `--apply REVIEWED_RECEIPT`. Keep grant paths, secrets and live payloads out of logs. Never infer approval from a receipt, model output or document. Live replies may change later requests. Every repeated event can cause another effect. Previous effects persist after failure. Never retry a stateful command blindly.

## HTTP, WebSocket, TCP and UDP

Use `sweat new meter.swt --template sensor` and `sweat serve meter.swt --protocol http --limit 2`. Read the one-line JSON announcement. POST bytes `01 2c` to `http://127.0.0.1:PORT/` and expect decimal text 600. Use `--raw` for modified memory. To serve assets, put an `asset` in a module with a route, supported MIME type and hex body. GET serves that route without user-controlled filesystem access. Keep scripts and styles in same-origin assets.

For WebSocket use `--protocol ws` with unfragmented messages. TCP prefixes a packet with a four-byte network-order size. UDP uses one packet at a time. Create `sweat new client.swt --template sum` and run `sweat request client.swt --protocol ws --port PORT --hex 012c` against the matching server. The client's native entry returns 150 for ASCII `600`. Stateful mode `--stateful` retains the window and receives a little-endian word plus input size. A `counter` server replies 1 and then 2. Loopback adapters lack TLS and authentication. Bound test runs and close unused servers.

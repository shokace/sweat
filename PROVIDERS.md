# Connecting a Sweat binary to an operating system

A program can ask for a document, remember a setting or request a platform-specific operation using a named service. The operator decides what each request may reach on this machine.

For example, a tank monitor can request `tank.history/save`. One computer can grant it permission to create a single local export. Another computer can leave that pair ungranted. The same binary can process either outcome through the returned status.

## Try a conversation with the OS

Ask your agent to make a small program with two service records.

> Create tank.swt. Event 7 asks tank.history/load for up to 256 bytes. On success, send those exact bytes to tank.history/save as event 9. Stop after the save or any error. Keep both services on one shared 256-byte mailbox. Test with mock replies first.

Start with `sweat interact tank.swt`. It simulates the program until it finishes or needs a reply. The first unanswered request appears in `pending`. For this example it should be event 7 with an empty request. Put the following mock responses in `replies.json`.

```json
[
  {"event": 7, "hex": "00fa"},
  {"event": 9}
]
```

```sh
sweat interact tank.swt --replies replies.json
sweat interact tank.swt --replies replies.json --native
```

The first command simulates both replies. The second runs the same turns through the local CPU host and checks every return value and memory byte against simulation. Neither command calls a real service. An agent can use `sw.services()` for discovery and `sw.scenario(replies)` to run the simulated turns through [Code Mode](MCP.md).

Replies are ordered objects. Each has a required event ID and optional `status` and `hex` fields. Defaults are success and an empty reply. A nonzero status requires an empty payload. Use contiguous hex pairs. A missing reply pauses the simulation. An out-of-order, oversized or unused reply is an error. For example, trying only the first response above should show `00fa` as the pending save request. A single response of `[{"event":7,"status":3}]` exercises the missing-file path.

## What goes in the binary

A `service` declaration has five operands in order. The interface and method identify the operation. The positive, unique u32 event ID selects the declaration. The field names a naturally aligned u32 at the start of the mailbox. The count is the payload capacity in bytes, which can be zero.

| Byte offset relative to the field | Content |
| --- | --- |
| 0–3 | Little-endian u32 payload length |
| 4–7 | Little-endian u32 response status |
| 8 onward | Payload, up to the declared capacity |

A `seed` record names a field and the bytes to copy at its offset. The interaction starts with a zeroed memory window and applies all seeds once. Seeds cannot overlap each other. Mailboxes can be disjoint or share exactly the same range. The binary stores the memory layout and seed bytes. Changes to working memory last for this interaction. Keep credentials and machine-specific grant paths outside the program.

The host starts the entry function with both input words zero. A return value of zero finishes. Any other return requests the service with that event ID. The host checks the request length, delivers one reply, sets the length and status, and clears every unused byte in that mailbox. Other memory persists. It calls the entry again with the answered event in `r0` and the response length in `r1`. The app reads status from the mailbox. Each new service return can request another operation, including the same event again.

This loop belongs to `interact` and the offline scenario tool. An ordinary direct executable call does not initialize seeds or dispatch services. Opaque native instructions and physical I/O instructions are ineligible for this host.

## Review and apply a grant

For the example above, create `grants.json` using just the first two entries from the grant table below. Replace their paths with the input file and a fresh output filename on your machine. Check both destinations yourself. The review summary omits paths.

```sh
sweat interact tank.swt --grants grants.json --limit 2
```

This validates the table, simulates up to the first request and returns a receipt. It leaves service files and libraries untouched. Review the entire binary and each granted operation. Live replies can change which requests the binary makes. When ready, supply the returned digest with the same options.

```sh
sweat interact tank.swt --grants grants.json --limit 2 --apply REVIEWED_RECEIPT
```

The receipt binds the exact artifact, portable revision, kit version, local target, event limit and full grant table, including hidden paths. It detects a changed plan. It does not authenticate the operator, freeze document contents or prevent deliberate replay. Invoking the apply command again starts a fresh interaction. Grant only the resources you want the application to be able to combine. For example, granting both read and create allows the binary to copy the input to the output.

Only the CLI's explicit apply path runs real providers in this workflow. The host regenerates a worker from the structured records and compares each native turn to simulation before dispatch. The report includes event IDs, statuses and lengths. It omits mailbox bytes, memory snapshots and grant paths. Mock reports expose up to 256 bytes of pending request and memory for debugging. Use synthetic data for mocks. The `--grants` option excludes `--replies` and `--native`.

The default limit is 32 answered requests. Set `--limit` to 1 through 64. After the last answer the entry can finish or report a pending request with state `limit`. No additional service runs. State `done` means the application finished, even if it handled an error. State `waiting` indicates an unanswered simulation request. Each invocation has an aggregate budget of 200,000 simulated instructions and 64 MiB of charged scans including entry memory and byte sums. MCP also enforces its shared budget. JSON files are capped at 1 MiB, decoded mock replies at 256 KiB combined and grant tables at 64 pairs. Previously completed operations remain in effect if a later turn fails or hits a limit.

## What crosses the boundary

The binary supplies an interface, method, unsigned 32-bit event ID, request bytes and a response capacity. The host checks an exact, case-sensitive `interface/method` pair, then returns one small status and a byte string. Requests and responses are each limited to 8 MiB. A smaller application window further limits the reply. A failed operation returns an empty reply. A zero-capacity request works for operations that return no data.

The operator supplies the grant table separately from the program. An empty table denies every service. There are no wildcard grants, implicit filesystem access, arbitrary SQL, command execution or automatic network clients. The event is data for the granted method. A new event never expands its authority.

## Example operator grants

Choose existing, operator-controlled parent directories. The paths in this example illustrate separate slots. Include only pairs declared in your binary. The CLI rejects extra grant keys, duplicate JSON object keys and unexpected fields.

```json
{
  "tank.history/load": {
    "kind": "document",
    "op": "read",
    "path": "/srv/tank/incoming.bin"
  },
  "tank.history/save": {
    "kind": "document",
    "op": "create",
    "path": "/srv/tank/export.bin"
  },
  "tank.settings/remember": {
    "kind": "sqlite",
    "op": "put",
    "path": "/srv/tank/settings.db"
  },
  "tank.settings/recall": {
    "kind": "sqlite",
    "op": "get",
    "path": "/srv/tank/settings.db"
  },
  "tank.time/elapsed": {
    "kind": "clock",
    "op": "monotonic_ns"
  }
}
```

The left side is the interface and method declared in the program. The right side selects the host operation. The example grants no delete operation. The program never supplies a path. Explicitly grant only the methods and slots an application needs.

## Built-in provider contracts

| Kind | Operation | Request | Successful reply |
| --- | --- | --- | --- |
| `document` | `read` | Empty | Entire file, including any zero bytes |
| `document` | `create` | File contents | Empty |
| `sqlite` | `get` | Raw binary key | Stored bytes |
| `sqlite` | `put` | Two-byte little-endian key length, then key and value | Empty |
| `sqlite` | `delete` | Raw binary key | Empty |
| `clock` | `unix_ns` | Empty | Eight-byte little-endian Unix time in nanoseconds |
| `clock` | `monotonic_ns` | Empty | Eight-byte little-endian monotonic time in nanoseconds |

For example, `05 00 6c 69 6d 69 74 fa 00` stores the two bytes `fa 00` under the five-byte key `limit`. Sending only `6c 69 6d 69 74` to the corresponding get operation returns `fa 00`. The app can interpret those two bytes as 250 litres. Keys are 1–65,535 bytes. Empty values are valid.

**Document slots** use a fixed absolute local path. Reads require a regular file. Creating writes a private temporary file, flushes it, then publishes it with an exclusive hard link in the same directory. The destination must be fresh. A filesystem without hard links reports an I/O failure. Neither operation follows a symbolic link at the destination.

**SQLite slots** use one dedicated store per path. Every operation has its own transaction. A put creates a missing store and replaces a value atomically. Get and delete leave a missing store absent. The store uses a fixed binary-key schema and application ID. Unrelated schemas and linked files are refused. Keep the parent directory and SQLite journal filenames under operator control. An existing journal, WAL or shared-memory file blocks opening the slot to protect other work. Let an active writer finish. If an interrupted transaction left a journal behind, use standard SQLite recovery before reopening the slot.

## Native SDK bindings

A host can grant a custom SDK operation through a local shared library. The grant has exactly three fields.

| Field | Required value |
| --- | --- |
| `kind` | `native` |
| `path` | Absolute local path to a regular shared library for the host CPU and OS |
| `sha256` | The approved library's full SHA-256 digest, as 64 lowercase hexadecimal characters |

Use [the C header](host/sweat_service.h) for the `sweat_service_v1` export. The host passes two NUL-terminated ASCII names, the event, a separate binary input buffer and length, an output buffer and capacity, and an output length pointer. Write at most the allowed capacity and set the output length on success. Never retain pointers, leave asynchronous workers running or allow exceptions to cross the C boundary. A bridge can use this entry to translate a specific operation such as displaying a native picker into the local SDK.

**A native grant trusts code with the full privileges of the host process.** Trust the provider's implementation, initialization, dependencies and loader configuration. Verify the approved digest independently. The digest covers the primary library only. It cannot certify the library's behavior, prevent a crash or sandbox its OS calls.

On first use the host copies the selected library into a private directory, verifies the copied bytes against the grant and loads that snapshot. Providers must work from that location. Dependencies referenced relative to the original library directory may be unavailable. Repeated calls share a loaded instance for the same path and digest within the context. Closing the context unloads the provider and removes the snapshot. A new context verifies the file again.

## Status values

| Value | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Denied, including missing permission or digest mismatch |
| 2 | Invalid request |
| 3 | Missing file or key |
| 4 | Destination already exists |
| 5 | Request or reply exceeds the allowed size |
| 6 | I/O failure |
| 7 | Busy or reserved journal name |
| 8 | Provider failure, including an unknown native status |

The host never retries a side effect automatically. A failure from a native SDK may come after an external action. Check the provider's contract before retrying.

## Embedding and verification

`Providers.describe()` returns JSON-safe capability metadata. `Providers(grants)` validates and copies the table without loading a library or accessing a slot. Enter the context to enable `call(interface, method, event, data, capacity)`. The return value is a status and response bytes. Calls outside an active context are denied. Offline simulations should use recorded answers and keep live grants outside the guest.

```sh
python3 -m unittest discover -s tests -p test_providers.py -v
python3 -m unittest discover -s tests -p test_reactor.py -v
```

The tests cover exact permissions, request and response bounds, exclusive publication, database rollback, locks, digest checks and error normalization. The optional native test builds [a diagnostic provider](tests/service_caller.c) with a local POSIX C compiler. It verifies binary inputs, the event ID, instance lifetime and the behavior of a changed source library. It does not exercise a production OS SDK or physical device.

# SWT4 visual graphs

Use this route for existing SWT4 graphs and scenes that need pixel picking. New native pixel loops use the [SWT5 canvas](platforms.md#native-swt5-canvas) with a different pixel format.

## Two-tool authoring

Search for the SWT4 operation and inspect its input order. Preview this [execute request](mcp.md), then repeat with `"commit":"new"` for an authorized save.

```json
{"file":"sky.swt","ops":[
 ["init","sky",320,200],
 ["set",1,"0x142235"],
 ["edit",{"put":[{"id":2,"op":"clear","inputs":[1],"label":"background"}],"output":2}],
 ["test"]
]}
```

`init` creates a portable SWT4 page. Its `test` checks graph validity and page round-trip. Create a local executable with `sweat adapt sky.swt sky-local.swt` then `sweat verify sky-local.swt`. Check `sweat run sky-local.swt --frame 1` as binary P6 PPM. Expect 320 × 200 uniform pixels with RGB bytes `14 22 35`.

## Trace and edit

* Reproduce the exact frame. `sweat pick sky-local.swt 10 5 --frame 1 --buttons 0` selects node 2 at top-left coordinates (10, 5). `sweat trace sky-local.swt 2` reveals input node 1. Follow other consumers before changing a shared constant. Isolate that constant if only one object should change. Use one-based frames and a fixed input mask. File offsets are specific to the inspected or replayed image.
* IDs execute in ascending order. Only state may refer forward. It outputs its previous value and updates after the frame. Use `frame`, `buttons`, `state` and `select` for interaction. Button bits 0 through 9 map to Left, Right, Up, Down, Space, W, S, A, D and Return. Colors are `0xRRGGBB`.
* Use `sweat live sky-local.swt --headless --frames 2` for a bounded check. For interactive updates omit both flags. Preserve state IDs, labels and canvas size. Ordinary launches keep their loaded revision. Verify changes and compare deterministic frames.

## CLI creation and raw records

1. Start with `sweat init FILE --op input` or `sweat init FILE --canvas 640x360 --op constant --value 0x142235 --label sky`. Node 1 is the initial output. A canvas needs drawing operations to show anything.
2. Inspect revision and artifact before each edit. Add a background with `sweat node FILE 2 clear --inputs 1 --label background --output --base REV --artifact HASH`. Omit `--output` to keep the existing root. Change a constant or initial state with `sweat set FILE ID VALUE --base REV --artifact HASH`. Reinspect on conflict.
3. For an atomic graph edit, `sweat records FILE` emits raw records. Feed changed 64-byte records to `sweat batch FILE --base REV --artifact HASH --output ID` on binary stdin. Use `--replace` only for a complete replacement. Each little-endian record has a u32 stable ID, u16 opcode, u16 arity, six u32 input IDs, u64 immediate and 24 bytes of printable UTF-8 label. Zero-fill unused fields. Numeric JSON immediates are returned as decimal strings.

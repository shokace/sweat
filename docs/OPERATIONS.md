# MCP and binary operation index

Sweat exposes two public MCP tools. The catalog contains **44 distinct method names**, 87 SWT5 record types, 33 SWT4 record types and 11 starting templates. Some method names have a second signature for graphs. A one-use device action is available separately.

Return to the [feature guide](../FEATURES.md) or go to [commands](COMMANDS.md), [target coverage](PLATFORM-INDEX.md) or [workflow examples](../MCP.md).

## Choose the right interface

- `search` finds signatures, operands, templates and short explanations. The three guide keywords are `direct`, `selection` and `dossier`.
- `execute` handles one transaction. In direct mode the first element in each operation is the method name without `sw.`. Supply positional arguments as a list, or use `call`, `args` and `kw` for a named request. `pick` selects a returned field. `as` names a result for reuse. The server returns the last result or the named results.
- The optional interpreter accepts short, bounded plans using the signatures below. Use it when the operation depends on calculations or a loop over previous results.
- The default session previews edits. Publishing requires explicit write access and a fresh artifact digest or the creation guard. Service, bus and device permissions are separate.

## Starting templates

Templates are editable starting points. Use `blank` for a new design. The agent can insert additional records, replace whole modules or work with an existing file.

| Template | What it starts with |
| --- | --- |
| `blank` | Return the first word. Start a custom program. |
| `tool` | Multiply the first argument by a named factor. |
| `sensor` | Decode a big-endian measurement and apply a calibration ratio. |
| `driver` | Change one control bit without disturbing nearby register bits. |
| `panel` | A native slider, numeric readout and reset button. |
| `sum` | Native vector reduction of bytes arriving on stdin. |
| `loop` | An explicit byte loop with a branch and length check. |
| `filter` | Transform a buffer in place with a configurable byte mask. |
| `pl011` | Write a byte to an initialized PL011-style transmit register if ready. |
| `uart16550` | Write a byte to an initialized byte-spaced 16550 UART if ready. |
| `counter` | Keep a request counter in an explicit memory field. |

## MCP methods

The first group needs no program. An SVD call needs a map pinned at startup. A creation or adaptation call needs a new filename. Other file methods work on the selected draft.

### Workspace and lookup

| Signature | Use |
| --- | --- |
| `sw.files(query='',limit=64,start=0)` | List visible .swt names in the workspace. Requires no file. |
| `sw.hardware()` | Return local CPU, GPU and memory budgets. Requires no file. |
| `sw.profile(profile)` | Audit an offline sweat.target.v1 dossier of cited target facts. No file, fetching or device access. |
| `sw.platforms(query='',start=0,limit=12)` | Find OS, SDK, CPU, board and peripheral routes. No file. |
| `sw.platform(name)` | ABI, object format, bindings and requirements for a platform or data descriptor. No file. |
| `sw.svd(query='',address=None,path=None,value=None,start=0,limit=12)` | Search an operator-pinned CMSIS-SVD register map by text or address, or inspect a path and decode a supplied integer. No hardware access. |
| `sw.register_plan(path,name='module.register',offset=0,target=None)` | Suggest MMIO record rows and report blockers for a path in the pinned --svd map. Advisory only. No draft changes. |
| `sw.devices(kind='',start=0,limit=24)` | Passive local board, I2C, SPI, GPIO, USB and serial inventory. No open, scan or write. No file. |
| `sw.describe(op,format='SWT5',bits=None)` | Full contract, effects, widths and constraints by operation name or opcode. No file. |
| `sw.pack(row,format='SWT5')` | Canonical record bytes as hex. Use [path,op,...args] or SWT4 {id,op,inputs?,value?,label?}. Accepts numeric opcode. |
| `sw.unpack(hex,format='SWT5')` | Decode one exact wire record. No file. |

### Record and byte inspection

| Signature | Use |
| --- | --- |
| `sw.record(name,start=0,limit=256)` | Read a record as canonical hex, its hash, file offset and next byte. |
| `sw.ingest(hex,options=None)` | Insert or replace concatenated canonical records. options are edit fields other than put. |
| `sw.explain(name)` | Resolve a record's contract, operand values, effects, register sources and consumers. |
| `sw.effects(query='',limit=16,start=0)` | Find record paths by effect e.g. memory.write, ui, io, canvas. |
| `sw.layout(name=None,offset=0,limit=12)` | Page exact byte regions of a file or one owner. Continue with offset=next. |
| `sw.at(offset=None,*,pc=None,address=None,base=None,bit=0,size=16)` | Locate one file offset, relative PC or address with text base. Read bits and trace instruction to operand. No process access. |
| `sw.patch(offset=None,expected=None,data=None,mask=None,via=None,*,pc=None,address=None,base=None)` | Compare and replace equal hex bytes within one field or instruction. Optional bit mask. CPU edits must lift to a portable record (or supplied via row) and re-encode exactly. |
| `sw.delta(section='code',start=0,limit=8)` | Page exact changed bytes between input and unsigned draft. Sections code, document or file. |

### Program structure and edits

| Signature | Use |
| --- | --- |
| `sw.info()` | Summarize the draft, entry, modules, word size, revision and target. |
| `sw.find(query='',op='',limit=64,start=0)` | Return matching paths by name, note or operation. Set op for exact matching. |
| `sw.get(name)` | One {path,op,args,note}. Hex strings for bytes. Blobs over 4096 bytes give a size and hash. |
| `sw.context(name=None,*,pc=None,offset=None,search=None,depth=1,limit=12,start=0)` | One selector. Map a path, relative PC or file offset to operands, consumers, register sources and bytes. |
| `sw.new(template='blank',bits=None,target='local')` | Create a fresh SWT5 file. Search template names. Targets include local, portable, macos-arm64, macos-x86_64, linux-arm64, linux-x86_64, windows-arm64, windows-x86_64, thumbv7m, rv32im, aarch64, x86_64, xtensa. Use .swt or Windows .swt.exe. Publishing macOS images requires a Mac. |
| `sw.adapt(file,target='local')` | Re-encode an SWT5 file from this workspace into a fresh destination. Keep project identity. Targets include local, portable, macos-arm64, macos-x86_64, linux-arm64, linux-x86_64, windows-arm64, windows-x86_64, thumbv7m, rv32im, aarch64, x86_64, xtensa. Use .swt or Windows .swt.exe. Publishing macOS images requires a Mac. |
| `sw.link(file,module,alias=None)` | Copy a module and transitive dependencies from another .swt here. |
| `sw.put(name,op,*args,note='')` | Insert or replace a positional record. Operands in catalog order. Use hex for byte arguments. |
| `sw.set(name,value,arg=None)` | Change one stored integer. Pick the operand by name when ambiguous. |
| `sw.bits(name,bit,width,value,arg=None)` | Replace a field of 1..64 bits, little endian, least significant bit 0. |
| `sw.edit(tx)` | Batch {put:[[path,op,...args]],drop:[path],rename:{old:new},entry,bits,before:{path:anchor},after,replace}. Keys optional. replace=True clears existing rows. |
| `sw.chunk(name,arg='bytes',start=0,limit=256)` | Read one hex slice from a binary operand. |

### Simulation and target checks

| Signature | Use |
| --- | --- |
| `sw.assess(profile)` | Compare target facts to this program's ABI, memory and peripherals. Dry encoding only. Search dossier. |
| `sw.services(start=0,limit=12)` | Page through a program's host service declarations, event numbers and shared buffers. No grants. |
| `sw.scenario(replies=None,limit=32)` | Simulate events with optional [{event,status?,hex?}] mock replies. Returns unanswered request or completion. No host calls. |
| `sw.fit(name)` | Check CPU object or adapter compatibility of an SWT5 draft in memory. No publication or launch. |
| `sw.machine(name,target='local',start=0,limit=256)` | Encode one function or step for a CPU. Return hex, relative PC, register map and bindings, without running it. |
| `sw.sim(a=0,b=0,hex=None,trace=0,entry=None)` | Simulate in memory. Returns {value,memory,steps,trace}. hex supplies initial window, zero by default. |
| `sw.test()` | Check all case records in the simulator. A mismatch fails the whole request. |
| `sw.diff()` | Return changed paths and layout changes since the request began. |

### Device previews

| Signature | Use |
| --- | --- |
| `sw.io(name=None,a=0,b=0,hex=None,replies=None,start=0,limit=12)` | Simulate ordered I2C or SPI bus records, never access pins. replies maps transfer paths to hex. Stop at a missing reply. |
| `sw.binding(options)` | Preview physical mapping and receipt, no device access. options={adapter:'linux' or 'esp32',device,lines?,name?,a?,b?,hex?}. Use a saved artifact. |
| `sw.board(options,at=None,flash_at=None,record=None)` | Map an offline ESP32 partition without writing it. options={chip,lines,name?,a?,b?,hex?,period?}, chip=esp32, esp32c3 or esp32s3. |
| `sw.ram(chip,link='uart',case=None,a=None,b=None,hex=None,record=None,address=None,gpio=None,repeat=False,offset=None)` | Preview native ESP32 execution offline. Map a record to IRAM or vice versa. Chip esp32, esp32s3 or esp32c3. Use a case or inputs. gpio audits a single pad, repeat checks an autonomous loop. |

### Graph signatures

The ten graph signatures add `init` and specialize nine shared methods. The format-aware byte and record bridge also understands SWT4.

| Signature | Use |
| --- | --- |
| `sw.init(title='', width=0, height=0)` | Create a portable SWT4 page. ID 1 is constant zero, title its label. Example sw.init('sky',320,200) |
| `sw.info()` | Summarize the SWT4 canvas, output, target, project, revision and input artifact. |
| `sw.find(query='', op='', limit=64, start=0)` | Find IDs by label, ID or operation. Returns decimal strings. Example sw.find(op='circle') |
| `sw.get(name)` | Inspect a record by ID or unique label, its inputs, consumers and byte offsets. Example sw.get('ball')['inputs']['rgb'] returns the color source ID. |
| `sw.context(name=None, depth=1, limit=8, start=0, search=None, offset=None)` | Trace dependencies and consumers by name or file byte offset. Example sw.context('ball') |
| `sw.set(name, value, arg=None)` | Change a constant or initial state, or rewire a named input. Example sw.set('sky',0x88ccff) |
| `sw.bits(name, bit, width, value, arg=None)` | Replace bits of a u64 immediate or named u32 input ID. Bit zero is least significant. |
| `sw.edit(tx)` | Atomic graph patch. put holds {id,op,inputs,value,label}, remove holds IDs. Optional output, width and height. Existing ops accept partial updates. Example sw.edit({"put":[{"id":2,"op":"clear","inputs":[1]}],"output":2}) |
| `sw.test()` | Validate graph and round-trip the binary page without executing the program. |
| `sw.diff()` | List changed record IDs and whether the canvas or output ID changed. |

### Separate hardware action

`apply_io` is available as the sole direct operation on a separately authorized `--io-once` server for the selected binding. It consumes the grant before attempting a real transaction. It is absent from ordinary sessions and cannot be combined with a file edit.

## SWT5 binary records

Read each row as a named path followed by its operation and ordered operands. The ID is the numeric opcode in the file. Word widths describe the project. Individual operands can have narrower limits. `describe` returns allowed values and side effects.

These rows include declarations and adapter actions as well as native instructions. A complete record does not imply support on every platform. Floating point needs AArch64 or x86-64. Device cycles require the supported RV32IM or Xtensa counters. Raw native bodies are specific to their declared ISA. The [format guide](../FORMAT.md) defines byte layout and target restrictions.

### Organization, panels, tests and native bodies

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 0 | `module` | 32 / 64 | Group named declarations under a single top-level namespace. |
| 1 | `fn` | 32 / 64 | Declare a callable function. On entry r0=a, r1=b, n is the window length in bytes. |
| 2 | `const word` | 32 / 64 | Define an unsigned word by name for imm, small or shift operands. |
| 3 | `field offset type` | 32 / 64 | Name a naturally aligned little-endian unsigned view in the shared byte window. |
| 4 | `window caption` | 32 / 64 | Set the panel title. The host initializes inputs then invokes the entry with (0,0). |
| 5 | `button field event min max initial caption` | 32 / 64 | Send (event,1) to the entry on press without writing the bound field. |
| 6 | `slider field event min max initial caption` | 32 / 64 | Set the bound u32 from a range slider, send (event,value), then refresh from memory. |
| 7 | `toggle field event min max initial caption` | 32 / 64 | Set the bound u32 to 0 or 1, send (event,value), then display its truth value. |
| 8 | `number field event min max initial caption` | 32 / 64 | Edit a bounded u32, write its field, send (event,value), then refresh from memory. |
| 9 | `value field event min max initial caption` | 32 / 64 | Show the current u32 field as a read-only number after entry execution. |
| 10 | `progress field event min max initial caption` | 32 / 64 | Show the bound u32 on a read-only progress indicator with the declared bounds. |
| 11 | `case a b input expected after` | 32 / 64 | Test the entry with a,b and an input window. Compare the returned word and optionally all final bytes. |
| 12 | `native isa bytes` | 32 / 64 | Append an opaque ISA-specific byte fragment to a freestanding function. |

### Registers and integer operations

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 13 | `lit dst imm` | 32 / 64 | Copy an unsigned literal or resolved constant into dst. |
| 14 | `mov dst src` | 32 / 64 | Copy the entire source word into dst. |
| 15 | `add dst lhs rhs` | 32 / 64 | Add lhs and rhs, wrapping at word width. |
| 16 | `sub dst lhs rhs` | 32 / 64 | Subtract rhs from lhs, wrapping at word width. |
| 17 | `mul dst lhs rhs` | 32 / 64 | Multiply lhs by rhs and retain the low word. |
| 18 | `and dst lhs rhs` | 32 / 64 | Keep each bit set in both lhs and rhs. |
| 19 | `or dst lhs rhs` | 32 / 64 | Set each bit present in either lhs or rhs. |
| 20 | `xor dst lhs rhs` | 32 / 64 | Set each bit where lhs and rhs differ. |
| 21 | `addi dst src small` | 32 / 64 | Add a 12-bit unsigned immediate to src, wrapping at word width. |
| 22 | `subi dst src small` | 32 / 64 | Subtract a 12-bit unsigned immediate from src, wrapping at word width. |
| 23 | `shl dst src shift` | 32 / 64 | Shift src left by shift bits. Zero-fill and discard bits above the word. |
| 24 | `shr dst src shift` | 32 / 64 | Shift unsigned src right by shift bits, filling with zeros. |
| 25 | `sar dst src shift` | 32 / 64 | Shift signed src right by shift bits, replicating the sign bit. |
| 26 | `not dst src` | 32 / 64 | Invert every bit of the source word. |
| 27 | `neg dst src` | 32 / 64 | Compute zero minus src, wrapping at word width. |
| 28 | `rev16 dst src` | 32 / 64 | Reverse byte order in the low 16 bits of src and zero-extend to word width. |
| 29 | `rev32 dst src` | 32 / 64 | Reverse byte order in the low 32 bits of src and zero-extend to word width. |
| 30 | `rev64 dst src` | 64 | Reverse byte order in the low 64 bits of src and zero-extend to word width. |
| 31 | `z8 dst src` | 32 / 64 | Zero-extend the low 8 bits of src to word width. |
| 32 | `z16 dst src` | 32 / 64 | Zero-extend the low 16 bits of src to word width. |
| 33 | `s8 dst src` | 32 / 64 | Sign-extend the low 8 bits of src to word width. |
| 34 | `s16 dst src` | 32 / 64 | Sign-extend the low 16 bits of src to word width. |
| 35 | `s32 dst src` | 32 / 64 | Sign-extend the low 32 bits of src to word width. |

### Named fields and bytes

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 36 | `read dst field` | 32 / 64 | Load a named field as an unsigned little-endian value and zero-extend to dst. |
| 37 | `write field src` | 32 / 64 | Store the low field-width bits of src in a named little-endian field. |
| 38 | `at8 dst index` | 32 / 64 | Load the unsigned 8-bit element at index and zero-extend. A missing or partial element yields zero. |
| 39 | `put8 index src` | 32 / 64 | Store the low 8 bits of src at element index. Ignore incomplete or missing elements. |

### Branches, functions and ordering

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 40 | `jump step` | 32 / 64 | Continue unconditionally at step in this function. |
| 41 | `jz src step` | 32 / 64 | Branch to step if src == 0. Otherwise continue at the next step. |
| 42 | `jnz src step` | 32 / 64 | Branch to step if src != 0. Otherwise continue at the next step. |
| 43 | `je lhs rhs step` | 32 / 64 | Branch to step if lhs == rhs. Otherwise continue at the next step. |
| 44 | `jne lhs rhs step` | 32 / 64 | Branch to step if lhs != rhs. Otherwise continue at the next step. |
| 45 | `jlt lhs rhs step` | 32 / 64 | Branch to step if unsigned(lhs) < unsigned(rhs). Otherwise continue at the next step. |
| 46 | `jge lhs rhs step` | 32 / 64 | Branch to step if unsigned(lhs) >= unsigned(rhs). Otherwise continue at the next step. |
| 47 | `jslt lhs rhs step` | 32 / 64 | Branch to step if signed(lhs) < signed(rhs). Otherwise continue at the next step. |
| 48 | `jsge lhs rhs step` | 32 / 64 | Branch to step if signed(lhs) >= signed(rhs). Otherwise continue at the next step. |
| 49 | `call function` | 32 / 64 | Invoke function with r0, r1 and the shared window. Return in r0 and invalidate r1..r5. |
| 50 | `ret src` | 32 / 64 | Return src as the caller's r0 or the result of the top-level invocation. |
| 51 | `nop` | 32 / 64 | Advance one step without changing the logical registers or memory. |
| 52 | `fence` | 32 / 64 | Order memory accesses with the target's full barrier. The simulator advances without a data change. |

### Assets, arithmetic and floating point

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 53 | `asset route mime bytes` | 32 / 64 | Attach a static HTTP response body and media type to a unique route. |
| 54 | `udiv dst lhs rhs` | 32 / 64 | Compute unsigned lhs divided by rhs, rounded down. Return zero for divisor zero. |
| 55 | `umod dst lhs rhs` | 32 / 64 | Compute the unsigned remainder of lhs divided by rhs. Return lhs for divisor zero. |
| 56 | `madd dst lhs rhs addend` | 32 / 64 | Multiply lhs by rhs, add addend and keep the low word. |
| 57 | `ror dst src shift` | 32 / 64 | Rotate the word right by shift bits. Low bits wrap back into the high end. |
| 58 | `extract dst src shift width` | 32 / 64 | Copy width bits starting at bit shift of src to the low end of dst and zero-extend. |
| 59 | `sum8 dst` | 32 / 64 | Sum all n unsigned bytes of the current window into dst, wrapping at word width. |
| 60 | `fadd dst lhs rhs` | 32 / 64 | Add the floating-point values encoded by lhs and rhs. Store the result bits in dst. |
| 61 | `fsub dst lhs rhs` | 32 / 64 | Subtract the floating-point value in rhs from lhs. Store the result bits in dst. |
| 62 | `fmul dst lhs rhs` | 32 / 64 | Multiply the floating-point values in lhs and rhs. Store the result bits in dst. |
| 63 | `fdiv dst lhs rhs` | 32 / 64 | Divide floating-point lhs by rhs. Nonzero over signed zero gives signed infinity, zero over zero gives NaN. |

### Indexed multi-byte memory

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 64 | `at16 dst index` | 32 / 64 | Load the unsigned 16-bit element at index and zero-extend. A missing or partial element yields zero. |
| 65 | `at32 dst index` | 32 / 64 | Load the unsigned 32-bit element at index and zero-extend. A missing or partial element yields zero. |
| 66 | `at64 dst index` | 64 | Load the unsigned 64-bit element at index and zero-extend. A missing or partial element yields zero. |
| 67 | `put16 index src` | 32 / 64 | Store the low 16 bits of src at element index. Ignore incomplete or missing elements. |
| 68 | `put32 index src` | 32 / 64 | Store the low 32 bits of src at element index. Ignore incomplete or missing elements. |
| 69 | `put64 index src` | 64 | Store the low 64 bits of src at element index. Ignore incomplete or missing elements. |

### Peripheral streams

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 70 | `bus protocol address hz mode` | 32 / 64 | Declare a single I2C or SPI endpoint. Its operations run in binary document order. |
| 71 | `pin bus role level` | 32 / 64 | Drive an explicitly bound auxiliary GPIO to a physical low or high level. |
| 72 | `pause bus us` | 32 / 64 | Wait for the requested interval before continuing this bus stream. |
| 73 | `send bus bytes` | 32 / 64 | Write the supplied bytes as one transaction. |
| 74 | `transfer bus bytes field count` | 32 / 64 | Write an optional prefix and capture the following read into memory. |
| 75 | `expect bus field pattern mask` | 32 / 64 | Stop before the next operation if any masked bit differs from the pattern. |
| 76 | `sendmem bus field count` | 32 / 64 | Transmit a contiguous memory slice starting at the named field. |
| 77 | `repeat bus count bytes` | 32 / 64 | Send a repeated byte pattern in whole-pattern chunks within the bus transfer limit. |
| 78 | `invoke bus function` | 32 / 64 | Run a structured function on the shared window and original bus arguments a and b. |

### Hardware registers and timing

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 79 | `register field address access read_action write_action` | 32 / 64 | Declare a naturally aligned device register and an independent field for simulated values. |
| 80 | `bitfield reg lsb width access read_action write_action` | 32 / 64 | Describe named register bits and their read and write behavior for the shadow simulation. |
| 81 | `rdio dst reg` | 32 / 64 | Read one absolute device register and zero-extend it into dst. Simulation reads the shadow field. |
| 82 | `wrio reg src` | 32 / 64 | Store the low bits of src directly to one absolute device register. No implicit read or barrier. |
| 83 | `wait_cycles imm` | 32 | Busy-wait on the low 32 bits of the hardware cycle counter. Simulation accounts for cycles without sleeping. |

### Drawing and host services

| ID | Record and operands | Bits | Behavior |
| --- | --- | --- | --- |
| 84 | `canvas width height caption` | 32 / 64 | Open a native drawing surface. Entry receives a one-based frame number and a button mask. |
| 85 | `service interface method event field count` | 32 / 64 | Declare a host request selected by a nonzero entry return. Only an operator can grant the method. |
| 86 | `seed field bytes` | 32 / 64 | Initialize bytes at a named field once before the first service event. |

## SWT4 graph operations

Graph nodes use an integer ID, a label, an opcode, input IDs and an optional stored value. Input names below represent earlier nodes. A state node can refer forward because its next value is committed after evaluation. Graph arithmetic uses unsigned 64-bit words unless the operation specifies a different interpretation.

| ID | Operation and input IDs | Stored | Behavior |
| --- | --- | --- | --- |
| 0 | `constant` | value | Return the stored unsigned 64-bit immediate every frame. |
| 1 | `input` | — | Return the host's unsigned numeric input, zero by default. |
| 2 | `length` | — | Return the length in bytes of the binary input supplied via --stdin. |
| 3 | `sum8` | — | Sum all unsigned bytes of binary input. The host reuses the sum within a frame. |
| 4 | `byte index` | — | Read one unsigned byte at a zero-based byte offset. Overrun stops the host with status 3. |
| 5 | `add a b` | — | Return a plus b modulo 2^64. |
| 6 | `sub a b` | — | Return a minus b modulo 2^64. |
| 7 | `mul a b` | — | Return the low 64 bits of a times b. |
| 8 | `div a b` | — | Divide unsigned a by b, rounding down. Return zero for divisor zero. |
| 9 | `mod a b` | — | Return unsigned a modulo b. Return a for divisor zero. |
| 10 | `and a b` | — | Keep bits set in both a and b. |
| 11 | `or a b` | — | Set bits present in either a or b. |
| 12 | `xor a b` | — | Set bits where a and b differ. |
| 13 | `shl value bits` | — | Shift value left by bits & 63, retaining the low 64 bits. |
| 14 | `shr value bits` | — | Shift value right by bits & 63 with zero fill. |
| 15 | `equal a b` | — | Return 1 if a equals b, otherwise 0. |
| 16 | `less a b` | — | Return 1 if unsigned a is less than unsigned b, otherwise 0. |
| 17 | `signed_less a b` | — | Compare a and b as signed two's-complement 64-bit values. Return 1 if a < b, otherwise 0. |
| 18 | `select test yes no` | — | Return yes if test is nonzero, otherwise no. Both input subgraphs run every frame. |
| 19 | `frame` | — | Return the one-based frame number, incremented before evaluation. |
| 20 | `buttons` | — | Return the host's current keyboard or supplied button bit mask. |
| 21 | `state next` | value | Read the previous frame's stored word, initially value. Commit next after all nodes finish. |
| 22 | `clear rgb` | — | Fill the entire canvas with rgb and return zero. |
| 23 | `rect x y width height rgb` | — | Fill the clipped rectangle from (x,y), excluding its right and bottom edges. Return zero. |
| 24 | `circle x y radius rgb` | — | Paint the clipped disk centered at (x,y) including its boundary. Return zero. |
| 25 | `pixel x y rgb` | — | Paint one in-bounds pixel at (x,y) and return zero. |
| 26 | `min a b` | — | Return the smaller unsigned value of a and b. |
| 27 | `max a b` | — | Return the larger unsigned value of a and b. |
| 28 | `popcount value` | — | Count the set bits in value. The result ranges from 0 to 64. |
| 29 | `swap64 value` | — | Reverse the order of the eight bytes in value. |
| 30 | `le32 index` | — | Load four bytes at a byte offset as little-endian u32 and zero-extend. Overrun exits with status 3. |
| 31 | `be32 index` | — | Load four bytes at a byte offset as big-endian u32 and zero-extend. Overrun exits with status 3. |
| 32 | `stdout_byte value` | — | Write the low byte of value to stdout in node order and return that byte. |

Recreate this index with `python3 build_reference.py` or check it with `python3 build_reference.py --check`.

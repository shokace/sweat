"""Versioned, JSON-ready operation contracts and bounded static instance information.

No instruction is executed or decoded here. Operation numbers, operand order, register
classes and memory sizes come from the wire-format modules. The behavioral descriptions
follow Index/check_flow, simulate, the ISA encoders, and the two runtime hosts.
"""

from . import model
from . import modules as m

SCHEMA = "sweat.semantics.v1"
_PREVIEW = 8
_WIDE = {"at64", "put64", "rev64"}
_FLOAT = {"fadd", "fsub", "fmul", "fdiv"}
_CLIPPED = {"rect", "circle", "pixel"}
_BOUND = {"slider", "number", "toggle"}
_READ_ONLY = {"progress", "value"}
_ALIGNMENT = {"xtensa": 1, "thumbv7m": 2, "rv32im": 4, "aarch64": 4, "x86_64": 1}
_BARRIERS = {
    "xtensa": "memw",
    "thumbv7m": "dmb sy",
    "rv32im": "fence iorw,iorw",
    "aarch64": "dmb sy",
    "x86_64": "mfence",
}
_MEDIA = (
    "text/html",
    "text/css",
    "text/plain",
    "application/json",
    "application/javascript",
    "image/png",
    "image/jpeg",
    "image/svg+xml",
    "application/octet-stream",
)
_BRANCH = {
    "jump": "always",
    "jz": "src == 0",
    "jnz": "src != 0",
    "je": "lhs == rhs",
    "jne": "lhs != rhs",
    "jlt": "unsigned(lhs) < unsigned(rhs)",
    "jge": "unsigned(lhs) >= unsigned(rhs)",
    "jslt": "signed(lhs) < signed(rhs)",
    "jsge": "signed(lhs) >= signed(rhs)",
}
_INDEXED = {
    f"{prefix}{width}": (prefix == "at", width // 8)
    for prefix in ("at", "put")
    for width in (8, 16, 32, 64)
}
# Each entry has a purpose and searchable effects. Unlisted opcodes fail closed.
_SWT5 = {
    "service": (
        "Declare a host request selected by a nonzero entry return. Only an operator can grant the method.",
        "declaration service.request memory.read memory.write",
    ),
    "seed": (
        "Initialize bytes at a named field once before the first service event.",
        "declaration service.initialization memory.write",
    ),
    "canvas": (
        "Open a native drawing surface. Entry receives a one-based frame number and a button mask.",
        "declaration window canvas memory.read",
    ),
    "wait_cycles": (
        "Busy-wait on the low 32 bits of the hardware cycle counter. Simulation accounts for cycles without sleeping.",
        "time.cycles",
    ),
    "register": (
        "Declare a naturally aligned device register and an independent field for simulated values.",
        "declaration io.register memory.layout",
    ),
    "bitfield": (
        "Describe named register bits and their read and write behavior for the shadow simulation.",
        "declaration io.bitfield",
    ),
    "rdio": (
        "Read one absolute device register and zero-extend it into dst. Simulation reads the shadow field.",
        "io.read mmio.read",
    ),
    "wrio": (
        "Store the low bits of src directly to one absolute device register. No implicit read or barrier.",
        "io.write mmio.write",
    ),
    "bus": (
        "Declare a single I2C or SPI endpoint. Its operations run in binary document order.",
        "declaration io.bus",
    ),
    "pin": (
        "Drive an explicitly bound auxiliary GPIO to a physical low or high level.",
        "io.pin io.write",
    ),
    "pause": ("Wait for the requested interval before continuing this bus stream.", "io.wait"),
    "send": ("Write the supplied bytes as one transaction.", "io.write"),
    "transfer": (
        "Write an optional prefix and capture the following read into memory.",
        "io.read io.write memory.write",
    ),
    "expect": (
        "Stop before the next operation if any masked bit differs from the pattern.",
        "io.check memory.read",
    ),
    "sendmem": (
        "Transmit a contiguous memory slice starting at the named field.",
        "io.write memory.read",
    ),
    "repeat": (
        "Send a repeated byte pattern in whole-pattern chunks within the bus transfer limit.",
        "io.write",
    ),
    "invoke": (
        "Run a structured function on the shared window and original bus arguments a and b.",
        "io.compute memory.read memory.write",
    ),
    "module": (
        "Group named declarations under a single top-level namespace.",
        "declaration namespace",
    ),
    "fn": (
        "Declare a callable function. On entry r0=a, r1=b, n is the window length in bytes.",
        "declaration function",
    ),
    "const": (
        "Define an unsigned word by name for imm, small or shift operands.",
        "declaration constant",
    ),
    "field": (
        "Name a naturally aligned little-endian unsigned view in the shared byte window.",
        "declaration memory.layout",
    ),
    "window": (
        "Set the panel title. The host initializes inputs then invokes the entry with (0,0).",
        "declaration ui.window",
    ),
    "button": (
        "Send (event,1) to the entry on press without writing the bound field.",
        "ui.button ui.event",
    ),
    "slider": (
        "Set the bound u32 from a range slider, send (event,value), then refresh from memory.",
        "ui.input ui.event memory.read memory.write",
    ),
    "toggle": (
        "Set the bound u32 to 0 or 1, send (event,value), then display its truth value.",
        "ui.input ui.event memory.read memory.write",
    ),
    "number": (
        "Edit a bounded u32, write its field, send (event,value), then refresh from memory.",
        "ui.input ui.event memory.read memory.write",
    ),
    "value": (
        "Show the current u32 field as a read-only number after entry execution.",
        "ui.output memory.read",
    ),
    "progress": (
        "Show the bound u32 on a read-only progress indicator with the declared bounds.",
        "ui.output memory.read",
    ),
    "case": (
        "Test the entry with a,b and an input window. Compare the returned word and optionally all final bytes.",
        "test assertion",
    ),
    "native": (
        "Append an opaque ISA-specific byte fragment to a freestanding function.",
        "opaque native effects.unknown",
    ),
    "lit": ("Copy an unsigned literal or resolved constant into dst.", "immediate"),
    "mov": ("Copy the entire source word into dst.", "copy"),
    "add": ("Add lhs and rhs, wrapping at word width.", "arithmetic wrap"),
    "sub": ("Subtract rhs from lhs, wrapping at word width.", "arithmetic wrap"),
    "mul": ("Multiply lhs by rhs and retain the low word.", "arithmetic wrap"),
    "and": ("Keep each bit set in both lhs and rhs.", "bitwise"),
    "or": ("Set each bit present in either lhs or rhs.", "bitwise"),
    "xor": ("Set each bit where lhs and rhs differ.", "bitwise"),
    "addi": (
        "Add a 12-bit unsigned immediate to src, wrapping at word width.",
        "arithmetic immediate wrap",
    ),
    "subi": (
        "Subtract a 12-bit unsigned immediate from src, wrapping at word width.",
        "arithmetic immediate wrap",
    ),
    "shl": (
        "Shift src left by shift bits. Zero-fill and discard bits above the word.",
        "bitwise shift",
    ),
    "shr": (
        "Shift unsigned src right by shift bits, filling with zeros.",
        "bitwise shift unsigned",
    ),
    "sar": (
        "Shift signed src right by shift bits, replicating the sign bit.",
        "bitwise shift signed",
    ),
    "not": ("Invert every bit of the source word.", "bitwise"),
    "neg": ("Compute zero minus src, wrapping at word width.", "arithmetic wrap"),
    "read": (
        "Load a named field as an unsigned little-endian value and zero-extend to dst.",
        "memory.read field",
    ),
    "write": (
        "Store the low field-width bits of src in a named little-endian field.",
        "memory.write field",
    ),
    "call": (
        "Invoke function with r0, r1 and the shared window. Return in r0 and invalidate r1..r5.",
        "control.call register.read register.write register.invalidate memory.shared",
    ),
    "ret": (
        "Return src as the caller's r0 or the result of the top-level invocation.",
        "control.return register.write",
    ),
    "nop": ("Advance one step without changing the logical registers or memory.", "control.nop"),
    "fence": (
        "Order memory accesses with the target's full barrier. The simulator advances without a data change.",
        "memory.fence",
    ),
    "asset": (
        "Attach a static HTTP response body and media type to a unique route.",
        "declaration http.asset",
    ),
    "udiv": (
        "Compute unsigned lhs divided by rhs, rounded down. Return zero for divisor zero.",
        "arithmetic unsigned division",
    ),
    "umod": (
        "Compute the unsigned remainder of lhs divided by rhs. Return lhs for divisor zero.",
        "arithmetic unsigned remainder",
    ),
    "madd": ("Multiply lhs by rhs, add addend and keep the low word.", "arithmetic wrap"),
    "ror": (
        "Rotate the word right by shift bits. Low bits wrap back into the high end.",
        "bitwise rotate",
    ),
    "extract": (
        "Copy width bits starting at bit shift of src to the low end of dst and zero-extend.",
        "bitwise extract",
    ),
    "sum8": (
        "Sum all n unsigned bytes of the current window into dst, wrapping at word width.",
        "memory.read reduction arithmetic",
    ),
    "fadd": (
        "Add the floating-point values encoded by lhs and rhs. Store the result bits in dst.",
        "float arithmetic",
    ),
    "fsub": (
        "Subtract the floating-point value in rhs from lhs. Store the result bits in dst.",
        "float arithmetic",
    ),
    "fmul": (
        "Multiply the floating-point values in lhs and rhs. Store the result bits in dst.",
        "float arithmetic",
    ),
    "fdiv": (
        "Divide floating-point lhs by rhs. Nonzero over signed zero gives signed infinity, zero over zero gives NaN.",
        "float arithmetic division",
    ),
}
for _op, _condition in _BRANCH.items():
    _SWT5[_op] = (
        ("Continue unconditionally at step in this function.", "control.branch jump")
        if _op == "jump"
        else (
            f"Branch to step if {_condition}. Otherwise continue at the next step.",
            "control.branch conditional",
        )
    )
for _op, (_load, _size) in _INDEXED.items():
    _SWT5[_op] = (
        (
            f"Load the unsigned {_size * 8}-bit element at index and zero-extend. A missing or partial element yields zero.",
            "memory.read indexed bounds",
        )
        if _load
        else (
            f"Store the low {_size * 8} bits of src at element index. Ignore incomplete or missing elements.",
            "memory.write indexed bounds",
        )
    )
for _size in (16, 32, 64):
    _SWT5[f"rev{_size}"] = (
        f"Reverse byte order in the low {_size} bits of src and zero-extend to word width.",
        "bitwise endian",
    )
for _op in ("z8", "z16", "s8", "s16", "s32"):
    _extension = "Sign" if _op[0] == "s" else "Zero"
    _SWT5[_op] = (
        f"{_extension}-extend the low {_op[1:]} bits of src to word width.",
        "bitwise extend " + ("signed" if _op[0] == "s" else "unsigned"),
    )

_SWT4 = {
    "constant": ("Return the stored unsigned 64-bit immediate every frame.", "pure constant"),
    "input": ("Return the host's unsigned numeric input, zero by default.", "input.number"),
    "length": (
        "Return the length in bytes of the binary input supplied via --stdin.",
        "input.length",
    ),
    "sum8": (
        "Sum all unsigned bytes of binary input. The host reuses the sum within a frame.",
        "input.bytes reduction",
    ),
    "byte": (
        "Read one unsigned byte at a zero-based byte offset. Overrun stops the host with status 3.",
        "input.bytes memory.read bounds",
    ),
    "add": ("Return a plus b modulo 2^64.", "pure arithmetic wrap"),
    "sub": ("Return a minus b modulo 2^64.", "pure arithmetic wrap"),
    "mul": ("Return the low 64 bits of a times b.", "pure arithmetic wrap"),
    "div": (
        "Divide unsigned a by b, rounding down. Return zero for divisor zero.",
        "pure arithmetic unsigned division",
    ),
    "mod": (
        "Return unsigned a modulo b. Return a for divisor zero.",
        "pure arithmetic unsigned remainder",
    ),
    "and": ("Keep bits set in both a and b.", "pure bitwise"),
    "or": ("Set bits present in either a or b.", "pure bitwise"),
    "xor": ("Set bits where a and b differ.", "pure bitwise"),
    "shl": ("Shift value left by bits & 63, retaining the low 64 bits.", "pure bitwise shift"),
    "shr": ("Shift value right by bits & 63 with zero fill.", "pure bitwise shift unsigned"),
    "equal": ("Return 1 if a equals b, otherwise 0.", "pure comparison"),
    "less": (
        "Return 1 if unsigned a is less than unsigned b, otherwise 0.",
        "pure comparison unsigned",
    ),
    "signed_less": (
        "Compare a and b as signed two's-complement 64-bit values. Return 1 if a < b, otherwise 0.",
        "pure comparison signed",
    ),
    "select": (
        "Return yes if test is nonzero, otherwise no. Both input subgraphs run every frame.",
        "pure select eager",
    ),
    "frame": ("Return the one-based frame number, incremented before evaluation.", "input.frame"),
    "buttons": ("Return the host's current keyboard or supplied button bit mask.", "input.buttons"),
    "state": (
        "Read the previous frame's stored word, initially value. Commit next after all nodes finish.",
        "state.read state.write delayed",
    ),
    "clear": ("Fill the entire canvas with rgb and return zero.", "canvas.write fill"),
    "rect": (
        "Fill the clipped rectangle from (x,y), excluding its right and bottom edges. Return zero.",
        "canvas.write rectangle",
    ),
    "circle": (
        "Paint the clipped disk centered at (x,y) including its boundary. Return zero.",
        "canvas.write circle",
    ),
    "pixel": ("Paint one in-bounds pixel at (x,y) and return zero.", "canvas.write pixel"),
    "min": ("Return the smaller unsigned value of a and b.", "pure comparison unsigned"),
    "max": ("Return the larger unsigned value of a and b.", "pure comparison unsigned"),
    "popcount": (
        "Count the set bits in value. The result ranges from 0 to 64.",
        "pure bitwise count",
    ),
    "swap64": ("Reverse the order of the eight bytes in value.", "pure bitwise endian"),
    "le32": (
        "Load four bytes at a byte offset as little-endian u32 and zero-extend. Overrun exits with status 3.",
        "input.bytes memory.read bounds",
    ),
    "be32": (
        "Load four bytes at a byte offset as big-endian u32 and zero-extend. Overrun exits with status 3.",
        "input.bytes memory.read bounds",
    ),
    "stdout_byte": (
        "Write the low byte of value to stdout in node order and return that byte.",
        "stdout.write stream",
    ),
}


def _effects(op):
    tags = _SWT5[op][1].split()
    if op in ("jlt", "jge", "jslt", "jsge"):
        tags.append("signed" if op in ("jslt", "jsge") else "unsigned")
    if any(k in m.READS for k in m.SIG[op]) or op == "sum8":
        tags.append("register.read")
    if "dst" in m.SIG[op]:
        tags.append("register.write")
    return tags


def _operand(op, name, bits):
    """Describe the validated operand rather than its integer/string wire tag."""
    word = bits or "word"
    item = {"name": name}
    if name == "dst" or name in m.READS:
        item.update(
            kind="register",
            role="write" if name == "dst" else "read",
            bits=word,
            allowed="r0..r5" if name == "dst" else "r0..r5,n",
        )
        if name == "index":
            item.update(unit="elements", element_bytes=_INDEXED[op][1])
        if op in _FLOAT:
            item["encoding"] = f"binary{bits}" if bits else "binary32 or binary64"
        elif op in ("jslt", "jsge", "sar"):
            item["signed"] = True
        elif op in ("jlt", "jge", "udiv", "umod"):
            item["signed"] = False
    elif name in m.IMMS:
        item.update(kind="immediate", role="literal or const path", min=0)
        if name == "imm":
            item["bits"] = word
            if op == "wait_cycles":
                item.update(min=1, max=0x3FFFFFFF, unit="CPU cycles")
        elif name == "small":
            item.update(bits=12, max=4095)
        else:
            item.update(unit="bits", max=bits - 1 if bits else "word_bits - 1")
    elif name in ("interface", "method"):
        item.update(
            kind="text",
            role="exact service " + name,
            max_ascii_bytes=191 if name == "interface" else 63,
        )
    elif name == "count" and op == "service":
        item.update(
            kind="unsigned",
            role="request and reply capacity",
            unit="bytes",
            min=0,
            max=m.MAX_SPAN - 8,
        )
    elif name == "reg":
        item.update(kind="path", role="device binding", target="register")
    elif name in ("read_action", "write_action", "access"):
        from . import mmio

        choices = {
            "access": mmio.ACCESS,
            "read_action": mmio.READ_ACTION,
            "write_action": mmio.WRITE_ACTION,
        }
        item.update(kind="enum", role="peripheral policy", choices=list(choices[name]))
    elif name == "lsb":
        item.update(kind="unsigned", role="least significant bit index", unit="bits", min=0)
    elif name == "address" and op == "register":
        item.update(kind="unsigned", role="absolute device address", unit="bytes", bits=word)
    elif op == "canvas" and name in ("width", "height"):
        item.update(kind="unsigned", role="surface dimension", unit="pixels", min=1, max=4096)
    elif name == "width" and op == "bitfield":
        item.update(kind="unsigned", role="field width inside register", unit="bits", min=1)
    elif name == "width":
        item.update(
            kind="unsigned", role="slice length", unit="bits", min=1, max="word_bits - shift"
        )
    elif name == "field":
        item.update(kind="path", role="binding" if op in m.CONTROLS else "location", target="field")
    elif name == "bus":
        item.update(kind="path", role="ordered stream", target="bus")
    elif name == "protocol":
        item.update(kind="enum", role="transport", choices=["i2c", "spi"])
    elif name == "role":
        item.update(kind="text", role="external GPIO binding", max_ascii_bytes=32)
    elif name in ("address", "hz", "mode", "level", "us", "count"):
        purpose = {
            "address": "7-bit I2C address or zero for SPI",
            "hz": "requested clock",
            "mode": "SPI polarity and phase or zero for I2C",
            "level": "physical level",
            "us": "minimum host delay",
            "count": "repetitions" if op == "repeat" else "transfer length",
        }
        item.update(kind="unsigned", role=purpose[name], bits=word)
        if name in ("hz", "us", "count"):
            item["unit"] = {
                "hz": "Hz",
                "us": "microseconds",
                "count": "copies" if op == "repeat" else "bytes",
            }[name]
    elif name == "step":
        item.update(kind="path", role="branch target", target="same-function instruction")
    elif name == "function":
        item.update(kind="path", role="callee", target="fn")
    elif name == "offset":
        item.update(
            kind="unsigned", role="window displacement", unit="bytes", min=0, max=m.MAX_SPAN - 1
        )
    elif name == "type":
        item.update(
            kind="enum",
            role="unsigned storage",
            choices=[k for k, s in m.FIELDS.items() if not bits or 8 * s <= bits],
        )
    elif name in m.BLOBS:
        role = {
            "input": "initial memory",
            "after": "expected memory",
            "asset": "HTTP body",
            "native": "instruction fragment",
            "seed": "nonempty service startup data",
            "send": "transmit payload",
            "transfer": "write prefix, optionally empty",
            "repeat": "nonempty transmit pattern",
            "pattern": "expected memory",
            "mask": "selected bits to compare",
        }
        item.update(kind="bytes", role=role[name if name != "bytes" else op], encoding="hex")
    elif name == "isa":
        item.update(kind="enum", role="target architecture", choices=list(m.DEVICES))
    elif name in ("route", "mime", "caption"):
        item.update(
            kind="text",
            role={"route": "HTTP path", "mime": "media type", "caption": "display text"}[name],
            max_utf8_bytes=71 if op in m.CONTROLS else 79,
        )
    elif name in ("event", "initial", "min", "max"):
        active = (
            (name == "event" and op not in _READ_ONLY)
            or (name == "initial" and op in _BOUND)
            or (name in ("min", "max") and op in (_BOUND | {"progress"}))
        )
        item.update(
            kind="unsigned",
            bits=32,
            role={
                "event": "entry r0",
                "initial": "startup field value",
                "min": "lower bound",
                "max": "upper bound",
            }[name]
            if active
            else "validated metadata",
        )
    else:
        item.update(
            kind="unsigned",
            bits=word,
            role={
                "a": "entry r0",
                "b": "entry r1",
                "expected": "expected return",
                "word": "constant value",
            }[name],
        )
    return item


def _memory(op):
    if op in _INDEXED:
        load, size = _INDEXED[op]
        return {
            "access": "read" if load else "write",
            "element_bytes": size,
            "index_unit": "elements",
            "byte_offset": f"index * {size}",
            "endian": "little",
            "bound": f"index < floor(n / {size})",
            "out_of_bounds": "zero" if load else "ignore",
        }
    if op == "sum8":
        return {"access": "read", "offset": 0, "bytes": "n", "byte_type": "u8"}
    if op in ("read", "write", "field"):
        return {
            "access": {"read": "read", "write": "write", "field": "layout"}[op],
            "endian": "little",
            "size": "field type",
            "offset_unit": "bytes",
        }


def _describe5(op, bits):
    description, _ = _SWT5[op]
    supported = [64] if op in _WIDE else [32] if op == "wait_cycles" else [32, 64]
    available = bits is None or bits in supported
    instruction = op in m.CODE or op == "native"
    rules = []
    row = {
        "schema": SCHEMA,
        "format": "SWT5",
        "op": op,
        "opcode": m.OPS.index(op),
        "bits": bits,
        "supported_bits": supported,
        "available": available,
        "description": description,
        "operands": [_operand(op, key, bits) for key in m.SIG[op]],
        "effects": _effects(op),
        "path": "module.function.step"
        if instruction
        else "module"
        if op == "module"
        else "module.member",
        "constraints": rules,
    }
    if op in m.IO_FORMS:
        rules.append(
            "Simulation has no hardware effects. A real transfer needs a device adapter and "
            "a reviewed receipt. MCP requires separate --io-once authorization for apply_io."
        )
        if op == "bus":
            rules.extend(
                [
                    "I2C address 8..119, mode 0, 10000..400000 Hz. Linux I2C clock is preconfigured.",
                    "SPI address 0, mode 0..3, 100000..20000000 Hz.",
                    "Stream limit 8192 operations, 4096 transfers, 2 MiB I/O, 5 s requested waits and 128 invocations.",
                ]
            )
        elif op == "pin":
            rules.append(
                "Level 0 or 1. Up to eight auxiliary roles with identifier names, excluding bus lines."
            )
        elif op == "pause":
            rules.append("1..1000000 microseconds. Host scheduling and transport can add latency.")
        elif op == "invoke":
            rules.append(
                "Structured function only. Check buffer preconditions. Return value is logged."
            )
        else:
            rules.append(
                "Per transfer 1..127 bytes on I2C or 1..4096 bytes on SPI including prefix and reply."
            )
        if op == "transfer":
            rules.append(
                "I2C uses repeated start. SPI sends zero dummy bytes under the same chip select."
            )
        elif op == "expect":
            rules.append(
                "Nonempty equal lengths and nonzero mask. Compare (observed XOR pattern) AND mask to zero."
            )
    if op in m.MMIO_FORMS:
        rules.append(
            "Absolute transfers only in freestanding images. Desktop access requires an OS adapter."
        )
        rules.append(
            "Shadow fields are test data. Bitfield policies describe the device, not physical access guards."
        )
        if op in m.DEVICE_CODE:
            rules.append(
                "Confirm the register address, access width, device state and required memory barriers."
            )
    if instruction:
        widths = {"aarch64": supported.copy(), "x86_64": supported.copy()}
        if op not in _WIDE | _FLOAT:
            widths.update(thumbv7m=[32], rv32im=[32], xtensa=[32])
        if op == "wait_cycles":
            widths = {"xtensa": [32], "rv32im": [32]}
            rules.append(
                "1..1073741823 cycles. Requires an enabled CCOUNT or machine-mode mcycle counter."
            )
        row["native_isa"] = [s for s in widths if bits is None or bits in widths[s]]
        if bits is None:
            row["isa_bits"] = widths
    if op in _WIDE:
        rules.append("Requires a 64-bit project.")
    if "register.read" in row["effects"]:
        rules.append(
            "Reads must be assigned on every incoming path. n is the read-only byte length."
        )
    if op in _BRANCH:
        row["branch"] = {
            "condition": _BRANCH[op],
            "fallthrough": op != "jump",
            "scope": "same function",
        }
    if op in _BRANCH or op == "call":
        rules.append("The target must fit the native branch range after layout.")
    if op in _INDEXED or op in ("read", "write", "sum8", "field"):
        row["memory"] = _memory(op)
    if op in ("read", "write", "field"):
        rules.append(
            "The caller supplies at least the declared span. Static field accesses assume it."
        )
    if op == "module":
        rules.append(
            "Use one top-level identifier with at most 63 ASCII letters, digits or underscores. No leading digit."
        )
    elif op == "service":
        rules.extend(
            [
                "Use a unique positive u32 event. Interface and method identifiers are exact and case sensitive.",
                "A u32 field starts a little-endian length, u32 status and count body bytes. Share an identical region or use disjoint regions.",
                "Entry starts with (0,0). Return an event to request that service or zero to stop. Resume with (event, reply length).",
                "Only the interact host dispatches real services. MCP can rehearse supplied replies.",
            ]
        )
    elif op == "seed":
        rules.append(
            "Requires a service. Seed ranges fit in 8 MiB and cannot overlap each other. Ordinary CPU calls use caller memory."
        )
    elif op == "fn":
        rules.extend(
            [
                "At least one step. Portable functions end in ret or jump and every step must be reachable.",
                "r2..r5 start unassigned. Calls are acyclic with at most 64 functions on a path.",
            ]
        )
    elif op == "const":
        rules.append("Every consuming immediate must still fit its own range after a change.")
    elif op == "field":
        row["field_bytes"] = {k: v for k, v in m.FIELDS.items() if not bits or 8 * v <= bits}
        rules.extend(
            [
                f"offset % size == 0 and offset + size <= {m.MAX_SPAN}. Type width cannot exceed word width.",
                "Fields may overlap. Changing field layout invalidates live compatibility.",
            ]
        )
    elif op == "canvas":
        rules.extend(
            [
                "One surface, no panel controls. width * height * 4 must fit the 8 MiB window.",
                "Desktop entry receives r0=frame starting at 1 and r1=button mask. The cleared window persists.",
                "RGBA bytes in row-major order from the top left. The presenter ignores alpha. Tail bytes are application state.",
            ]
        )
    elif op in m.CONTROLS or op == "window":
        row["presentation"] = (
            "AppKit on macOS, editor panel on other desktops. Freestanding code has no panel host."
        )
        rules.append(
            "One nonempty window title and 1..32 controls per panel. Layout changes require a fresh session."
        )
        if op != "window":
            rules.append("Bind a u32 field. Use a nonempty caption and min <= initial <= max.")
            if op == "toggle":
                rules.append("Bounds must be 0 and 1.")
            if op == "button":
                rules.append(
                    "The event value is always 1. The field only satisfies the descriptor layout."
                )
            if op in _BOUND:
                rules.append(
                    "Initialize the field at panel startup. Updates use the inclusive bounds."
                )
            if op in _READ_ONLY:
                rules.append(
                    "Display only. The host does not initialize this field from initial or dispatch events."
                )
    elif op == "asset":
        row["mime"] = list(_MEDIA)
        rules.append(
            "Use a unique route matching /[A-Za-z0-9_./-]* without '..'. Requires an HTTP host."
        )
    elif op == "case":
        rules.extend(
            [
                f"Input length must cover every field and be <= {m.MAX_SPAN} bytes.",
                "Empty after checks only the result. Otherwise match the entire input length.",
            ]
        )
    elif op == "native":
        row["alignment_bytes"] = dict(_ALIGNMENT)
        rules.extend(
            [
                "Nonempty fragments only. Every step in that function must be native and match the export ISA and alignment.",
                "Freestanding only. MCP edits require matching --device. No structured simulation "
                "or live loading. Supply the ABI and return.",
            ]
        )
    elif op == "call":
        row["abi"] = {"reads": ["r0", "r1", "n"], "writes": ["r0"], "invalidates": list(m.REG[1:6])}
        rules.append("Acyclic calls, depth <= 64. The callee can mutate the shared window.")
    elif op == "extract":
        rules.append("Bit zero is least significant. 1 <= width <= word_bits - shift.")
    elif op == "fence":
        row["barriers"] = {isa: _BARRIERS[isa] for isa in row["native_isa"]}
    elif op in _FLOAT:
        rules.extend(
            [
                "Use IEEE 754 bit patterns at project width. NaN payloads and floating-point environment can differ.",
                "No Thumbv7m or RV32IM floating-point encoder.",
            ]
        )
    return row


def _graph_operand(op, name):
    item = {
        "name": name,
        "kind": "node",
        "id_bits": 32,
        "bits": 64,
        "role": "next frame" if op == "state" else "current frame",
    }
    if name in ("x", "y"):
        item.update(unit="pixels", signed=True)
    elif name in ("width", "height", "radius"):
        item.update(unit="pixels", signed=False)
    elif name == "rgb":
        item.update(encoding="low 24 bits, 0xRRGGBB")
    elif name == "index":
        item.update(unit="bytes", signed=False)
    elif name == "bits":
        item.update(unit="bits", mask=63)
    elif op in ("less", "signed_less", "min", "max", "div", "mod"):
        item["signed"] = op == "signed_less"
    elif op == "stdout_byte":
        item["mask"] = 255
    return item


def _describe4(op):
    description, effects = _SWT4[op]
    opcode = model.OPS[op]
    rules = []
    args = model.SPEC[opcode][1].split()
    row = {
        "schema": SCHEMA,
        "format": "SWT4",
        "op": op,
        "opcode": opcode,
        "bits": 64,
        "supported_bits": [64],
        "available": True,
        "description": description,
        "effects": effects.split(),
        "operands": [_graph_operand(op, key) for key in args],
        "constraints": rules,
    }
    if args:
        rules.append(
            "next may reference any existing node, including self."
            if op == "state"
            else "Each input is an existing positive u32 ID lower than this node ID."
        )
    if op in ("state", "constant"):
        row["immediate"] = {
            "name": "value",
            "bits": 64,
            "kind": "unsigned",
            "default": 0,
            "role": "initial state" if op == "state" else "constant",
        }
    if op == "state":
        rules.append(
            "Commit all state updates together. A compatible live replacement preserves state by ID."
        )
    elif op in model.DRAW:
        rules.extend(
            [
                "Requires a canvas. Origin is top left. Each frame starts black. Later IDs paint over earlier ones.",
                "Canvas dimensions are 1..4096 with at most 4194304 pixels.",
            ]
        )
        if op in _CLIPPED:
            rules.append(
                "Ignore coordinates outside [-65536,65536] or unsigned sizes above 65536. Clip to the canvas."
            )
    elif op in ("length", "sum8", "byte", "le32", "be32"):
        rules.append(
            "Standalone binary stdin is limited to 8388608 bytes. A session supplies no stdin payload."
        )
        if op in ("byte", "le32", "be32"):
            row["memory"] = {
                "access": "read",
                "index_unit": "bytes",
                "bytes": 1 if op == "byte" else 4,
                "endian": {"byte": "single byte", "le32": "little", "be32": "big"}[op],
                "overrun_exit": 3,
            }
    elif op == "stdout_byte":
        rules.append(
            "Suppresses numeric output. Incompatible with canvas and live sessions. Write failure exits with status 4."
        )
    elif op == "buttons":
        row["low_bits"] = ["Left", "Right", "Up", "Down", "Space", "W", "S", "A", "D", "Return"]
    return row


def describe(format, op, bits=None):
    """One independent operation description. None selects all valid project widths."""
    model.check(type(format) is str and format in ("SWT4", "SWT5"), "expected SWT4 or SWT5")
    model.check(bits is None or type(bits) is int and bits in (32, 64), "expected 32 or 64 bits")
    if format == "SWT4":
        model.check(bits in (None, 64), "SWT4 uses 64-bit values")
        model.check(type(op) is str and op in model.OPS, "unknown SWT4 operation")
        return _describe4(op)
    model.check(type(op) is str and op in m.FORMS, "unknown SWT5 operation")
    return _describe5(op, bits)


def _position(index, item):
    """Function order follows document order, even with interleaved declarations."""
    seq = index.functions[item.parent]
    key = index.offset[item.name][0]
    lo, hi = 0, len(seq)
    while lo < hi:
        mid = (lo + hi) // 2
        if index.offset[seq[mid].name][0] < key:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _sources(index, item, registers):
    """Bounded backward search for reaching register assignments, including loop edges."""
    seq = index.functions[item.parent]
    result = {}
    for reg in registers:
        if reg == "n":
            result[reg] = {"definitions": [item.parent], "truncated": False}
            continue
        pending = [item]
        visited = set()
        definitions = set()
        truncated = False
        # A step can have many incoming branches. Bound both storage and search work.
        budget = 64
        while pending:
            current = pending.pop()
            if current.name in visited:
                continue
            visited.add(current.name)
            i = _position(index, current)
            if i == 0:
                definitions.add(item.parent)
            previous = []
            if i and seq[i - 1].op not in ("jump", "ret"):
                previous.append(seq[i - 1])
            incoming = index.users.get(current.name, ())
            if len(incoming) > budget:
                truncated = True
            previous.extend(index.by[name] for name in incoming[:budget])
            for pred in previous:
                if budget == 0:
                    truncated = True
                    break
                budget -= 1
                if (m.SIG[pred.op][:1] == ["dst"] and pred.args[0] == reg) or (
                    pred.op == "call" and reg == "r0"
                ):
                    definitions.add(pred.name)
                elif pred.name not in visited:
                    pending.append(pred)
        result[reg] = {
            "definitions": sorted(definitions)[:4],
            "truncated": truncated or len(definitions) > 4,
        }
    return result


def _field(index, name, access):
    offset, kind = index.by[name].args
    return {
        "field": name,
        "access": access,
        "offset": offset,
        "type": kind,
        "bytes": m.FIELDS[kind],
        "endian": "little",
    }


def bindings(index, name):
    """Summarize one validated SWT5 item. No blob expansion or dynamic execution."""
    model.check(type(name) is str and name in index.by, "unknown SWT5 path")
    item = index.by[name]
    op, args = item.op, item.values()
    users = index.users.get(name, ())
    reads = [args[key] for key in m.SIG[op] if key in m.READS]
    writes = [args["dst"]] if "dst" in args else []
    invalidates = []
    if op in ("fn", "call"):
        reads = ["r0", "r1", "n"]
        writes = ["r0"]
        invalidates = list(m.REG[1:6])
    elif op == "ret":
        writes = ["r0"]
    elif op in _INDEXED or op == "sum8":
        reads.append("n")
    reads = list(dict.fromkeys(reads))
    out = {
        "schema": SCHEMA,
        "format": "SWT5",
        "path": name,
        "bits": index.p.bits,
        "op": op,
        "effects": _effects(op),
        "reads": reads,
        "writes": writes,
        "invalidates": invalidates,
        "dependencies": item.refs(),
        "consumers": list(users[:_PREVIEW]),
        "consumer_count": len(users),
        "resolved": {
            k: {"bytes": len(v)} if type(v) is bytes else v
            for k, v in zip(m.SIG[op], index.resolve(item))
        },
    }
    if len(users) > _PREVIEW:
        out["consumers_truncated"] = True
    if op in ("service", "seed"):
        out["scope"] = "Service session only. No implicit OS grants."
        out["memory"] = _field(
            index, args["field"], "read/write" if op == "service" else "initialize"
        )
        out["memory"]["bytes"] = 8 + args["count"] if op == "service" else len(args["bytes"])
        if op == "service":
            out["service_key"] = args["interface"] + "/" + args["method"]
    if op == "canvas":
        out["memory"] = {
            "access": "read",
            "offset": 0,
            "bytes": args["width"] * args["height"] * 4,
            "layout": "RGBA",
        }
        out["scope"] = (
            "Desktop presenter after each entry call. A freestanding caller supplies its own surface."
        )
    if op in m.MMIO_FORMS:
        from . import mmio

        key = name if op == "register" else args["reg"]
        out["peripheral"] = mmio.location(index, key)
        out["scope"] = (
            "Absolute MMIO on freestanding CPUs. Simulator uses a separate shadow window."
        )
        if op == "bitfield":
            out["mask"] = ((1 << args["width"]) - 1) << args["lsb"]
    if op in m.IO_FORMS:
        out["stream"] = args.get("bus", name)
        out["scope"] = "Device adapter only. No physical effects during inspection or simulation."
        if "field" in args:
            out["memory"] = _field(index, args["field"], "write" if op == "transfer" else "read")
            out["memory"]["bytes"] = args.get("count", len(args.get("pattern", b"")))
        if op == "invoke":
            out["callee"] = args["function"]
    if op in m.CODE:
        seq = index.functions[item.parent]
        i = _position(index, item)
        if reads:
            out["register_inputs"] = _sources(index, item, reads)
        if op not in ("ret", "jump"):
            out["fallthrough"] = seq[i + 1].name
        if op in _BRANCH:
            out["branch"] = {"condition": _BRANCH[op], "target": args["step"]}
        if op == "call":
            out["callee"] = args["function"]
            out["memory"] = {"access": "shared", "scope": "callee effects unknown"}
    if op in ("module", "fn"):
        children = index.children.get(name, ())
        out.update(member_count=len(children), members=list(children[:_PREVIEW]))
        if op == "fn":
            out["entry"] = name == index.p.entry
            out["opaque"] = index.functions[name][0].op == "native"
            out["scope"] = "ABI contract only. Function body effects are excluded."
    if op == "native":
        out["scope"] = "Opaque bytes. Register, memory and control effects unknown."
    elif op in ("field", "read", "write") or op in m.CONTROLS:
        if op == "field":
            out["memory"] = _field(index, name, "layout")
        else:
            access = {
                "read": "read",
                "write": "write",
                "button": "binding",
                "value": "read",
                "progress": "read",
                "slider": "read/write",
                "toggle": "read/write",
                "number": "read/write",
            }[op]
            out["memory"] = _field(index, args["field"], access)
        out["scope"] = (
            "Explicit field references only. Overlapping aliases and dynamic indexing are excluded."
        )
        if op in m.CONTROLS and op not in _READ_ONLY:
            out["dispatch"] = {
                "function": index.p.entry,
                "r0": args["event"],
                "r1": 1 if op == "button" else "new value",
            }
    elif op in _INDEXED or op == "sum8":
        out["memory"] = _memory(op)
        if op in _INDEXED:
            out["memory"]["index_register"] = args["index"]
            out["scope"] = "Offset and bounds depend on runtime registers."
    elif op == "case":
        out["test_entry"] = index.p.entry
        out["check_memory"] = bool(args["after"])
    return out


def graph_bindings(nodes, id):
    """One SWT4 node. IDs are integers. The graph is limited to 256 nodes."""
    model.check(type(id) is int and id in nodes, "unknown SWT4 ID")
    node = nodes[id]
    op = node.op
    inputs = dict(zip(model.SPEC[model.OPS[op]][1].split(), node.inputs))
    users = sorted(k for k, n in nodes.items() if id in n.inputs)
    result = {
        "schema": SCHEMA,
        "format": "SWT4",
        "id": id,
        "bits": 64,
        "op": op,
        "effects": _SWT4[op][1].split(),
        "dependencies": list(node.inputs),
        "consumers": users[:_PREVIEW],
        "consumer_count": len(users),
        "reads": [] if op == "state" else list(node.inputs),
        "writes": [id],
        "resolved": {name: {"id": k, "op": nodes[k].op} for name, k in inputs.items()},
    }
    if len(users) > _PREVIEW:
        result["consumers_truncated"] = True
    for name, k in inputs.items():
        if nodes[k].op == "constant":
            result["resolved"][name]["value"] = nodes[k].value
    if op in ("constant", "state"):
        result["immediate"] = node.value
    if op == "state":
        result["deferred_reads"] = [inputs["next"]]
        result["scope"] = (
            "Immediate seeds a new state ID. Compatible live replacements preserve its current value."
        )
    if op in ("byte", "le32", "be32"):
        result["memory"] = _describe4(op)["memory"]
        result["memory"]["index_node"] = inputs["index"]
        if nodes[inputs["index"]].op == "constant":
            result["memory"]["offset"] = nodes[inputs["index"]].value
    if op in model.DRAW:
        result["scope"] = (
            "Canvas coordinates are clipped. Other draws can overwrite pixels in ID order."
        )
    return result

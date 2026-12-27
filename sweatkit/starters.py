"""Small, self-contained initial binary graphs, editable in their entirety."""

from .modules import Program, check

TEMPLATES = {
    "blank": "Return the first word. Start a custom program.",
    "tool": "Multiply the first argument by a named factor.",
    "sensor": "Decode a big-endian measurement and apply a calibration ratio.",
    "driver": "Change one control bit without disturbing nearby register bits.",
    "panel": "A native slider, numeric readout and reset button.",
    "sum": "Native vector reduction of bytes arriving on stdin.",
    "loop": "An explicit byte loop with a branch and length check.",
    "filter": "Transform a buffer in place with a configurable byte mask.",
    "pl011": "Write a byte to an initialized PL011-style transmit register if ready.",
    "uart16550": "Write a byte to an initialized byte-spaced 16550 UART if ready.",
    "counter": "Keep a request counter in an explicit memory field.",
}


def starter(kind="blank", bits=None):
    check(kind in TEMPLATES, "unknown template")
    bits = bits or (
        32 if kind in ("driver", "panel", "sensor", "counter", "pl011", "uart16550") else 64
    )
    if kind == "blank":
        return Program.new(
            bits,
            "app.main",
            [["app", "module"], ["app.main", "fn"], ["app.main.return", "ret", "r0"]],
        )
    if kind == "tool":
        return Program.new(
            bits,
            "app.scale",
            [
                ["app", "module", {"note": "Scale the first argument."}],
                ["app.factor", "const", 2, {"note": "Multiplier used by scale."}],
                ["app.scale", "fn"],
                ["app.scale.factor", "lit", "r2", "app.factor"],
                ["app.scale.product", "mul", "r0", "r0", "r2"],
                ["app.scale.return", "ret", "r0"],
            ],
        )
    if kind == "sensor":
        return Program.new(
            bits,
            "meter.decode",
            [
                [
                    "meter",
                    "module",
                    {"note": "Two input bytes, network order. Return the calibrated reading."},
                ],
                ["meter.sample", "field", 0, "u16"],
                ["meter.decode", "fn"],
                ["meter.decode.read", "read", "r0", "meter.sample"],
                ["meter.decode.order", "rev16", "r0", "r0"],
                ["meter.decode.convert", "call", "scale.convert"],
                ["meter.decode.return", "ret", "r0"],
                [
                    "scale",
                    "module",
                    {"note": "Integer calibration independent of the wire format."},
                ],
                ["scale.gain", "const", 2],
                ["scale.convert", "fn"],
                ["scale.convert.factor", "lit", "r2", "scale.gain"],
                ["scale.convert.apply", "mul", "r0", "r0", "r2"],
                ["scale.convert.out", "ret", "r0"],
                ["meter.zero", "case", 0, 0, "0000", 0, "0000"],
                ["meter.reading", "case", 0, 0, "012c", 600, "012c"],
            ],
        )
    if kind in ("pl011", "uart16550"):
        arm = kind == "pl011"
        return Program.new(
            bits,
            "uart.send",
            [
                [
                    "uart",
                    "module",
                    {"note": "One nonblocking write. The caller initializes the UART first."},
                ],
                ["uart.status", "field", 24 if arm else 5, "u32" if arm else "u8"],
                ["uart.tx", "field", 0, "u32" if arm else "u8"],
                ["uart.byte", "const", 83, {"note": "ASCII S"}],
                ["uart.send", "fn"],
                ["uart.send.poll", "read", "r0", "uart.status"],
                ["uart.send.mask", "lit", "r1", 32],
                ["uart.send.check", "and", "r0", "r0", "r1"],
                ["uart.send.busy", "jnz" if arm else "jz", "r0", "uart.send.no"],
                ["uart.send.value", "lit", "r1", "uart.byte"],
                ["uart.send.low", "z8", "r1", "r1"],
                ["uart.send.commit", "write", "uart.tx", "r1"],
                ["uart.send.barrier", "fence"],
                ["uart.send.yes", "lit", "r0", 1],
                ["uart.send.done", "ret", "r0"],
                ["uart.send.no", "lit", "r0", 0],
                ["uart.send.wait", "ret", "r0"],
                [
                    "uart.ready",
                    "case",
                    0,
                    0,
                    "00" * 28 if arm else "000000000020",
                    1,
                    "53" + "00" * 27 if arm else "530000000020",
                ],
                [
                    "uart.busy",
                    "case",
                    0,
                    0,
                    "00" * 24 + "20000000" if arm else "00" * 6,
                    0,
                    "00" * 24 + "20000000" if arm else "00" * 6,
                ],
            ],
        )
    if kind == "driver":
        return Program.new(
            bits,
            "port.enable",
            [
                [
                    "port",
                    "module",
                    {"note": "Read-modify-write over a caller-supplied register block."},
                ],
                [
                    "port.control",
                    "field",
                    0,
                    "u32",
                    {"note": "Use only on an ordinary read/write register."},
                ],
                ["port.mask", "const", 8, {"note": "Enable bit 3."}],
                [
                    "port.enable",
                    "fn",
                    {"note": "Preserve other control bits. Caller owns synchronization."},
                ],
                ["port.enable.read", "read", "r0", "port.control"],
                ["port.enable.bit", "lit", "r1", "port.mask"],
                ["port.enable.combine", "or", "r0", "r0", "r1"],
                ["port.enable.commit", "write", "port.control", "r0"],
                ["port.enable.order", "fence"],
                ["port.enable.out", "ret", "r0"],
                ["port.preserve", "case", 0, 0, "41000000", 73, "49000000"],
                ["port.repeat", "case", 0, 0, "49000000", 73, "49000000"],
            ],
        )
    if kind == "panel":
        return Program.new(
            bits,
            "calc.change",
            [
                ["calc", "module", {"note": "A quantity and a per-unit price."}],
                ["calc.quantity", "field", 0, "u32"],
                ["calc.total", "field", 4, "u32"],
                ["calc.price", "const", 7],
                ["calc.change", "fn"],
                ["calc.change.reset_id", "lit", "r2", 2],
                ["calc.change.choose", "jne", "r0", "r2", "calc.change.load"],
                ["calc.change.one", "lit", "r1", 1],
                ["calc.change.reset", "write", "calc.quantity", "r1"],
                ["calc.change.load", "read", "r0", "calc.quantity"],
                ["calc.change.rate", "lit", "r1", "calc.price"],
                ["calc.change.multiply", "mul", "r0", "r0", "r1"],
                ["calc.change.save", "write", "calc.total", "r0"],
                ["calc.change.out", "ret", "r0"],
                ["ui", "module"],
                ["ui.window", "window", "Sweat · Cost calculator"],
                ["ui.items", "slider", "calc.quantity", 1, 1, 100, 3, "Quantity"],
                ["ui.readout", "value", "calc.quantity", 0, 0, 100, 0, "Items"],
                ["ui.price", "value", "calc.total", 0, 0, 10000, 0, "Total"],
                ["ui.clear", "button", "calc.quantity", 2, 0, 1, 0, "Reset quantity"],
                ["calc.three", "case", 1, 3, "0300000000000000", 21, "0300000015000000"],
                ["calc.reset", "case", 2, 1, "040000001c000000", 7, "0100000007000000"],
            ],
        )
    if kind == "counter":
        return Program.new(
            bits,
            "app.tick",
            [
                ["app", "module"],
                ["app.count", "field", 0, "u32"],
                ["app.tick", "fn"],
                ["app.tick.read", "read", "r0", "app.count"],
                ["app.tick.step", "addi", "r0", "r0", 1],
                ["app.tick.save", "write", "app.count", "r0"],
                ["app.tick.out", "ret", "r0"],
                ["app.step", "case", 0, 0, "29000000", 42, "2a000000"],
            ],
        )
    if kind == "sum":
        return Program.new(
            bits,
            "data.run",
            [
                ["data", "module"],
                ["data.run", "fn"],
                ["data.run.sum", "sum8", "r0"],
                ["data.run.out", "ret", "r0"],
                ["data.check", "case", 0, 0, "414243", 198, "414243"],
            ],
        )
    rows = [
        ["data", "module", {"note": "The window length is available as n."}],
        ["data.run", "fn"],
        ["data.run.init", "lit", "r0", 0],
        ["data.run.first", "lit", "r1", 0],
    ]
    if kind == "filter":
        rows.extend([["data.mask", "const", 32], ["data.run.mask", "lit", "r3", "data.mask"]])
    rows.extend(
        [["data.run.empty", "jz", "n", "data.run.out"], ["data.run.load", "at8", "r2", "r1"]]
    )
    if kind == "loop":
        rows.extend(
            [
                ["data.run.sum", "add", "r0", "r0", "r2"],
                ["data.check", "case", 0, 0, "414243", 198, "414243"],
            ]
        )
    else:
        rows.extend(
            [
                ["data.run.toggle", "xor", "r2", "r2", "r3"],
                ["data.run.store", "put8", "r1", "r2"],
                ["data.check", "case", 0, 0, "414243", 3, "616263"],
            ]
        )
    rows.extend(
        [
            ["data.run.advance", "addi", "r1", "r1", 1],
            ["data.run.again", "jlt", "r1", "n", "data.run.load"],
            ["data.run.out", "ret", "r0" if kind == "loop" else "n"],
        ]
    )
    return Program.new(bits, "data.run", rows)

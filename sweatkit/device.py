"""The physical I/O boundary. No opens on preview or automatic retries.

A receipt binds the entire artifact, transport, wiring and input bytes. It is
a mismatch guard, not an electrical safety check or authentication token.
The CLI or the server operator must opt into an actual transfer independently.
"""

import json
from pathlib import Path

from . import bus, images, modules, native, wire
from .model import check


def options(sub):
    q = sub.add_parser(
        "devices", help="inspect passive host peripheral metadata without probing a bus"
    )
    q.add_argument("--kind", default="", choices=("", "i2c", "spi", "gpio", "serial", "usb"))
    q.add_argument("--start", type=int, default=0)
    q.add_argument("--limit", type=int, default=24)
    q = sub.add_parser(
        "bridge", help="explicitly open a serial port for the Sweat bridge handshake only"
    )
    q.add_argument("--identify", metavar="PORT", required=True)
    q = sub.add_parser(
        "bus", help="simulate one binary bus stream, or apply an exact reviewed hardware plan"
    )
    q.add_argument("file", type=Path)
    q.add_argument("--name", help="one named SWT5 bus")
    q.add_argument("--a", default="0")
    q.add_argument("--b", default="0")
    q.add_argument("--hex", help="initial window, zero-filled to the declared span")
    q.add_argument(
        "--reply",
        action="append",
        default=[],
        metavar="PATH=HEX",
        help="one simulated transfer reply",
    )
    q.add_argument("--start", type=int, default=0)
    q.add_argument("--limit", type=int, default=12)
    mode = q.add_mutually_exclusive_group()
    mode.add_argument(
        "--linux", metavar="DEVICE", help="preview an explicit i2c-dev or spidev binding"
    )
    mode.add_argument("--esp32", metavar="PORT", help="preview an explicit ESP32 bridge binding")
    q.add_argument(
        "--line",
        action="append",
        default=[],
        metavar="ROLE=LINE",
        help="Linux /dev/gpiochipN:offset or ESP32 GPIO number",
    )
    q.add_argument(
        "--apply",
        metavar="RECEIPT",
        help="perform real I/O using the exact receipt from a matching preview",
    )


def _pairs(values):
    out = {}
    for pair in values:
        name, sep, value = pair.partition("=")
        check(sep and name and value and name not in out, "use distinct name=value entries")
        out[name] = value
    return out


class Binding:
    """Create one validated passive binding. Enter the adapter only in apply()."""

    def __init__(self, c, adapter, device, lines=None, name=None, a=0, b=0, hex=None):
        self.c = c
        self.name = bus.select(c.index, name)
        stream = bus.validate(c.index, self.name)
        check(stream["operations"], "selected bus has no operations")
        check(not c.index.opaque, "physical I/O requires fully structured records")
        self.config = stream["config"]
        lines = {} if lines is None else lines
        check(type(lines) is dict, "lines must map roles to explicitly assigned pins")
        names = set(stream["roles"])
        if adapter == "linux":
            from .linux_bus import LinuxBus

            cls = LinuxBus
        else:
            check(adapter == "esp32", "choose linux or esp32")
            from .esp_bus import EspBus

            cls = EspBus
            if self.config["protocol"] == "i2c":
                names.update(("sda", "scl"))
            else:
                names.update(("sck", "mosi", "cs"))
                if stream["read_bytes"] or "miso" in lines:
                    names.add("miso")
        check(set(lines) == names, "bind exactly these roles " + ", ".join(sorted(names)))
        self.driver = cls(dict(self.config), device, dict(lines))
        self.a, self.b = modules.number(a), modules.number(b)
        check(max(self.a, self.b) < 1 << c.p.bits, "bus arguments exceed word width")
        check(hex is None or type(hex) is str, "initial data must be hex")
        self.data = wire.binary(hex, modules.MAX_SPAN) if hex else b""
        self.plan = dict(
            schema="sweat.io.v1",
            kit=modules.VERSION,
            artifact=c.artifact,
            revision=c.revision,
            adapter=adapter,
            device=device,
            lines=dict(lines),
            bus=self.name,
            a=str(self.a),
            b=str(self.b),
            input_bytes=len(self.data),
            input_sha256=images.digest(self.data),
        )
        self.receipt = images.digest(
            json.dumps(self.plan, sort_keys=True, separators=(",", ":")).encode()
        )
        self.started = False

    def preview(self, start=0, limit=12, **kwargs):
        trace = bus.run(
            self.c.index, self.name, self.a, self.b, self.data.hex(), None, start, limit, **kwargs
        )
        return dict(
            plan=self.plan,
            receipt=self.receipt,
            simulation=trace,
            notice="No device opened. Check electrical levels, bus, pins and the entire stream before applying. Real effects cannot be undone.",
        )

    def apply(self, receipt, start=0, limit=12, guard=None):
        check(not self.started, "device session already used")
        check(
            type(receipt) is str and receipt == self.receipt,
            "hardware receipt mismatch, preview the exact binding again",
        )
        # Validate paging, input, and all deterministic work up to any reads before opening.
        self.preview(start, limit)
        if guard:
            guard()
        self.started = True
        try:
            with self.driver as driver:
                result = bus.run(
                    self.c.index,
                    self.name,
                    self.a,
                    self.b,
                    self.data.hex(),
                    None,
                    start,
                    limit,
                    adapter=driver,
                )
                if self.plan["adapter"] == "esp32":
                    result["bridge"] = driver.identify()
            return dict(plan=self.plan, receipt=self.receipt, execution=result)
        except (ValueError, OSError) as exc:
            raise ValueError(
                f"hardware stopped, earlier actions may have taken effect. {exc}"
            ) from None


def execute(a):
    if a.cmd == "devices":
        from . import peripherals

        return peripherals.probe(a.kind, a.start, a.limit)
    if a.cmd == "bridge":
        from . import esp_bus

        return esp_bus.identify(a.identify)
    c = native.extract(images.readfile(a.file))
    replies = _pairs(a.reply)
    if a.linux is None and a.esp32 is None:
        check(a.apply is None and not a.line, "select --linux or --esp32 to bind hardware")
        return bus.run(c.index, a.name, a.a, a.b, a.hex, replies, a.start, a.limit)
    check(not replies, "simulated replies require an unbound dry run")
    lines = _pairs(a.line)
    if a.esp32 is not None:
        lines = {k: modules.number(v) for k, v in lines.items()}
    job = Binding(
        c,
        "esp32" if a.esp32 is not None else "linux",
        a.esp32 or a.linux,
        lines,
        a.name,
        a.a,
        a.b,
        a.hex,
    )
    if a.apply is None:
        return job.preview(a.start, a.limit)
    return job.apply(a.apply, a.start, a.limit)

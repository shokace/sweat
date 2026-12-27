"""Reversible data partitions for a reusable standalone ESP32 runner.

The user program stays a canonical SWT5 binary. Per-board data is derived
from that image and explicit wiring, without compiling a per-device sketch.
There is no serial or flash writer here.
"""

import os
import struct
import tempfile
import zlib
from pathlib import Path

from . import address, bus, device, device_compute, esp_bus, images, modules, native, wire
from .model import check

CHIPS = {1: "esp32", 2: "esp32c3", 3: "esp32s3"}
OFFSET = 0x300000
CAPACITY = 1 << 20
FLASH_SIZE = OFFSET + CAPACITY
MAGIC = b"SWTIO1\r\n"
HEADER = struct.Struct("<8s13I")
STEP = struct.Struct("<BBHIII")
CRC = struct.Struct("<I")
SCHEMA = "sweat.device.v1"


def _chip(name):
    check(type(name) is str and name in CHIPS.values(), "choose esp32, esp32c3 or esp32s3")
    return next(i for i, s in CHIPS.items() if s == name)


def _step(index, v, roles, entries):
    a = v.values()
    payload = b""
    x = y = 0
    if v.op == "pin":
        x, y = roles.index(a["role"]), a["level"]
    elif v.op == "pause":
        x = a["us"]
    elif v.op == "invoke":
        x = entries[a["function"]]
    elif v.op in ("transfer", "expect", "sendmem"):
        x = index.by[a["field"]].args[0]
        if v.op == "expect":
            payload = a["pattern"] + a["mask"]
            y = len(a["pattern"])
        else:
            y = a["count"]
            payload = a.get("bytes", b"")
    elif v.op in ("repeat", "send"):
        payload = a["bytes"]
        x = a.get("count", 0)
    else:
        raise ValueError("unrecognized on-board operation")
    return (
        STEP.pack(modules.OPS.index(v.op), 0, len(payload), x, y, index.offset[v.name][0]) + payload
    )


class Partition:
    def __init__(
        self,
        index,
        chip,
        lines,
        name=None,
        a=0,
        b=0,
        hex=None,
        period=0,
        *,
        budget=None,
        charge=None,
    ):
        chip_id = _chip(chip)
        name = bus.select(index, name)
        stream = bus.validate(index, name)
        check(stream["operations"] and not index.opaque, "select a structured, nonempty bus")
        check(
            type(period) is int and (period == 0 or 50 <= period <= 3_600_000),
            "period is zero or 50..3600000 milliseconds",
        )
        check(type(lines) is dict, "lines maps roles to board GPIO numbers")
        check(
            set(lines) - bus.RESERVED == set(stream["roles"]),
            "bind exactly the declared GPIO roles",
        )
        check(
            not (
                stream["config"]["protocol"] == "spi"
                and stream["read_bytes"]
                and "miso" not in lines
            ),
            "SPI readback needs a confirmed MISO pin",
        )
        # This constructor checks the mapping in memory. An on-board export
        # never enters the context manager or acquires a serial descriptor.
        cfg = esp_bus.EspBus(stream["config"], "/dev/ttyACM0", lines).configuration(chip)
        check(hex is None or type(hex) is str, "initial data must be hex")
        initial = wire.binary(hex, device_compute.MAX_SPAN) if hex else b""
        span = max(index.span, len(initial))
        check(span <= device_compute.MAX_SPAN, "on-board memory exceeds 32 KiB")
        a, b = modules.number(a), modules.number(b)
        check(max(a, b) < 1 << 32, "on-board arguments are 32-bit words")
        steps = index.buses[name]
        code, entries = device_compute.encode(index, [v.args[1] for v in steps if v.op == "invoke"])
        script = bytearray()
        self.steps = []
        for v in steps:
            part = _step(index, v, stream["roles"], entries)
            self.steps.append((len(script), len(part), v.name))
            script.extend(part)
        self.index = index
        self.entries = entries
        doc = index.p.portable()
        total = (
            HEADER.size + len(cfg) + len(initial) + len(code) + len(script) + len(doc) + CRC.size
        )
        check(total <= CAPACITY, "device partition exceeds 1 MiB including the editable .swt")
        # Check deterministic computations up to the first physical read.
        extra = 0

        def account(n):
            nonlocal extra
            if charge:
                charge(n)
            # bus.run also charges copying the window. Only sum8 scans
            # consume additional instruction units on the board.
            extra += (n + 31) // 32

        preflight = bus.run(
            index, name, a, b, initial.hex(), limit=1, budget=budget, charge=account
        )
        copied = (
            1 + stream["invocations"]
            if not preflight["pending"]
            else 1 + sum(v.op == "invoke" for v in steps[: preflight["pending"]["index"]])
        )
        units = preflight["steps"] + extra - copied * ((span + 31) // 32)
        check(units <= device_compute.MAX_STEPS, "on-board compute budget exceeded")
        head = HEADER.pack(
            MAGIC,
            total,
            chip_id,
            len(cfg),
            len(steps),
            len(script),
            len(code),
            len(initial),
            span,
            a,
            b,
            len(doc),
            period,
            index.offset[name][0],
        )
        body = b"".join([head, cfg, initial, code, script, doc])
        self.raw = body + CRC.pack(zlib.crc32(body))
        self.sections = {}
        pos = 0
        for key, width in (
            ("header", len(head)),
            ("pins", len(cfg)),
            ("initial", len(initial)),
            ("compute", len(code)),
            ("script", len(script)),
            ("portable", len(doc)),
            ("crc", 4),
        ):
            self.sections[key] = (pos, width)
            pos += width
        self.report = dict(
            schema=SCHEMA,
            chip=chip,
            bus=name,
            config=stream["config"],
            lines=lines,
            period_ms=period,
            memory_bytes=span,
            bytes=total,
            flash_offset=OFFSET,
            operations=len(steps),
            compute_bytes=len(code),
            script_bytes=len(script),
            initial_bytes=len(initial),
            portable_bytes=len(doc),
            a=a,
            b=b,
            compute_units=units,
            preflight=preflight["state"],
            pending=preflight["pending"],
            revision=index.p.revision(),
            sha256=images.digest(self.raw),
            offsets={key: pair[0] for key, pair in self.sections.items()},
            scope="offline data partition for the matching SweatDevice host, no board access",
        )

    def at(self, offset):
        check(type(offset) is int and 0 <= offset < len(self.raw), "outside the device partition")
        section = next(k for k, (i, n) in self.sections.items() if i <= offset < i + n)
        pos = offset - self.sections[section][0]
        owner = None
        detail = {}
        if section == "script":
            start, n, owner = next(row for row in self.steps if row[0] <= pos < row[0] + row[1])
            detail.update(relative=pos - start, bytes=n)
        elif section == "compute":
            number, byte = divmod(pos, device_compute.INSTRUCTION.size)
            fn = max(
                (key for key, first in self.entries.items() if first <= number),
                key=self.entries.get,
            )
            owner = self.index.functions[fn][number - self.entries[fn]].name
            detail.update(instruction=number, byte=byte)
        elif section == "portable":
            c = native.extract(self.index.p.portable())
            detail = address.AddressMap.for_native(c).at(pos)
            owner = detail["owner"]
        return dict(
            offset=offset,
            flash_offset=OFFSET + offset,
            section=section,
            owner=owner,
            detail=detail,
            value=self.raw[offset],
            op=self.index.by[owner].op if owner else None,
        )

    def range(self, name):
        check(type(name) is str and name in self.index.by, "unknown path")
        pos, n = self.index.offset[name]
        spans = [("portable", modules.HEADER.size + pos, n)]
        spans.extend(("script", p, w) for p, w, k in self.steps if k == name)
        member = self.index.by[name]
        if member.parent in self.entries:
            j = next(i for i, v in enumerate(self.index.functions[member.parent]) if v.name == name)
            spans.append(("compute", 16 * (self.entries[member.parent] + j), 16))
        elif name in self.entries:
            spans.append(("compute", 16 * self.entries[name], 16 * len(self.index.functions[name])))
        return [
            dict(
                section=k,
                offset=self.sections[k][0] + p,
                flash_offset=OFFSET + self.sections[k][0] + p,
                size=w,
            )
            for k, p, w in spans
        ]


def recover(data):
    """Check all variable-length sections and reproduce the exact partition.

    A full flash image's host is ignored. Never copy or trust firmware from a
    recovered device. Only use the embedded portable document after validation.
    """
    if len(data) == FLASH_SIZE:
        data = data[OFFSET:]
    check(HEADER.size + 4 <= len(data) <= CAPACITY, "bad device partition length")
    sig, total, chip_id, ncfg, nsteps, ns, nc, ni, span, a, b, nd, period, doc_offset = (
        HEADER.unpack_from(data)
    )
    check(sig == MAGIC and chip_id in CHIPS, "unsupported device header")
    check(
        HEADER.size + ncfg + ni + nc + ns + nd + 4 == total <= len(data)
        and (
            total == len(data)
            or len(data) == CAPACITY
            and data[total:] == b"\xff" * (CAPACITY - total)
        ),
        "inconsistent device sections",
    )
    check(
        12 <= ncfg <= 12 + bus.MAX_ROLES
        and ni <= span <= device_compute.MAX_SPAN
        and 1 <= nsteps <= bus.MAX_OPERATIONS
        and nc <= device_compute.MAX_CODE
        and nc % 16 == 0,
        "device header exceeds limits",
    )
    raw = data[:total]
    check(CRC.unpack_from(raw, total - 4)[0] == zlib.crc32(raw[:-4]), "device CRC mismatch")
    portable = raw[total - nd - 4 : total - 4]
    c = native.extract(portable)
    check(c.target == native.PORTABLE, "missing portable records")
    name = next((k for k in c.index.buses if c.index.offset[k][0] == doc_offset), None)
    check(name is not None, "unknown bus offset")
    cfg = raw[HEADER.size : HEADER.size + ncfg]
    init = raw[HEADER.size + ncfg : HEADER.size + ncfg + ni]
    roles = bus.validate(c.index, name)["roles"]
    check(len(cfg) == 12 + len(roles), "unexpected GPIO roles")
    lines = dict(zip(roles, cfg[12:]))
    labels = ("sda", "scl") if cfg[0] == 1 else ("sck", "mosi", "cs", "miso")
    lines.update((k, v) for k, v in zip(labels, cfg[7:11]) if v != 255)
    result = Partition(c.index, CHIPS[chip_id], lines, name, a, b, init.hex(), period)
    check(result.raw == raw, "device bytes differ from the checked reconstruction")
    return result


def _write(path, data):
    check(not path.exists() and not path.is_symlink(), "choose a new output file")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "sweat.tmp"
        with staged.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        staged.chmod(0o600)
        os.link(staged, path)


def host_folder():
    return Path.home() / ".local" / "share" / "sweat" / "boards" / SCHEMA


def checked_host(data, chip):
    """Accept only the explicitly built blank 4 MiB SweatDevice layout."""
    check(
        len(data) == FLASH_SIZE and data[OFFSET:] == b"\xff" * CAPACITY,
        "expected an empty 4 MiB SweatDevice host",
    )
    app = 0x10000
    table = data[0x8000:0x8C00]
    check(
        data[app] == 0xE9
        and int.from_bytes(data[app + 12 : app + 14], "little")
        == {"esp32": 0, "esp32c3": 5, "esp32s3": 9}[chip],
        "wrong application chip ID",
    )
    found = False
    for pos in range(0, len(table), 32):
        magic, kind, sub, off, n, label, flags = struct.unpack_from("<HBBII16sI", table, pos)
        if magic != 0x50AA:
            break
        if label.rstrip(b"\0") == b"sweat":
            check(
                (kind, sub, off, n, flags) == (1, 0x40, OFFSET, CAPACITY, 0) and not found,
                "unexpected Sweat partition",
            )
            found = True
        else:
            check(off + n <= OFFSET, "partition overlaps device data")
    check(found, "missing Sweat data partition")
    return data


def attach(part, folder):
    import json

    chip = part.report["chip"]
    manifest = json.loads((folder / "manifest.json").read_text())
    check(manifest["schema"] == SCHEMA, "wrong board host version")
    filename = chip + "-device.bin"
    data = images.readfile(folder / filename)
    check(
        images.digest(data) == manifest["files"].get(filename), "board host differs from manifest"
    )
    checked_host(data, chip)
    return data[:OFFSET] + part.raw.ljust(CAPACITY, b"\xff")


def options(sub):
    q = sub.add_parser(
        "onboard", help="derive a reversible offline ESP32 data partition, no serial access"
    )
    q.add_argument("file", type=Path)
    q.add_argument("--chip", required=True, choices=tuple(CHIPS.values()))
    q.add_argument("--name", help="bus path")
    q.add_argument("--a", default="0")
    q.add_argument("--b", default="0")
    q.add_argument("--hex", help="initial bytes")
    q.add_argument("--period", type=int, default=0, help="delay between runs in ms, 0 to run once")
    q.add_argument("--line", action="append", default=[], metavar="ROLE=GPIO")
    q.add_argument(
        "--out",
        type=Path,
        help="fresh .bin output. Without this option, only report sizes and mapping",
    )
    q.add_argument(
        "--full", action="store_true", help="include the trusted blank 4 MiB device host"
    )
    q.add_argument(
        "--hosts", type=Path, default=host_folder(), help="local trusted board pack directory"
    )
    _selectors(q)
    q = sub.add_parser(
        "recover", help="verify a Sweat device data partition and extract its portable .swt"
    )
    q.add_argument("file", type=Path)
    q.add_argument("--out", type=Path, help="fresh portable .swt output")
    _selectors(q)


def _selectors(q):
    group = q.add_mutually_exclusive_group()
    group.add_argument(
        "--at", type=lambda s: int(s, 0), help="relative byte offset in the device data partition"
    )
    group.add_argument(
        "--flash-at", type=lambda s: int(s, 0), help="byte offset in the 4 MiB flash layout"
    )
    group.add_argument("--record", help="map record to all derived offsets")


def report(part, at=None, flash_at=None, record=None):
    check(sum(v is not None for v in (at, flash_at, record)) <= 1, "choose one map selector")
    if flash_at is not None:
        at = modules.number(flash_at) - OFFSET
    if at is not None:
        return part.at(at)
    if record is not None:
        return dict(path=record, regions=part.range(record))
    return dict(part.report)


def execute(a):
    data = images.readfile(a.file)
    if a.cmd == "recover":
        part = recover(data)
        out = report(part, a.at, a.flash_at, a.record)
        out.update(
            verified=True, scope="exact portable records and device data, no trust in firmware"
        )
        blob = part.index.p.portable()
        suffix = ".swt"
    else:
        c = native.extract(data)
        lines = {k: modules.number(v) for k, v in device._pairs(a.line).items()}
        part = Partition(c.index, a.chip, lines, a.name, a.a, a.b, a.hex, a.period)
        out = report(part, a.at, a.flash_at, a.record)
        blob = attach(part, a.hosts) if a.full else part.raw
        check(recover(blob).index.p == c.p, "device program did not round trip")
        out["image"] = "full" if a.full else "data"
        out["image_bytes"] = len(blob)
        suffix = ".bin"
    if a.out:
        check(a.out.suffix.lower() == suffix, "choose a new " + suffix + " filename")
        _write(a.out, blob)
        out.update(file=str(a.out), output_sha256=images.digest(blob))
    return out

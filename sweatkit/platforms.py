"""Data-only target discovery and deterministic, non-executing object handoffs.

catalog, describe and fit operate on trusted tables and an already-decoded
index. Only the CLI reads the program or publishes files. No device discovery,
host-pack load, guest plugin, SDK invocation or network request is involved.
"""

import json
import re
import struct
from copy import deepcopy
from pathlib import Path

from . import (
    bus,
    device_compute,
    images,
    machine,
    modules,
    native,
    objects,
    portable_abi,
)
from .model import check

_APPLE = "https://developer.apple.com/documentation/xcode/writing-"
_MS = "https://learn.microsoft.com/en-us/cpp/build/"
_ARM = "https://github.com/ARM-software/abi-aa/blob/main/"
_X64 = "https://gitlab.com/x86-psABIs/x86-64-ABI"
_PICO = "https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html"
_PI = "https://www.raspberrypi.com/news/raspberry-pi-os-64-bit/"
_ESP = "https://docs.espressif.com/projects/arduino-esp32/en/latest/getting_started.html"
_KERNEL = "https://docs.kernel.org/"
_SMALL = ("rv32im", "thumbv7m", "xtensa")
_TAG = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")


def _registry():
    table = {}

    def add(name, kind, **data):
        compatible = kind in ("sdk", "desktop", "freestanding")
        data.setdefault("words", [32] if data.get("target") in _SMALL else [32, 64])
        table[name] = dict(name=name, kind=kind, handoff=compatible, blockers=[], **data)

    for name, p in portable_abi.PROFILES.items():
        add(name, "sdk", **p)
    for name in modules.TARGETS:
        os, arch = name.split("-")
        arm = arch == "arm64"
        if os == "macos":
            fmt = "mach-o"
            abi = "Apple ARM64" if arm else "Darwin AMD64"
            source = _APPLE + (
                "arm64-code-for-apple-platforms" if arm else "64-bit-intel-code-for-apple-platforms"
            )
        elif os == "windows":
            fmt = "coff"
            abi = "Windows ARM64" if arm else "Microsoft x64"
            source = _MS + ("arm64-windows-abi-conventions" if arm else "x64-calling-convention")
        else:
            fmt = "elf"
            abi = "AAPCS64" if arm else "System V AMD64"
            source = _ARM + "aapcs64/aapcs64.rst" if arm else _X64
        add(
            name,
            "desktop",
            os=os,
            arch=arch,
            target=name,
            abi=abi,
            format=fmt,
            needs="Native host pack for an executable. A matching linker and caller for an object.",
            command=f"sweat adapt FILE OUTPUT --target {name}",
            source=source,
        )
    for target, abi, needs, source in (
        (
            "aarch64",
            "AAPCS64",
            "AArch64 boot code, linker script and aligned stack",
            _ARM + "aapcs64/aapcs64.rst",
        ),
        ("x86_64", "System V AMD64", "Long mode, matching boot code and aligned stack", _X64),
        (
            "thumbv7m",
            "AAPCS32 base, Thumb-2 EABI5",
            "Thumb-2 Cortex-M3 class board and startup",
            _ARM + "aapcs32/aapcs32.rst",
        ),
        (
            "rv32im",
            "RISC-V ILP32 soft-float",
            "RV32IM board and startup",
            "https://riscv-non-isa.github.io/riscv-elf-psabi-doc/",
        ),
        (
            "xtensa",
            "Xtensa CALL0",
            "LX6/LX7 subset, CALL0 caller and 16-byte aligned stack. Incompatible with ordinary ESP-IDF windowed callers.",
            "https://gcc.gnu.org/onlinedocs/gcc/Xtensa-Options.html",
        ),
    ):
        add(
            target,
            "freestanding",
            os="bare-metal",
            arch=target,
            target=target,
            abi=abi,
            format="elf",
            needs=needs,
            source=source,
        )
    for name, base, needs, source in (
        (
            "raspberry-pi-arm64",
            "linux-arm64",
            "64-bit Raspberry Pi OS. Use linux-i2c or linux-spi for bus access.",
            _PI,
        ),
        (
            "raspberry-pi-baremetal-arm64",
            "aarch64",
            "Board-specific 64-bit boot, memory map and peripherals",
            "https://www.raspberrypi.com/documentation/computers/config_txt.html",
        ),
        (
            "raspberry-pi-pico2-arm",
            "thumbv7m",
            "RP2350 Cortex-M33, Thumb-2 subset, base PCS and Pico SDK",
            _PICO,
        ),
        (
            "raspberry-pi-pico2-riscv",
            "rv32im",
            "RP2350 Hazard3, RV32IM subset, ILP32 and Pico SDK",
            _PICO,
        ),
    ):
        table[name] = dict(table[base], name=name, base=base, needs=needs, source=source)
    for proto, doc, node in (
        ("i2c", "i2c/dev-interface.html", "/dev/i2c-N"),
        ("spi", "spi/spidev.html", "/dev/spidevN.M"),
    ):
        add(
            "linux-" + proto,
            "adapter",
            os="linux",
            arch="host",
            protocol=proto,
            source=_KERNEL + doc,
            needs="Linux or Raspberry Pi OS userspace "
            + proto
            + " bus, device permissions and optional GPIO v2 lines",
            command=f"sweat bus FILE --name BUS --linux {node}",
        )
    for chip in ("esp32", "esp32c3", "esp32s3"):
        c3 = chip == "esp32c3"
        add(
            chip,
            "adapter",
            os="esp32",
            arch="rv32imc" if c3 else "xtensa",
            source=_ESP,
            needs="Sweat runner or bridge for a wired bus. A RAM test accepts structured 32-bit computation.",
            command=f"sweat onboard FILE --chip {chip} --name BUS --line ROLE=GPIO",
            ram_command=f"sweat ram FILE --chip {chip}",
            related="esp-idf-rv32im" if c3 else "xtensa",
        )
    return table


_REGISTRY = _registry()
_BLOCKERS = {
    "raspberry-pi": "Select raspberry-pi-arm64 for 64-bit Raspberry Pi OS, a Pico 2 core, or a Linux bus adapter.",
    "raspberry-pi-pico": "RP2040 uses Cortex-M0+ (ARMv6-M). The Thumb-2 backend requires ARMv7-M or compatible.",
    "raspberry-pi-armv7": "No 32-bit Arm Linux native host. Linux userspace bus adapters are separate.",
    "watchos-arm64_32": "No ILP32 Apple ABI. watchos-arm64 is LP64 for watchOS 26+.",
    "esp-idf-xtensa": "The CALL0 backend cannot serve a windowed ABI caller. Choose an ESP32 runner or bridge.",
    "linux-kernel": "Kernel modules require kernel build and entry metadata. linux-i2c and linux-spi are userspace routes.",
}


def catalog(query="", start=0, limit=12):
    """Bounded, case-insensitive search over the built-in profile metadata."""
    check(type(query) is str and len(query) <= 128, "use a search string up to 128 characters")
    check(
        type(start) is int and 0 <= start <= 1_000_000 and type(limit) is int and 1 <= limit <= 64,
        "use a nonnegative start and limit 1..64",
    )
    tokens = query.casefold().split()
    matches = []
    for name, p in sorted(_REGISTRY.items()):
        text = " ".join(
            str(p.get(key, ""))
            for key in ("name", "os", "arch", "kind", "abi", "format", "target", "needs")
        ).casefold()
        if all(token in text for token in tokens):
            matches.append(
                {
                    k: p[k]
                    for k in ("name", "kind", "arch", "target", "abi", "format", "handoff")
                    if k in p
                }
            )
    end = start + limit
    return {
        "platforms": matches[start:end],
        "total": len(matches),
        "start": start,
        "next": end if end < len(matches) else None,
    }


def describe(name):
    """A declaration can name an existing binary contract. It cannot change it."""
    if type(name) is dict:
        fields = {"id", "base", "arch", "abi", "format"}
        check(
            fields <= name.keys() <= fields | {"needs"}
            and all(type(v) is str for v in name.values()),
            "use an object with id, base, arch, abi, format and optional needs",
        )
        key, base = name["id"], name["base"]
        check(
            _TAG.fullmatch(key) and key not in _REGISTRY and key not in _BLOCKERS,
            "choose a fresh lower-case platform id",
        )
        check(
            base in _REGISTRY and _REGISTRY[base]["handoff"],
            "base must name a built-in object contract",
        )
        p = deepcopy(_REGISTRY[base])
        for field in ("arch", "abi", "format"):
            check(name[field] == p[field], f"{field} must match {base} exactly")
        extra = name.get("needs", "")
        check(
            not extra or (len(extra) <= 200 and extra.isprintable()),
            "needs must be short printable text",
        )
        p.update(
            name=key,
            base=base,
            kind="declaration",
            declared=True,
            needs=p["needs"] + (" " + extra if extra else ""),
        )
        p.pop("command", None)
        return p
    check(type(name) is str and _TAG.fullmatch(name), "use a lower-case platform tag")
    if name not in _REGISTRY:
        return {
            "name": name,
            "kind": "blocked",
            "handoff": False,
            "blockers": [
                _BLOCKERS.get(
                    name,
                    "Unknown platform. Select a verified machine and ABI with sweat platforms.",
                )
            ],
        }
    return deepcopy(_REGISTRY[name])


def _text_offset(data, image, fmt):
    """Decode the single text section in one of our object writers."""
    if fmt == "mach-o":
        # MH_OBJECT, first LC_SEGMENT_64, first section_64.
        check(data[104:111] == b"__text\0", "unexpected Mach-O section")
        size, offset = struct.unpack_from("<QI", data, 144)
    elif fmt == "coff":
        check(data[20:26] == b".text\0", "unexpected COFF section")
        size, offset = struct.unpack_from("<II", data, 36)
    else:
        short = data[4] == 1
        table = struct.unpack_from("<I" if short else "<Q", data, 32 if short else 40)[0]
        stride = struct.unpack_from("<H", data, 46 if short else 58)[0]
        # Section zero is null, section one holds text.
        offset, size = struct.unpack_from(
            "<II" if short else "<QQ", data, table + stride + (16 if short else 24)
        )
    check(
        size == len(image.data) and data[offset : offset + size] == image.data,
        "object text differs from machine image",
    )
    return offset


def _json(value):
    return (json.dumps(value, separators=(",", ":"), sort_keys=True) + "\n").encode()


def _summary(blob):
    return {"bytes": len(blob), "sha256": images.digest(blob)}


def _map(image, offset, prefix):
    index = image.index
    records = {}
    for path, (start, width) in index.offset.items():
        record = [modules.HEADER.size + start, width]
        if path in image.ranges:
            a, b = image.ranges[path]
            record += [a, b - a, offset + a if b > a else None]
        records[path] = record
    gap = []
    cursor = 0
    for a, b in image.ranges.values():
        if a > cursor:
            gap.append([cursor, a - cursor])
        cursor = b
    if cursor < len(image.data):
        gap.append([cursor, len(image.data) - cursor])
    symbols = {name: list(row) for name, row in zip(image.ends, objects.symbols(image, prefix))}
    return {
        "schema": "sweat.object-map.v1",
        "text_offset": offset,
        "text": _summary(image.data),
        "registers": image.registers,
        "bindings": image.bindings,
        "functions": symbols,
        "padding": gap,
        "records": records,
    }


def _bundle(index, p, prefix):
    check(p["handoff"], "choose an object platform")
    check(index.p.bits in p["words"], "this platform requires a 32-bit project")
    check(not index.opaque or not p.get("declared"), "a declaration cannot verify opaque code")
    base = p.get("base", p["name"])
    if base in portable_abi.PROFILES:
        data, im = portable_abi.encode(index, base, prefix)
    else:
        im = machine.Image(index, p["target"])
        data = objects.obj(im, prefix)
    offset = _text_offset(data, im, p["format"])
    hdr = objects.header(im, prefix)
    if p["os"] == "uefi" and p["arch"] == "x86_64":
        # PE/COFF callers targeting Microsoft x64 already use these registers.
        # GNU/Clang callers using SysV by default need an explicit declaration.
        word = f"uint{im.bits}_t ".encode()
        hdr = (
            b"#if defined(__x86_64__) && !defined(_WIN32)\n"
            + hdr.replace(b"\n" + word, b"\n__attribute__((ms_abi)) " + word)
            + b"#else\n"
            + hdr
            + b"#endif\n"
        )
    obj = "sweat.obj" if p["format"] == "coff" else "sweat.o"
    mapping = _map(im, offset, prefix)
    files = {
        obj: data,
        "sweat.h": hdr,
        "map.json": _json(mapping),
        "program.swt": index.p.portable(),
    }
    notes = []
    if index.controls:
        notes.append("Window controls remain in program.swt. The caller supplies the UI.")
    if index.canvas:
        notes.append(
            "The caller presents the RGBA surface and supplies a frame number and button mask."
        )
    if index.services:
        notes.append(
            "Named service requests and seeds require a caller-supplied event loop and explicit grants."
        )
    if index.buses:
        notes.append("Bus streams remain in program.swt. The caller supplies transport and wiring.")
    if index.assets:
        notes.append("Assets remain in program.swt. The caller supplies asset loading.")
    if index.physical:
        notes.append(
            "Contains physical addresses. Verify register ownership and the board memory map before use."
        )
    if index.opaque:
        notes.append(
            "Opaque code is architecture-bound. Calling convention and effects are unchecked."
        )
    if p.get("declared"):
        notes.append(
            "ABI compatibility was declared by the caller. The new platform has no independent validation."
        )
    if im.isa == "xtensa":
        notes.append("Requires CALL0. Ordinary ESP-IDF windowed callers are incompatible.")
    return files, {
        "schema": "sweat.handoff.v1",
        "platform": p,
        "name": p["name"],
        "status": "object",
        "fits": True,
        "blockers": [],
        "project": index.p.project.hex(),
        "revision": index.p.revision(),
        "word_bits": index.p.bits,
        "memory_bytes": index.span,
        "entry": index.p.entry,
        "symbol": prefix,
        "opaque": index.opaque,
        "physical": index.physical,
        "object": obj,
        "files": {k: _summary(v) for k, v in files.items()},
        "notes": notes,
        "map": {
            "text_offset": offset,
            "text_bytes": len(im.data),
            "records": len(index.offset),
            "functions": len(im.ends),
            "entry": mapping["functions"][index.p.entry],
        },
    }


def _adapter(index, p):
    check(not index.opaque, "physical adapters require structured records")
    streams = [
        name
        for name, steps in index.buses.items()
        if steps and ("protocol" not in p or index.by[name].args[0] == p["protocol"])
    ]
    if not streams and p["os"] == "esp32":
        from . import esp_ram

        check(
            index.p.bits == 32 and not index.physical,
            "RAM preview needs structured 32-bit computation",
        )
        check(index.span <= esp_ram.MAX_DATA, "RAM test window exceeds 8192 bytes")
        isa = esp_ram.CHIPS[p["name"]][1]
        code = machine.Image(index, isa).data
        check(esp_ram.TEXT + len(code) <= esp_ram.MAX_CODE, "RAM test text exceeds 32 KiB")
        return {
            "name": p["name"],
            "status": "ram-candidate",
            "fits": None,
            "blockers": [],
            "code": _summary(code),
            "command": p["ram_command"],
            "pending": "Simulate the selected inputs with sweat ram. No RAM test has run.",
        }
    check(streams, "add a nonempty " + p.get("protocol", "I2C or SPI") + " bus stream")
    result = {
        "name": p["name"],
        "status": "needs-binding",
        "fits": None,
        "blockers": [],
        "buses": len(streams),
        "examples": streams[:8],
        "command": p["command"],
    }
    if len(streams) > 1:
        result["pending"] = "Select one stream with --name, then confirm wiring."
        return result
    key = streams[0]
    result["bus"] = bus.validate(index, key)
    if p["os"] == "esp32":
        check(index.span <= device_compute.MAX_SPAN, "on-board memory exceeds 32 KiB")
        entries = [v.args[1] for v in index.buses[key] if v.op == "invoke"]
        code, _ = device_compute.encode(index, entries)
        result["compute_bytes"] = len(code)
        result["pending"] = (
            "Confirm pins, device partition size and execution budget with sweat onboard."
        )
    else:
        result["pending"] = "Bind the Linux device and lines for a receipt preview."
    return result


def fit(index, name):
    """Check one object or adapter route entirely in memory. Never link or run."""
    p = describe(name)
    try:
        if p["blockers"]:
            return {
                "name": p["name"],
                "status": "blocked",
                "fits": False,
                "blockers": p["blockers"],
            }
        if p["kind"] == "adapter":
            return _adapter(index, p)
        return _bundle(index, p, "sweat_entry")[1]
    except ValueError as exc:
        return {"name": p["name"], "status": "blocked", "fits": False, "blockers": [str(exc)]}


def options(sub):
    q = sub.add_parser("platforms", help="search local platform and adapter contracts")
    q.add_argument("query", nargs="?", default="")
    q.add_argument("--start", type=int, default=0)
    q.add_argument("--limit", type=int, default=12)
    q = sub.add_parser("platform", help="describe a platform or check an SWT5 program in memory")
    q.add_argument("name")
    q.add_argument("--file", type=Path)
    q = sub.add_parser("handoff", help="write an object, ABI header, byte map and portable copy")
    q.add_argument("file", type=Path)
    q.add_argument("--platform", required=True)
    q.add_argument("--out", required=True, type=Path, help="new directory under an existing parent")
    q.add_argument("--prefix", default="sweat_entry")


def _name(value):
    if not value.lstrip().startswith("{"):
        return value
    check(len(value) <= 1024, "use a short inline platform description")

    def unique(pairs):
        check(len(dict(pairs)) == len(pairs), "use distinct descriptor keys")
        return dict(pairs)

    return json.loads(value, object_pairs_hook=unique)


def _publish(path, files):
    """Reserve a fresh directory. Publish the completion manifest last."""
    check(not path.exists() and not path.is_symlink(), "choose a fresh handoff directory")
    path.mkdir(mode=0o700)
    created = []
    try:
        for name, data in files.items():
            dest = path / name
            with dest.open("xb") as stream:
                created.append(dest)
                stream.write(data)
    except BaseException:
        for dest in created:
            dest.unlink(missing_ok=True)
        path.rmdir()
        raise


def execute(a):
    if a.cmd == "platforms":
        return catalog(a.query, a.start, a.limit)
    name = _name(a.name if a.cmd == "platform" else a.platform)
    p = describe(name)
    if a.cmd == "platform":
        if a.file:
            p["fit"] = fit(native.extract(images.readfile(a.file)).index, name)
        return p
    check(a.cmd == "handoff", "unknown platform command")
    if not p["handoff"]:
        raise ValueError(
            p["blockers"][0] if p["blockers"] else "binding route only, use " + p["command"]
        )
    index = native.extract(images.readfile(a.file)).index
    files, manifest = _bundle(index, p, a.prefix)
    files["manifest.json"] = _json(manifest)
    _publish(a.out, files)
    return dict(manifest, out=str(a.out), manifest=_summary(files["manifest.json"]))

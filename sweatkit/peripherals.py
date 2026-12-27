"""Bounded, passive device inventory. No device opens, bus scans or writes.

Inventory describes OS metadata, not wiring or electrical compatibility. The
public API accepts only a category and page bounds. Paths, serial numbers,
USB manufacturer strings and arbitrary registry data are never query inputs.
"""

import ctypes as C
import os
import re
import stat
import sys
from pathlib import Path

from .model import check

KINDS = ("i2c", "spi", "gpio", "serial", "usb")
_MAX_ENTRIES = 512
_SYS = Path("/sys")
_PROC = Path("/proc")
_DEV = Path("/dev")
_SERIAL = r"tty(?:USB|ACM)[0-9]{1,5}"
_MAC_PORTS = ("usbmodem", "usbserial", "SLAB_USBtoUART", "wchusbserial", "wchusbmodem")


class _Scan:
    def __init__(self):
        self.truncated = False

    def names(self, root, devices=False):
        found = []
        try:
            with os.scandir(root) as entries:
                for n, entry in enumerate(entries):
                    if n >= _MAX_ENTRIES:
                        self.truncated = True
                        break
                    if devices:
                        try:
                            if not stat.S_ISCHR(entry.stat(follow_symlinks=False).st_mode):
                                continue
                        except OSError:
                            continue
                    found.append(entry.name)
        except FileNotFoundError:
            pass
        except OSError:
            self.truncated = True
        return sorted(found)


def _read(path):
    """Only small regular metadata attributes below sysfs or the device tree."""
    try:
        target = path.resolve(strict=True)
        if not (target.is_relative_to(_SYS) or target.is_relative_to(_PROC / "device-tree")):
            return ""
        if not target.is_file():
            return ""
        with target.open("rb") as stream:
            data = stream.read(129)
        if len(data) <= 128:
            return data.split(b"\0", 1)[0].decode("ascii").strip()
    except (OSError, UnicodeError, RuntimeError):
        pass
    return ""


def _board():
    for path in (_SYS / "firmware/devicetree/base/model", _PROC / "device-tree/model"):
        model = _read(path)
        if re.fullmatch(
            r"Raspberry Pi (?:[0-9]{1,3}\+?|Zero(?: 2)?(?: WH?)?|Compute Module(?: [0-9]+[A-Z]?)?|Model)"
            r"(?: Model)?(?: [AB]\+?)?(?: Rev [0-9.]{1,8})?",
            model,
        ):
            return model
    return None


def _token(text):
    # Kernel aliases only. Never copy arbitrary free-form text into a tool result.
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,47}", text):
        return text
    return None


def _binding(folder):
    try:
        driver = Path(os.readlink(folder / "driver")).name
        return {"bound": True, "driver": _token(driver)}
    except FileNotFoundError:
        return {"bound": False} if folder.is_dir() else {"bound": None}
    except OSError:
        return {"bound": None}


def _ids(folder):
    vid, pid = _read(folder / "idVendor"), _read(folder / "idProduct")
    if all(re.fullmatch(r"[0-9a-fA-F]{4}", value) for value in (vid, pid)):
        return {"vid": vid.lower(), "pid": pid.lower()}
    return {}


def _serial_ids(name):
    try:
        path = (_SYS / "class/tty" / name / "device").resolve(strict=True)
    except (OSError, RuntimeError):
        return {}
    for _ in range(8):
        if not path.is_relative_to(_SYS) or path == _SYS:
            break
        pair = _ids(path)
        if pair:
            return pair
        path = path.parent
    return {}


def _linux(scan, kind):
    names = set(scan.names(_DEV, devices=True))

    def device(name):
        return "/dev/" + name if name in names else None

    if kind in ("", "i2c"):
        root = _SYS / "bus/i2c/devices"
        entries = scan.names(root)
        candidates = names.union(entries, scan.names(_SYS / "class/i2c-dev"))
        adapters = sorted(int(n[4:]) for n in candidates if re.fullmatch(r"i2c-[0-9]{1,6}", n))
        for n in adapters:
            label = f"i2c-{n}"
            yield {"kind": "i2c", "role": "adapter", "bus": n, "device": device(label)}
        for name in entries:
            match = re.fullmatch(r"([0-9]{1,6})-([0-9a-fA-F]{4})", name)
            if not match or int(match[2], 16) > 0x7F:
                continue
            bus = int(match[1])
            yield dict(
                kind="i2c",
                role="client",
                bus=bus,
                address=int(match[2], 16),
                device=device(f"i2c-{bus}"),
                name=_token(_read(root / name / "name")),
                **_binding(root / name),
            )
    if kind in ("", "spi"):
        root = _SYS / "bus/spi/devices"
        pairs = set()
        for name in names.union(scan.names(root), scan.names(_SYS / "class/spidev")):
            match = re.fullmatch(r"spi(?:dev)?([0-9]{1,6})\.([0-9]{1,6})", name)
            if match:
                pairs.add(tuple(map(int, match.groups())))
        for bus, select in sorted(pairs):
            folder = root / f"spi{bus}.{select}"
            yield dict(
                kind="spi",
                bus=bus,
                chip_select=select,
                device=device(f"spidev{bus}.{select}"),
                name=_token(_read(folder / "modalias").removeprefix("spi:")),
                **_binding(folder),
            )
    if kind in ("", "gpio"):
        # Legacy /sys/class/gpio/gpiochipN uses a global line base for N.
        # The character device ABI uses a chip number instead.
        root = _SYS / "bus/gpio/devices"
        for name in sorted(names.union(scan.names(root))):
            if re.fullmatch(r"gpiochip[0-9]{1,6}", name):
                count = _read(root / name / "ngpio")
                yield {
                    "kind": "gpio",
                    "chip": int(name[8:]),
                    "device": device(name),
                    "lines": int(count) if re.fullmatch(r"[0-9]{1,6}", count) else None,
                }
    if kind in ("", "serial"):
        for name in sorted(names.union(scan.names(_SYS / "class/tty"))):
            if re.fullmatch(_SERIAL, name):
                yield dict(kind="serial", device=device(name), **_serial_ids(name))
    if kind in ("", "usb"):
        root = _SYS / "bus/usb/devices"
        for name in scan.names(root):
            if re.fullmatch(r"[0-9]{1,4}-[0-9.]{1,30}", name):
                pair = _ids(root / name)
                if pair:
                    yield dict(kind="usb", **pair)


def _registry(scan, serial):
    """Read only matching IORegistry properties, without opening IOService."""
    io = C.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, u32, text = C.c_void_p, C.c_uint32, C.c_char_p

    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.restype = result
        fn.argtypes = args
        return fn

    matching = bind(io, "IOServiceMatching", ptr, text)
    services = bind(io, "IOServiceGetMatchingServices", C.c_int, u32, ptr, C.POINTER(u32))
    item = bind(io, "IOIteratorNext", u32, u32)
    release = bind(io, "IOObjectRelease", C.c_int, u32)
    search = bind(io, "IORegistryEntrySearchCFProperty", ptr, u32, text, ptr, ptr, u32)
    create = bind(cf, "CFStringCreateWithCString", ptr, ptr, text, u32)
    free = bind(cf, "CFRelease", None, ptr)
    type_id = bind(cf, "CFGetTypeID", C.c_ulong, ptr)
    number_type = bind(cf, "CFNumberGetTypeID", C.c_ulong)()
    string_type = bind(cf, "CFStringGetTypeID", C.c_ulong)()
    number = bind(cf, "CFNumberGetValue", C.c_bool, ptr, C.c_long, ptr)
    string = bind(cf, "CFStringGetCString", C.c_bool, ptr, ptr, C.c_long, u32)
    utf8 = 0x08000100

    def value(entry, key):
        prop = create(None, key, utf8)
        if not prop:
            return None
        try:
            # Search parents only for VID/PID on a serial interface.
            flags = 3 if serial and key != b"IOCalloutDevice" else 0
            obj = search(entry, b"IOService", prop, None, flags)
        finally:
            free(prop)
        if obj:
            try:
                if key == b"IOCalloutDevice" and type_id(obj) == string_type:
                    buf = C.create_string_buffer(128)
                    if string(obj, buf, len(buf), utf8):
                        return buf.value.decode("ascii", "ignore")
                elif type_id(obj) == number_type:
                    n = C.c_int32()
                    if number(obj, 3, C.byref(n)) and 0 <= n.value <= 65535:
                        return f"{n.value:04x}"
            finally:
                free(obj)
        return None

    query = matching(b"IOSerialBSDClient" if serial else b"IOUSBHostDevice")
    iterator = u32()
    if not query or services(0, query, C.byref(iterator)) != 0:
        raise OSError("IORegistry not available")
    try:
        for _ in range(_MAX_ENTRIES):
            entry = item(iterator)
            if not entry:
                return
            try:
                path = value(entry, b"IOCalloutDevice") if serial else None
                yield path, value(entry, b"idVendor"), value(entry, b"idProduct")
            finally:
                release(entry)
        scan.truncated = True
    finally:
        release(iterator)


def _mac_port(path):
    # BSD callout suffixes may literally be USB serial numbers.
    for prefix in _MAC_PORTS:
        if path and path.startswith("/dev/cu." + prefix):
            return "/dev/cu." + prefix + "*"
    return None


def _mac(scan, kind):
    for category in ("serial", "usb"):
        if kind and category != kind:
            continue
        serial = category == "serial"
        seen = False
        try:
            for path, vid, pid in _registry(scan, serial):
                pair = {"vid": vid, "pid": pid} if vid and pid else {}
                if serial:
                    pattern = _mac_port(path)
                    if pattern or pair:
                        seen = True
                        yield dict(kind="serial", pattern=pattern, **pair)
                elif pair:
                    yield dict(kind="usb", **pair)
        except (AttributeError, OSError):
            scan.truncated = True
        if serial and not seen:
            for name in scan.names(_DEV, devices=True):
                pattern = _mac_port("/dev/" + name)
                if pattern:
                    yield {"kind": "serial", "pattern": pattern}


def _windows(scan, kind):
    if kind not in ("", "serial"):
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            count = winreg.QueryInfoKey(key)[1]
            scan.truncated = count > _MAX_ENTRIES
            for i in range(min(count, _MAX_ENTRIES)):
                _, port, reg_type = winreg.EnumValue(key, i)
                if reg_type == winreg.REG_SZ and re.fullmatch(r"COM[1-9][0-9]{0,4}", port):
                    yield {"kind": "serial", "device": port}
    except FileNotFoundError:
        pass
    except OSError:
        scan.truncated = True


def probe(kind="", start=0, limit=24):
    """Page passive metadata only. Serial bridges never establish board identity."""
    check(type(kind) is str and (not kind or kind in KINDS), "choose i2c, spi, gpio, serial or usb")
    check(
        type(start) is int
        and 0 <= start <= _MAX_ENTRIES
        and type(limit) is int
        and 1 <= limit <= 64,
        "use start 0..512 and limit 1..64",
    )
    host = {"darwin": "macos", "win32": "windows", "linux": "linux"}.get(sys.platform, "other")
    reader = {"macos": _mac, "linux": _linux, "windows": _windows}.get(host)
    scan = _Scan()
    devices = []
    limitations = [
        "Passive OS metadata only. Wiring, electrical compatibility and attached displays are unverified.",
        "USB IDs and serial bridges do not establish the connected board model.",
    ]
    if host == "linux":
        limitations.append(
            "I2C clients are kernel declarations. Unlisted addresses were not probed."
        )
    elif host == "macos":
        limitations.append("Callout suffixes are hidden because they may contain serial numbers.")
    elif host == "windows":
        limitations.append("Only registered COM ports are listed on Windows.")
    else:
        limitations.append("No inventory provider on this host.")
    if reader:
        for row in reader(scan, kind):
            if len(devices) >= _MAX_ENTRIES:
                scan.truncated = True
                break
            devices.append(row)
    end = start + limit
    return {
        "host": host,
        "board": _board() if host == "linux" else None,
        "passive": True,
        "devices": devices[start:end],
        "total": len(devices),
        "next": end if end < len(devices) else None,
        "truncated": scan.truncated,
        "limitations": limitations,
    }

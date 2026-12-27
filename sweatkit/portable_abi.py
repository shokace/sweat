"""Export an SWT5 program's callable functions to a platform toolchain.

The OS or board SDK provides the entry point, process or task, permissions,
device setup, UI, bus adapter and final link.  Only the integer/buffer ABI
described by objects.header is exported.  All profiles are little-endian.
The machine backend names a matching register convention. A desktop host
pack is unnecessary. A 32-bit Sweat word still uses a full native
pointer in the third argument on LP64/LLP64 targets.
"""

import struct
from bisect import bisect_right

from . import machine, objects
from .modules import check

PROFILES = {}

_APPLE = "https://developer.apple.com/xcode/system-requirements"
_WATCH = "https://developer.apple.com/news/?id=zt8rydnt"
_UEFI = "https://uefi.org/specs/UEFI/2.11/02_Overview.html"
_ESP = "https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-guides/build-system.html"
_ZEPHYR = "https://docs.zephyrproject.org/latest/hardware/arch/"
_FREERTOS = "https://www.freertos.org/"


def _profile(os, arch, target, abi, fmt, needs, source, **metadata):
    PROFILES[f"{os}-{arch}"] = dict(
        os=os, arch=arch, target=target, abi=abi, format=fmt, needs=needs, source=source, **metadata
    )


def _profiles():
    # PLATFORM_* in <mach-o/loader.h>. Device and simulator objects are
    # different even when their CPU subtype and instruction bytes agree.
    for os, platform, minimum, intel in (
        ("ios", 2, 15, False),
        ("ios-simulator", 7, 15, True),
        ("tvos", 3, 15, False),
        ("tvos-simulator", 8, 15, True),
        ("watchos", 4, 26, False),
        ("watchos-simulator", 9, 9, True),
        ("visionos", 11, 1, False),
        ("visionos-simulator", 12, 1, False),
        ("maccatalyst", 6, 15, True),
    ):
        for arch in ("arm64", "x86_64") if intel else ("arm64",):
            requirement = f"Xcode {os} SDK, {arch} app target, minimum {minimum}.0"
            if os == "watchos":
                requirement += " (LP64 only, excludes arm64_32)"
            _profile(
                os,
                arch,
                "macos-" + arch,
                "Apple ARM64" if arch == "arm64" else "Darwin AMD64",
                "mach-o",
                requirement,
                _WATCH if os == "watchos" else _APPLE,
                platform=platform,
                minimum=f"{minimum}.0",
            )

    # EI_OSABI of target Clang's ET_REL output. In particular NetBSD does
    # not put ELFOSABI_NETBSD in a normal relocatable object.
    for arch in ("arm64", "x86_64"):
        ndk = "arm64-v8a" if arch == "arm64" else "x86_64"
        abi = "AAPCS64" if arch == "arm64" else "System V AMD64"
        for os, osabi, needs, source in (
            (
                "android",
                0,
                f"Android NDK {ndk}, API 21+ native library and app wrapper",
                "https://developer.android.com/ndk/guides/abis",
            ),
            (
                "freebsd",
                9,
                "FreeBSD base system toolchain and application",
                "https://man.freebsd.org/cgi/man.cgi?query=elf&sektion=5",
            ),
            (
                "netbsd",
                0,
                "NetBSD toolchain, startup objects and application",
                "https://man.netbsd.org/elf.5",
            ),
            (
                "openbsd",
                12,
                "OpenBSD toolchain and application. Branch landing pads included.",
                "https://www.openbsd.org/74.html",
            ),
            (
                "fuchsia",
                0,
                "Fuchsia SDK and component. The object omits shadow-call-stack instrumentation.",
                "https://fuchsia.dev/fuchsia-src/concepts/kernel/shadow_call_stack",
            ),
        ):
            _profile(os, arch, "linux-" + arch, abi, "elf", needs, source, osabi=osabi)
        _profile(
            "uefi",
            arch,
            "windows-" + arch,
            "EFIAPI AAPCS64" if arch == "arm64" else "EFIAPI Microsoft x64",
            "coff",
            "UEFI PE32+ application, EFIAPI caller and firmware entry point",
            _UEFI,
        )

    for os, isa, requirement, source in (
        ("zephyr", "thumbv7m", "Zephyr Cortex-M3 board/application", _ZEPHYR + "arm_cortex_m.html"),
        ("zephyr", "rv32im", "Zephyr RV32IM board/application", _ZEPHYR + "risc-v.html"),
        ("esp-idf", "rv32im", "ESP-IDF ESP32-C3 RV32IMC component and app_main", _ESP),
        (
            "freertos",
            "thumbv7m",
            "FreeRTOS Cortex-M3 port and task",
            _FREERTOS
            + "Documentation/02-Kernel/03-Supported-devices/04-Demos/ARM-Cortex/RTOS-Cortex-M3-M4",
        ),
        (
            "freertos",
            "rv32im",
            "FreeRTOS RV32IM port and task",
            _FREERTOS + "Using-FreeRTOS-on-RISC-V",
        ),
    ):
        abi = "AAPCS32 base, Thumb-2 EABI5" if isa == "thumbv7m" else "RISC-V ILP32 soft-float"
        _profile(os, isa, isa, abi, "elf", requirement + ", 32-bit project", source, osabi=0)


_profiles()


def _apple(data, profile):
    """Set LC_BUILD_VERSION on the single-architecture MH_OBJECT."""
    data = bytearray(data)
    count, size = struct.unpack_from("<II", data, 16)
    offset = 32
    for _ in range(count):
        cmd, length = struct.unpack_from("<II", data, offset)
        check(8 <= length <= 32 + size - offset, "invalid Mach-O load command")
        if cmd == 0x32:
            check(length == 24, "unexpected build version command")
            major, minor = map(int, profile["minimum"].split("."))
            # SDK and ntools stay zero. The SDK is selected by the final link.
            struct.pack_into("<II", data, offset + 8, profile["platform"], major << 16 | minor << 8)
            return bytes(data)
        offset += length
    raise ValueError("missing Mach-O build version")


def _openbsd_entries(image):
    """Give each globally callable entry a BTI c or ENDBR64 landing pad.

    Insert before each prologue. A branch to a step still lands on the step,
    while a call to a function lands on its new entry. Replay the encoder's
    PC-relative fixups, including calls across intervening functions.
    """
    pad = b"\x5f\x24\x03\xd5" if image.isa == "aarch64" else b"\xf3\x0f\x1e\xfa"
    old_entries = []
    out = bytearray()
    for name, end in image.ends.items():
        start, prologue_end = image.ranges[name]
        old_entries.append(start)
        image.starts[name] = len(out)
        out.extend(pad)
        shift = len(out) - start
        image.ranges[name] = image.starts[name], prologue_end + shift
        for step in image.index.functions[name]:
            a, b = image.ranges[step.name]
            image.starts[step.name] = a + shift
            image.ranges[step.name] = a + shift, b + shift
        out.extend(image.data[start:end])
        image.ends[name] = len(out)
    for i, (offset, size, label, patch) in enumerate(image.fixups):
        offset += len(pad) * bisect_right(old_entries, offset)
        out[offset : offset + size] = patch(image.starts[label] - offset)
        image.fixups[i] = offset, size, label, patch
    image.data = bytes(out)


def encode(index, profile, prefix="sweat_entry"):
    """Return a relocatable object and its exact code image, without I/O."""
    check(isinstance(profile, str) and profile in PROFILES, "unknown object profile")
    check(isinstance(prefix, str), "invalid external symbol")
    check(not index.opaque, "raw native functions have no verified object ABI")
    p = PROFILES[profile]
    # The machine encoder permits physical I/O only on its freestanding
    # backends. Here those are restricted to the explicit board profiles.
    check(
        not index.physical or p["os"] in ("esp-idf", "zephyr", "freertos"),
        "absolute peripheral operations require an embedded profile",
    )
    image = machine.Image(index, p["target"])
    if p["os"] == "openbsd":
        _openbsd_entries(image)
    data = objects.obj(image, prefix)
    if p["format"] == "mach-o":
        data = _apple(data, p)
    elif p["format"] == "elf" and p["osabi"]:
        data = data[:7] + bytes([p["osabi"]]) + data[8:]
    return data, image

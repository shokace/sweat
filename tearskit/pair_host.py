"""Read-only bank of OS startup files. No assembler, IR, lowering, linker or JIT.

A host supplies the OS entry point and input/output contract. Every application
instruction, including return instructions and branches, comes from the author.
Only a first-party application slot can be edited. The bank is release pinned.
"""

import io
import struct
import subprocess
import sys
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

from .pair_format import SLOTS, TARGETS, require, sha

HOME = Path(__file__).resolve().parents[1]
BANK = HOME / "packs" / "hosts-v1.zip"
if not BANK.exists() and (HOME / "support" / "hosts-v1.zip").is_file():
    BANK = HOME / "support" / "hosts-v1.zip"
BANK_SHA256 = "54b5edb5336f7576a55990401c5233c9cd2089e9fb7fdcd7c04fbf61791e9888"
TEXT = b"SWT6:TEXT:SLOT!!"
META = b"SWT6:HOST:EMPTY!"
# This 16-byte descriptor is part of every existing SWT6 console and canvas.
ABI = b"SWEAT:ABI:00001!"


def _locations(blank, start, capacity, target):
    """Preferred code address and start of the OS signature in a *trusted blank*."""
    if target.startswith("macos-"):
        address = sig = None
        pos = 32
        for _ in range(struct.unpack_from("<I", blank, 16)[0]):
            cmd, size = struct.unpack_from("<II", blank, pos)
            if cmd == 25:  # LC_SEGMENT_64
                vm, _, offset, n = struct.unpack_from("<QQQQ", blank, pos + 24)
                if offset <= start and start + capacity <= offset + n:
                    address = vm + start - offset
            if cmd == 29:  # LC_CODE_SIGNATURE
                sig, extent = struct.unpack_from("<II", blank, pos + 8)
                require(sig + extent == len(blank), "unexpected signature location")
            pos += size
        require(address is not None and sig is not None, "missing host segment")
        return address, sig
    if target.startswith("linux-"):
        pos = struct.unpack_from("<Q", blank, 32)[0]
        stride, count = struct.unpack_from("<HH", blank, 54)
        for i in range(count):
            ty, fl, off, va, _, n = struct.unpack_from(
                "<IIQQQQ", blank, pos + i * stride
            )
            if ty == 1 and fl & 1 and off <= start and start + capacity <= off + n:
                return va + start - off, len(blank)
    if target.startswith("windows-"):
        pos = struct.unpack_from("<I", blank, 60)[0]
        count = struct.unpack_from("<H", blank, pos + 6)[0]
        base = struct.unpack_from("<Q", blank, pos + 48)[0]
        sections = pos + 24 + struct.unpack_from("<H", blank, pos + 20)[0]
        for i in range(count):
            addr, n, off = struct.unpack_from("<III", blank, sections + i * 40 + 12)
            if off <= start and start + capacity <= off + n:
                return base + addr + start - off, len(blank)
    raise ValueError("invalid trusted executable template")


@lru_cache(maxsize=1)
def _bank():
    data = BANK.read_bytes()
    require(sha(data) == BANK_SHA256, "startup bank differs from the release")
    return data


@lru_cache(maxsize=12)
def template(target, kind, capacity):
    key = f"{target}-{SLOTS.index(capacity)}" + ("-canvas" if kind == "canvas" else "")
    with zipfile.ZipFile(io.BytesIO(_bank())) as z:
        blank = z.read(key)
    require(blank.count(TEXT) == blank.count(META) == 1, "invalid startup slots")
    start = blank.index(TEXT)
    table = blank.index(META)
    address, sig = _locations(blank, start, capacity, target)
    require(
        blank.startswith(TEXT.ljust(capacity, b"\0"), start)
        and blank.startswith(META.ljust(160, b"\0"), table)
        and max(start + capacity, table + 160) <= sig,
        "invalid startup bank layout",
    )
    return blank, start, table, address, sig


def _header(spec, n):
    canvas = spec["kind"] == "canvas"
    # Fixed scalar inputs used by the OS entry point, never a program.
    return struct.pack(
        "<16s4I32xII80sII",
        ABI,
        TARGETS.index(spec["target"]) + 1,
        n,
        0,
        96 if canvas else 88,
        spec["span"],
        0,
        spec["title"].encode(),
        spec["width"],
        spec["height"],
    )


def layout(spec, n):
    capacity = next((k for k in SLOTS if k >= n), None)
    require(capacity is not None, "desktop application exceeds host capacity")
    return template(spec["target"], spec["kind"], capacity)


def _codesign(data, *, signing_page_size=None):
    require(sys.platform == "darwin", "macOS signing requires access to a Mac")
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "App"
        path.write_bytes(data)
        path.chmod(0o700)

        def run(flags, message):
            result = subprocess.run(
                ["/usr/bin/codesign", *flags, str(path)],
                capture_output=True,
                timeout=30,
                check=False,
            )
            require(not result.returncode, message)

        if signing_page_size is not None:
            # Keep the ad hoc identifier used by the pinned Mach-O signatures.
            run(
                [
                    "--force", "-s", "-", "--timestamp=none", "-i", "org.sweat.native",
                    "--pagesize", str(signing_page_size),
                ],
                "macOS could not sign the local image",
            )
        # A successful signing invocation alone does not verify the result.
        run(["--verify", "--strict"], "macOS signature check failed")
        return path.read_bytes()


def verify_signature(binary, target):
    if target.startswith("macos-") and sys.platform == "darwin":
        _codesign(binary)
        return "valid-local-ad-hoc"
    return "unchecked-on-this-host" if target.startswith("macos-") else "not-applicable"


def seal(spec, raw, sig):
    if spec["target"].startswith("macos-"):
        # Match the existing signature allocation in the first-party images.
        # The signing Mac's default can differ from the destination architecture.
        page_size = 16384 if spec["target"] == "macos-arm64" else 4096
        signed = _codesign(raw, signing_page_size=page_size)
        require(
            len(raw) == len(signed) and signed[:sig] == raw[:sig],
            f"unexpected change outside the signature (offset {sig}, "
            f"file size {len(raw)} before signing, {len(signed)} after)",
        )
        return signed
    return raw


def place(spec, code):
    if spec["kind"] == "image":
        from . import pair_image

        return code, 0, pair_image.layout(spec, code)[0]
    if spec["kind"] == "bare":
        return code, 0, spec["load_address"]
    blank, start, table, address, sig = layout(spec, len(code))
    output = bytearray(blank)
    output[start : start + 16] = bytes(16)
    output[start : start + len(code)] = code
    output[table : table + 160] = _header(spec, len(code))
    return seal(spec, bytes(output), sig), start, address


def validate(spec, binary, offset, length, address):
    if spec["kind"] == "image":
        from . import pair_image

        base, _, _ = pair_image.layout(spec, binary)
        require(not offset and len(binary) == length and address == base, "wrong whole-image mapping")
        return
    if spec["kind"] == "bare":
        require(
            not offset and len(binary) == length and address == spec["load_address"],
            "bare images must consist entirely of the supplied bytes",
        )
        return
    blank, start, table, va, sig = layout(spec, length)
    require(
        len(binary) == len(blank) and start == offset and va == address,
        "map does not describe the selected executable layout",
    )
    # Compare against a pinned OS envelope. Never regenerate application code.
    require(
        binary[table : table + 160] == _header(spec, length),
        "native ABI differs from map",
    )
    clean = bytearray(binary[:sig])
    clean[table : table + 160] = blank[table : table + 160]
    end = start + max(16, length)
    if length < 16:
        require(
            not any(binary[start + length : end]), "unexpected contents in slot padding"
        )
    clean[start:end] = blank[start:end]
    require(clean == blank[:sig], "bytes outside the application slot changed")

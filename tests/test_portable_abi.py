"""Verify object bytes and, with Clang 21+ and LLD/Apple ld, real caller links."""

import importlib.util
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sweatkit import modules, objects
from sweatkit.portable_abi import PROFILES, encode

APPLE = {
    "ios": (2, 15, "ios15.0"),
    "tvos": (3, 15, "tvos15.0"),
    "watchos": (4, 26, "watchos26.0"),
    "maccatalyst": (6, 15, "ios15.0-macabi"),
    "ios-simulator": (7, 15, "ios15.0-simulator"),
    "tvos-simulator": (8, 15, "tvos15.0-simulator"),
    "watchos-simulator": (9, 9, "watchos9.0-simulator"),
    "visionos": (11, 1, "xros1.0"),
    "visionos-simulator": (12, 1, "xros1.0-simulator"),
}
ELF = {"arm64": 183, "x86_64": 62, "thumbv7m": 40, "rv32im": 243}
OSABI = {"freebsd": 9, "openbsd": 12}
SMALL = {"rv32im", "thumbv7m"}
CPU = None
if importlib.util.find_spec("unicorn"):
    CPU = runpy.run_path(str(Path(__file__).with_name("emulated_native.py")))["cpu"]


def fixture(bits=32):
    return modules.Index(
        modules.Program.new(
            bits,
            "tank.read",
            [
                ["tank", "module"],
                ["tank.sample", "field", 0, "u16"],
                ["tank.read", "fn"],
                ["tank.read.values", "add", "r0", "r0", "r1"],
                ["tank.read.length", "add", "r0", "r0", "n"],
                ["tank.read.sample", "read", "r2", "tank.sample"],
                ["tank.read.all", "add", "r0", "r0", "r2"],
                ["tank.read.scale", "call", "tank.double"],
                ["tank.read.out", "ret", "r0"],
                ["tank.double", "fn"],
                ["tank.double.twice", "add", "r0", "r0", "r0"],
                ["tank.double.out", "ret", "r0"],
            ],
        )
    )


def apple_commands(data):
    ncmds, size = struct.unpack_from("<II", data, 16)
    pos = 32
    for _ in range(ncmds):
        tag, count = struct.unpack_from("<II", data, pos)
        yield tag, pos
        pos += count
    assert pos == 32 + size


def machine_text(data, fmt):
    """Extract the actual linked .text from deterministic test fixtures."""
    if fmt == "mach-o":
        for tag, pos in apple_commands(data):
            if tag != 0x19:
                continue
            n = struct.unpack_from("<I", data, pos + 64)[0]
            for i in range(n):
                section = pos + 72 + i * 80
                if data.startswith(b"__text\0", section):
                    size, offset = struct.unpack_from("<QI", data, section + 40)
                    return data[offset : offset + size]
    elif fmt == "coff":
        start = 0
        if data[:2] == b"MZ":
            start = struct.unpack_from("<I", data, 60)[0] + 4
        headers = struct.unpack_from("<HHIIIHH", data, start)
        for i in range(headers[1]):
            section = start + 20 + headers[5] + i * 40
            if data.startswith(b".text\0", section):
                size, offset = struct.unpack_from("<II", data, section + 16)
                return data[offset : offset + size]
    else:
        short = data[4] == 1
        table = (
            struct.unpack_from("<I", data, 32)[0]
            if short
            else struct.unpack_from("<Q", data, 40)[0]
        )
        stride, num, names = struct.unpack_from("<HHH", data, 46 if short else 58)
        sections = [
            struct.unpack_from("<10I" if short else "<IIQQQQIIQQ", data, table + i * stride)
            for i in range(num)
        ]
        for row in sections:
            if data.startswith(b".text\0", sections[names][4] + row[0]):
                return data[row[4] : row[4] + row[5]]
    raise AssertionError("missing text section")


def apple_version(data):
    versions = [
        struct.unpack_from("<II", data, offset + 8)
        for tag, offset in apple_commands(data)
        if tag == 0x32
    ]
    assert len(versions) == 1
    return versions[0]


class PortableTests(unittest.TestCase):
    def test_metadata_and_code_bytes(self):
        for name, p in PROFILES.items():
            os, arch, fmt = p["os"], p["arch"], p["format"]
            with self.subTest(profile=name):
                self.assertEqual(name, f"{os}-{arch}")
                self.assertTrue(p["source"].startswith("https://"))
                self.assertTrue(p["abi"] and p["needs"])
                data, im = encode(fixture(), name, "tank_level")
                self.assertEqual(im.target, p["target"])
                self.assertEqual(data, encode(fixture(), name, "tank_level")[0])
                self.assertEqual(machine_text(data, fmt), im.data)
                self.assertIn(b"tank_level\0", data)
                self.assertIn(b"tank_level__tank__double\0", data)
                self.assertIn(b"uint32_t tank_level(", objects.header(im, "tank_level"))
                if os in APPLE:
                    self.assertEqual(fmt, "mach-o")
                    cpu, subtype = (0x100000C, 0) if arch == "arm64" else (0x1000007, 3)
                    self.assertEqual(struct.unpack_from("<4I", data), (0xFEEDFACF, cpu, subtype, 1))
                    platform, major, _ = APPLE[os]
                    self.assertEqual(apple_version(data), (platform, major << 16))
                    self.assertIn(b"_tank_level\0", data)
                elif os == "uefi":
                    self.assertEqual(fmt, "coff")
                    code = 0xAA64 if arch == "arm64" else 0x8664
                    self.assertEqual(struct.unpack_from("<HH", data), (code, 1))
                    self.assertEqual(im.registers["r0"], "w0" if arch == "arm64" else "ecx")
                else:
                    self.assertEqual(fmt, "elf")
                    short = arch in SMALL
                    self.assertEqual(data[:7], b"\x7fELF" + bytes([1 if short else 2, 1, 1]))
                    self.assertEqual(data[7:9], bytes([OSABI.get(os, 0), 0]))
                    self.assertEqual(struct.unpack_from("<HH", data, 16), (1, ELF[arch]))
                    flags = struct.unpack_from("<I", data, 36 if short else 48)[0]
                    self.assertEqual(flags, 0x5000000 if arch == "thumbv7m" else 0)

    def test_supported_pairs_only(self):
        expected = {f"{os}-arm64" for os in APPLE}
        expected.update(
            f"{os}-x86_64"
            for os in ("ios-simulator", "tvos-simulator", "watchos-simulator", "maccatalyst")
        )
        expected.update(
            f"{os}-{arch}"
            for os in ("android", "netbsd", "openbsd", "freebsd", "fuchsia", "uefi")
            for arch in ("arm64", "x86_64")
        )
        expected.update(f"{os}-{arch}" for os in ("zephyr", "freertos") for arch in SMALL)
        self.assertEqual(set(PROFILES), expected | {"esp-idf-rv32im"})
        for key in ("watchos-arm64_32", "ios-x86_64", "esp-idf-xtensa", "android-armv7", None, []):
            with self.assertRaisesRegex(ValueError, "profile"):
                encode(fixture(), key)
        for prefix in ("", "a.b", "_not_valid!", "x" * 64, None):
            with self.assertRaisesRegex(ValueError, "symbol"):
                encode(fixture(), "ios-arm64", prefix)

    def test_absolute_io_and_opaque_guards(self):
        physical = modules.Index(
            modules.Program.new(
                32,
                "m.f",
                [
                    ["m", "module"],
                    ["m.word", "field", 0, "u32"],
                    ["m.port", "register", "m.word", 0x40001000, "read-write", "none", "none"],
                    ["m.f", "fn"],
                    ["m.f.sample", "rdio", "r0", "m.port"],
                    ["m.f.end", "ret", "r0"],
                ],
            )
        )
        raw = modules.Index(
            modules.Program.new(
                32, "m.f", [["m", "module"], ["m.f", "fn"], ["m.f.bytes", "native", "x86_64", "c3"]]
            )
        )
        for name, p in PROFILES.items():
            with self.subTest(profile=name):
                with self.assertRaisesRegex(ValueError, "raw native"):
                    encode(raw, name)
                if p["arch"] in SMALL:
                    self.assertTrue(encode(physical, name)[0])
                    with self.assertRaisesRegex(ValueError, "32-bit"):
                        encode(fixture(64), name)
                else:
                    with self.assertRaisesRegex(ValueError, "peripheral"):
                        encode(physical, name)

    def test_openbsd_landing_pads_and_internal_fixups(self):
        idx = modules.Index(
            modules.Program.new(
                32,
                "m.main",
                [
                    ["m", "module"],
                    ["m.main", "fn"],
                    ["m.main.skip", "jz", "r0", "m.main.end"],
                    ["m.main.use", "call", "m.last"],
                    ["m.main.end", "ret", "r0"],
                    ["m.mid", "fn"],
                    ["m.mid.twice", "add", "r0", "r0", "r0"],
                    ["m.mid.end", "ret", "r0"],
                    ["m.last", "fn"],
                    ["m.last.back", "call", "m.mid"],
                    ["m.last.end", "ret", "r0"],
                ],
            )
        )
        for arch, pad in (("x86_64", "f30f1efa"), ("arm64", "5f2403d5")):
            data, im = encode(idx, "openbsd-" + arch)
            self.assertEqual(machine_text(data, "elf"), im.data)
            for key, offset, size in objects.symbols(im, "fn"):
                self.assertTrue(im.data.startswith(bytes.fromhex(pad), offset), key)
                self.assertGreater(size, 4)
            end = 0
            for fn in im.ends:
                self.assertEqual(im.starts[fn], end)
                for key in [fn] + [s.name for s in idx.functions[fn]]:
                    a, b = im.ranges[key]
                    self.assertEqual(a, end)
                    self.assertEqual(a, im.starts[key])
                    end = b
                self.assertEqual(end, im.ends[fn])
            for offset, size, label, patch in im.fixups:
                self.assertEqual(im.data[offset : offset + size], patch(im.starts[label] - offset))
            if CPU:
                self.assertEqual(CPU(im, 0, 0, b"")[0], 0)
                self.assertEqual(CPU(im, 3, 0, b"")[0], 6)

    @unittest.skipUnless(CPU, "optional Unicorn CPU emulator")
    def test_argument_registers_buffer_length_and_preserved_registers(self):
        for name, p in PROFILES.items():
            for bits in (32,) if p["arch"] in SMALL else (32, 64):
                with self.subTest(profile=name, bits=bits):
                    data, im = encode(fixture(bits), name)
                    self.assertEqual(im.data, machine_text(data, p["format"]))
                    sample = b"\x1e\x01"
                    self.assertEqual(CPU(im, 7, 5, sample), (600, sample))
                    if bits == 64:
                        self.assertEqual(
                            CPU(im, (1 << 48) + 7, 5, sample), ((1 << 49) + 600, sample)
                        )


def clang_target(p):
    os, arch = p["os"], p["arch"]
    if os in APPLE:
        return [arch + "-apple-" + APPLE[os][2]]
    if arch == "thumbv7m":
        return ["thumbv7m-none-eabi", "-mfloat-abi=soft"]
    if arch == "rv32im":
        march = "rv32imc" if os == "esp-idf" else "rv32im"
        return ["riscv32-none-elf", "-march=" + march, "-mabi=ilp32"]
    cpu = "aarch64" if arch == "arm64" else arch
    system = {"android": "linux-android21", "uefi": "unknown-windows-msvc"}.get(os, "unknown-" + os)
    return [cpu + "-" + system]


def apple_system(folder, profile):
    """Apple ld now requires a system library even with zero imported symbols."""
    sdk = {
        "ios": "iphoneos",
        "ios-simulator": "iphonesimulator",
        "tvos": "appletvos",
        "tvos-simulator": "appletvsimulator",
        "watchos": "watchos",
        "watchos-simulator": "watchsimulator",
        "visionos": "xros",
        "visionos-simulator": "xrsimulator",
        "maccatalyst": "macosx",
    }[profile["os"]]
    query = subprocess.run(
        ["xcrun", "--sdk", sdk, "--show-sdk-path"], capture_output=True, text=True
    )
    root = Path(query.stdout.strip()) / "usr/lib"
    if query.returncode == 0 and (root / "libSystem.tbd").is_file():
        return ["-L" + str(root), "-lSystem"]
    # A standalone Command Line Tools installation may have no mobile SDK.
    # This link-only fixture exports nothing. Any actual OS reference must fail.
    platform = profile["os"].replace("visionos", "xros")
    target = profile["arch"] + "-" + platform
    (folder / "libSystem.tbd").write_text(
        "--- !tapi-tbd\n"
        "tbd-version: 4\n"
        f"targets: [ {target} ]\n"
        "install-name: '/usr/lib/libSystem.B.dylib'\n"
        "...\n"
    )
    return ["-L.", "-lSystem"]


class CrossLinkTests(unittest.TestCase):
    """Cross-link a freestanding caller. No OS startup, flashing or process launch."""

    @classmethod
    def setUpClass(cls):
        for compiler in ("clang-21", "/opt/homebrew/opt/llvm/bin/clang", "clang"):
            if not shutil.which(compiler):
                continue
            version = subprocess.check_output([compiler, "--version"], text=True)
            match = re.search(r"clang version (\d+)", version)
            if match and int(match.group(1)) >= 21:
                cls.clang = compiler
                return
        raise unittest.SkipTest("optional upstream Clang 21+ for current object ABI references")

    def link(self, fmt, linker):
        executable = shutil.which(linker) or shutil.which(
            "/opt/local/libexec/llvm-17/bin/" + linker
        )
        if not executable:
            self.skipTest("optional " + linker)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "caller.c").write_text(
                '#include "sensor.h"\n'
                "uint32_t sweat_probe(uint32_t a, uint32_t b, volatile uint8_t *mem, uint32_t n) "
                "{ return sweat_entry(7, 5, mem, 2); }\n"
            )
            for name, p in PROFILES.items():
                if p["format"] != fmt:
                    continue
                with self.subTest(profile=name):
                    data, im = encode(fixture(), name)
                    (folder / "sensor.h").write_bytes(objects.header(im, "sweat_entry"))
                    (folder / "fn.o").write_bytes(data)
                    flags = [
                        "-ffreestanding",
                        "-O2",
                        "-fno-stack-protector",
                        "-fno-asynchronous-unwind-tables",
                    ]
                    flags += ["-mno-red-zone" if fmt == "coff" else "-fPIC"]
                    subprocess.run(
                        [
                            self.clang,
                            "-target",
                            *clang_target(p),
                            *flags,
                            "-c",
                            "caller.c",
                            "-o",
                            "caller.o",
                        ],
                        check=True,
                        cwd=folder,
                    )
                    caller = (folder / "caller.o").read_bytes()
                    if fmt == "mach-o":
                        self.assertEqual(data[:16], caller[:16])
                        self.assertEqual(apple_version(data), apple_version(caller))
                        flags = [
                            "-dylib",
                            *apple_system(folder, p),
                            "-arch",
                            p["arch"],
                            "-platform_version",
                            str(p["platform"]),
                            p["minimum"],
                            p["minimum"],
                            "-o",
                            "linked",
                        ]
                    elif fmt == "elf":
                        self.assertEqual(data[:20], caller[:20])
                        flags = ["-z", "defs", "--entry=sweat_probe", "-o", "linked"]
                        if p["os"] == "android":
                            flags += ["-shared", "-Bsymbolic", "-z", "max-page-size=16384"]
                        elif p["arch"] not in SMALL:
                            flags += ["-pie"]
                    else:
                        self.assertEqual(data[:2], caller[:2])
                        flags = [
                            "/nodefaultlib",
                            "/subsystem:efi_application",
                            "/entry:sweat_probe",
                            "/out:linked",
                        ]
                    subprocess.run([executable, *flags, "caller.o", "fn.o"], check=True, cwd=folder)
                    linked = (folder / "linked").read_bytes()
                    if fmt == "mach-o":
                        self.assertEqual(apple_version(data), apple_version(linked))
                    elif fmt == "coff":
                        pe = struct.unpack_from("<I", linked, 60)[0]
                        self.assertEqual(linked[pe : pe + 6], b"PE\0\0" + data[:2])
                        self.assertEqual(struct.unpack_from("<H", linked, pe + 24)[0], 0x20B)
                        self.assertEqual(struct.unpack_from("<H", linked, pe + 24 + 68)[0], 10)
                    else:
                        self.assertEqual(linked[7], data[7])
                    code = machine_text(linked, fmt)
                    self.assertIn(im.data, code)
                    if CPU:
                        # Caller first in this two-object link. Executing it also tests
                        # the toolchain's resolution of the external Sweat symbol.
                        linked_image = SimpleNamespace(data=code, isa=im.isa, target=im.target)
                        sample = b"\x1e\x01"
                        self.assertEqual(CPU(linked_image, 0, 0, sample), (600, sample))

    @unittest.skipUnless(sys.platform == "darwin", "requires Apple ld")
    def test_macho_dylibs(self):
        self.link("mach-o", "/usr/bin/ld")

    def test_elf_links(self):
        self.link("elf", "ld.lld")

    def test_coff_efi_subsystem(self):
        self.link("coff", "lld-link")

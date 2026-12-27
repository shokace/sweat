"""Build blank executable slots. Use 'canvas' or 'console' to build only one kind."""

import hashlib
import json
import tempfile
from pathlib import Path

from build_hosts import dest, run, tool
from sweatkit.hardware import probe
from sweatkit.model import TARGETS
from sweatkit.modules import SIZES


def linux_desktop(path, cc, cpu):
    # Cross-link from any host without copying a target sysroot. The temporary
    # DSO supplies only the ELF import names. Only glibc's real functions are
    # called at runtime, and only the interactive path loads Xlib.
    symbols = path / "imports.S"
    symbols.write_text(
        ".text\n"
        + "".join(
            f".globl {name}\n.type {name}, %function\n{name}:\n"
            for name in ("dlopen", "dlsym", "dlclose", "clock_gettime", "nanosleep")
        )
    )
    imports = path / "imports.o"
    libc = path / "libc.so.6"
    run(*cc, "-c", symbols, "-o", imports)
    run(tool("ld.lld"), "-shared", "-soname", libc.name, imports, "-o", libc)
    loader = "/lib/ld-linux-aarch64.so.1" if cpu == "arm64" else "/lib64/ld-linux-x86-64.so.2"
    return ["-dynamic-linker", loader, "-z", "now", libc]


def windows_imports(path, cpu, canvas):
    libraries = {"kernel32": Path("host/kernel32.def")}
    if canvas:
        for dll, names in {
            "kernel32": "GetStdHandle ReadFile WriteFile GetCommandLineA ExitProcess "
            "GetModuleHandleW MultiByteToWideChar Sleep GetTickCount64",
            "user32": "RegisterClassW CreateWindowExW DefWindowProcW DestroyWindow "
            "AdjustWindowRect PeekMessageW TranslateMessage DispatchMessageW GetDC ReleaseDC "
            "LoadCursorW",
            "gdi32": "StretchDIBits",
        }.items():
            spec = path / (dll + ".def")
            spec.write_text(f"LIBRARY {dll}.dll\nEXPORTS\n" + "\n".join(names.split()) + "\n")
            libraries[dll] = spec
    for dll, spec in libraries.items():
        lib = path / (dll + ".lib")
        run(
            tool("llvm-dlltool"),
            "-m",
            "arm64" if cpu == "arm64" else "i386:x86-64",
            "-d",
            spec,
            "-l",
            lib,
        )
        yield lib


def build(target, slot, canvas=False):
    osname, cpu = target.split("-")
    arch = "aarch64" if cpu == "arm64" else cpu
    text, data = SIZES[slot]
    flags = [
        "-O3",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-fno-ident",
        f"-DHOST_ID={TARGETS.index(target) + 1}",
        f"-DTEXT_SIZE={text}",
        f"-DMAP_SIZE={data}",
    ]
    if canvas:
        flags.append("-DSWT_NATIVE_CANVAS")
    with tempfile.TemporaryDirectory(dir=dest) as d:
        path = Path(d)
        out = path / "host"
        asm = path / "slot.o"
        if osname == "macos":
            cc = ["/usr/bin/clang", *flags, "-arch", cpu, "-mmacosx-version-min=12.0"]
            run(*cc, "-c", "host/native.S", "-o", asm)
            run(
                *cc,
                "-x",
                "objective-c",
                "-fobjc-arc",
                "host/native.c",
                "-x",
                "none",
                asm,
                "-framework",
                "AppKit",
                *(["-framework", "QuartzCore", "-framework", "Metal"] if canvas else []),
                "-o",
                out,
            )
            run(
                "/usr/bin/codesign",
                "--force",
                "-s",
                "-",
                "-i",
                "org.sweat.native",
                "--timestamp=none",
                out,
            )
        else:
            triple = arch + ("-linux-gnu" if osname == "linux" else "-pc-windows-msvc")
            cc = [
                tool("clang"),
                "--target=" + triple,
                *flags,
                "-ffreestanding",
                "-fno-stack-protector",
            ]
            obj = path / "host.o"
            run(*cc, "-c", "host/native.c", "-o", obj)
            run(*cc, "-c", "host/native.S", "-o", asm)
            if osname == "linux":
                libs = linux_desktop(path, cc, cpu) if canvas else ["-static"]
                run(tool("ld.lld"), *libs, "-s", obj, asm, "-o", out)
            else:
                run(
                    tool("lld-link"),
                    "/timestamp:0",
                    "/nodefaultlib",
                    "/subsystem:console",
                    "/entry:mainCRTStartup",
                    obj,
                    asm,
                    *windows_imports(path, cpu, canvas),
                    "/out:" + str(out),
                )
        raw = out.read_bytes()
        for magic, n in [(b"SWT5:TEXT:SLOT!!", text), (b"SWT5:MODULES:v1!", data)]:
            if raw.count(magic) != 1 or not raw[raw.index(magic) :].startswith(
                magic.ljust(n, b"\0")
            ):
                raise ValueError(f"unusable slot {magic}")
        name = f"{target}-{slot}" + ("-canvas" if canvas else "")
        folder = dest / "native"
        folder.mkdir(exist_ok=True)
        out.replace(folder / name)
        print(name, len(raw), flush=True)
        return name, hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    import sys

    hw = probe()
    targets = sys.argv[1:]
    kinds = (False, True)
    if targets and targets[0] in ("canvas", "console"):
        kinds = (targets.pop(0) == "canvas",)
    targets = targets or [hw["target"]]
    if targets == ["all"]:
        targets = TARGETS if hw["target"].startswith("macos") else TARGETS[2:]
    manifest = dest / "native" / "manifest.json"
    known = json.loads(manifest.read_text()) if manifest.is_file() else {}
    for target in targets:
        if target not in TARGETS:
            raise SystemExit("unknown target")
        for canvas in kinds:
            for slot in range(len(SIZES)):
                name, checksum = build(target, slot, canvas)
                known[name] = checksum
    manifest.write_text(json.dumps(known, indent=2, sort_keys=True) + "\n")

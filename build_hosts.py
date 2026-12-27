"""Build environment adapters once. Application authoring never invokes this."""

import argparse
import hashlib
import json
import shutil
import subprocess as sp
import tempfile
from pathlib import Path

from sweatkit.hardware import probe
from sweatkit.model import CAPACITY, MAGIC, TARGETS

root = Path(__file__).resolve().parent
dest = root / "packs"
dest.mkdir(exist_ok=True)
parser = argparse.ArgumentParser()
parser.add_argument("targets", nargs="*")
args = parser.parse_args()


def tool(name):
    path = shutil.which(name)
    if path:
        return path
    for d in (
        "/opt/local/libexec/llvm-17/bin",
        "/opt/homebrew/opt/llvm/bin",
        "/usr/lib/llvm-18/bin",
    ):
        if (Path(d) / name).exists():
            return str(Path(d) / name)
    raise SystemExit(f"Missing {name}. Install LLVM with LLD or build just the local target.")


def run(*args):
    sp.run(list(map(str, args)), check=True, cwd=root)


def build(target):
    osname, cpu = target.split("-")
    arch = "aarch64" if cpu == "arm64" else cpu
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        out = Path(tmp) / "host"
        flags = [
            "-O3",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fno-ident",
            f"-DHOST_ID={TARGETS.index(target) + 1}",
        ]
        src = "host/standalone.c"
        if osname == "macos":
            run(
                "/usr/bin/clang",
                *flags,
                "-x",
                "objective-c",
                "-fobjc-arc",
                "-arch",
                cpu,
                "-mmacosx-version-min=12.0",
                src,
                "-framework",
                "AppKit",
                "-framework",
                "QuartzCore",
                "-framework",
                "Metal",
                "-o",
                out,
            )
            run(
                "/usr/bin/codesign",
                "--force",
                "-s",
                "-",
                "-i",
                "org.sweat.host",
                "--timestamp=none",
                out,
            )
        else:
            obj = Path(tmp) / "host.o"
            triple = arch + ("-linux-gnu" if osname == "linux" else "-pc-windows-msvc")
            run(
                tool("clang"),
                "--target=" + triple,
                *flags,
                "-ffreestanding",
                "-fno-stack-protector",
                "-c",
                src,
                "-o",
                obj,
            )
            if osname == "linux":
                run(tool("ld.lld"), "-static", "-s", obj, "-o", out)
            else:
                lib = Path(tmp) / "kernel32.lib"
                run(
                    tool("llvm-dlltool"),
                    "-m",
                    "arm64" if cpu == "arm64" else "i386:x86-64",
                    "-d",
                    "host/kernel32.def",
                    "-l",
                    lib,
                )
                run(
                    tool("lld-link"),
                    "/timestamp:0",
                    "/nodefaultlib",
                    "/subsystem:console",
                    "/entry:mainCRTStartup",
                    obj,
                    lib,
                    "/out:" + str(out),
                )
        blob = out.read_bytes()
        if blob.count(MAGIC) != 1 or any(
            blob[blob.index(MAGIC) + 17 : blob.index(MAGIC) + CAPACITY]
        ):
            raise RuntimeError("missing or ambiguous page")
        out.replace(dest / target)
        print(target, len(blob), flush=True)


if __name__ == "__main__":
    hw = probe()
    native = hw["target"].split("-")[0]
    targets = args.targets or [hw["target"]]
    if targets == ["all"]:
        targets = list(TARGETS if native == "macos" else TARGETS[2:])
    old = dest / "manifest.json"
    hashes = json.loads(old.read_text()) if old.is_file() else {}
    for t in TARGETS:
        if t not in targets and (dest / t).exists():
            blob = (dest / t).read_bytes()
            if hashlib.sha256(blob).hexdigest() != hashes.get(t):
                raise SystemExit(f"Unexpected existing host {t}. Rebuild it explicitly.")
    for target in targets:
        if target not in TARGETS:
            raise SystemExit(f"unknown target {target}")
        build(target)
    manifest = {
        k: hashlib.sha256((dest / k).read_bytes()).hexdigest()
        for k in TARGETS
        if (dest / k).is_file()
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

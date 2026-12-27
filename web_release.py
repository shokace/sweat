"""Assemble the public, binary-only kit from an explicitly trusted Sweat checkout."""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sweatkit.distribution import DATA, LICENSES, PYTHON, SKILL, packs, relative
from sweatkit.modules import VERSION
from sweatkit.updates import SCHEMA, manifest

source = Path(__file__).resolve().parent

VERSIONS = {"39", "310", "311", "312", "313", "314"}


def compile_one(python):
    executable = shutil.which(python)
    if not executable:
        raise SystemExit(f"Cannot find {python}")
    # Older CPython versions serialize some constants in hash order. A fixed
    # build seed makes a second build with identical inputs byte-for-byte equal.
    # -I also discards the seed, so use a fresh cwd and disable site imports.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    env["PYTHONHASHSEED"] = "0"
    with tempfile.TemporaryDirectory() as tmp:
        # Path components interned by pathlib affect how older CPython
        # versions serialize matching constants. Use the same relative
        # layout for every checkout, including the project directory.
        project = Path(tmp) / "sweat"
        (project / "sweatkit").mkdir(parents=True)
        for file in PYTHON:
            shutil.copyfile(relative(file), project / file)
        version = subprocess.check_output(
            [
                str(Path(executable).absolute()),
                "-sS",
                "-c",
                """
import sys,py_compile
from pathlib import Path
if sys.implementation.name!="cpython":
    raise SystemExit("Use CPython to build the kit")
for i,name in enumerate(sys.argv[3:]):
    py_compile.compile(str(Path(sys.argv[1])/name),str(Path(sys.argv[2])/str(i)),name,
        doraise=True,optimize=0,invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
print("%d%d"%sys.version_info[:2])
""",
                "./sweat",
                ".",
                *PYTHON,
            ],
            cwd=tmp,
            env=env,
            text=True,
        ).strip()
        if version not in VERSIONS:
            raise SystemExit(f"Unsupported interpreter cp{version}")
        prefix = "cp" + version + "/"
        blobs = {
            prefix + (name + "c" if name.endswith(".py") else name + ".pyc"): (
                Path(tmp) / str(i)
            ).read_bytes()
            for i, name in enumerate(PYTHON)
        }
        for path in DATA:
            blobs[prefix + path] = relative(path).read_bytes()
        return blobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("python", nargs=6, help="One CPython per minor version, 3.9 through 3.14")
    args = parser.parse_args()
    dest = args.output.resolve()
    downloads = dest / "downloads"
    for f in PYTHON:
        relative(f)
    _, hosts = packs(require_all=True)
    blobs = {name: relative(name).read_bytes() for name in [*hosts, *SKILL, *LICENSES]}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for addition in pool.map(compile_one, args.python):
            if set(addition) & set(blobs):
                raise SystemExit("Repeated interpreter version")
            blobs.update(addition)
    if len(blobs) != 6 * (len(PYTHON) + len(DATA)) + len(SKILL) + len(hosts) + len(LICENSES):
        raise SystemExit("Unexpected release inventory")
    if any(
        str(source).encode() in value or str(Path.home()).encode() in value
        for value in blobs.values()
    ):
        raise SystemExit("Private path in release input")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for path, data in sorted(blobs.items()):
            archive.writestr(
                zipfile.ZipInfo(path),
                data,
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )
    data = stream.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    filename = "sweat-" + sha[:16] + ".zip"
    release = manifest(
        {
            "schema": SCHEMA,
            "version": VERSION,
            "size": len(data),
            "sha256": sha,
            "archive": filename,
        }
    )
    template = relative("sweatkit/updates.py").read_text(encoding="utf-8")
    if template.count("BOOT = None") != 1:
        raise SystemExit("Malformed installer template")
    installer = template.replace("BOOT = None", "BOOT = " + repr(release)).encode()
    downloads.mkdir(parents=True, exist_ok=True)
    pinned = downloads / f"install-{VERSION}.py"
    if pinned.exists() and pinned.read_bytes() != installer:
        raise SystemExit("This version already has a different installer. Increment VERSION.")
    pinned.write_bytes(installer)
    (downloads / filename).write_bytes(data)
    (dest / "install.py").write_bytes(installer)
    (downloads / "checksums.txt").write_bytes((sha + "  " + filename + "\n").encode())
    (downloads / "installer.sha256").write_bytes(
        (hashlib.sha256(installer).hexdigest() + "  install.py\n").encode()
    )
    for path in LICENSES:
        (downloads / (path + ".txt")).write_bytes(blobs[path])
    (downloads / "latest.json").write_bytes(
        (json.dumps(release, sort_keys=True, indent=2) + "\n").encode()
    )
    print("Sweat", VERSION, filename, len(data), "bytes", sha)


if __name__ == "__main__":
    main()

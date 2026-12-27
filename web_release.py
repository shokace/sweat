"""Zip the exact editor, skill and startup files. No translators or application input."""

import argparse
import hashlib
import io
import json
import zipfile
from pathlib import Path

from sweatkit import VERSION
from sweatkit.distribution import DATA, LICENSES, PYTHON, SKILL, packs, relative
from sweatkit.updates import SCHEMA, manifest

source = Path(__file__).resolve().parent


def files():
    _, hosts = packs()
    inputs = [*PYTHON, *DATA, *SKILL, *LICENSES]
    blobs = {name: relative(name).read_bytes() for name in inputs}
    for host in hosts:
        blobs["packs/" + Path(host).name] = relative(host).read_bytes()
    if len(blobs) != len(inputs) + len(hosts):
        raise SystemExit("Unexpected release inventory")
    if any(
        str(source).encode() in value or str(Path.home()).encode() in value
        for value in blobs.values()
    ):
        raise SystemExit("Private path in release input")
    return blobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    dest = args.output.resolve()
    downloads = dest / "downloads"
    blobs = files()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for path, data in sorted(blobs.items()):
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = (0o100755 if path == "sweat" else 0o100644) << 16
            archive.writestr(
                info,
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
        raise SystemExit(
            "This version already has a different installer. Increment VERSION."
        )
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

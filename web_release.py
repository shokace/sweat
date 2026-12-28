"""Zip the exact editor, skill and startup files. No translators or application input."""

import argparse
import hashlib
import io
import json
import re
import tempfile
import zipfile
from pathlib import Path

from tearskit import VERSION
from tearskit.distribution import DATA, LICENSES, PYTHON, SKILL, packs, relative
from tearskit.updates import SCHEMA, manifest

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


def recorded(path, release, installer, title=None, changes=None):
    """Add a release once. Existing versions must reproduce both original pins."""
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise SystemExit("Duplicate release field")
        return value

    def order(tag):
        if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
            raise SystemExit("Invalid release version")
        return tuple(map(int, tag.split(".")))

    tag = release["version"]
    pins = dict(installer=hashlib.sha256(installer).hexdigest(), archive=release["sha256"])
    history = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if not isinstance(history, dict) or not history:
        raise SystemExit("Missing release history")
    if tag in history:
        row = history[tag]
        if any(row.get(k) != v for k, v in pins.items()):
            raise SystemExit("Published version has different pins. Increment VERSION.")
        if (title and title != row["title"]) or (changes and changes != row["changes"]):
            raise SystemExit("Release notes already recorded")
        return None
    if order(tag) <= max(map(order, history)):
        raise SystemExit("Refusing to downgrade the release history")
    if not (title and changes and all(t and t.isprintable() and t.strip() == t
                                      for t in (title, *changes))):
        raise SystemExit("Use --title and at least one --change for the new release")
    history[tag] = dict(title=title, changes=changes, **pins)
    return (json.dumps(history, indent=2, ensure_ascii=False) + "\n").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--record", action="store_true", help="record this version and both package hashes")
    parser.add_argument("--title", help="short release headline")
    parser.add_argument("--change", action="append", help="one change to display, repeat for more")
    args = parser.parse_args()
    if (args.title or args.change) and not args.record:
        parser.error("--title and --change require --record")
    dest = args.output.resolve()
    downloads = dest / "downloads"
    blobs = files()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for path, data in sorted(blobs.items()):
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = (0o100755 if path == "tears" else 0o100644) << 16
            # Use stored members so pins reproduce across Python and zlib versions.
            archive.writestr(info, data, compress_type=zipfile.ZIP_STORED)
    data = stream.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    filename = "tears-" + sha[:16] + ".zip"
    release = manifest(
        {
            "schema": SCHEMA,
            "version": VERSION,
            "size": len(data),
            "sha256": sha,
            "archive": filename,
        }
    )
    template = relative("tearskit/updates.py").read_text(encoding="utf-8")
    if template.count("BOOT = None") != 1:
        raise SystemExit("Malformed installer template")
    installer = template.replace("BOOT = None", "BOOT = " + repr(release)).encode()
    history = source / "releases.json"
    entry = recorded(history, release, installer, args.title, args.change) if args.record else None
    downloads.mkdir(parents=True, exist_ok=True)
    pinned = downloads / f"install-{VERSION}.py"
    if pinned.exists() and pinned.read_bytes() != installer:
        raise SystemExit(
            "This version already has a different installer. Increment VERSION."
        )
    archive_file = downloads / filename
    if archive_file.exists() and archive_file.read_bytes() != data:
        raise SystemExit("Conflicting archive at the content-addressed destination")
    pinned.write_bytes(installer)
    archive_file.write_bytes(data)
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
    if entry is not None:
        with tempfile.TemporaryDirectory(dir=source) as tmp:
            candidate = Path(tmp) / "releases.json"
            candidate.write_bytes(entry)
            candidate.replace(history)
    print("Tears", VERSION, filename, len(data), "bytes", sha)


if __name__ == "__main__":
    main()

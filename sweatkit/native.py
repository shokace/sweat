"""SWT5 image layout, exact verification, atomic publication and external snapshots."""

import json
import os
import struct
import subprocess as sp
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import history
from .images import PACKS, digest, locked, readfile
from .machine import Image
from .modules import (
    DEVICES,
    HEADER,
    MAGIC,
    PLATFORMS,
    SIZES,
    SLOT,
    TARGETS,
    Index,
    Program,
    check,
)

NATIVE_PACKS = PACKS / "native"
PORTABLE = "portable"


@dataclass
class Carrier:
    raw: bytes
    index: Index
    target: str
    directory: int
    doc: int
    image: object

    @property
    def p(self):
        return self.index.p

    @property
    def artifact(self):
        return digest(self.raw)

    @property
    def revision(self):
        return self.p.revision()

    def text_offset(self):
        if self.target == PORTABLE:
            return None
        if self.target in DEVICES:
            start = self.doc + len(self.p.encode())
            return start if self.raw[start:] == self.image.data else None
        _, size = slot_for(self.image)
        try:
            _, text, table = template(self.target, size, bool(self.index.canvas))
        except (ValueError, OSError):
            return None
        return (
            text
            if table == self.directory
            and self.raw[text : text + len(self.image.data)] == self.image.data
            else None
        )


def extract(raw):
    pos = raw.find(MAGIC)
    check(pos >= 0 and pos + HEADER.size <= len(raw), "missing SWT5 directory")
    _, target, ncode, ndoc, ndesc, checksum = HEADER.unpack_from(raw, pos)
    variant, target = divmod(target, 256)
    check(target <= len(PLATFORMS) and (target or variant == 0), "unknown native target")
    name = PLATFORMS[target - 1] if target else PORTABLE
    start = pos + HEADER.size
    end = start + ndesc + ndoc
    check(end <= len(raw), "truncated directory")
    if target:
        hashed = raw[pos + 16 : pos + 32] + raw[start:end]
    else:
        check(pos == 0 and ncode == ndesc == 0 and end == len(raw), "invalid portable envelope")
        hashed = raw[start:end]
    check(digest(hashed) == checksum.hex(), "module checksum mismatch")
    p = Program.decode(raw[start + ndesc : end])
    index = Index(p)
    image = Image(index, name, variant) if target else None
    if target:
        check(
            index.descriptor() == raw[start : start + ndesc] and ncode == len(image.data),
            "inconsistent image descriptors",
        )
    return Carrier(raw, index, name, pos, start + ndesc, image)


def template(target, size, canvas=False):
    check(target in TARGETS and size in range(len(SIZES)), "invalid host")
    key = f"{target}-{size}" + ("-canvas" if canvas else "")
    manifest = NATIVE_PACKS / "manifest.json"
    check(manifest.is_file(), "install the native packs or run build_native.py")
    hashes = json.loads(manifest.read_text())
    check(key in hashes, "native pack unavailable for " + key)
    raw = readfile(NATIVE_PACKS / key)
    check(
        digest(raw) == hashes[key] and raw.count(SLOT) == raw.count(MAGIC) == 1,
        "untrusted native pack",
    )
    text, table = raw.index(SLOT), raw.index(MAGIC)
    codecap, mapcap = SIZES[size]
    check(
        raw.startswith(SLOT.ljust(codecap, b"\0"), text)
        and raw.startswith(MAGIC.ljust(mapcap, b"\0"), table),
        "unexpected contents of native slots",
    )
    check(text + codecap <= table or table + mapcap <= text, "overlapping slots")
    return raw, text, table


def slot_for(image):
    need = HEADER.size + len(image.index.descriptor()) + len(image.index.p.encode())
    for i, (textsize, mapsize) in enumerate(SIZES):
        if need <= mapsize and len(image.data) <= textsize:
            return (textsize, mapsize), i
    raise ValueError("desktop slots full; split modules or export a freestanding object")


def assemble(index, target, variant=0):
    if target == PORTABLE:
        return index.p.portable(), None
    image = Image(index, target, variant)
    desc = index.descriptor()
    doc = index.p.encode()
    args = PLATFORMS.index(target) + 1 + 256 * variant, len(image.data), len(doc), len(desc)
    checksum = bytes.fromhex(digest(struct.pack("<4I", *args) + desc + doc))
    page = HEADER.pack(MAGIC, *args, checksum) + desc + doc
    if target in DEVICES:
        return page + image.data, image
    _, size = slot_for(image)
    blank, text, table = template(target, size, bool(index.canvas))
    blob = bytearray(blank)
    blob[text : text + max(16, len(image.data))] = image.data.ljust(16, b"\0")
    blob[table : table + len(page)] = page
    return bytes(blob), image


def selection(index, target, hw):
    if target != hw["target"] or not any(v.op == "sum8" for v in index.p.items):
        return 0
    from .tuning import cached

    choice = cached(hw, index.p.project) or cached(hw)
    return choice["selected"] if choice else 0


def plan(index, target, hw, variant=None):
    if variant is None:
        variant = selection(index, target, hw)
    local = target == hw["target"]
    im = None if target == PORTABLE else Image(index, target, variant)
    slot = slot_for(im)[1] if target in TARGETS else None
    suffix = "-canvas" if index.canvas else ""
    installed = slot is None or (NATIVE_PACKS / f"{target}-{slot}{suffix}").is_file()
    signing = not target.startswith("macos-") or sys.platform == "darwin"
    ram = (8 << 20) + len(index.p.encode()) + (len(im.data) if im else 0)
    if local:
        check(ram <= hw["ram_budget_bytes"], "native buffers exceed the current RAM budget")
    return dict(
        target=target,
        local=local,
        pack_present=installed,
        signing_available=signing,
        representation="executable"
        if target in TARGETS
        else "portable"
        if target == PORTABLE
        else "freestanding",
        native_bytes=len(im.data) if im else 0,
        records=len(index.p.items),
        bits=index.p.bits,
        memory_span=index.span,
        estimated_buffers=ram,
        slot=slot,
        presentation=("native canvas" if target in TARGETS else "caller-provided canvas")
        if index.canvas
        else ("AppKit" if target.startswith("macos-") else "editor panel")
        if index.controls
        else "console",
        opaque=index.opaque,
        absolute_mmio=index.physical,
        variant=variant,
    )


def stage(path, index, target, variant=0):
    raw, image = assemble(index, target, variant)
    path.write_bytes(raw)
    if target in TARGETS:
        path.chmod(0o700)
    else:
        path.chmod(0o600)
    if target.startswith("macos-"):
        check(sys.platform == "darwin", "use a Mac to sign macOS executables")
        sp.run(
            [
                "/usr/bin/codesign",
                "--force",
                "-s",
                "-",
                "--timestamp=none",
                "-i",
                "org.sweat.modules",
                path,
            ],
            timeout=45,
            capture_output=True,
            check=True,
        )
    data = path.read_bytes()
    check(extract(data).p == index.p, "unexpected stage contents")
    return data


def verified(c):
    variant = c.image.variant if c.image else 0
    if c.target.startswith("macos-"):
        with tempfile.TemporaryDirectory() as d:
            raw = stage(Path(d) / "checked.swt", c.index, c.target, variant)
    else:
        raw = assemble(c.index, c.target, variant)[0]
    check(
        raw == c.raw, "machine image differs from the trusted reconstruction; adapt to a fresh path"
    )
    return dict(
        verified=True,
        revision=c.revision,
        artifact=c.artifact,
        scope="exact reconstruction from portable records",
        opaque=c.index.opaque,
        target=c.target,
    )


def record(path, p, prev=None, source=None, checkpoint=False, merged=None):
    if history.mode() == "off":
        check(not checkpoint, "checkpoint requires history")
        return
    project = p.project.hex()
    with history.open_store(write=True) as db:
        head = prev or p
        event = db.tip(project, source or path, head.revision())
        if event is None or checkpoint:
            event = db.append(project, "raw", head.portable(), cut=checkpoint)
        else:
            check(
                db.read(head.revision()) == ("raw", head.portable()), "incorrect history snapshot"
            )
        if head != p:
            event = db.append(project, "raw", p.portable(), event, merged)
        db.point(project, path, event)


def timeline(path, p):
    if history.mode() == "off":
        return []
    with history.open_store() as db:
        if not db:
            return []
        name = p.project.hex()
        return list(db.timeline(name, db.tip(name, path, p.revision())))


def previous(path, p, rev):
    check(
        any(e["revision"] == rev for e in timeline(path, p)), "revision absent from this timeline"
    )
    with history.open_store() as db:
        kind, raw = db.read(rev)
        c = extract(raw)
        check(
            kind == "raw" and c.target == PORTABLE and c.p.project == p.project,
            "wrong project snapshot",
        )
        return c.p


def publish(
    path,
    p,
    target,
    hw,
    old=None,
    source=None,
    checkpoint=False,
    merged=None,
    variant=None,
    guard=None,
):
    index = Index(p)
    settings = plan(index, target, hw, variant)
    path = Path(path)
    check(
        path.name.lower().endswith(".swt")
        or (target.startswith("windows-") and path.name.lower().endswith(".swt.exe")),
        "expected .swt or Windows .swt.exe",
    )
    check(not path.is_symlink(), "refusing symlink output")
    with locked(path):
        if old is not None:
            check(
                old.target == target and old.p.project == p.project,
                "use a new path when changing targets",
            )
            check(readfile(path) == old.raw, "file changed during edit")
        else:
            check(not path.exists(), "destination exists")
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            work = Path(tmp) / "stage.swt"
            blob = stage(work, index, target, settings["variant"])
            with work.open("rb+") as f:
                os.fsync(f.fileno())
            if old is not None:
                check(readfile(path) == old.raw, "file changed during publication")
            if guard:
                guard()
            record(path, p, old.p if old else None, source, checkpoint, merged)
            if old is None:
                os.link(work, path)
            else:
                os.replace(work, path)
    return dict(
        file=str(path),
        format="SWT5",
        project=p.project.hex(),
        revision=p.revision(),
        artifact=digest(blob),
        bytes=len(blob),
        history=history.mode(),
        **settings,
    )

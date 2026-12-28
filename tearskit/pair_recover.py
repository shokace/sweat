"""Preview and publish a lost map. Only the new map is ever written."""

from dataclasses import dataclass
from pathlib import Path

from . import pair, pair_format as fmt, pair_host, pair_image, pair_io as io
from . import recover_host, recover_image, recover_record
from .pair_format import require
from .recover_file import Source, sibling


def _layout(data):
    """Inspect the declared container, without enumerating native symbols."""
    from . import recover_elf, recover_macho, recover_nsis, recover_pe, recover_wasm

    identity, readonly = {}, []
    if data.startswith(b"\x7fELF"):
        layout = recover_elf.describe(data, layout_only=True, readonly=readonly, identity=identity)
    elif data.startswith(b"MZ"):
        layout = recover_pe.describe(data, layout_only=True, identity=identity)
        if layout:
            end = max(r["offset"] + r["size"] for r in layout["ranges"])
            if recover_nsis.describe(data, end, layout_only=True):
                identity["overlay"] = "NSIS"
    elif data.startswith(b"\0asm"):
        layout = recover_wasm.describe(data)
    elif data.startswith(b"#!") and data.find(b"\n", 0, 4096) > 1:
        layout = dict(format="Script", architecture=None, entry=None, ranges=[])
    else:
        layout = recover_macho.describe(data, layout_only=True, identity=identity)
    if layout is None:
        return None, []
    identity.update(file_format=layout["format"], architecture=layout["architecture"],
                    entry_file_offset=layout["entry"], scope="structure")
    sections = []
    if layout["format"] == "ELF":
        sections = [(".rodata", lo, hi) for lo, hi in readonly]
    elif layout["format"] == "PE":
        sections = [(row["name"], row["offset"], row["offset"] + row["size"])
                    for row in layout["ranges"] if row["note"].startswith("PE section ")]
    return identity, sections


def identify(source, items=()):
    """Report validated header facts separately from possible UI evidence."""
    from . import recover_ui
    from .recover_file import ScanLimit

    scope = "opaque"
    try:
        with source.metadata() as window:
            identity, sections = _layout(window)
    except ScanLimit:
        identity, sections, scope = None, [], "limited"
    if not identity:
        identity = dict(file_format="Unknown", architecture=None, entry_file_offset=None, scope=scope)
    evidence = recover_ui.markers(source)
    qt = any(row["family"] == "Qt" for row in evidence)
    for item in items:
        for name, low, high in sections:
            if low <= item["offset"] and item["offset"] + item["size"] <= high:
                item["section"] = name
                break
        item["hints"] = recover_ui.hints(item["context"], item.get("section"), qt=qt)
    source.check()
    return dict(identity, binary=source.path.name, binary_sha256=source.digest, binary_bytes=source.size,
                offset_scope="file", ui_markers=evidence, executed=False)


def text_page(source, text, *, encoding="auto", start=0, limit=12):
    """Find literal spans before building a map. UI clues never authorize an edit."""
    from . import mcp_stdio, recover_text

    page = recover_text.locate(source, text, encoding=encoding, start=start, limit=limit,
                               guard=source.guard)
    result = dict(page, **identify(source, page["items"]))
    # The layout, evidence and hints share the same page budget. Resume
    # at the first omitted file offset, including any alternative encodings.
    while len(result["items"]) > 1 and len(mcp_stdio._compact(result).encode()) > recover_text.MAX_BYTES:
        cursor = result["items"].pop()["offset"]
        result.update(next=cursor, scanned_to=cursor, complete=False)
    return result


def search_text(binary, text=None, *, encoding="auto", start=0, limit=12, guard=None, cache=None):
    from . import recover_text

    binary = Path(binary)
    require(not binary.name.lower().endswith(io.MAP_SUFFIXES), "select a binary, not its map")
    if text is not None:
        recover_text.validate(text, encoding, start, limit)
    source = Source(binary, guard, cache=cache)
    if text is None:
        return identify(source)
    return text_page(source, text, encoding=encoding, start=start, limit=limit)


def _native(source, spec, offset, length):
    # Derive a replacement identity without claiming lineage from a lost map.
    fields = dict(spec)
    if "project" not in fields:
        # Keep the original v1 prefix so an identical recovery retains its ID.
        fields["project"] = fmt.sha(
            b"Sweat recovery v1\0" + source.path.name.encode() + b"\0"
            + fields["target"].encode() + b"\0" + bytes.fromhex(source.digest)
        )[:32]
    normalized = fmt.normalize(fields, length)
    if normalized["kind"] == "image":
        address = pair_image.layout(normalized, source.data)[0]
    elif normalized["kind"] == "bare":
        address = normalized["load_address"]
    else:
        address = pair_host.layout(normalized, length)[3]
    sidecar = fmt.encode(normalized, source.size, offset, length, address, source.digest)
    return pair.parse(source.data, sidecar)


def _identify(source, target, load_address):
    if target is not None or load_address is not None:
        require(
            target in fmt.DEVICES and type(load_address) is int
            and source.path.suffix == ".bin" and 0 < source.size <= fmt.MAX_CODE,
            "bare recovery needs a .bin file of 1..8388608 bytes, a device target and a load address",
        )
        fields = dict(target=target, kind="bare", load_address=load_address,
                      ranges=[dict(name="image", kind="code", offset=0, size=source.size)])
        return _native(source, fields, 0, source.size), "bare"
    if source.size <= fmt.MAX_CODE:
        for reader, method in ((recover_image, "image"), (recover_host, "host")):
            match = reader.recognize(source.data)
            if match is not None:
                if method == "image" and "project" in match[0]:
                    method = "bundled-example"
                return _native(source, *match), method
    return None, "observed"


def _restore(source, backup, cache=None):
    path = io._leaf(backup)
    initial = path.lstat()
    raw = io.read(path, fmt.MAX_MAP)
    if raw.startswith(recover_record.MAGIC):
        values = recover_record.decode(raw, cache=cache)
        require(source.size == values["size"] and source.digest == values["sha256"],
                "backup belongs to a different file")
        restored = recover_record.Record(source, raw, values)
    else:
        require(source.size <= fmt.MAX_CODE, "file too large for an SWT6 backup")
        restored = pair.parse(source.data, raw)

    def check():
        require(io._revision(path.lstat()) == io._revision(initial)
                and io.read(path, fmt.MAX_MAP) == raw, "backup changed")

    check()
    return restored, check


@dataclass(frozen=True)
class Proposal:
    path: Path
    source: Source
    mapped: object
    method: str
    backup_check: object = None

    @property
    def artifact(self):
        return self.mapped.artifact

    @property
    def binary_sha256(self):
        return self.source.digest

    def report(self):
        p = self.mapped
        info = p.info()
        return dict(
            info, binary=self.source.path.name, map=self.path.name,
            method=self.method, executed=False, changed_bytes=0,
            editable_bytes=isinstance(p, pair.Pair),
            metadata={
                "backup": "Supplied matching map. Verify its origin separately.",
                "bundled-example": "Exact bundled Probe bytes. Its bundled map may differ from a previous map.",
                "observed": "Observed structure. Add labels with map or edit a new copy with patch_copy.",
                "bare": "Device and load address supplied by the caller. Original labels and checks unknown.",
                "host": "Pinned startup layout. Original project, labels, checks and requirements unknown.",
                "image": "Whole-image layout. Original project, labels, checks and requirements unknown.",
            }[self.method],
            sample=[{k: row[k] for k in ("name", "kind", "offset", "size") if k in row}
                    for row in p.spec["ranges"][:8]],
        )

    def save(self, binary_sha256, reviewed):
        require(binary_sha256 == self.source.digest, "supply the reviewed binary SHA-256")
        require(reviewed == self.mapped.artifact, "supply the reviewed recovery preview SHA-256")
        def guard():
            if self.backup_check:
                self.backup_check()
            self.source.recheck()

        io.publish_map(self.path, self.mapped.sidecar, guard)


def preview(binary, binary_sha256=None, *, target=None, load_address=None,
            backup=None, destination=None, guard=None, cache=None, extension=io.MAP_SUFFIX):
    binary = Path(binary)
    require(not binary.name.lower().endswith(io.MAP_SUFFIXES), "select the surviving binary")
    if destination is not None:
        extension = io._leaf(destination).suffix
    path, suffix = sibling(binary, extension=extension)
    io.check_map_slot(path)
    require(not io._exists(path), "map already exists, recovery never replaces a map")
    source = Source(binary, guard, cache=cache)
    require(binary_sha256 is None or binary_sha256 == source.digest,
            "binary SHA-256 changed since review")
    backup_check = None
    if backup is not None:
        require(target is None and load_address is None, "a backup already specifies its layout")
        mapped, backup_check = _restore(source, backup, cache)
        method = "backup"
    else:
        mapped, method = _identify(source, target, load_address)
    if isinstance(mapped, pair.Pair):
        spec = mapped.spec
        ext = ".bin" if spec["kind"] == "bare" else ".exe" if spec["target"].startswith("windows-") else ""
        if str(binary.name).endswith(ext):
            path, suffix = sibling(binary, ext, extension=extension)
        elif method == "backup":
            raise ValueError("use the original binary suffix for this backup")
        else:
            # A renamed foreign-platform file can still receive observations.
            mapped, method = None, "observed"
    if mapped is None:
        mapped = recover_record.create(source, suffix, cache=cache)
    if isinstance(mapped, recover_record.Record):
        require(mapped._facts["suffix"] == suffix, "use the original file suffix for this backup")
    if destination is not None:
        require(path == destination, "file must name the binary's sibling map")
    source.check()
    io.check_map_slot(path)
    require(not io._exists(path), "map already exists, recovery never replaces a map")
    return Proposal(path, source, mapped, method, backup_check)


def execute(args):
    proposal = preview(args.binary, args.expect, target=args.target, load_address=args.load_address,
                       backup=args.from_map, extension=io.LEGACY_SUFFIX if args.legacy_swt else io.MAP_SUFFIX)
    output = proposal.report()
    if args.save is None:
        return dict(output, status="preview", preview=proposal.mapped.artifact)
    proposal.save(args.expect, args.save)
    return dict(output, status="saved")


def in_workspace(request, binary, binary_sha256, target, load_address, backup):
    from .pair_workspace import leaf

    path = request.api.root / request.file
    stem = path.stem
    require(type(binary) is str and binary[:len(stem)] == stem
            and binary[len(stem):].lower() in ("", ".exe", ".bin"),
            "use the exact sibling binary name in this workspace")
    if backup is not None:
        backup = request.api.root / leaf(backup)
    return preview(
        request.api.root / binary, binary_sha256, target=target, load_address=load_address,
        backup=backup, destination=path, guard=request.guard, cache=request.api.cache,
    )

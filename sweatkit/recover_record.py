"""Descriptive .swt maps for programs outside Sweat's editable layouts.

A record binds file-relative observations and optional annotations to a single
regular file. It has a separate reader and cannot be parsed as a native pair.
"""

import hashlib
import json
import re
from dataclasses import dataclass

from . import mcp_stdio, pair_format as fmt
from .pair_format import require
from .recover_file import MAX_LENGTH, ScanLimit, Source, companion

MAGIC = b"SWTR:SIDECAR:v1!"
MAX_OBSERVED = 8192
MAX_ANNOTATIONS = 8192
FIELDS = (
    "suffix", "sha256", "size", "format", "architecture", "entry", "scope",
    "observations", "annotations",
)


def _text(value, maximum):
    # Names from a binary are untrusted text. Never interpret or execute them.
    raw = "".join(c if c.isprintable() else " " for c in value)
    return raw.encode()[:maximum].decode("utf-8", "ignore")


def _observed(rows, length, entry):
    """Preserve file coverage even for a stripped, empty or unrecognized input."""
    if not length:
        return []
    result = [dict(name="file", kind="data", offset=0, size=length,
                   note="Entire file. Ranges can overlap.", links=[])]
    if entry is not None:
        result.append(dict(name="file.entry", kind="function", offset=entry, size=1,
                           note="Entry position only. Extent unknown.", links=[]))
    names = {r["name"] for r in result}
    for i, row in enumerate(rows):
        if len(result) >= MAX_OBSERVED:
            break
        raw = _text(row["name"], 240)
        name = re.sub(r"[^A-Za-z0-9_.:-]", "_", raw)[:160]
        if not name or not fmt.NAME.fullmatch(name):
            name = "label." + name
        if name in names:
            name = f"{name}.{i}"
            while name in names:
                name += "_"
        names.add(name)
        note = row.get("note", "")
        if raw != name:
            note = raw + " " + note
        result.append(dict(row, name=name, note=_text(note, 480), links=[]))
    return result


def _describe(data):
    from . import recover_elf, recover_macho, recover_pe, recover_wasm

    for reader in (recover_elf, recover_pe, recover_macho, recover_wasm):
        details = reader.describe(data)
        if details is not None:
            if reader is recover_pe:
                from . import recover_nsis

                rows = details["ranges"]
                end = max(row["offset"] + row["size"] for row in rows)
                overlay = recover_nsis.describe(data, end)
                if overlay:
                    rows.extend(overlay)
                elif end < len(data):
                    rows.append(dict(name="pe.overlay", kind="data", offset=end,
                                     size=len(data) - end, note="Bytes after the PE sections."))
            return details, "structure"
    if data.startswith(b"#!"):
        end = data.find(b"\n", 0, 4096)
        if end > 1:
            return dict(format="Script", architecture=None, entry=None, ranges=[
                dict(name="script.shebang", kind="data", offset=0, size=end + 1,
                     note="Interpreter declaration. No interpreter was invoked.")
            ]), "structure"
    return None, "opaque"


def create(source, suffix):
    with source.metadata() as data:
        try:
            details, scope = _describe(data)
        except ScanLimit:
            details, scope = None, "limited"
    details = details or dict(format="Unknown", architecture=None, entry=None, ranges=[])
    rows = _observed(details["ranges"], source.size, details["entry"])
    if len(rows) < len(details["ranges"]) + int(bool(source.size)) + int(details["entry"] is not None):
        scope = "limited"
    values = dict(
        suffix=suffix, sha256=source.digest, size=source.size, format=details["format"],
        architecture=details["architecture"], entry=details["entry"], scope=scope,
        observations=rows, annotations=[],
    )
    return _record(source, values)


def _validate(values):
    fmt.keys(values, FIELDS, FIELDS)
    size = fmt.number(values["size"], MAX_LENGTH, "invalid file size")
    sha = values["sha256"]
    require(type(sha) is str and fmt.SHA.fullmatch(sha), "invalid file digest")
    suffix = values["suffix"]
    require(type(suffix) is str and suffix.lower() in ("", ".bin", ".exe"), "invalid suffix")
    fmt.text(values["format"], 64, "invalid file format", False)
    if values["architecture"] is not None:
        fmt.text(values["architecture"], 64, "invalid architecture", False)
    if values["entry"] is not None:
        fmt.number(values["entry"], size - 1, "invalid entry position")
    require(values["scope"] in ("opaque", "limited", "structure"), "invalid scope")
    observed = fmt.seq(values["observations"], MAX_OBSERVED, "observations")
    annotations = fmt.seq(values["annotations"], MAX_ANNOTATIONS, "annotations")
    names = set()
    references = set()
    for rows in (observed, annotations):
        for row in rows:
            fmt.keys(row, ("name", "note", "kind", "offset", "size", "links"),
                     ("name", "kind", "links", "note"))
            fmt._named(row, names)
            references.update(row["links"])
            if rows is observed:
                require(not row["links"] and row["kind"] in ("function", "data"),
                        "invalid observation")
            if row["kind"] == "feature":
                require(row["links"] and not {"offset", "size"}.intersection(row),
                        "features link to named rows")
            else:
                require(row["kind"] in ("code", "data", "function"), "invalid file range kind")
                start = fmt.number(row.get("offset"), size, "invalid file offset")
                fmt.number(row.get("size"), size - start, "invalid file span", 1)
    require(references <= names, "unknown range link")
    fmt._check_features(observed + annotations, names)
    require(
        (not size and not observed)
        or (size and observed and observed[0]["name"] == "file"
            and observed[0]["offset"] == 0 and observed[0]["size"] == size),
        "missing file coverage",
    )


def _encode(values):
    _validate(values)
    payload = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    raw = MAGIC + hashlib.sha256(payload).digest() + payload
    require(len(raw) <= fmt.MAX_MAP, "map too large")
    return raw


def decode(raw):
    head = len(MAGIC) + 32
    require(head < len(raw) <= fmt.MAX_MAP and raw.startswith(MAGIC), "invalid recovery map")
    data = raw[head:]
    require(hashlib.sha256(data).digest() == raw[len(MAGIC):head], "map checksum mismatch")
    try:
        values = mcp_stdio.parse_json(data)
    except (ValueError, RecursionError):
        raise ValueError("invalid recovery map payload") from None
    require(raw == _encode(values), "noncanonical recovery map")
    return values


def spec(values):
    ranges = [
        dict(row, source=label, links=list(row["links"]))
        for label, field in (("observed", "observations"), ("annotation", "annotations"))
        for row in values[field]
    ]
    project = fmt.sha(b"SWTR project v1\0" + bytes.fromhex(values["sha256"]))[:32]
    return dict(kind="observed", target=None, project=project,
                origin="", ranges=ranges,
                dependencies=[], checks=[], file_format=values["format"],
                architecture=values["architecture"], entry_file_offset=values["entry"],
                scope=values["scope"])


@dataclass(frozen=True)
class Record:
    binary: Source
    sidecar: bytes
    values: dict
    spec: dict
    start = 0
    address = None

    @property
    def length(self):
        return self.binary.size

    @property
    def code(self):
        return self.binary

    @property
    def artifact(self):
        return fmt.sha(self.sidecar)

    def info(self):
        return dict(
            kind="observed", format="SWTR1", file_format=self.values["format"],
            architecture=self.values["architecture"], entry_file_offset=self.values["entry"],
            scope=self.values["scope"], artifact=self.artifact, binary_sha256=self.binary.digest,
            binary_bytes=self.length, map_bytes=len(self.sidecar), ranges=len(self.spec["ranges"]),
            annotations=len(self.values["annotations"]), offset_scope="file",
            target=None, project=self.spec["project"], editable_bytes=False, patch_copy=self.length > 0, checks=0,
        )

    def verify(self):
        return dict(self.info(), verified=True, executed=False, signature="unchecked",
                    verification="Map structure and file digest only. Labels are untrusted.")

    def amend(self, rows):
        # Reuse the map operation while keeping the observed rows immutable.
        observed = self.values["observations"]
        current = self.spec["ranges"][:len(observed)]
        require(rows[:len(observed)] == current, "only annotations can change")
        annotations = []
        for item in rows[len(observed):]:
            row = dict(item)
            require(row.pop("source", "annotation") == "annotation", "invalid annotation source")
            row["links"] = list(fmt.seq(row.get("links", []), 256, "links"))
            row.setdefault("note", "")
            annotations.append(row)
        return _record(self.binary, dict(self.values, annotations=annotations))


def _record(source, values):
    return Record(source, _encode(values), values, spec(values))


def load(path, raw, guard):
    values = decode(raw)
    source = Source(companion(path, values["suffix"]), guard)
    require(
        source.size == values["size"] and source.digest == values["sha256"],
        "companion file differs from recovery map",
    )
    return Record(source, raw, values, spec(values))

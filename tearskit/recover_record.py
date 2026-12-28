"""Descriptive .trs maps for programs outside the editable Tears layouts.

A record binds file-relative observations and optional annotations to a single
regular file. It has a separate reader and cannot be parsed as a native pair.
"""

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import cached_property

from . import mcp_stdio, pair_format as fmt
from .pair_format import require
from .recover_file import MAX_LENGTH, ScanLimit, Source, companion

MAGIC = b"SWTR:SIDECAR:v1!"
MAX_OBSERVED = 8192
MAX_ANNOTATIONS = 8192
_CACHE_ENTRIES = 8
_CACHE_BYTES = 4 << 20
FIELDS = (
    "suffix", "sha256", "size", "format", "architecture", "entry", "scope",
    "observations", "annotations",
)


def _copy(values):
    # These are all the mutable containers in a validated SWTR1 record.
    result = values.copy()
    for field in ("observations", "annotations"):
        result[field] = [dict(row, links=row["links"].copy()) for row in values[field]]
    return result


class Cache:
    """One session's recent analyses and validated maps, bounded by count and wire size.

    Only create can populate (file digest, size, suffix) keys. Decoding a map
    establishes its validity for those exact map bytes, never its provenance.
    """

    def __init__(self):
        self._entries = OrderedDict()
        self._input = self._rows = None

    def clear(self):
        self._entries.clear()
        self._input = self._rows = None

    def _hash_input(self, data):
        # Compare the entire new read with the immutable bytes previously
        # hashed here. No supplied digest, timestamp or filename can authorize reuse.
        if self._input is None or data != self._input[1]:
            self._input = fmt.sha(data), data
        return self._input

    def _get(self, key):
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
            return entry

    def _put(self, key, raw, values, *, shared_rows=None):
        if len(raw) > _CACHE_BYTES:
            return
        if shared_rows is None:
            private = _copy(values)
        else:
            private = _copy(dict(values, observations=[]))
            private["observations"] = shared_rows
        self._entries[key] = raw, private
        while (len(self._entries) > _CACHE_ENTRIES
               or sum(len(data) for data, _ in self._entries.values()) > _CACHE_BYTES):
            self._entries.popitem(last=False)

    def _observations(self, source):
        # Only create() can establish this structural provenance. A decoded
        # sidecar with a matching self-declared digest is not evidence.
        entry = self._get((source.digest, source.size, ""))
        return entry[1] if entry else None

    def _label_map(self, values, known):
        # Only unmodified structural rows are shared. Each replacement still
        # validates names, links, offsets, sizes and the new file digest.
        rows = known["observations"]
        if self._rows is None or self._rows[0] is not rows:
            self._rows = rows, _json(rows)
        values = dict(values, observations=rows)
        raw = _encode(values, known=known, encoded_rows=self._rows[1])
        if len(raw) <= _CACHE_BYTES:
            self._put(raw, raw, values, shared_rows=rows)
        else:
            self._rows = None
        return raw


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


def _analysis_key(source, suffix):
    source.recheck()
    return source.digest, source.size, suffix


def create(source, suffix, cache=None):
    # Virtual edit overlays have their own verification protocol. Only cache
    # observations made from a checked file, using the caller's current guard.
    if type(source) is not Source or type(suffix) is not str:
        cache = None
    if cache is not None:
        key = _analysis_key(source, suffix)
        hit = cache._get(key)
        if hit is not None:
            raw, values = hit
            require(len(raw) <= fmt.MAX_MAP, "map too large")
            return Record(source, raw, values)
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
    record = _record(source, values)
    if cache is not None:
        cache._put(key, record.sidecar, values)
    return record


def _validate(values, *, known=None):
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
        if rows is observed and known is not None and size == known["size"] and rows is known["observations"]:
            # The complete canonical observations were validated in create().
            names.update(row["name"] for row in rows)
            continue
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
    if any(row["kind"] == "feature" for row in annotations):
        fmt._check_features(observed + annotations, names)
    require(
        (not size and not observed)
        or (size and observed and observed[0]["name"] == "file"
            and observed[0]["offset"] == 0 and observed[0]["size"] == size),
        "missing file coverage",
    )


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _encode(values, *, known=None, encoded_rows=None):
    _validate(values, known=known)
    if encoded_rows is None:
        payload = _json(values)
    else:
        # Preserve the canonical sorted-key wire form of the same rows.
        payload = b"{" + b",".join(
            _json(k) + b":" + (encoded_rows if k == "observations" else _json(values[k]))
            for k in sorted(values)
        ) + b"}"
    raw = MAGIC + hashlib.sha256(payload).digest() + payload
    require(len(raw) <= fmt.MAX_MAP, "map too large")
    return raw


def _decode(raw, cache):
    head = len(MAGIC) + 32
    require(head < len(raw) <= fmt.MAX_MAP and raw.startswith(MAGIC), "invalid recovery map")
    if type(raw) is not bytes:
        raw = memoryview(raw).tobytes()
    data = memoryview(raw)[head:]
    require(hashlib.sha256(data).digest() == raw[len(MAGIC):head], "map checksum mismatch")
    if cache is not None:
        hit = cache._get(raw)
        if hit is not None:
            return hit
    try:
        values = mcp_stdio.parse_json(data.tobytes())
    except (ValueError, RecursionError):
        raise ValueError("invalid recovery map payload") from None
    require(raw == _encode(values), "noncanonical recovery map")
    if cache is not None:
        cache._put(raw, raw, values)
    return raw, values


def decode(raw, cache=None):
    values = _decode(raw, cache)[1]
    return _copy(values) if cache is not None else values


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
    _facts: dict
    start = 0
    address = None

    @cached_property
    def values(self):
        return _copy(self._facts)

    @cached_property
    def spec(self):
        return spec(self._facts)

    @property
    def length(self):
        return self.binary.size

    @property
    def code(self):
        return self.binary

    @cached_property
    def artifact(self):
        return fmt.sha(self.sidecar)

    def info(self):
        values = self._facts
        return dict(
            kind="observed", format="SWTR1", file_format=values["format"],
            architecture=values["architecture"], entry_file_offset=values["entry"],
            scope=values["scope"], artifact=self.artifact, binary_sha256=self.binary.digest,
            binary_bytes=self.length, map_bytes=len(self.sidecar),
            ranges=len(values["observations"]) + len(values["annotations"]),
            annotations=len(values["annotations"]), offset_scope="file",
            target=None, project=fmt.sha(b"SWTR project v1\0" + bytes.fromhex(self.binary.digest))[:32],
            editable_bytes=False, patch_copy=self.length > 0, checks=0,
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
    return Record(source, _encode(values), values)


def load(path, raw, guard, cache=None, *, input_snapshot=False):
    raw, values = _decode(raw, cache)
    source = Source(companion(path, values["suffix"]), guard, cache=cache if input_snapshot else None)
    require(
        source.size == values["size"] and source.digest == values["sha256"],
        "companion file differs from recovery map",
    )
    return Record(source, raw, values)

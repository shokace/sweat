"""Sweat native pairs. The application bytes are always supplied by the author.

There is intentionally no inverse of the map: a program cannot be reconstructed
from the descriptions. Edits compare original bytes in the application image.
"""

from collections import defaultdict
from dataclasses import dataclass

from . import pair_format as fmt
from . import pair_image
from . import pair_host as host
from . import hardware, pair_profile
from .pair_format import (
    DEVICES,
    MAX_CODE,
    MAX_MAP,
    MAX_RANGES,
    SLOTS,
    TARGETS,
    number,
    require,
    sha,
)

__all__ = [
    "DEVICES",
    "MAX_CODE",
    "MAX_MAP",
    "MAX_RANGES",
    "TARGETS",
    "Pair",
    "abi",
    "context",
    "create",
    "diff",
    "edit",
    "example",
    "load",
    "parse",
    "paths",
    "plan",
    "port",
    "probe",
    "publish",
    "revise",
    "targets",
    "verify",
    "variant",
]


def probe():
    hw = hardware.probe()
    return dict(hw, **pair_profile.classes(hw))


def variant(source):
    """Fork a same-target candidate without changing even signature bytes."""
    source = parse(source.binary, source.sidecar)
    spec = dict(source.spec, origin=source.artifact)
    spec.pop("calibration", None)
    return _remap(source, spec)


def _remap(p, spec):
    return parse(
        p.binary,
        fmt.encode(spec, len(p.binary), p.start, p.length, p.address, sha(p.binary)),
    )


def architecture(target):
    cpu = target.split("-")[-1]
    return "aarch64" if cpu == "arm64" else cpu


def abi(target):
    require(
        target in fmt.ALL_TARGETS,
        "unsupported target. Use targets to discover available ABIs",
    )
    cpu = architecture(target)
    if target in DEVICES:
        return {
            "target": target,
            "isa": cpu,
            "format": "flat",
            "entry": "first supplied byte",
            "limit": MAX_CODE,
            "load_address": "author-specified",
            "runtime": "device-specific",
            "note": "Bare bytes only. No startup code, flashing, vector table or automatic device support.",
        }
    arm = cpu == "aarch64"
    windows = target.startswith("windows-")
    return {
        "target": target,
        "isa": cpu,
        "format": {"macos": "Mach-O", "windows": "PE32+", "linux": "ELF64"}[
            target.split("-")[0]
        ],
        "convention": "Windows ARM64"
        if (windows and arm)
        else "Win64"
        if windows
        else "Apple ARM64"
        if target == "macos-arm64"
        else "AAPCS64"
        if arm
        else "System V AMD64",
        "inputs": dict(
            zip(
                ("a", "b", "memory", "size"),
                ["x0", "x1", "x2", "x3"]
                if arm
                else ["rcx", "rdx", "r8", "r9"]
                if windows
                else ["rdi", "rsi", "rdx", "rcx"],
            )
        ),
        "result": "x0" if arm else "rax",
        "entry": "first supplied byte",
        "limit": SLOTS[-1],
        "memory_limit": MAX_CODE,
        "endian": "little",
        "host": "console and canvas only, existing OS startup file",
        "image": {
            "limit": MAX_CODE,
            "entry": "declared by the OS header",
            "startup": "none added",
            "offsets": "whole file, linear layout, range named entry is required",
        },
        "canvas": "a=frame, b=buttons, memory starts with RGBA pixels",
        "signing": "Mac required" if target.startswith("macos-") else "none",
    }


def targets():
    return {
        "format": "SWT6",
        "compiler": False,
        "desktop": list(TARGETS),
        "bare": list(DEVICES),
        "hosts_sha256": host.BANK_SHA256,
        "examples_sha256": pair_image.PROBES_SHA256,
        "slots": list(SLOTS),
        "targets": {target: abi(target) for target in fmt.ALL_TARGETS},
    }


@dataclass(frozen=True)
class Pair:
    binary: bytes
    sidecar: bytes
    spec: dict
    start: int
    length: int
    address: int

    @property
    def code(self):
        return self.binary[self.start : self.start + self.length]

    @property
    def artifact(self):
        return sha(self.sidecar)

    def info(self):
        image = self.spec["kind"] == "image"
        return {
            "whole_file": self.start == 0,
            "entry_file_offset": pair_image.layout(self.spec, self.binary)[1]
            if image
            else self.start,
            "startup_added": self.spec["kind"] in ("canvas", "console"),
            "format": "SWT6",
            "requires": self.spec["requires"],
            "calibration": self.spec.get("calibration"),
            "project": self.spec["project"],
            "target": self.spec["target"],
            "kind": self.spec["kind"],
            "origin": self.spec["origin"],
            "artifact": self.artifact,
            "binary_sha256": sha(self.binary),
            "binary_bytes": len(self.binary),
            "map_bytes": len(self.sidecar),
            "native_bytes": self.length,
            "code_file_offset": self.start,
            "preferred_address": self.address,
            "span": self.spec["span"],
            "width": self.spec["width"],
            "height": self.spec["height"],
            "title": self.spec["title"],
            "ranges": len(self.spec["ranges"]),
            "checks": len(self.spec["checks"]),
            "dependencies": len(self.spec["dependencies"]),
            "compiler": False,
        }


def parse(binary, sidecar):
    return _parsed(binary, sidecar, fmt.decode(sidecar))


def _parsed(binary, sidecar, decoded):
    spec, size, offset, length, address, digest = decoded
    require(
        type(binary) is bytes and len(binary) == size and sha(binary) == digest,
        "executable missing or changed. This map belongs to a different file",
    )
    host.validate(spec, binary, offset, length, address)
    return Pair(binary, sidecar, spec, offset, length, address)


def verify(p):
    p = parse(p.binary, p.sidecar)
    return dict(
        p.info(),
        verified=True,
        signature=host.verify_signature(p.binary, p.spec["target"]),
        scope="pair integrity and layout only. No attestation of origin, safety or behavior",
    )


def example(target):
    return pair_image.example(target)


def create(code, spec):
    require(type(code) is bytes, "supply the application's machine bytes")
    spec = fmt.normalize(spec, len(code))
    binary, start, address = host.place(spec, code)
    meta = fmt.encode(spec, len(binary), start, len(code), address, sha(binary))
    p = parse(binary, meta)
    require(p.code == code, "application bytes changed")
    return p


def plan(p, target=None, *, hw=None):
    if target is None or target == "local":
        hw = probe() if hw is None else hw
        target = hw["target"]
    local = pair_profile.eligibility(p, hw) if hw and target == hw["target"] else None
    original = abi(p.spec["target"])
    same = target == p.spec["target"]
    desc = abi(target)
    if p.spec["kind"] == "image":
        for info in (original, desc):
            if info["target"] in TARGETS:
                info.pop("inputs", None)
                info.pop("result", None)
                info.pop("canvas", None)
                info.update(info.pop("image"), host="supplied whole image")
    differing = {
        key: {"source": original.get(key), "destination": desc.get(key)}
        for key in (
            "isa",
            "format",
            "convention",
            "inputs",
            "result",
            "signing",
            "limit",
        )
        if original.get(key) != desc.get(key)
    }
    return {
        "source": p.info(),
        "project": p.spec["project"],
        "target": target,
        "abi": desc,
        "action": (
            "check-device"
            if same and target in DEVICES
            else "review-requirements"
            if same and local and not local["allowed"]
            else "matching-target"
            if same
            else "author-port"
        ),
        "compatible_target": same,
        "local_eligibility": local,
        "abi_changes": differing,
        "feature_count": sum(r["kind"] == "feature" for r in p.spec["ranges"]),
        "fits_byte_limit": p.length <= desc["limit"],
        "execution_verified": False,
        "requires_new_application_bytes": not same,
        "binary_required": True,
        "compiler": False,
        "dependencies": list(p.spec["dependencies"]),
        "checks": len(p.spec["checks"]),
        "review": [
            "Inspect the original executable bytes and every relevant mapped feature.",
            "Check CPU features, OS and hardware dependencies against the destination.",
            "Use a reviewed matching image or supply the complete new native bytes and ranges.",
            "Check behavior independently on the destination. A checksum cannot prove correctness.",
        ],
    }


def port(source, code, spec):
    source = parse(source.binary, source.sidecar)
    require(
        type(spec) is dict and "target" in spec, "provide a destination target and map"
    )
    target = spec["target"]
    require(
        target in fmt.ALL_TARGETS and target != source.spec["target"],
        "select a different supported target",
    )
    require(
        "project" not in spec or spec["project"] == source.spec["project"],
        "different project",
    )
    require("ranges" in spec, "describe destination byte ranges explicitly")
    if architecture(target) != architecture(source.spec["target"]):
        require(
            code != source.code, "different CPU. Supply newly authored native bytes"
        )
    return create(
        code, dict(spec, project=source.spec["project"], origin=source.artifact)
    )


def revise(p, code, spec):
    """Complete, explicitly authored replacement with a fresh layout. No relocations are inferred."""
    p = parse(p.binary, p.sidecar)
    require(type(spec) is dict and "ranges" in spec, "supply the revised layout")
    for k in ("project", "origin", "target", "kind"):
        require(
            spec.get(k, p.spec[k]) == p.spec[k], "cannot change " + k + " in a revision"
        )
    return create(
        code,
        {**spec, **{k: p.spec[k] for k in ("project", "origin", "target", "kind")}},
    )


def _hex(value):
    require(
        type(value) is str
        and 0 < len(value) <= 2 * MAX_CODE
        and len(value) % 2 == 0
        and fmt.re.fullmatch(r"[a-fA-F0-9]+", value),
        "use a non-empty even number of hex digits",
    )
    return bytes.fromhex(value)


def edit(p, changes, spec=None):
    """Apply non-overlapping exact replacements to a copy of the input executable."""
    p = parse(p.binary, p.sidecar)
    updated = (
        dict(p.spec if spec is None else spec)
        if spec is None or type(spec) is dict
        else None
    )
    require(updated is not None, "invalid annotations")
    if "calibration" in updated:
        require(
            "calibration" in p.spec and updated["calibration"] == p.spec["calibration"],
            "measurements are read-only",
        )
        del updated["calibration"]
    updated = fmt.normalize(updated, p.length)
    for k in p.spec:
        if k not in ("dependencies", "ranges", "checks", "requires", "calibration"):
            require(
                updated[k] == p.spec[k],
                "immutable field " + k + ". Use a fresh pair for a new ABI",
            )
    spans = []
    for change in fmt.seq(changes, MAX_RANGES, "patches"):
        fields = ("offset", "expect", "hex")
        fmt.keys(change, fields, fields)
        offset = number(
            change["offset"], p.length - 1, "offset outside application bytes"
        )
        old, new = _hex(change["expect"]), _hex(change["hex"])
        require(
            len(old) == len(new) and offset + len(old) <= p.length,
            "same-length replacement must fit in the application",
        )
        i = p.start + offset
        require(
            p.binary[i : i + len(old)] == old, "expected bytes differ at " + str(offset)
        )
        spans.append((i, i + len(old), new))
    raw = bytearray(p.binary)
    prev = p.start
    for start, end, value in sorted(spans):
        require(start >= prev, "overlapping patches")
        raw[start:end] = value
        prev = end
    binary = bytes(raw)
    if binary != p.binary and p.spec["kind"] != "bare":
        if p.spec["kind"] == "image":
            _, _, sig = pair_image.layout(updated, binary)
            require(
                sig == pair_image.layout(p.spec, p.binary)[-1]
                and binary[sig:] == p.binary[sig:],
                "OS signature region is managed by the platform",
            )
        else:
            sig = host.layout(p.spec, p.length)[-1]
        binary = host.seal(p.spec, binary, sig)
    if binary == p.binary and updated == {
        k: v for k, v in p.spec.items() if k != "calibration"
    }:
        return p
    sidecar = fmt.encode(
        updated, len(binary), p.start, p.length, p.address, sha(binary)
    )
    return parse(binary, sidecar)


def context(p, name=None, *, offset=None, search=None, start=0, limit=12, depth=0):
    """Select a bounded neighborhood. Map strings are untrusted annotations."""
    number(start, MAX_RANGES + 4096, "invalid start")
    number(limit, 128, "limit must be 1..128", 1)
    number(depth, 4, "depth must be 0..4")
    require(sum(v is not None for v in [name, offset, search]) <= 1, "use one selector")
    rows = p.spec["ranges"]
    by_name = {r["name"]: r for r in rows}
    reverse = defaultdict(list)
    for row in rows:
        for dep in row["links"]:
            reverse[dep].append(row["name"])
    if name is not None:
        require(type(name) is str and name in by_name, "no such range")
        items = [name]
    elif offset is not None:
        number(offset, p.length - 1, "offset outside application bytes")
        items = [
            r["name"]
            for r in rows
            if r["kind"] not in ("feature", "memory")
            and r["offset"] <= offset < r["offset"] + r["size"]
        ]
    else:
        query = fmt.text(
            "" if search is None else search, 256, "invalid search"
        ).casefold()
        items = [
            r["name"]
            for r in rows
            if not query
            or query in r["name"].casefold()
            or query in r["note"].casefold()
        ]
    seen = set(items)
    frontier = items[:]
    for _ in range(depth):
        following = []
        for key in frontier:
            for other in by_name[key]["links"] + reverse[key]:
                if other not in seen:
                    following.append(other)
                    seen.add(other)
        items.extend(following)
        frontier = following
    result = []
    for key in items[start : start + limit]:
        row = by_name[key].copy()
        row["used_by"] = reverse[key][:32]
        row["consumer_count"] = len(reverse[key])
        row["link_count"] = len(row["links"])
        row["links"] = row["links"][:32]
        if row["kind"] not in ("feature", "memory"):
            i = row["offset"]
            row["file_offset"] = p.start + i
            row["address"] = None if p.address is None else p.address + i
            row["hex"] = p.binary[
                p.start + i : p.start + i + min(row["size"], 64)
            ].hex()
            row["truncated"] = row["size"] > 64
        result.append(row)
    return {
        "artifact": p.artifact,
        "project": p.spec["project"],
        "target": p.spec["target"],
        "code_file_offset": p.start,
        "offset_scope": "file" if p.address is None else
            "program start. Memory ranges use buffer start. Addresses exclude ASLR.",
        "total": len(items),
        "next": start + limit if start + limit < len(items) else None,
        "ranges": result,
    }


def _different(data, other):
    """Scan only pages which differ. Adjacent spans cross page boundaries."""
    common = min(len(data), len(other))
    position = None
    for base in range(0, common, 8192):
        end = min(base + 8192, common)
        if data[base:end] == other[base:end]:
            if position is not None:
                yield position, base
                position = None
            continue
        for i in range(base, end):
            if data[i] != other[i]:
                if position is None:
                    position = i
            elif position is not None:
                yield position, i
                position = None
    if len(data) != len(other) and position is None:
        position = common
    if position is not None:
        yield position, max(len(data), len(other))


def diff(a, b, start=0, limit=12):
    number(start, MAX_CODE, "invalid start")
    number(limit, 128, "invalid limit", 1)
    old, new = a.code, b.code
    spans = []
    changes = count = 0
    for pos, end in _different(old, new):
        if start <= count < start + limit:
            spans.append(
                {
                    "offset": pos,
                    "size": end - pos,
                    "before": old[pos : min(end, pos + 64)].hex(),
                    "after": new[pos : min(end, pos + 64)].hex(),
                    "truncated": end - pos > 64,
                }
            )
        changes += end - pos
        count += 1
    file_changes = (
        changes
        if a.start == b.start == 0
        else sum(end - begin for begin, end in _different(a.binary, b.binary))
    )
    signature_changes = 0
    if (
        a.spec["target"] == b.spec["target"]
        and a.spec["target"].startswith("macos-")
        and a.spec["kind"] == b.spec["kind"]
    ):

        def boundary(p):
            if p.spec["kind"] == "image":
                return pair_image.layout(p.spec, p.binary)[-1]
            return host.layout(p.spec, p.length)[-1]

        cut = boundary(a)
        if cut == boundary(b):
            signature_changes = sum(
                hi - lo for lo, hi in _different(a.binary[cut:], b.binary[cut:])
            )
            if a.spec["kind"] == "image":
                changes -= signature_changes
    return {
        "changed_signature_bytes": signature_changes,
        "same_project": a.spec["project"] == b.spec["project"],
        "same_target": a.spec["target"] == b.spec["target"],
        "before": a.artifact,
        "after": b.artifact,
        "descriptions_changed": a.spec != b.spec,
        "changed_application_bytes": changes,
        "changed_file_bytes": file_changes,
        "runs": count,
        "changes": spans,
        "next": start + limit if start + limit < count else None,
    }


def paths(path, target, kind):
    from .pair_io import paths as locate

    return locate(path, target, kind)


def load(path):
    from .pair_io import load as read

    return read(path)


def publish(path, p, commit, guard=None):
    from .pair_io import publish as save

    return save(path, p, commit, guard=guard)

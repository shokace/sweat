"""SWT6 describes a companion image. It contains no executable instruction stream."""

import hashlib
import re
import secrets
import struct


TARGETS = (
    "macos-arm64",
    "macos-x86_64",
    "linux-arm64",
    "linux-x86_64",
    "windows-arm64",
    "windows-x86_64",
)
DEVICES = ("thumbv7m", "rv32im", "aarch64", "x86_64", "xtensa")
SLOTS = (4096, 16384, 65536, 524288)
MAX_CODE = 8 << 20
MAX_MAP = 16 << 20
MAX_RANGES = 65535

MAGIC = b"SWT6:SIDECAR:v1!"
ALL_TARGETS = TARGETS + DEVICES
KINDS = ("console", "canvas", "bare", "image")
TYPES = ("code", "function", "data", "memory", "feature")
# All offsets in the range records are relative to the application entry or its buffer.
FIXED = struct.Struct("<32s16s32sBBHIIIQIIIHHI")
RANGE = struct.Struct("<BII")
U16 = struct.Struct("<H")
CHECK = struct.Struct("<I32s")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,190}")
SHA = re.compile("[0-9a-f]{64}")
PROJECT = re.compile("[0-9a-f]{32}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def number(value, maxval, message, low=0):
    require(type(value) is int and low <= value <= maxval, message)
    return value


def text(s, limit, message, empty=True):
    require(
        type(s) is str and (s or empty) and len(s) <= limit and s.isprintable(), message
    )
    require(len(s.encode()) <= limit, message)
    return s


def seq(data, maxlen, field):
    require(type(data) is list and len(data) <= maxlen, "invalid " + field)
    return data


def keys(obj, allowed, needed=()):
    require(
        type(obj) is dict and obj.keys() <= set(allowed) and obj.keys() >= set(needed),
        "expected fields " + ", ".join(allowed),
    )


def _named(obj, names):
    name = obj.get("name")
    require(
        type(name) is str and NAME.fullmatch(name) and name not in names,
        "missing, invalid or duplicate map name",
    )
    names.add(name)
    links = seq(obj.get("links", []), 256, "links")
    require(
        all(type(v) is str and NAME.fullmatch(v) and v != name for v in links)
        and len(set(links)) == len(links),
        "invalid reference at " + name,
    )
    return {
        "name": name,
        "note": text(obj.get("note", ""), 1024, "invalid note at " + name),
        "links": list(links),
    }


def _check_features(ranges, ids):
    # Feature-only cycles do not describe a single byte. Traverse backwards from
    # mapped nodes once, including cycles with an actual mapped destination.
    reachable = {r["name"] for r in ranges if r["kind"] != "feature"}
    parents = {}
    for item in ranges:
        if item["kind"] == "feature":
            for key in item["links"]:
                parents.setdefault(key, []).append(item["name"])
    seen = list(reachable)
    for key in seen:
        for parent in parents.get(key, ()):
            if parent not in reachable:
                reachable.add(parent)
                seen.append(parent)
    require(reachable == ids, "feature has no path to a mapped range")


def normalize(spec, length):
    """Check all relationships and bounds. Nothing in this document generates code."""
    number(length, MAX_CODE, "supply 1..8388608 application bytes", 1)
    keys(
        spec,
        (
            "target",
            "kind",
            "project",
            "origin",
            "span",
            "width",
            "height",
            "title",
            "load_address",
            "ranges",
            "checks",
            "dependencies",
            "requires",
        ),
        ["target"],
    )
    target, kind = spec["target"], spec.get("kind", "console")
    require(
        target in ALL_TARGETS and kind in KINDS,
        "explicit supported target and kind required",
    )
    require(
        (kind == "bare") == (target in DEVICES), "bare image requires a bare target"
    )
    require(
        kind in ("bare", "image") or length <= SLOTS[-1],
        "desktop host capacity exceeded",
    )
    project = spec["project"] if "project" in spec else secrets.token_hex(16)
    origin = spec.get("origin", "")
    require(
        type(project) is str and PROJECT.fullmatch(project),
        "project must be 32 lowercase hex digits",
    )
    require(
        type(origin) is str
        and (origin == "" or (SHA.fullmatch(origin) and origin != "0" * 64)),
        "invalid source artifact",
    )
    span = number(spec.get("span", 0), MAX_CODE, "invalid memory span")
    w = number(spec.get("width", 0), 4096, "invalid width")
    h = number(spec.get("height", 0), 4096, "invalid height")
    # Pinned canvas hosts have a built-in fallback. Preserve explicit empty
    # titles when reading old maps and supply the new name only when omitted.
    default_title = "Tears" if kind == "canvas" else ""
    title = text(spec.get("title", default_title), 79, "title exceeds 79 printable UTF-8 bytes")
    base = number(
        spec.get("load_address", 0), (1 << 64) - length, "invalid load address"
    )
    if kind == "image":
        require("ranges" in spec, "supply explicit whole-file ranges")
    if kind == "canvas":
        require(
            w and h and 4 * w * h <= span,
            "canvas requires width, height and RGBA memory",
        )
    else:
        require(not (w or h or title), "only a canvas has dimensions or a title")
    if kind != "bare":
        require(not base, "desktop preferred addresses come from the OS host")
    elif target in ("thumbv7m", "rv32im", "xtensa"):
        require(base + length <= 1 << 32, "image outside target address space")
    deps = [
        text(s, 512, "invalid dependency", False)
        for s in seq(spec.get("dependencies", []), 256, "dependencies")
    ]
    require(len(set(deps)) == len(deps), "duplicate dependency")
    items = seq(
        spec.get(
            "ranges",
            [{"name": "entry", "kind": "function", "offset": 0, "size": length}],
        ),
        MAX_RANGES,
        "ranges",
    )
    names, ranges, spans = set(), [], []
    budget = 0
    for item in items:
        keys(
            item, ("name", "kind", "note", "links", "offset", "size"), ("name", "kind")
        )
        row = _named(item, names)
        typ = row["kind"] = item["kind"]
        require(typ in TYPES, "unknown range kind")
        if typ == "feature":
            require(
                "offset" not in item and "size" not in item and row["links"],
                "a feature describes other names, not an instruction",
            )
        else:
            limit = span if typ == "memory" else length
            start = row["offset"] = number(
                item.get("offset"), limit, "invalid range offset"
            )
            size = row["size"] = number(
                item.get("size"), limit - start, "invalid range size", 1
            )
            if typ != "memory":
                spans.append((start, start + size))
        ranges.append(row)
        budget += len(row["links"]) * 2 + len(row["note"]) + len(row["name"]) + 15
        require(budget <= MAX_MAP, "map too large")
    boundary = 0
    for start, end in sorted(spans):
        require(start <= boundary, f"unmapped application byte at {boundary}")
        boundary = max(boundary, end)
    require(boundary == length, f"unmapped application byte at {boundary}")
    ids = {x["name"] for x in ranges}
    checks = []
    for case in seq(spec.get("checks", []), 4096, "checks"):
        keys(
            case,
            ("name", "note", "links", "args", "exit", "stdout_sha256"),
            ("name", "stdout_sha256"),
        )
        row = _named(case, names)
        row["args"] = [
            text(s, 256, "invalid test argument", False)
            for s in seq(case.get("args", []), 16, "arguments")
        ]
        row["exit"] = number(case.get("exit", 0), 255, "invalid expected exit code")
        digest = row["stdout_sha256"] = case["stdout_sha256"]
        require(
            type(digest) is str and SHA.fullmatch(digest),
            "test must pin stdout SHA-256",
        )
        checks.append(row)
    for row in ranges + checks:
        for label in row["links"]:
            require(label in ids, "unknown range linked from " + row["name"])
    _check_features(ranges, ids)
    from . import pair_profile

    return {
        "requires": pair_profile.requirements(spec.get("requires", {})),
        "project": project,
        "origin": origin,
        "target": target,
        "kind": kind,
        "span": span,
        "width": w,
        "height": h,
        "title": title,
        "load_address": base,
        "dependencies": deps,
        "ranges": ranges,
        "checks": checks,
    }


def encode(spec, size, offset, length, address, digest):
    """Canonical little-endian data only. No opcode, literal pool or patch log."""
    rows, checks, deps = spec["ranges"], spec["checks"], spec["dependencies"]
    labels = {row["name"]: i for i, row in enumerate(rows)}
    out = bytearray(
        FIXED.pack(
            bytes.fromhex(digest),
            bytes.fromhex(spec["project"]),
            bytes.fromhex(spec["origin"] or "00" * 32),
            ALL_TARGETS.index(spec["target"]),
            KINDS.index(spec["kind"]),
            int(bool(spec.get("requires"))) | (int(bool(spec.get("calibration"))) << 1),
            size,
            offset,
            length,
            address,
            spec["span"],
            spec["width"],
            spec["height"],
            len(deps),
            len(checks),
            len(rows),
        )
    )

    def string(s):
        data = s.encode()
        out.extend(U16.pack(len(data)))
        out.extend(data)

    def common(row):
        string(row["name"])
        string(row["note"])
        out.extend(U16.pack(len(row["links"])))
        for link in row["links"]:
            out.extend(U16.pack(labels[link]))
        require(len(out) < MAX_MAP, "map too large")

    string(spec["title"])
    for s in deps:
        string(s)
    for row in rows:
        out.extend(
            RANGE.pack(
                TYPES.index(row["kind"]), row.get("offset", 0), row.get("size", 0)
            )
        )
        common(row)
    for row in checks:
        out.extend(CHECK.pack(row["exit"], bytes.fromhex(row["stdout_sha256"])))
        out.extend(U16.pack(len(row["args"])))
        for s in row["args"]:
            string(s)
        common(row)
    from . import pair_profile

    pair_profile.write(spec, out, string)
    require(len(out) + 48 <= MAX_MAP, "map too large")
    return MAGIC + hashlib.sha256(out).digest() + bytes(out)


def decode(raw):
    require(
        type(raw) is bytes
        and 48 + FIXED.size <= len(raw) <= MAX_MAP
        and raw.startswith(MAGIC),
        "expected a separate SWT6 .trs or .swt map. For SWT4/5 keep the 0.7.1 kit",
    )
    require(hashlib.sha256(raw[48:]).digest() == raw[16:48], "map checksum mismatch")
    pos = 48

    def take(form):
        nonlocal pos
        require(pos + form.size <= len(raw), "truncated map")
        v = form.unpack_from(raw, pos)
        pos += form.size
        return v

    def string():
        nonlocal pos
        n = take(U16)[0]
        require(pos + n <= len(raw), "truncated map string")
        s = raw[pos : pos + n].decode("utf-8")
        pos += n
        return s

    def common():
        name, note = string(), string()
        k = number(take(U16)[0], 256, "too many links")
        return {"name": name, "note": note, "links": [take(U16)[0] for _ in range(k)]}

    (
        digest,
        project,
        origin,
        t,
        k,
        flags,
        total,
        offset,
        length,
        address,
        span,
        w,
        h,
        nd,
        nc,
        nr,
    ) = take(FIXED)
    require(
        t < len(ALL_TARGETS)
        and k < len(KINDS)
        and not (flags & ~3)
        and nd <= 256
        and nc <= 4096
        and nr <= MAX_RANGES,
        "unknown map version or invalid counts",
    )
    require(
        0 < total <= MAX_CODE
        and offset + length <= total
        and address + length <= 1 << 64,
        "invalid image range",
    )
    title = string()
    deps = [string() for _ in range(nd)]
    rows, checks = [], []
    for _ in range(nr):
        idx, start, size = take(RANGE)
        require(idx < len(TYPES), "unknown range kind")
        row = common()
        row["kind"] = TYPES[idx]
        if row["kind"] != "feature":
            row.update(offset=start, size=size)
        else:
            require(not (start or size), "invalid feature span")
        rows.append(row)
    for _ in range(nc):
        status, expected = take(CHECK)
        n = number(take(U16)[0], 16, "too many arguments")
        args = [string() for _ in range(n)]
        checks.append(
            dict(common(), args=args, exit=status, stdout_sha256=expected.hex())
        )
    from . import pair_profile

    extra = pair_profile.read(flags, take, string, digest)
    require(pos == len(raw), "unexpected map trailer")
    for row in rows + checks:
        require(all(l < nr for l in row["links"]), "unknown range reference")
        row["links"] = [rows[l]["name"] for l in row["links"]]
    spec = normalize(
        {
            "project": project.hex(),
            "origin": origin.hex() if any(origin) else "",
            "target": ALL_TARGETS[t],
            "kind": KINDS[k],
            "span": span,
            "width": w,
            "height": h,
            "title": title,
            "load_address": address if KINDS[k] == "bare" else 0,
            "dependencies": deps,
            "ranges": rows,
            "checks": checks,
        },
        length,
    )
    if "calibration" in extra:
        require(
            spec["origin"] and 1 <= nc <= 8 and spec["kind"] != "bare",
            "invalid measurement context",
        )
    spec.update(extra)
    return spec, total, offset, length, address, digest.hex()

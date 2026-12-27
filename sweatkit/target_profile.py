"""Audit a caller-supplied target dossier against a local, immutable binary contract.

No locator in the dossier is ever opened. The CLI can separately compare a
local file to a digest. Neither operation authenticates the document or claims.
"""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from . import mmio, modules, platforms
from .model import check

SCHEMA = "sweat.target.v1"
MAX_BYTES = 32 << 10
MAX_SOURCE_BYTES = 128 << 20
MAX_TOTAL_SOURCE_BYTES = 256 << 20
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_TEXT = {"arch", "abi", "format", "os", "cpu", "sdk", "endian"}
_NUM = {"clock_hz", "text_base", "text_bytes", "data_base", "data_bytes"}
_BOARD = {"bare-metal", "esp-idf", "zephyr", "freertos"}
_SMALL = {"rv32im", "thumbv7m", "xtensa", "rv32imc"}


def _digest(profile):
    # Bound hostile nested or shared references before serializing them.
    remaining = MAX_BYTES

    def visit(value, depth):
        nonlocal remaining
        remaining -= 1
        check(depth <= 6 and remaining >= 0, "oversized or deep target profile")
        if type(value) is str:
            remaining -= len(value)
            check(remaining >= 0 and value.isprintable(), "invalid target profile text")
        elif type(value) is dict:
            check(len(value) <= 16, "too many target fields")
            for key, child in value.items():
                check(type(key) is str and len(key) <= 24, "invalid target key")
                visit(key, depth + 1)
                visit(child, depth + 1)
        elif type(value) is list:
            check(len(value) <= 64, "too many target records")
            for child in value:
                visit(child, depth + 1)
        else:
            check(type(value) is int and 0 <= value < 1 << 64, "expected target text or uint64")

    visit(profile, 0)
    data = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    check(len(data) <= MAX_BYTES, "target profile exceeds 32 KiB")
    return hashlib.sha256(data).hexdigest()


def _text(value, limit=96):
    return type(value) is str and 0 < len(value) <= limit and value.strip() == value


def _id(value):
    return _text(value, 63) and _ID.fullmatch(value)


def _number(value):
    if type(value) is str:
        check(re.fullmatch(r"0[xX][a-fA-F0-9]{1,16}|[0-9]{1,20}", value), "invalid target number")
        value = int(value, 16 if value[:2].lower() == "0x" else 10)
    check(type(value) is int and 0 <= value < 1 << 64, "expected a uint64 target number")
    return value


def _source(row):
    check(
        type(row) is dict and row.keys() == {"id", "url", "sha256"} and _id(row["id"]),
        "each target source requires id, url and sha256",
    )
    link, digest = row["url"], row["sha256"]
    check(_text(digest, 64) and re.fullmatch("[a-f0-9]{64}", digest), "invalid source SHA-256")
    check(_text(link, 384) and link.startswith("https://"), "use a public HTTPS document URL")
    host, _, path = link[8:].partition("/")
    check(
        _HOST.fullmatch(host)
        and not host.endswith((".local", ".internal", ".localhost"))
        and re.fullmatch(r"[a-zA-Z0-9._~+/-]+", path)
        and not set(path.split("/")) & {".", "..", ""},
        "use a stable HTTPS document path without credentials, query, port or fragment",
    )


def _value(fact, value):
    if fact in _TEXT:
        check(_text(value), "invalid target fact text")
        check(fact != "endian" or value in ("little", "big"), "use little or big endianness")
        return fact, value
    if fact in _NUM:
        n = _number(value)
        check(n or fact.endswith("_base"), "expected a positive byte count or clock rate")
        return fact, n
    check(
        fact in ("mmio", "bus") and type(value) is dict and modules.valid_name(value.get("name")),
        "unknown target fact or missing I/O name",
    )
    row = value.copy()
    if fact == "mmio":
        check(
            row.keys() == {"name", "address", "bytes", "access", "read_action", "write_action"},
            "MMIO needs name, address, bytes, access, read_action and write_action",
        )
        row["bytes"] = _number(row["bytes"])
        check(
            row["bytes"] in (1, 2, 4, 8)
            and row["access"] in mmio.ACCESS
            and row["read_action"] in mmio.READ_ACTION
            and row["write_action"] in mmio.WRITE_ACTION,
            "invalid register width or policy",
        )
    else:
        check(
            row.keys() == {"name", "protocol", "address", "max_hz", "mode", "roles"},
            "bus needs name, protocol, address, max_hz, mode and roles",
        )
        row["max_hz"] = _number(row["max_hz"])
        row["mode"] = _number(row["mode"])
        roles = row["roles"]
        check(
            row["protocol"] in ("i2c", "spi")
            and row["max_hz"] > 0
            and row["mode"] <= 3
            and type(roles) is list
            and len(roles) <= 8
            and all(_text(r, 32) and modules.SEGMENT.fullmatch(r) for r in roles)
            and len(set(roles)) == len(roles),
            "invalid I/O protocol, speed, mode or pin roles",
        )
        row["roles"] = sorted(roles)
    row["address"] = _number(row["address"])
    return fact + "." + row["name"], row


def _parse(profile, conflicts):
    check(
        type(profile) is dict
        and {"schema", "id", "platform", "device", "sources", "claims"}
        <= profile.keys()
        <= {"schema", "id", "platform", "device", "sources", "claims", "unknowns"}
        and profile["schema"] == SCHEMA
        and _id(profile["id"])
        and _text(profile["device"]),
        "expected sweat.target.v1 with id, platform, device, sources, claims and optional unknowns",
    )
    sources = profile["sources"]
    claims = profile["claims"]
    unknowns = profile.get("unknowns", [])
    check(
        type(sources) is list
        and len(sources) <= 12
        and type(claims) is list
        and type(unknowns) is list
        and len(unknowns) <= 12
        and all(_text(u) for u in unknowns),
        "use up to 12 sources, 64 cited claims and 12 short unknowns",
    )
    ids, urls = set(), {}
    for row in sources:
        _source(row)
        check(row["id"] not in ids, "duplicate target source id")
        ids.add(row["id"])
        if urls.setdefault(row["url"], row["sha256"]) != row["sha256"]:
            conflicts.append("Resolve inconsistent digests for source " + row["id"])
    facts, origin = {}, {}
    for i, row in enumerate(claims):
        check(
            type(row) is dict
            and row.keys() == {"fact", "value", "source", "section"}
            and _id(row["source"])
            and row["source"] in ids
            and _text(row["section"], 128)
            and _text(row["fact"], 32),
            "each claim needs fact, value, known source and page or section locator",
        )
        key, value = _value(row["fact"], row["value"])
        if key in facts and facts[key] != value:
            conflicts.append(f"Claims {origin[key]} and {i} disagree on {key}")
        else:
            facts[key] = value
            origin.setdefault(key, i)
    return facts, origin


def _contract(spec, facts, origin, conflicts, gaps, checks):
    if type(spec) is dict:
        check(
            {"id", "base", "arch", "abi", "format"}
            <= spec.keys()
            <= {"id", "base", "arch", "abi", "format", "needs"}
            and _id(spec["id"])
            and _id(spec["base"])
            and all(_text(v, 200) for v in spec.values()),
            "invalid declared platform",
        )
        try:
            p = platforms.describe(spec)
        except ValueError as exc:
            p = {"name": spec["id"], "kind": "blocked", "blockers": [str(exc)], "handoff": False}
    else:
        p = platforms.describe(spec)
    if p["blockers"]:
        conflicts.extend(p["blockers"])
        checks.append(
            "Identify a matching ISA, calling convention and object writer. Add and test missing support before a handoff."
        )
    if p.get("declared"):
        checks.append("Confirm the declared platform against the base ABI with a real SDK caller.")
    required = ["arch"]
    if p["kind"] != "adapter":
        required += ["abi", "format", "endian"]
    if p.get("os") in _BOARD:
        required += ["cpu", "text_base", "text_bytes", "data_base", "data_bytes"]
    if p["kind"] == "sdk" or p.get("os") not in _BOARD and p["handoff"]:
        required += ["os", "sdk"]
    for field in required:
        if field not in facts:
            gaps.append("Cite " + field)
    for field in ("arch", "abi", "format", "os", "endian"):
        expected = "little" if field == "endian" and p["handoff"] else p.get(field)
        if expected is not None and field in facts and facts[field] != expected:
            conflicts.append(f"Claim {origin[field]} contradicts {p['name']} {field} ({expected})")
    core = re.sub(r"[-_ ]", "", facts.get("cpu", "").lower())
    if p.get("target") == "thumbv7m" and core in {
        "cm0",
        "cm0+",
        "cm0plus",
        "cortexm0",
        "cortexm0+",
        "cortexm0plus",
        "armv6m",
    }:
        conflicts.append("An ARMv6-M core cannot run the Thumb-2 backend.")
    if p.get("needs"):
        checks.append(p["needs"][:200])
    return p


def _memory(p, facts, actual, conflicts, gaps):
    """Check proposed half-open byte ranges, including the final addressed byte."""
    isa = p.get("target", p.get("arch"))
    width = 32 if isa in _SMALL else 64 if p["handoff"] else None
    end = 1 << (width or 64)
    windows = {}
    ranges = []
    for kind in ("text", "data"):
        base, size = facts.get(kind + "_base"), facts.get(kind + "_bytes")
        if base is None and size is None:
            continue
        if base is None or size is None:
            if p.get("os") not in _BOARD:
                gaps.append("Cite the complete " + kind + " window")
            if base is not None and base >= end or size is not None and size > end:
                conflicts.append(kind + " window exceeds address width")
            if size is not None and size < (actual.get(kind) or 0):
                conflicts.append(kind + " window too small")
            continue
        if base + size > end:
            conflicts.append(kind + " window exceeds address width")
        ranges.append((base, base + size, kind))
        needed = actual.get(kind)
        row = {"base": base, "bytes": size}
        if needed is not None:
            alignment = 16 if kind == "text" else actual["alignment"]
            pad = (-base) % alignment if needed else 0
            row.update(required=needed, padding=pad, remaining=size - needed - pad)
            if row["remaining"] < 0:
                conflicts.append(f"{kind} window short by {-row['remaining']} bytes")
        windows[kind] = row
    for key, value in facts.items():
        if key.startswith("mmio."):
            base, size = value["address"], value["bytes"]
            if base % size or base + size > end:
                conflicts.append("Unaligned or out-of-range " + key)
            ranges.append((base, base + size, key))
    for base, size, name in actual.get("registers", ()):
        for kind, window in windows.items():
            if base < window["base"] + window["bytes"] and base + size > window["base"]:
                conflicts.append(f"Program register {name} overlaps the {kind} window")
    high, owner = 0, ""
    for lo, hi, label in sorted(ranges):
        if lo < high:
            conflicts.append(f"Overlapping windows {owner} and {label}")
        if hi > high:
            high, owner = hi, label
    return {"address_bits": width, "windows": windows}


def _io(index, facts, conflicts, gaps, checks):
    touched = set()
    for item in index.p.items:
        if item.op in ("rdio", "wrio"):
            touched.add(item.values()["reg"])
    for reg in sorted(touched):
        claim = facts.get("mmio." + reg)
        if claim is None:
            gaps.append("Cite register address, width and effects for " + reg)
            continue
        spec = mmio.location(index, reg)
        for key in ("address", "bytes", "access", "read_action", "write_action"):
            if claim[key] != spec[key]:
                conflicts.append(f"Register {reg} {key} disagrees with the program")
    for name, steps in index.buses.items():
        row = facts.get("bus." + name)
        if row is None:
            gaps.append("Cite bus configuration and pin roles for " + name)
            continue
        proto, address, hz, mode = index.by[name].args
        if (row["protocol"], row["address"], row["mode"]) != (proto, address, mode):
            conflicts.append("Protocol, address or mode mismatch for " + name)
        if hz > row["max_hz"]:
            conflicts.append("Clock exceeds device limit for " + name)
        roles = {v.args[1] for v in steps if v.op == "pin"}
        if not roles.issubset(row["roles"]):
            conflicts.append("Missing auxiliary pin roles for " + name)
    if touched:
        checks.append(
            "Review every affected bit, alias, protection domain, side effect and reserved mask against the exact silicon revision."
        )
    if index.buses:
        checks.append(
            "Verify controller, pin routing, polarity, voltage, timing and transport ownership before binding a bus."
        )
    if any(v.op == "wait_cycles" for v in index.p.items):
        if "clock_hz" not in facts:
            gaps.append("Cite clock_hz for cycle waits")
        checks.append(
            "Check oscillator configuration and measure wait timing on the intended core."
        )
    return touched


def _image(index, profile, p, facts, conflicts, gaps, checks):
    fit = (
        {"status": "blocked", "blockers": []}
        if p["blockers"]
        else platforms.fit(index, profile["platform"])
    )
    conflicts.extend(fit["blockers"])
    largest = max((len(v.args[2]) for v in index.cases), default=0)
    required = max(index.span, largest)
    touched = _io(index, facts, conflicts, gaps, checks)
    image = {
        "status": fit["status"],
        "revision": index.p.revision(),
        "entry": index.p.entry,
        "word_bits": index.p.bits,
        "records": len(index.by),
        "cases": len(index.cases),
        "field_span": index.span,
        "max_case_bytes": largest,
        "data_bytes": required,
        "mmio_registers": len(touched),
        "buses": len(index.buses),
        "opaque": index.opaque,
    }
    if fit["status"] == "object":
        image.update(
            object=fit["files"][fit["object"]],
            text_bytes=fit["map"]["text_bytes"],
            text_offset=fit["map"]["text_offset"],
            symbol=fit["symbol"],
        )
        checks.append(
            "Link a matching caller and check the final section addresses, startup, stack, heap and reserved regions."
        )
    elif fit["status"] == "ram-candidate":
        image.update(code=fit["code"], text_bytes=fit["code"]["bytes"])
        gaps.append("A RAM candidate omits the loader, startup and final placement.")
    elif fit["status"] == "needs-binding":
        image["compute_bytes"] = fit.get("compute_bytes")
        gaps.append(
            "Select and bind the actual bus controller and pins. No application object was produced."
        )
    if fit["status"] == "blocked":
        checks.append("Resolve the program or backend blocker and repeat the in-memory encoding.")
    if index.opaque:
        gaps.append(
            "Independently audit opaque instructions, memory effects and calling convention."
        )
    if any(
        v.op in ("sum8", "at8", "at16", "at32", "at64", "put8", "put16", "put32", "put64")
        for v in index.p.items
    ):
        checks.append(
            "Bound runtime buffer lengths separately. The measured span covers declarations and saved cases."
        )
    if index.controls or index.assets or getattr(index, "services", None):
        checks.append("Bind the required UI, assets and services in the host or SDK wrapper.")
    checks.append(
        "Run known inputs through the linked target. Check returned words and changed bytes."
    )

    def ranges():
        for name in sorted(touched):
            reg = mmio.location(index, name)
            yield reg["address"], reg["bytes"], name

    return image, {
        "text": image.get("text_bytes"),
        "data": required,
        "alignment": index.p.bits // 8,
        "registers": ranges(),
    }


def _short(messages):
    return [s if len(s) <= 200 else s[:197] + "..." for s in messages[:10]]


def _audit(profile, index):
    digest = _digest(profile)
    conflicts, gaps = [], []
    checks = ["Check source digests, exact device revision and cited passages independently."]
    facts, origin = _parse(profile, conflicts)
    p = _contract(profile["platform"], facts, origin, conflicts, gaps, checks)
    unknowns = profile.get("unknowns", [])
    if unknowns:
        gaps.append("Resolve the caller's open questions.")
    image, actual = None, {}
    if index is not None:
        image, actual = _image(index, profile, p, facts, conflicts, gaps, checks)
    memory = _memory(p, facts, actual, conflicts, gaps)
    status = (
        "blocked"
        if conflicts
        else "incomplete"
        if gaps
        else "described"
        if index is None
        else "candidate"
    )
    return {
        "schema": "sweat.target.audit.v1",
        "id": profile["id"],
        "profile_sha256": digest,
        "device": profile["device"],
        "platform": p["name"],
        "status": status,
        "contract": {
            k: p[k]
            for k in ("kind", "base", "target", "arch", "abi", "format", "os", "words", "handoff")
            if k in p
        },
        "source_count": len(profile["sources"]),
        "claim_count": len(profile["claims"]),
        "evidence_verified": False,
        "physical_verified": False,
        "sdk_verified": False,
        "conflicts": _short(conflicts),
        "conflict_count": len(conflicts),
        "gaps": _short(gaps),
        "gap_count": len(gaps),
        "unknowns": unknowns.copy(),
        "checks": _short(checks),
        "memory": memory,
        "image": image,
    }


def inspect(profile):
    """Check citations, internal consistency and the named registry contract only."""
    return _audit(profile, None)


def assess(index, profile):
    """Dry-encode an indexed SWT5 program and compare it with the supplied claims."""
    check(isinstance(index, modules.Index), "expected a validated SWT5 index")
    return _audit(profile, index)


def _bindings(sources, arguments):
    """Resolve operator choices only. Never derive paths from references or URLs."""
    check(len(arguments) <= 12, "use at most 12 --source arguments")
    paths = {}
    for arg in arguments:
        key, sep, value = arg.partition("=")
        check(sep and _id(key) and value, "expected --source ID=LOCAL_PATH")
        check(key in sources, "unknown source id " + key)
        check(key not in paths, "duplicate source binding " + key)
        path = Path(value)
        check(
            value != "-"
            and value.isprintable()
            and not value.replace("\\", "/").startswith("//")
            and ":" not in value[len(path.drive) :],
            "expected a local document for " + key,
        )
        paths[key] = path

    # Check all regular-file sizes before opening even the first document.
    total, files = 0, {}
    for key in sources:
        if key not in paths:
            continue
        path = paths[key]
        try:
            before = path.lstat()
        except OSError:
            raise ValueError("cannot inspect local document for " + key) from None
        check(stat.S_ISREG(before.st_mode), "expected a regular file without a symlink for " + key)
        check(0 < before.st_size <= MAX_SOURCE_BYTES, "invalid source size for " + key)
        total += before.st_size
        check(total <= MAX_TOTAL_SOURCE_BYTES, "combined source documents exceed the byte limit")
        files[key] = path, before
    return files


def _source_digest(key, path, before):
    error = "local document changed during check for " + key

    def verify(current, reference):
        check(
            stat.S_ISREG(current.st_mode)
            and os.path.samestat(reference, current)
            and current.st_size == reference.st_size
            and current.st_mtime_ns == reference.st_mtime_ns,
            error,
        )

    flags = os.O_RDONLY
    for option in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY"):
        flags |= getattr(os, option, 0)
    digest = hashlib.sha256()
    try:
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            verify(opened, before)
            # Windows path and handle APIs can report different ctime fields
            # after an in-place edit. Compare each against its own snapshot.
            if os.name != "nt":
                check(opened.st_ctime_ns == before.st_ctime_ns, error)
            remaining = before.st_size
            while remaining:
                block = os.read(fd, min(remaining, 128 << 10))
                check(block, error)
                digest.update(block)
                remaining -= len(block)
            check(not os.read(fd, 1), error)
            finished = os.fstat(fd)
            verify(finished, opened)
            check(finished.st_ctime_ns == opened.st_ctime_ns, error)
            after = path.lstat()
            verify(after, before)
            check(after.st_ctime_ns == before.st_ctime_ns, error)
        finally:
            os.close(fd)
    except OSError:
        raise ValueError("cannot read local document for " + key) from None
    return digest.hexdigest()


def audit_local(profile, bindings, index=None):
    """CLI only. Compare exact file bytes after the ordinary path-free audit."""
    report = inspect(profile) if index is None else assess(index, profile)
    if not bindings:
        return report
    sources = {row["id"]: row["sha256"] for row in profile["sources"]}
    files = _bindings(sources, bindings)
    matched, mismatched, details = [], [], []
    unbound = [key for key in sources if key not in files]
    for key, (path, before) in files.items():
        actual = _source_digest(key, path, before)
        (matched if actual == sources[key] else mismatched).append(key)
        details.append(
            {"id": key, "bytes": before.st_size, "sha256": actual, "expected_sha256": sources[key]}
        )
    report["source_check"] = {
        "status": "mismatch" if mismatched else "partial" if unbound else "matched",
        "matched": matched,
        "mismatched": mismatched,
        "unbound": unbound,
        "files": details,
        "provenance_verified": False,
        "claims_verified": False,
    }
    if mismatched:
        report["status"] = "blocked"
        report["conflict_count"] += len(mismatched)
        report["conflicts"] = _short(
            ["Local SHA-256 mismatch for " + key for key in mismatched] + report["conflicts"]
        )
    if unbound:
        if report["status"] != "blocked":
            report["status"] = "incomplete"
        report["gap_count"] += len(unbound)
        report["gaps"] = _short(
            ["Bind a local document for " + key for key in unbound] + report["gaps"]
        )
    report["checks"][0] = (
        "Confirm document origin, exact device revision and cited passages independently."
    )
    return report

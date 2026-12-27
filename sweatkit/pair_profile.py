"""Portable requirements and records of a local native measurement."""

import hashlib
import json
import re
import struct

from . import pair_format as fmt
from .pair_format import require

REQUIRE = struct.Struct("<QHHH")
CALIB = struct.Struct("<32s32sQQQBBBB")
TOKEN = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,62}")


def _digest(obj):
    packed = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(packed.encode()).hexdigest()


def classes(hw):
    cpu = _digest(
        [
            hw.get("target"),
            hw.get("processor"),
            hw.get("cpu_details", {}),
            sorted(set(hw.get("features", []))),
            hw.get("translated_probe"),
        ]
    )
    gpus = sorted(
        (str(gpu.get("name", "")), str(gpu.get("backend", "")))
        for gpu in hw.get("gpus", [])
    )
    return dict(
        cpu_class=cpu,
        class_id=_digest(
            [
                cpu,
                hw.get("os_version"),
                hw.get("logical_cpus"),
                hw.get("ram_bytes"),
                gpus,
            ]
        ),
        physical_unit_verified=False,
        recommend_remeasure=True,
    )


def eligibility(p, hw):
    ids = classes(hw)
    spec = p.spec
    req = spec.get("requires") or {}
    reasons = []
    if spec["target"] != hw.get("target"):
        reasons.append("different OS or architecture")
    missing = sorted(set(req.get("features", [])) - set(hw.get("features", [])))
    if missing:
        reasons.append("missing or unverified CPU features")
    if req.get("min_ram_bytes", 0) > (hw.get("ram_bytes") or 0):
        reasons.append("insufficient or unverified memory")
    if req.get("min_cpus", 0) > (hw.get("logical_cpus") or 0):
        reasons.append("insufficient or unverified logical CPU count")
    if req.get("gpu") and not any(
        g.get("backend") == req["gpu"] for g in hw.get("gpus", [])
    ):
        reasons.append("required GPU backend unavailable")
    if ids["cpu_class"] in req.get("exclude_cpu", []):
        reasons.append("CPU class explicitly excluded")
    previous = spec.get("calibration")
    return dict(
        ids,
        allowed=not reasons,
        reasons=reasons,
        missing_features=missing,
        previous_class_match=(previous["class_id"] == ids["class_id"])
        if previous
        else None,
        scope="Declared capabilities only. Verify behavior and measure on each machine.",
    )


def requirements(req):
    fmt.keys(
        req, ("min_ram_bytes", "min_cpus", "gpu", "features", "exclude_cpu", "note")
    )
    out = {}
    for key, maximum in (("min_ram_bytes", (1 << 63) - 1), ("min_cpus", 65535)):
        if key in req:
            out[key] = fmt.number(req[key], maximum, "invalid " + key, 1)
    if "gpu" in req:
        gpu = req["gpu"]
        require(type(gpu) is str and TOKEN.fullmatch(gpu), "invalid GPU backend")
        out["gpu"] = gpu
    for key, pattern, limit in (("features", TOKEN, 64), ("exclude_cpu", fmt.SHA, 16)):
        if key in req:
            values = fmt.seq(req[key], limit, key)
            require(
                values
                and all(type(v) is str and pattern.fullmatch(v) for v in values)
                and len(values) == len(set(values)),
                "invalid " + key,
            )
            out[key] = sorted(values)
    if "note" in req:
        out["note"] = fmt.text(req["note"], 512, "invalid hardware note", False)
    require(
        "exclude_cpu" not in req or "note" in req,
        "explain CPU exclusions with an evidence note",
    )
    return out


def calibration(data):
    fields = (
        "class_id",
        "binary_sha256",
        "baseline_ns",
        "median_ns",
        "mad_ns",
        "rounds",
        "wins",
        "candidates",
        "selected",
    )
    fmt.keys(data, fields, fields)
    for k in fields[:2]:
        require(
            type(data[k]) is str and fmt.SHA.fullmatch(data[k]),
            "invalid calibration digest",
        )
    for k in fields[2:5]:
        fmt.number(
            data[k], 120_000_000_000, "invalid measurement", 0 if k == "mad_ns" else 1
        )
    rounds = fmt.number(data["rounds"], 31, "invalid round count", 5)
    fmt.number(data["wins"], rounds, "invalid wins")
    count = fmt.number(data["candidates"], 6, "invalid candidate count", 2)
    selected = fmt.number(data["selected"], count - 1, "invalid selected index")
    if selected:
        from .pair_tune import _minimum_wins

        threshold = _minimum_wins(rounds, count - 1)
        require(
            threshold is not None
            and data["wins"] >= threshold
            and 20 * data["median_ns"] <= 19 * data["baseline_ns"] + 20,
            "inconsistent measurement",
        )
    else:
        require(data["baseline_ns"] == data["median_ns"], "inconsistent baseline")
    return dict(data)


def write(spec, out, string):
    req = spec.get("requires")
    if req:
        features = req.get("features", [])
        exclusions = req.get("exclude_cpu", [])
        out.extend(
            REQUIRE.pack(
                req.get("min_ram_bytes", 0),
                req.get("min_cpus", 0),
                len(features),
                len(exclusions),
            )
        )
        string(req.get("gpu", ""))
        string(req.get("note", ""))
        for f in features:
            string(f)
        for v in exclusions:
            out.extend(bytes.fromhex(v))
    cal = spec.get("calibration")
    if cal:
        out.extend(
            CALIB.pack(
                bytes.fromhex(cal["class_id"]),
                bytes.fromhex(cal["binary_sha256"]),
                cal["baseline_ns"],
                cal["median_ns"],
                cal["mad_ns"],
                cal["rounds"],
                cal["wins"],
                cal["candidates"],
                cal["selected"],
            )
        )


def read(flags, take, string, digest):
    extra = {}
    if flags & 1:
        ram, cpus, nf, ne = take(REQUIRE)
        require(nf <= 64 and ne <= 16, "invalid hardware requirements")
        req = dict(
            min_ram_bytes=ram,
            min_cpus=cpus,
            gpu=string(),
            note=string(),
            features=[string() for _ in range(nf)],
            exclude_cpu=[take(struct.Struct("<32s"))[0].hex() for _ in range(ne)],
        )
        req = {k: v for k, v in req.items() if v}
        require(req and requirements(req) == req, "noncanonical hardware requirements")
        extra["requires"] = req
    if flags & 2:
        shape, binary, base, center, mad, rounds, wins, count, selected = take(CALIB)
        require(binary == digest, "measurement belongs to different bytes")
        extra["calibration"] = calibration(
            dict(
                class_id=shape.hex(),
                binary_sha256=binary.hex(),
                baseline_ns=base,
                median_ns=center,
                mad_ns=mad,
                rounds=rounds,
                wins=wins,
                candidates=count,
                selected=selected,
            )
        )
    return extra


def attach(winner, report, hw):
    """Describe the selected local run. Never synthesize or replace application bytes."""
    from . import pair

    winner = pair.parse(winner.binary, winner.sidecar)
    results = report["results"]
    index = fmt.number(report["selected"], len(results) - 1, "invalid selected index")
    baseline, row = results[0], results[index]
    local = eligibility(winner, hw)
    require(
        winner.artifact == row["artifact"]
        and fmt.sha(winner.binary) == row["binary_sha256"]
        and report["target"] == hw["target"] == winner.spec["target"]
        and local["allowed"],
        "winner or target changed",
    )
    if index:
        require(
            winner.spec["origin"] and winner.spec["origin"] == baseline.get("artifact"),
            "winner origin differs from baseline",
        )
        digest = baseline.get("binary_sha256")
        require(
            type(digest) is str and fmt.SHA.fullmatch(digest),
            "invalid baseline digest",
        )
        require(digest != row["binary_sha256"], "identical binary cannot win")
    for key, expected in (
        ("project", winner.spec["project"]),
        ("kind", winner.spec["kind"]),
        ("cases", len(winner.spec["checks"])),
        ("class_id", local["class_id"]),
        ("decisive", bool(index)),
    ):
        value = report.get(key, expected)
        require(
            type(value) is type(expected) and value == expected,
            f"inconsistent report {key}",
        )
    cal = calibration(
        dict(
            class_id=local["class_id"],
            binary_sha256=row["binary_sha256"],
            baseline_ns=baseline["median_ns"],
            median_ns=row["median_ns"],
            mad_ns=row["mad_ns"],
            rounds=report["rounds"],
            wins=row["wins"],
            candidates=len(results),
            selected=index,
        )
    )
    spec = dict(winner.spec, origin=baseline["artifact"], calibration=cal)
    return pair._remap(winner, spec)


def check_copy(path, source):
    """A variant must not unquarantine or re-enable an input."""
    import os
    from . import pair, pair_live

    app, meta = pair.paths(path, source.spec["target"], source.spec["kind"])
    pair_live._origin(app)
    pair_live._origin(meta)
    if os.name == "posix" and source.spec["kind"] != "bare":
        import stat

        require(
            app.lstat().st_mode & stat.S_IXUSR,
            "source application lacks execute permission",
        )

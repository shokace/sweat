"""Pure, bounded comparison of declared coverage across native applications."""

from . import pair
from .pair_format import require

MAX_PAGE = 8


def compare(source, destination, base, *, start=0, limit=MAX_PAGE):
    """Check integrity and compare named descriptions without executing any bytes.

    Items follow source order then destination additions, within each section.
    Count every change even when returning a single page. Keep exact hashes and
    names in the page so the client can retrieve details without guessing.
    """
    require(type(start) is int and start >= 0, "use a nonnegative start")
    require(type(limit) is int and 1 <= limit <= MAX_PAGE, "use limit 1..8")
    source = pair.parse(source.binary, source.sidecar)
    require(type(base) is str and source.artifact == base, "source artifact changed")
    destination = pair.parse(destination.binary, destination.sidecar)
    a, b = source.spec, destination.spec
    changes = []
    total = 0

    def record(kind, name, status, fields=(), old=None, new=None):
        nonlocal total
        if start <= total < start + limit:
            item = {"kind": kind, "name": name, "status": status}
            if fields:
                item["fields"] = fields
            if kind == "check" and (
                status != "modified" or "exit" in fields or "stdout_sha256" in fields
            ):
                for key, check in (("before", old), ("after", new)):
                    if check is not None:
                        item[key] = {
                            "exit": check["exit"],
                            "stdout_sha256": check["stdout_sha256"],
                        }
            changes.append(item)
        total += 1

    def compare_named(kind, old, new):
        shared = modified = expectations = arguments = 0
        for name, row in old.items():
            if name not in new:
                record(kind, name, "missing", old=row)
                continue
            shared += 1
            other = new[name]
            fields = [k for k in row if row[k] != other[k]]
            if fields:
                modified += 1
                expectations += int("exit" in fields or "stdout_sha256" in fields)
                arguments += int("args" in fields)
                record(kind, name, "modified", fields, row, other)
        for name, row in new.items():
            if name not in old:
                record(kind, name, "added", new=row)
        counts = {
            "source": len(old),
            "destination": len(new),
            "shared": shared,
            "missing": len(old) - shared,
            "added": len(new) - shared,
            "modified": modified,
            "unchanged": shared - modified,
        }
        if kind == "check":
            counts.update(
                changed_expectations=expectations, changed_arguments=arguments
            )
        return counts

    def features(spec):
        return {r["name"]: r for r in spec["ranges"] if r["kind"] == "feature"}

    feature_counts = compare_named("feature", features(a), features(b))
    check_counts = compare_named(
        "check",
        {r["name"]: r for r in a["checks"]},
        {r["name"]: r for r in b["checks"]},
    )
    # Dependencies are plain text. A changed declaration is one removal and
    # one addition, with no attempt to infer names or version compatibility.
    before, after = set(a["dependencies"]), set(b["dependencies"])
    shared = len(before & after)
    for label in a["dependencies"]:
        if label not in after:
            record("dependency", label, "missing")
    for label in b["dependencies"]:
        if label not in before:
            record("dependency", label, "added")

    def identity(p):
        return {
            "target": p.spec["target"],
            "project": p.spec["project"],
            "origin": p.spec["origin"],
            "artifact": p.artifact,
            "binary_sha256": pair.sha(p.binary),
        }

    return {
        "source": identity(source),
        "destination": identity(destination),
        "integrity": "both maps and executable digests verified",
        "same_project": a["project"] == b["project"],
        "origin_matches_source": b["origin"] == base,
        "different_target": a["target"] != b["target"],
        "requirements_changed": a.get("requires") != b.get("requires"),
        "features": feature_counts,
        "checks": check_counts,
        "dependencies": {
            "source": len(before),
            "destination": len(after),
            "shared": shared,
            "missing": len(before) - shared,
            "added": len(after) - shared,
        },
        "changes": changes,
        "total": total,
        "next": start + len(changes) if start + len(changes) < total else None,
        "executed": False,
        "equivalence": "unclaimed",
        "scope": "Declared features, requirements, check descriptions and dependencies only. Matching names do not prove behavior.",
    }

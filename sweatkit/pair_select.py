"""Bounded read-only projections over an already validated pair's map."""

import json

from .pair_format import MAX_RANGES, NAME, TYPES, number, require, text

MAX_BYTES = 8 << 10
DEFAULTS = {
    "ranges": ("name", "kind", "offset", "size"),
    "checks": ("name", "exit"),
    "dependencies": ("name",),
}
EXTRA = ("note", "links", "link_count")
FIELDS = {
    "ranges": DEFAULTS["ranges"] + EXTRA,
    "checks": DEFAULTS["checks"] + EXTRA + ("args", "stdout_sha256"),
    "dependencies": DEFAULTS["dependencies"],
}


def _filters(table, where):
    allowed = {"prefix", "contains"}
    if table != "dependencies":
        allowed.add("linked")
    if table == "ranges":
        allowed.add("kind")
    require(type(where) is dict and where.keys() <= allowed, "invalid filter for " + table)
    for key, value in where.items():
        text(value, 256, "use short nonempty filter text", False)
        if key == "kind":
            require(value in TYPES, "unknown range kind")
        if key == "linked":
            require(NAME.fullmatch(value), "linked requires an exact range name")
    contains = where.get("contains", "").casefold()
    return where.get("kind"), where.get("prefix"), where.get("linked"), contains


def _project(row, fields):
    out = {}
    for field in fields:
        if field == "link_count":
            out[field] = len(row["links"])
        elif field == "links":
            out[field] = row[field][:12]
            if len(row[field]) > 12:
                out["links_next"] = 12
        elif field == "args":
            out[field] = row[field].copy()
        elif field in row:  # Descriptive features have no byte span.
            out[field] = row[field]
    return out


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def select(p, table="ranges", where=None, fields=None, summary=None, start=0, limit=12, cancel=None):
    """AND the filters. Count all matches, then page in original map order.

    Prefix and outgoing linked names are case-sensitive. Contains case-folds
    names and notes. Dependencies are rows with a single name field.
    Summaries cover every match, independently of pagination.
    """
    require(type(table) is str and table in FIELDS, "unknown map table")
    spec = getattr(p, "spec", None)
    require(
        type(spec) is dict and type(spec.get(table)) is list and len(spec[table]) <= MAX_RANGES,
        "select requires a validated map",
    )
    require(
        summary is None or (type(summary) is str and summary in ("count", "kind")),
        "summary must be count or kind",
    )
    require(summary != "kind" or table == "ranges", "group by kind on ranges only")
    require(cancel is None or callable(cancel), "expected a local cancellation callback")
    number(start, MAX_RANGES, "invalid page start")
    number(limit, 64, "limit must be 1..64", 1)
    kind, prefix, linked, contains = _filters(table, {} if where is None else where)
    if fields is None:
        fields = DEFAULTS[table]
    else:
        require(summary is None, "choose fields or a summary")
        require(
            type(fields) is list and 0 < len(fields) <= len(FIELDS[table])
            and all(type(f) is str and f in FIELDS[table] for f in fields)
            and len(set(fields)) == len(fields),
            "select distinct fields from " + table,
        )

    def guard():
        if cancel is not None:
            require(not cancel(), "request cancelled")

    items, groups, total = [], {}, 0
    sizes, used = [], 0
    for index, value in enumerate(spec[table]):
        if index % 128 == 0:
            guard()
        row = {"name": value} if table == "dependencies" else value
        if kind and row["kind"] != kind:
            continue
        if prefix and not row["name"].startswith(prefix):
            continue
        if linked and linked not in row["links"]:
            continue
        if contains and not (
            contains in row["name"].casefold() or contains in row.get("note", "").casefold()
        ):
            continue
        if summary == "kind":
            key = row["kind"]
            groups[key] = groups.get(key, 0) + 1
        elif summary is None and total >= start and len(items) < limit and used < MAX_BYTES:
            out = _project(row, fields)
            sizes.append(_size(out) + int(bool(items)))  # Include the separating comma.
            used += sizes[-1]
            items.append(out)
        total += 1
    guard()
    if summary == "count":
        return {"total": total}
    if summary == "kind":
        return {"total": total, "kind": dict(sorted(groups.items()))}
    # Only now do we know the encoded lengths of the total and continuation.
    # Trim the tail without skipping a row or rejecting an exact fit.
    while True:
        end = start + len(items)
        page = {"total": total, "items": [], "next": end if end < total else None}
        if used + _size(page) <= MAX_BYTES:
            page["items"] = items
            return page
        require(len(items) > 1, "selected row exceeds 8 KiB, request fewer fields")
        items.pop()
        used -= sizes.pop()

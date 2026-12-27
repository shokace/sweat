"""Atomic module transactions and bounded, position-aware context for SWT5."""

from collections import defaultdict, deque
from dataclasses import replace

from .images import digest
from .modules import (
    BLOBS,
    CODE,
    IMMS,
    MAX_ITEMS,
    NUMBERS,
    READS,
    REFTYPES,
    SIG,
    Index,
    Item,
    Program,
    check,
    number,
    valid_name,
)


def rewrite(v, source, dest):
    def fix(name):
        return (
            dest + name[len(source) :] if name == source or name.startswith(source + ".") else name
        )

    args = tuple(
        fix(arg) if k in REFTYPES or (k in IMMS and type(arg) is str) else arg
        for k, arg in zip(SIG[v.op], v.args)
    )
    return replace(v, name=fix(v.name), args=args)


def patch(p, transaction):
    check(
        type(transaction) is dict
        and transaction
        and set(transaction)
        <= {"put", "drop", "rename", "entry", "bits", "replace", "before", "after"},
        "use put, drop, rename, entry, bits, replace, before or after",
    )
    whole = transaction.get("replace", False)
    check(type(whole) is bool, "replace must be boolean")
    entry = p.entry
    rows = list(p.items) if not whole else []
    rename = transaction.get("rename", {})
    check(type(rename) is dict and len(rename) <= 256, "rename requires a small path mapping")
    for previous, new in rename.items():
        check(
            valid_name(previous) and valid_name(new) and any(v.name == previous for v in rows),
            "rename expects an existing path and a new path",
        )
        check(not any(v.name == new for v in rows), "rename destination already exists")
        if entry == previous or entry.startswith(previous + "."):
            entry = new + entry[len(previous) :]
        rows = [rewrite(v, previous, new) for v in rows]
    entry = transaction.get("entry", entry)
    updates = transaction.get("put", [])
    drops = transaction.get("drop", [])
    check(
        type(updates) is list and type(drops) is list and all(valid_name(v) for v in drops),
        "put and drop must be arrays of records and paths",
    )
    check(len(updates) <= MAX_ITEMS, "too many changes")
    by = {v.name: v for v in rows}
    updates = list(map(Item.parse, updates))
    names = {v.name for v in updates}
    check(len(names) == len(updates) and len(drops) == len(set(drops)), "repeated change")
    check(set(drops) <= by.keys() and not names.intersection(drops), "missing or ambiguous removal")
    for key in drops:
        del by[key]
    # Insertion anchors are explicit. Replacing a record otherwise preserves its order.
    before, after = transaction.get("before", {}), transaction.get("after", {})
    check(
        type(before) is dict and type(after) is dict and not before.keys() & after.keys(),
        "use before or after mapping per inserted path",
    )
    placed = before.keys() | after.keys()
    check(placed <= names, "only put records can move")
    attached = defaultdict(list)
    by.update((v.name, v) for v in updates)
    for v in updates:
        if v.name in placed:
            side = "before" if v.name in before else "after"
            key = transaction[side][v.name]
            check(valid_name(key) and key in by and key not in placed, "missing or moving anchor")
            attached[key, side].append(v)
    out = []
    for key, v in by.items():
        if key in placed:
            continue
        out.extend(attached[key, "before"])
        out.append(v)
        out.extend(attached[key, "after"])
    return replace(p, items=tuple(out), entry=entry, bits=transaction.get("bits", p.bits))


def modify(p, name, value, arg=None, bit=None, width=1):
    index = Index(p)
    check(name in index.by, "missing record")
    changed = change_operand(index.by[name], value, arg, bit, width)
    return patch(p, {"put": [changed.row()]})


def change_operand(v, value, arg=None, bit=None, width=1):
    value = number(value)
    if arg is None:
        candidates = [k for k in SIG[v.op] if k in IMMS | {"word", "initial", "bytes"}]
        check(len(candidates) == 1, "choose one numeric or byte field using --arg")
        arg = candidates[0]
    check(
        arg in SIG[v.op] and arg in IMMS | NUMBERS | BLOBS,
        "select a stored integer or binary operand",
    )
    i = SIG[v.op].index(arg)
    args = list(v.args)
    old = args[i]
    check(type(old) in (bytes, int), "edit the referenced constant instead")
    if bit is not None:
        size = len(old) * 8 if type(old) is bytes else 64
        check(
            0 <= bit < size and 1 <= width <= min(64, size - bit) and value < 1 << width,
            "invalid bit range or replacement",
        )
        # A partial bit edit needs at most nine bytes, even on an 8 MiB asset.
        lo, hi = bit // 8, (bit + width + 7) // 8
        prev = int.from_bytes(old[lo:hi], "little") if type(old) is bytes else old
        shift = bit % 8 if type(old) is bytes else bit
        new = (prev & ~(((1 << width) - 1) << shift)) | (value << shift)
        args[i] = (
            old[:lo] + new.to_bytes(hi - lo, "little") + old[hi:] if type(old) is bytes else new
        )
    else:
        check(type(old) is int, "use bits or edit for binary fields")
        args[i] = value
    return replace(v, args=tuple(args))


def link(p, library, module, alias=None):
    idx = Index(library)
    check(module in idx.by and idx.by[module].op == "module", "select a module from the library")
    alias = alias or module
    check(valid_name(alias) and "." not in alias, "use a single new module name")
    check(p.bits == library.bits, "module word sizes differ")
    seen = set()
    todo = [module]
    contents = defaultdict(list)
    for v in library.items:
        contents[v.name.split(".")[0]].append(v)
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        seen.add(key)
        for v in contents[key]:
            todo.extend(dep.split(".")[0] for dep in v.refs())
    names = {v.name for v in p.items}
    items = list(p.items)
    for v in library.items:
        if v.name.split(".")[0] not in seen:
            continue
        v = rewrite(v, module, alias)
        check(v.name not in names, "link collision at " + v.name)
        names.add(v.name)
        items.append(v)
    return replace(p, items=tuple(items))


def difference(left, right):
    a = Index(left)
    b = Index(right)
    all_names = set(a.by) | set(b.by)
    changed = sorted(k for k in all_names if a.by.get(k) != b.by.get(k))
    seq = lambda idx, fn: [v.name for v in idx.functions.get(fn, [])]
    reorder = sorted(fn for fn in set(a.functions) | set(b.functions) if seq(a, fn) != seq(b, fn))
    return dict(
        records=changed,
        entry_changed=left.entry != right.entry,
        bits_changed=left.bits != right.bits,
        function_layouts=reorder,
        layout_changed=[v.name for v in left.items] != [v.name for v in right.items],
    )


def merge(ancestor, left, right):
    check(ancestor.project == left.project == right.project, "cannot merge unrelated programs")

    def choose(old, a, b, label):
        if a == b or b == old:
            return a
        if a == old:
            return b
        raise ValueError("merge conflict at " + label)

    # Preserve the order of instructions exactly. Never guess a new joint order.
    before, a, b = (Index(q) for q in (ancestor, left, right))
    names = choose(list(before.by), list(a.by), list(b.by), "record order")
    rows = [choose(before.by.get(k), a.by.get(k), b.by.get(k), k) for k in names]
    for k in before.by.keys() - set(names):
        choose(before.by.get(k), a.by.get(k), b.by.get(k), k)
    return Program(
        left.project,
        choose(ancestor.bits, left.bits, right.bits, "bits"),
        choose(ancestor.entry, left.entry, right.entry, "entry"),
        tuple(rows),
    )


def describe(c):
    idx = c.index
    modules = [
        {"name": v.name, "note": v.note, "members": len(idx.children[v.name])}
        for v in c.p.items
        if v.op == "module"
    ]
    return dict(
        format="SWT5",
        project=c.p.project.hex(),
        revision=c.revision,
        artifact=c.artifact,
        target=c.target,
        bits=c.p.bits,
        entry=c.p.entry,
        bytes=len(c.raw),
        records=len(c.p.items),
        semantic_bytes=len(c.p.encode()),
        native_bytes=len(c.image.data) if c.image else 0,
        memory_span=idx.span,
        call_depth=idx.depth,
        functions=len(idx.functions),
        variant=c.image.variant if c.image else 0,
        controls=len(idx.controls),
        canvas=idx.canvas.values() if idx.canvas else None,
        service_count=len(idx.services),
        seed_count=len(idx.seeds),
        cases=len(idx.cases),
        opaque=idx.opaque,
        absolute_mmio=idx.physical,
        register_count=len(idx.registers),
        modules=modules[:64],
        module_count=len(modules),
        validation="portable metadata only; use verify before trusting local machine offsets",
    )


def neighborhood(idx, fn, focus, budget):
    # Recover reaching register definitions even across a loop backedge or join.
    seq = idx.functions[fn]
    prev = defaultdict(list)
    for i, v in enumerate(seq):
        if i and seq[i - 1].op not in ("jump", "ret"):
            prev[v.name].append(seq[i - 1])
        if "step" in SIG[v.op]:
            prev[v.args[-1]].append(v)
    v = idx.by[focus]
    inputs = {arg for arg, k in zip(v.args, SIG[v.op]) if k in READS}
    if v.op == "call":
        inputs.update(("r0", "r1"))
    result = {}
    scanned = 0
    for reg in sorted(inputs):
        paths = set()
        seen = set()
        queue = deque([v])
        while queue and scanned < budget:
            item = queue.popleft()
            if item.name in seen:
                continue
            seen.add(item.name)
            scanned += 1
            if seq[0] == item:
                paths.add(fn)
            for source in prev[item.name]:
                if (SIG[source.op][:1] == ["dst"] and source.args[0] == reg) or (
                    source.op == "call" and reg == "r0"
                ):
                    paths.add(source.name)
                else:
                    queue.append(source)
        result[reg] = dict(definitions=sorted(paths)[:32], truncated=bool(queue or len(paths) > 32))
    return result


def context(c, name=None, offset=None, pc=None, search=None, depth=1, limit=32, start=0):
    idx = c.index
    check(
        0 <= depth <= 8 and 1 <= limit <= 512 and start >= 0, "depth 0..8, limit 1..512, start >=0"
    )
    check(
        sum(v is not None for v in (name, offset, pc, search)) <= 1, "choose one context selector"
    )
    textbase = c.text_offset()
    image = c.image
    if offset is not None:
        name = next(
            (k for k, (i, n) in idx.offset.items() if c.doc + i <= offset < c.doc + i + n), None
        )
        if name is None and textbase is not None:
            pc = offset - textbase
        check(name or pc is not None, "no record at this file offset")
    if pc is not None:
        check(image is not None, "no native code in portable image")
        name = next((k for k, (i, end) in image.ranges.items() if i <= pc < end), None)
        check(name, "offset outside a function")
    if name is not None:
        check(name in idx.by, "unknown path " + name)
    out = dict(
        format="SWT5",
        revision=c.revision,
        artifact=c.artifact,
        bits=c.p.bits,
        target=c.target,
        entry=c.p.entry,
        selected=name,
        registers=image.registers if image else {},
        code_file_offset=textbase,
        offset_scope="file, pc is relative to first function",
        memory_span=idx.span,
    )

    def row(k):
        v = idx.by[k]
        i, n = idx.offset[k]
        operands = {}
        pos = c.doc + i + 10 + len(k) + len(v.note.encode())
        for arg, key in zip(v.args, SIG[v.op]):
            tag, length = (
                (1, 8)
                if type(arg) is int
                else (2, len(arg.encode()))
                if type(arg) is str
                else (5, len(arg))
            )
            operands[key] = dict(offset=pos + tag, size=length)
            pos += tag + length
        d = dict(
            path=k,
            op=v.op,
            note=v.note,
            args={
                name: val.hex()
                if type(val) is bytes and len(val) <= 64
                else {"bytes": len(val), "digest": digest(val)}
                if type(val) is bytes
                else str(val)
                if type(val) is int and val >= 2**53
                else val
                for name, val in v.values().items()
            },
            offset=c.doc + i,
            record_bytes=n,
            operands=operands,
            uses=idx.edges[k],
            used_by=idx.users[k][:limit],
            consumer_count=len(idx.users[k]),
            members=len(idx.children[k]),
        )
        if image and k in image.ranges:
            pc, end = image.ranges[k]
            d.update(
                pc=pc,
                code_bytes=end - pc,
                hex=image.data[pc : min(pc + 64, end)].hex(),
                native_offset=pc + textbase if textbase is not None else None,
            )
            if k in image.bindings:
                d["result_binding"] = image.bindings[k]
            if k in image.ends:
                d["function_bytes"] = image.ends[k] - pc
        return d

    if search is not None:
        term = search.casefold()
        keys = [
            v.name for v in c.p.items if term in (v.name + " " + v.op + " " + v.note).casefold()
        ]
    elif name is None:
        keys = idx.children[""]
    else:
        selected = idx.by[name]
        if selected.op in CODE:
            out["register_inputs"] = neighborhood(idx, selected.parent, name, 10000)
        seen = {name}
        keys = [name]
        queue = deque([(name, 0)])
        while queue:
            k, d = queue.popleft()
            if d >= depth:
                continue
            related = idx.children[k] + idx.edges[k] + idx.users[k]
            for ref in related:
                if ref in seen:
                    continue
                seen.add(ref)
                keys.append(ref)
                queue.append((ref, d + 1))
    out.update(
        total=len(keys),
        next=start + limit if start + limit < len(keys) else None,
        records=[row(k) for k in keys[start : start + limit]],
    )
    return out

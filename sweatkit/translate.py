"""Bidirectional views of one SWT draft, shared by both MCP invocation styles.

File positions are local to a selected artifact or the unsigned draft. Stable
record identities, not numeric addresses, cross a revision or a CPU boundary.
"""

from . import address, inverse, model, modules, semantics, wire
from .mcp_binary import bounded, text
from .mcp_graph import GraphSession
from .model import check


def _region(view, name, kind, arg=None):
    return next((r for r in view.map.owned(name) if r["kind"] == kind and r["arg"] == arg), None)


class View:
    def __init__(self, draft, source, original):
        self.graph = isinstance(draft, GraphSession)
        self.source = source
        self.original = original
        if not self.graph:
            self.raw = source.raw
            self.map = address.AddressMap.for_native(source)
            self.format = "SWT5"
            self.doc = source.doc
            self.end = source.doc + modules.HEADER.unpack_from(self.raw, source.directory)[3]
            self.target = source.target
        else:
            self.target = draft.target
            if original:
                self.raw = draft.raw
            else:
                page = model.page([draft._head()], draft.target, draft.kernel, draft.gpu)
                self.raw = (
                    page
                    if draft.portable
                    else (
                        draft.raw[: draft.offset]
                        + page
                        + draft.raw[draft.offset + model.CAPACITY :]
                    )
                )
            self.map = address.AddressMap.for_graph(self.raw, source, draft.offset)
            self.format = "SWT4"
            self.doc = draft.offset + model.HEADER.size
            self.end = self.doc + model.HEADER.unpack_from(self.raw, draft.offset)[4]

    def header(self):
        return dict(
            format=self.format,
            target=self.target,
            size=self.map.size,
            scope="artifact" if self.original else "draft before signing",
            text=self.map.text_status,
            code_offset=self.map.text_offset,
            code_bytes=self.map.text_size,
        )

    def range(self, scope):
        if scope == "code":
            check(self.map.text_offset is not None, "no matched native code, use document or file")
            return self.map.text_offset, self.map.text_size
        if scope == "document":
            return self.doc, self.end - self.doc
        check(scope == "file", "choose code, document or file")
        return 0, len(self.raw)

    def locate(self, offset, pc, address, base, bit):
        check(
            sum(v is not None for v in (offset, pc, address)) == 1,
            "choose offset, pc or address with base",
        )
        check(
            (address is None) == (base is None), "supply both address and generated-text load base"
        )
        if address is not None:
            pc = modules.number(address) - modules.number(base)
        return self.map.at(offset, bit) if offset is not None else self.map.pc(pc, bit)


def _identity(draft, old=False):
    if isinstance(draft, GraphSession):
        draft._require()
        if old:
            check(draft.original, "no original artifact")
            return draft.original[0].graph, True
        return draft.graph, not draft.changed()
    if old:
        check(draft.old, "no original artifact")
        return draft.old, True
    c = draft._view()
    return c, c is draft.old


def _deltas(left, right, scope, start, limit, budget):
    """Report contiguous physical replacements by section position, not an LCS."""
    a, n = left.range(scope)
    b, m = right.range(scope)
    stop = max(n, m)
    bounded(start, 0, stop)
    bounded(limit, 1, 16)
    pos = start
    hunks = []
    count = 0
    data1 = memoryview(left.raw)[a : a + n]
    data2 = memoryview(right.raw)[b : b + m]
    # Skip equal pages in C. Bound both the work and output of a dense scan.
    edge = min(stop, start + (2 << 20))
    budget.work((edge - start) // 32)
    while pos < edge and len(hunks) < limit:
        if pos < min(n, m):
            end = min(pos + 4096, edge, n, m)
            if data1[pos:end] == data2[pos:end]:
                pos = end
                continue
            while pos < end and data1[pos] == data2[pos]:
                pos += 1
        lo = pos
        while pos < min(lo + 64, edge) and (pos >= min(n, m) or data1[pos] != data2[pos]):
            pos += 1
        if pos == lo:
            continue

        def part(view, base, length, data):
            if lo >= length:
                return None
            row = view.map.at(base + lo)
            return dict(
                offset=base + lo,
                owner=row["owner"],
                arg=row["arg"],
                kind=row["kind"],
                hex=data[lo:pos].hex(),
            )

        count += pos - lo
        hunks.append(dict(start=lo, before=part(left, a, n, data1), after=part(right, b, m, data2)))
    return dict(
        section=scope,
        before_bytes=n,
        after_bytes=m,
        start=start,
        through=pos,
        changed_bytes=count,
        hunks=hunks,
        next=pos if pos < stop else None,
        scope="positional byte changes on this page, " + right.header()["scope"],
    )


class Bridge:
    def __init__(self, request):
        self.request = request
        self.d = request.draft
        self.graph = isinstance(self.d, GraphSession)
        self.fmt = "SWT4" if self.graph else "SWT5"
        self.original = self.current = None

    def _view(self, old=False):
        ref, original = _identity(self.d, old)
        cached = self.original if original else self.current
        if cached is not None and ref is cached.source:
            return cached
        self.request.work(len(ref.nodes if self.graph else ref.index.by))
        view = View(self.d, ref, original)
        if original:
            self.original = view
        else:
            self.current = view
        return view

    def _owner(self, name):
        return self.d._resolve(name) if self.graph else text(name)

    def explain(self, name):
        if self.graph:
            key = self._owner(name)
            item = self.d.graph.nodes[key]
            binding = semantics.graph_bindings(self.d.graph.nodes, key)
            bits = 64
        else:
            idx = self.d._flush()
            item = self.d._item(name)
            binding = semantics.bindings(idx, item.name)
            bits = idx.p.bits
        return dict(contract=semantics.describe(self.fmt, item.op, bits), binding=binding)

    def effects(self, query="", limit=16, start=0):
        needle = text(query).casefold()
        items = self.d.graph.nodes if self.graph else self.d._flush().by
        self.request.work(len(items))
        cached = {}
        bounded(start, 0, modules.MAX_ITEMS)
        bounded(limit, 1, 128)
        matches = []
        total = 0
        for key, v in items.items():
            if v.op not in cached:
                cached[v.op] = semantics.describe(self.fmt, v.op)["effects"]
            tags = cached[v.op]
            if any(needle in tag.lower() for tag in tags):
                if start <= total < start + limit:
                    matches.append(dict(path=str(key), op=v.op, effects=tags))
                total += 1
        return dict(
            records=matches, total=total, next=start + limit if start + limit < total else None
        )

    def record(self, name, start=0, limit=256):
        view = self._view()
        key = self._owner(name)
        regions = view.map.owned(key)
        pos = next(r["offset"] for r in regions if r["kind"] == "record")
        size = model.RECORD.size if self.graph else self.d.index.offset[key][1]
        return dict(
            format=self.fmt,
            path=str(key),
            offset=pos,
            **wire.chunk(view.raw[pos : pos + size], start, limit),
        )

    def ingest(self, hex, options=None):
        opts = {} if options is None else options
        check(type(opts) is dict and "put" not in opts, "options are edit fields other than put")
        rows = wire.rows(wire.binary(hex), self.fmt)
        self.d.edit(dict(put=rows, **opts))
        return dict(records=len(rows), format=self.fmt)

    def layout(self, name=None, offset=0, limit=12):
        view = self._view()
        if name is None:
            page = view.map.regions(offset, bounded(limit, 1, 64))
        else:
            key = self._owner(name)
            regions = view.map.owned(key)
            bounded(offset, 0, len(view.raw))
            regions = [r for r in regions if r["offset"] + r["size"] > offset]
            bounded(limit, 1, 64)
            page = dict(
                regions=regions[:limit],
                next=regions[limit]["offset"] if len(regions) > limit else None,
            )
        return dict(**view.header(), **page)

    def at(self, offset=None, *, pc=None, address=None, base=None, bit=0, size=16):
        view = self._view()
        r = view.locate(offset, pc, address, base, bit)
        i = r["offset"] + r["byte"]
        end = r["offset"] + r["size"]
        out = dict(
            **view.header(),
            position=i,
            region=r,
            bit_value=(view.raw[i] >> bit) & 1,
            hex=view.raw[i : min(i + bounded(size, 1, 4096), end)].hex(),
            edit="derived or structural",
        )
        if r["owner"] is not None:
            contract = semantics.describe(self.fmt, r["op"])
            out.update(description=contract["description"], effects=contract["effects"])
            if r["kind"] == "operand":
                out["edit"] = "payload"
                if r["encoding"] in ("u32", "u64"):
                    out["value"] = int.from_bytes(view.raw[r["offset"] : end], "little")
                elif r["encoding"] == "utf8":
                    out["value"] = view.raw[r["offset"] : end].decode()
            elif r["kind"] == "code" and r["op"] in ("rdio", "wrio"):
                out.update(
                    edit="edit register declaration or instruction",
                    peripheral=semantics.bindings(self.d.index, r["owner"])["peripheral"],
                )
            elif r["kind"] == "code" and r["op"] in modules.CODE:
                idx = self.d.index
                related = []
                for use, name, key in inverse.inputs(idx, idx.by[r["owner"]]):
                    span = _region(view, name, "operand", key)
                    if span:
                        related.append(
                            dict(
                                operand=use,
                                path=name,
                                arg=key,
                                offset=span["offset"],
                                value=idx.by[name].values()[key],
                                consumers=len(idx.users.get(name, ())),
                            )
                        )
                out.update(edit="verified inverse", sources=related)
            if r["op"] == "native":
                out["edit"] = (
                    "opaque device bytes"
                    if self.request.api.device == view.target
                    else "inspect only"
                )
        return out

    def delta(self, section="code", start=0, limit=8):
        return _deltas(self._view(True), self._view(), section, start, limit, self.request)

    def patch(
        self,
        offset=None,
        expected=None,
        data=None,
        mask=None,
        via=None,
        *,
        pc=None,
        address=None,
        base=None,
    ):
        """Compare and replace, one field only. Keep the semantic source authoritative."""
        view = self._view()
        row = view.locate(offset, pc, address, base, 0)
        owner = row["owner"]
        check(owner is not None, "headers, checksums, padding and host bytes are not writable")
        expect = wire.binary(expected, 4096)
        payload = wire.binary(data, 4096)
        check(
            len(payload) == len(expect) and row["byte"] + len(expect) <= row["size"],
            "replace equal bytes inside a single region",
        )
        start = row["offset"] + row["byte"]
        end = start + len(payload)
        check(view.raw[start:end] == expect, "expected bytes differ, locate the record again")
        if mask is not None:
            selection = wire.binary(mask, 4096)
            check(len(selection) == len(payload), "mask length must match data")
            payload = bytes(x ^ ((x ^ y) & m) for x, y, m in zip(expect, payload, selection))
        check(expect != payload, "patch would not change these bytes")
        name = owner
        key = row["arg"]
        if row["kind"] == "code" and row["encoding"] == "generated":
            c = view.source
            check(row["op"] in modules.CODE, "function prologues are derived")
            wanted = (
                view.raw[row["offset"] : start]
                + payload
                + view.raw[end : row["offset"] + row["size"]]
            )
            self.request.work(len(c.index.by))
            new = inverse.lift(c.image, owner, wanted, via)
            name = new.name
            old = c.index.by[name]
            changed = [k for k, v in old.values().items() if new.values().get(k) != v]
            key = changed[0] if old.op == new.op and len(changed) == 1 else None
            self.d.pending[name] = new
            resulting = self._view()
            hit = _region(resulting, owner, "code")
            check(
                hit
                and hit["size"] == len(wanted)
                and resulting.raw[hit["offset"] : hit["offset"] + len(wanted)] == wanted,
                "requested CPU bytes do not round trip through this record",
            )
            new_offset = hit["offset"] + row["byte"]
        else:
            check(via is None, "via is only for generated CPU instructions")
            check(
                row["kind"] == "operand"
                or row["kind"] == "code"
                and row["encoding"] == "native"
                or row["kind"] == "record"
                and row["field"] in ("note", "label", "opcode"),
                "use edit for structural changes, descriptors and integrity bytes are derived",
            )
            if row["kind"] == "code":
                check(
                    self.request.api.device == view.target,
                    "opaque device edits require matching --device",
                )
                region = _region(view, owner, "operand", "bytes")
                loc = region["offset"] + row["byte"]
            else:
                loc = start
            if self.graph:
                pos = next(r["offset"] for r in view.map.owned(owner) if r["kind"] == "record")
                size = model.RECORD.size
            else:
                pos, size = self.d.index.offset[name]
                pos += view.doc
            check(pos <= loc and loc + len(payload) <= pos + size, "not a record payload")
            raw = view.raw[pos:loc] + payload + view.raw[loc + len(payload) : pos + size]
            if self.graph:
                self.d.edit({"put": wire.rows(raw, "SWT4")})
            else:
                try:
                    v = modules.Item.decode(raw)
                except (UnicodeError, IndexError):
                    raise ValueError("replacement lacks a canonical encoding") from None
                check(v.name == name, "use edit to rename")
                self.d.pending[name] = v
            resulting = self._view()
            if self.graph:
                new_offset = (
                    next(r["offset"] for r in resulting.map.owned(owner) if r["kind"] == "record")
                    + loc
                    - pos
                )
            elif row["kind"] == "code":
                new_offset = _region(resulting, owner, "code")["offset"] + row["byte"]
            else:
                new_offset = resulting.doc + self.d.index.offset[name][0] + loc - pos
        check(
            resulting.raw[new_offset : new_offset + len(payload)] == payload,
            "requested bytes did not round trip through the binary",
        )
        users = self.d._users[name] if self.graph else self.d.index.users.get(name, ())
        return dict(
            path=str(name),
            arg=key,
            owner=str(owner),
            offset=start,
            draft_offset=new_offset,
            bytes=len(payload),
            verified=True,
            consumer_count=len(users),
            consumers=list(map(str, users[:8])),
            scope="exact draft range, shared consumers and integrity fields can also change",
        )

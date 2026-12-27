"""A request-local SWT4 editor. Only the host can supply bytes and publish a file.

A transaction can change records, the output ID and the canvas together, e.g.
{"put": [{"id": 2, "value": "0x88ccff"}, {"id": 8, "op": "clear", "inputs": [2]}],
 "remove": [9], "output": 8, "width": 320, "height": 200}.
Each ID may occur once. Omitted fields survive an update to the same operation.
Switching operations keeps the label but resets the inputs and immediate.
"""

import re
from collections import deque
from dataclasses import replace

from . import history, images, model
from .model import Graph, Node, Revision, check

SCALARS = ("constant", "state")
ARGS = {op: fields.split() for op, fields in model.SPEC}
FIRST_RECORD = model.HEADER.size + 16 + 64 + model.STATE.size


def catalog():
    """Expose signatures on demand. None of the operation names are callable attributes."""
    rows = [
        (
            "init(title='', width=0, height=0)",
            (
                "Create a portable SWT4 page. ID 1 is constant zero, title its label. "
                "Example sw.init('sky',320,200)"
            ),
        ),
        (
            "info()",
            "Summarize the SWT4 canvas, output, target, project, revision and input artifact.",
        ),
        (
            "find(query='', op='', limit=64, start=0)",
            "Find IDs by label, ID or operation. Returns decimal strings. Example sw.find(op='circle')",
        ),
        (
            "get(name)",
            (
                "Inspect a record by ID or unique label, its inputs, consumers and byte offsets. "
                "Example sw.get('ball')['inputs']['rgb'] returns the color source ID."
            ),
        ),
        (
            "context(name=None, depth=1, limit=8, start=0, search=None, offset=None)",
            "Trace dependencies and consumers by name or file byte offset. Example sw.context('ball')",
        ),
        (
            "set(name, value, arg=None)",
            "Change a constant or initial state, or rewire a named input. Example sw.set('sky',0x88ccff)",
        ),
        (
            "bits(name, bit, width, value, arg=None)",
            "Replace bits of a u64 immediate or named u32 input ID. Bit zero is least significant.",
        ),
        (
            "edit(tx)",
            (
                "Atomic graph patch. put holds {id,op,inputs,value,label}, remove holds IDs. "
                "Optional output, width and height. Existing ops accept partial updates. "
                'Example sw.edit({"put":[{"id":2,"op":"clear","inputs":[1]}],"output":2})'
            ),
        ),
        ("test()", "Validate graph and round-trip the binary page without executing the program."),
        ("diff()", "List changed record IDs and whether the canvas or output ID changed."),
    ]
    result = [
        {
            "name": "sw." + sig.split("(")[0],
            "signature": "sw." + sig,
            "description": desc,
            "kind": "SWT4",
        }
        for sig, desc in rows
    ]
    for row in model.catalog():
        op, fields = row["op"], row["inputs"]
        operands = ", ".join(fields)
        desc = f"{row['effect']} record, opcode {row['opcode']}."
        operand = ""
        if fields:
            desc += f" Supply the input IDs for {operands} in this order."
            operand += ', "inputs":[' + operands + "]"
        else:
            desc += " Takes no input IDs."
        if row["immediate"]:
            desc += " Accepts a u64 value."
            operand += ', "value":value'
        if op == "state":
            desc += " Only state can read a later ID."
        if op in model.DRAW:
            desc += " Canvas color is a 0xRRGGBB constant or computed value."
        sig = 'sw.edit({"put":[{"id":id, "op":"' + op + '"' + operand + "}]})"
        result.append({"name": op, "signature": sig, "description": desc, "kind": "SWT4"})
    return result


def _unsigned(value, width):
    if type(value) is str and re.fullmatch(r"[0-9]{1,20}|0[xX][a-fA-F0-9]{1,16}", value):
        value = int(value, 16 if value[:2].lower() == "0x" else 10)
    check(type(value) is int and 0 <= value < 1 << width, f"expected an unsigned {width}-bit value")
    return value


def _id(value):
    key = _unsigned(value, 32)
    check(key > 0, "SWT4 node IDs start at 1")
    return key


def _label(text):
    check(
        type(text) is str
        and len(text) <= 24
        and text.isprintable()
        and len(text.encode("utf-8")) <= 24,
        "expected up to 24 printable UTF-8 bytes",
    )
    return text


def _bounds(limit, start):
    check(
        type(limit) is int
        and 1 <= limit <= model.MAX_NODES
        and type(start) is int
        and 0 <= start <= model.MAX_NODES,
        "SWT4 limit must be 1..256 and start 0..256",
    )


def _node(row, key, old):
    check(set(row) <= {"id", "op", "inputs", "value", "label"}, "unknown SWT4 node field")
    op = row.get("op", old.op if old else None)
    check(type(op) is str and op in ARGS, "expected an SWT4 operation")
    label = _label(row.get("label", old.label if old else ""))
    same = old and old.op == op
    inputs = old.inputs if same else ()
    if "inputs" in row:
        refs = row["inputs"]
        check(type(refs) is list and len(refs) == len(ARGS[op]), "wrong input list for " + op)
        inputs = tuple(_id(i) for i in refs)
    value = _unsigned(row.get("value", old.value if same else 0), 64)
    return Node(key, op, inputs, value, label)


class GraphSession:
    """Hold verified edits in memory until the host commits the whole request."""

    def __init__(self, raw):
        self.raw = raw
        self.original = []
        self.graph = None
        self._verified = False
        if raw is not None:
            check(type(raw) is bytes and len(raw) <= images.MAX_FILE, "invalid SWT4 image size")
            self.original, self.target, self.kernel, self.gpu, self.offset = model.extract(raw)
            self.portable = self.offset == 0 and len(raw) == model.CAPACITY
            self.artifact = images.digest(raw)
            self.project = self.original[0].project
            self._stage(self.original[0].graph)

    def init(self, title="", width=0, height=0, *, target="linux-x86_64"):
        check(self.graph is None, "a program already exists")
        check(target in model.TARGETS, "unsupported SWT4 target hint")
        graph = Graph({1: Node(1, "constant", label=_label(title))}, 1, width, height)
        self._stage(graph)
        self.project = model.create(graph)[0].project
        self.artifact = None
        self.offset = self.kernel = self.gpu = 0
        self.portable = True
        self.target = target

    def _require(self):
        check(self.graph is not None, "open a program or use sw.init first")

    def changed(self):
        return self.graph is not None and (
            not self.original or self.graph != self.original[0].graph
        )

    def _head(self):
        self._require()
        return Revision(self.project, self.graph) if self.changed() else self.original[0]

    def _stage(self, graph):
        check(type(graph.width) is int and type(graph.height) is int, "expected integer dimensions")
        graph.encode()  # Check all references, operand widths, canvas and output together.
        self.graph = graph
        self._positions = {key: i for i, key in enumerate(sorted(graph.nodes))}
        self._users = {key: [] for key in graph.nodes}
        for key in self._positions:
            for source in set(graph.nodes[key].inputs):
                self._users[source].append(key)

    def verify(self):
        """Check the exact incoming image once. No bytes from it are executed."""
        self._require()
        if self.raw is not None and not self._verified:
            if self.portable:
                page = model.page(self.original, self.target, self.kernel, self.gpu, legacy=True)
                check(page == self.raw, "noncanonical SWT4 page")
            else:
                images.verified(self.raw)
            self._verified = True
        return {
            "verified": True,
            "scope": "page" if self.portable else "host and page",
            "artifact": self.artifact,
        }

    def info(self):
        head = self._head()
        out = {
            "format": "SWT4",
            "project": self.project.hex(),
            "revision": head.id,
            "target": self.target,
            "representation": "portable" if self.portable else "executable",
            "canvas": [self.graph.width, self.graph.height],
            "records": len(self.graph.nodes),
            "output": self.graph.output,
            "page_offset": self.offset,
            "changed": self.changed(),
            "input_verified": self._verified,
        }
        if not out["changed"]:
            out["artifact"] = self.artifact
        return out

    def _resolve(self, name):
        self._require()
        if type(name) is str and not (name.isascii() and name.isdecimal()):
            check(name and len(name) <= 24, "expected a record ID or nonempty label")
            keys = [v.id for v in self.graph.nodes.values() if v.label == name]
            check(len(keys) == 1, "missing or ambiguous label, use the numeric ID")
            return keys[0]
        key = _id(name)
        check(key in self.graph.nodes, "unknown SWT4 node ID")
        return key

    def find(self, query="", op="", limit=64, start=0):
        self._require()
        _bounds(limit, start)
        check(type(query) is str and len(query) <= 128, "expected a short SWT4 search string")
        check(type(op) is str and (not op or op in ARGS), "invalid SWT4 operation filter")
        term = query.casefold()
        keys = [
            str(k)
            for k, v in sorted(self.graph.nodes.items())
            if (not op or v.op == op) and term in f"{k} {v.op} {v.label}".casefold()
        ]
        return keys[start : start + limit]

    def get(self, name):
        key = self._resolve(name)
        node = self.graph.nodes[key]
        start = self.offset + FIRST_RECORD + self._positions[key] * model.RECORD.size
        inputs = dict(zip(ARGS[node.op], node.inputs))
        users = list(map(str, self._users[key]))
        row = {
            "id": key,
            "path": str(key),
            "label": node.label,
            "op": node.op,
            "inputs": inputs,
            "args": inputs.copy(),
            "note": node.label,
            "uses": list(map(str, node.inputs)),
            "used_by": users,
            "consumer_count": len(users),
            "offset": start,
            "record_bytes": model.RECORD.size,
            "input_offsets": {field: start + 8 + 4 * i for i, field in enumerate(inputs)},
        }
        if node.op in SCALARS:
            # Keep all 64 bits available for guest arithmetic. The MCP response
            # encoder converts wide integers to decimal strings on the wire.
            row.update(value=node.value, immediate_offset=start + 32)
            row["args"]["value"] = row["value"]
        return row

    def context(self, name=None, depth=1, limit=8, start=0, search=None, offset=None):
        self._require()
        _bounds(limit, start)
        check(type(depth) is int and 0 <= depth <= 8, "SWT4 depth must be 0..8")
        check(
            sum(v is not None for v in (name, search, offset)) <= 1, "choose one context selector"
        )
        keys = list(self._positions)
        if offset is not None:
            check(type(offset) is int, "expected an integer byte offset")
            i = (offset - self.offset - FIRST_RECORD) // model.RECORD.size
            check(0 <= i < len(keys), "offset outside SWT4 records")
            name = keys[i]
        selected = None
        if name is not None:
            selected = self._resolve(name)
            keys = []
            seen = {selected}
            queue = deque([(selected, 0)])
            while queue:
                key, distance = queue.popleft()
                keys.append(key)
                if distance < depth:
                    for nxt in (*self.graph.nodes[key].inputs, *self._users[key]):
                        if nxt not in seen:
                            seen.add(nxt)
                            queue.append((nxt, distance + 1))
        elif search is not None:
            keys = self.find(search, limit=model.MAX_NODES)
        out = {
            "format": "SWT4",
            "revision": self._head().id,
            "selected": str(selected) if selected else None,
            "total": len(keys),
            "next": start + limit if start + limit < len(keys) else None,
            "records": [self.get(k) for k in keys[start : start + limit]],
        }
        if self.changed():
            out["scope"] = "draft"
        else:
            out["artifact"] = self.artifact
        return out

    def _operand(self, name, arg):
        node = self.graph.nodes[self._resolve(name)]
        if node.op in SCALARS and arg in (None, "value"):
            return node, None, node.value
        check(type(arg) is str and arg in ARGS[node.op], "choose a constant, state or named input")
        index = ARGS[node.op].index(arg)
        return node, index, node.inputs[index]

    def set(self, name, value, arg=None):
        self.verify()
        node, index, _ = self._operand(name, arg)
        if index is None:
            node = replace(node, value=_unsigned(value, 64))
        else:
            inputs = list(node.inputs)
            inputs[index] = _id(value)
            node = replace(node, inputs=tuple(inputs))
        self._stage(replace(self.graph, nodes={**self.graph.nodes, node.id: node}))

    def bits(self, name, bit, width, value, arg=None):
        self._require()
        _, index, old = self._operand(name, arg)
        size = 64 if index is None else 32
        check(
            type(bit) is int
            and type(width) is int
            and 0 <= bit < size
            and 1 <= width <= size - bit,
            "bit range outside operand",
        )
        mask = ((1 << width) - 1) << bit
        self.set(name, (old & ~mask) | (_unsigned(value, width) << bit), arg)

    def edit(self, tx):
        self.verify()
        check(
            type(tx) is dict
            and tx
            and set(tx) <= {"put", "remove", "drop", "output", "width", "height"},
            "use put, remove, output, width or height",
        )
        check(not ("remove" in tx and "drop" in tx), "use one removal list")
        puts, drops = tx.get("put", []), tx.get("remove", tx.get("drop", []))
        check(
            all(type(rows) is list and len(rows) <= model.MAX_NODES for rows in (puts, drops)),
            "put and remove require arrays of at most 256 records",
        )
        nodes = self.graph.nodes.copy()
        changed = set()
        for item in drops:
            key = _id(item)
            check(key in nodes, "missing or repeated removal")
            del nodes[key]
            changed.add(key)
        for row in puts:
            check(type(row) is dict and "id" in row, "put requires records with an ID")
            key = _id(row["id"])
            check(key not in changed, "use one edit per SWT4 node ID")
            nodes[key] = _node(row, key, nodes.get(key))
            changed.add(key)
        self._stage(
            Graph(
                nodes,
                _id(tx.get("output", self.graph.output)),
                tx.get("width", self.graph.width),
                tx.get("height", self.graph.height),
            )
        )

    def diff(self):
        self._require()
        base = self.original[0].graph if self.original else Graph({}, 0)
        return {
            "records": [str(k) for k in model.changes(base, self.graph)],
            "output_changed": base.output != self.graph.output,
            "canvas_changed": (base.width, base.height) != (self.graph.width, self.graph.height),
        }

    def test(self):
        head = self._head()
        page = model.page([head], self.target, self.kernel, self.gpu)
        chain, target, kernel, gpu, _ = model.extract(page)
        check(
            (chain, target, kernel, gpu)
            == ([history.current(head)], self.target, self.kernel, self.gpu),
            "SWT4 page round trip failed",
        )
        return {
            "valid": True,
            "records": len(self.graph.nodes),
            "revision": head.id,
            "scope": "graph and page round trip only",
        }

    def validate(self):
        self.test()

    def publish(self, path, hw, guard):
        """Host-only. Recheck the original artifact under the writer lock."""
        check(callable(guard), "publication requires a host guard")
        check(self.changed(), "no SWT4 change to publish")
        self.verify()
        self.test()
        if not self.portable and self.target == hw["target"]:
            ram, gpu = images.estimate(self.graph, self.gpu)
            check(
                ram <= hw["ram_budget_bytes"] and gpu <= hw["gpu_budget_bytes"],
                "edited app exceeds hardware budget",
            )
        renderer = "metal" if self.gpu else "cpu" if self.graph.width else "none"
        settings = {"target": self.target, "kernel": self.kernel, "renderer": renderer}
        result = images.publish(
            path,
            [self._head()] + self.original,
            settings,
            expected=self.artifact,
            portable=self.portable,
            guard=guard,
        )
        return {
            "format": "SWT4",
            "revision": result["revision"],
            "artifact": result["artifact"],
            "bytes": result["size"],
            "target": self.target,
            "history": result["history"],
        }

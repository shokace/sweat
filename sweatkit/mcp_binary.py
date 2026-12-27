"""In-memory draft for one program. There is no guest-callable publish operation."""

from dataclasses import replace

from . import author, bus, device, native, starters
from .images import digest
from .modules import DEVICES, HEADER, MAX_ITEMS, PLATFORMS, Index, Item, Program, check
from .sim import simulate


def bounded(value, lo, hi):
    check(type(value) is int and lo <= value <= hi, f"expected integer {lo}..{hi}")
    return value


def text(s, n=256):
    check(type(s) is str and len(s) <= n, "expected short text")
    return s


def inspectable(c):
    check(not c.index.opaque, "opaque instructions are outside the MCP workspace API")
    return c


def outward(arg):
    if type(arg) is bytes:
        if len(arg) > 4096:
            return dict(bytes=len(arg), sha256=digest(arg))
        return arg.hex()
    return arg


class Draft:
    def __init__(self, budget, hw, raw=None):
        self.budget = budget
        self.hw = hw
        self.source = None
        self.old = native.extract(raw) if raw is not None else None
        self.current = self.old
        self.pending = {}
        self.tested = None
        self.steps = 200_000
        self.scanned = 32 << 20
        self.index = self.old.index if self.old else None
        self.variant = self.old.image.variant if self.old and self.old.image else 0
        self.target = self.old.target if self.old else None

    def _replace(self, p):
        self.budget.work(len(p.items))
        self.index = Index(p)
        if self.index.opaque or self.old and self.old.index.opaque:
            check(
                self.target in DEVICES and self.budget.api.device == self.target,
                "opaque edits require matching freestanding --device",
            )
        self.pending.clear()
        self.current = self.tested = None

    def _flush(self):
        check(self.index, "select an existing file or start with sw.new()")
        if self.pending:
            p = self.index.p
            items = dict(self.index.by)
            items.update(self.pending)
            self._replace(replace(p, items=tuple(items.values())))
        return self.index

    def _view(self):
        index = self._flush()
        if self.current is None:
            self.budget.work(len(index.by))
            raw, image = native.assemble(index, self.target, self.variant)
            pos = 0
            if self.target in native.TARGETS:
                pos = native.template(self.target, native.slot_for(image)[1], bool(index.canvas))[2]
            doc = pos + HEADER.size + (len(index.descriptor()) if image else 0)
            self.current = native.Carrier(raw, index, self.target, pos, doc, image)
        return self.current

    def _initial(self, p, target):
        check(self.index is None, "select a fresh filename to create or adapt")
        self.target = self.hw["target"] if target == "local" else text(target)
        check(
            self.target == native.PORTABLE or self.target in PLATFORMS,
            "target must be local, portable or one of " + ", ".join(PLATFORMS),
        )
        self._replace(p)
        self.variant = native.selection(self.index, self.target, self.hw)

    def new(self, template="blank", bits=None, target="local"):
        check(bits is None or (type(bits) is int and bits in (32, 64)), "use 32 or 64 bits")
        if bits is None and target in ("thumbv7m", "rv32im", "xtensa"):
            bits = 32
        self._initial(starters.starter(text(template), bits), target)

    def adapt(self, file, target="local"):
        self.source = self.budget.path(file)
        c = inspectable(native.extract(self.budget.read(file)))
        self._initial(c.p, target)

    def link(self, file, module, alias=None):
        p = self._flush().p
        lib = inspectable(native.extract(self.budget.read(file)))
        self._replace(author.link(p, lib.p, text(module), text(alias) if alias else None))

    def info(self):
        c = self._view()
        out = author.describe(c)
        out["modules"] = out["modules"][:16]
        out["validation"] = "in-memory draft" if c is not self.old else "metadata"
        out["buses"] = list(c.index.buses)[:16]
        out["bus_count"] = len(c.index.buses)
        out["opaque_edit_target"] = self.budget.api.device
        if c is not self.old:
            out.pop("artifact")
        return out

    def find(self, query="", op="", limit=64, start=0):
        index = self._flush()
        bounded(limit, 1, 2048)
        bounded(start, 0, MAX_ITEMS)
        needle = text(query).casefold()
        op = text(op, 64)
        self.budget.work(len(index.by))
        matches = []
        for v in index.p.items:
            if (not op or v.op == op) and (
                not needle or needle in f"{v.name} {v.note} {v.op}".casefold()
            ):
                if start:
                    start -= 1
                else:
                    matches.append(v.name)
                    if len(matches) == limit:
                        break
        return matches

    def _item(self, name):
        check(self.index, "no program selected")
        v = self.pending.get(text(name)) or self.index.by.get(name)
        check(v, "unknown path " + name)
        return v

    def get(self, name):
        v = self._item(name)
        return dict(
            path=v.name, op=v.op, note=v.note, args={k: outward(a) for k, a in v.values().items()}
        )

    def context(self, name=None, *, pc=None, offset=None, search=None, depth=1, limit=12, start=0):
        for value in (name, search):
            if value is not None:
                text(value)
        for value in (pc, offset):
            if value is not None:
                bounded(value, 0, 1 << 26)
        c = self._view()
        self.budget.work(len(c.p.items))
        out = author.context(
            c,
            name,
            offset,
            pc,
            search,
            bounded(depth, 0, 8),
            bounded(limit, 1, 64),
            bounded(start, 0, MAX_ITEMS),
        )
        if c is not self.old:
            out["scope"] = "draft before signing"
            out.pop("artifact")
        elif c.image and c.text_offset() is None:
            out["scope"] = "reconstructed code only, file bytes unavailable"
        return out

    def machine(self, name, target="local", start=0, limit=256):
        index = self._flush()
        target = self.hw["target"] if target == "local" else text(target)
        self.budget.work(len(index.by))
        variant = self.variant if target == self.target else 0
        image = native.Image(index, target, variant)
        check(text(name) in image.ranges, "use a function or instruction path")
        pos, end = image.ranges[name]
        end = image.ends.get(name, end)
        first = pos + bounded(start, 0, end - pos)
        last = min(end, first + bounded(limit, 1, 4096))
        return dict(
            path=name,
            target=target,
            variant=variant,
            pc=first,
            size=end - pos,
            hex=image.data[first:last].hex(),
            next=last - pos if last < end else None,
            registers=image.registers,
            bindings=image.bindings.get(name, {}),
        )

    def chunk(self, name, arg="bytes", start=0, limit=256):
        v = self._item(name)
        data = v.values().get(text(arg))
        check(type(data) is bytes, "expected a byte operand")
        bounded(start, 0, len(data))
        end = min(len(data), start + bounded(limit, 1, 4096))
        return dict(
            size=len(data), hex=data[start:end].hex(), next=end if end < len(data) else None
        )

    def put(self, name, op, *args, note=""):
        check(self.index, "select a program or call sw.new() first")
        v = Item.parse([name, op, *args, {"note": note}])
        check(
            v.op != "native" or self.target == self.budget.api.device == v.args[0],
            "opaque instructions require matching freestanding --device",
        )
        self.pending[v.name] = v

    def set(self, name, value, arg=None):
        self.pending[name] = author.change_operand(self._item(name), value, arg)

    def bits(self, name, bit, width, value, arg=None):
        v = self._item(name)
        self.pending[name] = author.change_operand(
            v, value, arg, bounded(bit, 0, (8 << 23) - 1), bounded(width, 1, 64)
        )

    def edit(self, tx):
        check(type(tx) is dict, "edit expects a transaction dictionary")
        p = self._flush().p
        self.budget.work(len(p.items) * len(tx.get("rename", {})))
        self._replace(author.patch(p, tx))

    def diff(self):
        p = self._flush().p
        if not self.old:
            return dict(created=True, records=len(p.items), target=self.target, entry=p.entry)
        self.budget.work(len(p.items) * 2)
        d = author.difference(self.old.p, p)
        d["total"] = len(d["records"])
        d["records"] = d["records"][:128]
        d["function_layouts"] = d["function_layouts"][:128]
        return d

    def _charge(self, count):
        self.scanned -= count
        check(self.scanned >= 0, "memory scan budget exceeded")

    def io(self, name=None, a=0, b=0, hex=None, replies=None, start=0, limit=12):
        result = bus.run(
            self._flush(),
            name,
            a,
            b,
            hex,
            replies,
            start,
            limit,
            budget=self.budget,
            charge=self._charge,
            steps=self.steps,
        )
        self.steps -= result["steps"]
        return result

    def services(self, start=0, limit=12):
        from . import reactor

        index = self._flush()
        self.budget.work(len(index.services))
        return reactor.services(index, start, limit)

    def scenario(self, replies=None, limit=32):
        from . import reactor

        return reactor.scenario(self._flush(), replies, limit, simulate=self._sim)

    def assess(self, profile):
        from . import target_profile

        index = self._flush()
        self.budget.work(len(index.by))
        return target_profile.assess(index, profile)

    def fit(self, name):
        from . import platforms

        index = self._flush()
        self.budget.work(len(index.by))
        return platforms.fit(index, name)

    def binding(self, options):
        check(self.old and not self.changed(), "preview the saved artifact without edits")
        check(type(options) is dict, "use an options object")
        job = device.Binding(self.old, **options)
        out = job.preview(limit=6, budget=self.budget, charge=self._charge, steps=self.steps)
        self.steps -= out["simulation"]["steps"]
        return out

    def board(self, options, at=None, flash_at=None, record=None):
        from . import onboard

        check(
            type(options) is dict
            and set(options) <= {"chip", "lines", "name", "a", "b", "hex", "period"},
            "use chip, lines, name, a, b, hex and period",
        )
        index = self._flush()
        self.budget.work(len(index.by))
        part = onboard.Partition(index, **options, budget=self.budget, charge=self._charge)
        self.steps -= part.report["compute_units"]
        check(self.steps >= 0, "simulation step budget exceeded")
        return onboard.report(part, at, flash_at, record)

    def ram(
        self,
        chip,
        link="uart",
        case=None,
        a=None,
        b=None,
        hex=None,
        record=None,
        address=None,
        gpio=None,
        repeat=False,
        offset=None,
    ):
        from .esp_ram import Trial

        index = self._flush()
        self.budget.work(len(index.by))
        trial = Trial(
            index,
            chip,
            link,
            case,
            a,
            b,
            hex,
            gpio=gpio,
            repeat=repeat,
            charge=self._charge,
            steps=self.steps,
            carrier=self.old if self.old and self.old.index is index else None,
        )
        self.steps -= trial.report["simulated_steps"]
        return trial.locate(record, address, offset)

    def _sim(self, index, a, b, data, trace=0, entry=None):
        self.budget.work(len(index.by))
        check(self.steps > 0, "simulation step budget exceeded")
        self._charge(index.span if data is None else len(data))
        s = simulate(
            index, a, b, data, limit=self.steps, trace=trace, entry=entry, charge=self._charge
        )
        self.steps -= s["steps"]
        return s

    def sim(self, a=0, b=0, hex=None, trace=0, entry=None):
        data = bytes.fromhex(hex) if hex is not None else None
        if entry is not None:
            text(entry)
        s = self._sim(self._flush(), a, b, data, bounded(trace, 0, 256), entry)
        return dict(
            value=int(s["result"]),
            memory=outward(s["memory"]),
            steps=s["steps"],
            trace=s["trace"],
            trace_truncated=s["trace_truncated"],
        )

    def test(self):
        index = self._flush()
        if index.opaque:
            check(not index.cases, "opaque programs require a target-specific test harness")
            return dict(passed=0, scope="opaque, structural checks only")
        if self.tested is not None:
            return self.tested
        check(len(index.cases) <= 512, "more than 512 cases, use the CLI test harness")
        for v in index.cases:
            a, b, data, expected, after = v.args
            s = self._sim(index, a, b, data)
            check(int(s["result"]) == expected, f"{v.name} expected {expected}, got {s['result']}")
            check(not after or after == s["memory"], v.name + " memory mismatch")
        self.tested = dict(
            passed=len(index.cases),
            scope="simulator with MMIO shadow fields" if index.physical else "simulator",
        )
        return self.tested

    def changed(self):
        if self.index is None:
            return False
        p = self._flush().p
        return not self.old or p != self.old.p

    def validate(self):
        c = self._view()
        check(Program.decode(c.p.encode()) == c.p, "noncanonical draft")
        native.plan(c.index, c.target, self.hw, self.variant)

    def verify(self):
        if self.old:
            check(
                self.old.target not in native.TARGETS or self.old.target == self.hw["target"],
                "foreign executable, use sw.adapt on a fresh filename",
            )
            native.verified(self.old)
        self.test()

    def publish(self, path, hw, guard):
        return native.publish(
            path,
            self.index.p,
            self.target,
            hw,
            self.old,
            source=self.source,
            variant=self.variant,
            guard=guard,
        )

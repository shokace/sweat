"""Binary peripheral transactions shared by dry runs and explicit device tests.

A stream is a subsequence of named records and runs in document order. The
default transport is inert. Nothing in this module discovers or opens ports.
"""

import hashlib
import re
import time

from . import modules, sim
from .model import check
from .wire import binary

ROLE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,31}")
MAX_BYTES = 2 << 20
MAX_DELAY = 5_000_000
MAX_PAUSE = 1_000_000
MAX_STEPS = 200_000
MAX_TRANSFERS = 4096
MAX_ROLES = 8
MAX_OPERATIONS = 8192
MAX_COMPUTE = 128
PROTOCOLS = {"i2c": (127, 10_000, 400_000), "spi": (4096, 100_000, 20_000_000)}
RESERVED = {"sda", "scl", "sck", "cs", "miso", "mosi"}


def select(index, name):
    if name is None:
        check(len(index.buses) == 1, "select one bus by name")
        name = next(iter(index.buses))
    check(type(name) is str and name in index.buses, "unknown bus")
    return name


def validate(index, name):
    """No I/O. Bound the full transport plan before any physical binding."""
    cfg = index.by[name].values()
    proto, addr, hz, mode = index.by[name].args
    check(proto in PROTOCOLS, "bus protocol must be i2c or spi")
    cap, lo, hi = PROTOCOLS[proto]
    check(lo <= hz <= hi, f"{proto} needs {lo}..{hi} Hz")
    if proto == "i2c":
        check(8 <= addr <= 0x77 and mode == 0, "I2C uses 7-bit address 0x08..0x77 and mode 0")
    else:
        check(addr == 0 and 0 <= mode <= 3, "SPI uses address 0 and mode 0..3")
    roles = set()
    tx = rx = span = pause = transfers = compute = 0
    steps = index.buses[name]
    check(len(steps) <= MAX_OPERATIONS, "too many bus operations")
    for v in steps:
        a = v.values()
        data = a.get("bytes", b"")
        count = a.get("count", 0)
        why = " at " + v.name
        if v.op == "pin":
            check(
                ROLE.fullmatch(a["role"])
                and a["role"].lower() not in RESERVED
                and a["level"] in (0, 1),
                "use an auxiliary pin role and physical level 0 or 1" + why,
            )
            roles.add(a["role"])
        elif v.op == "pause":
            check(1 <= a["us"] <= MAX_PAUSE, "pause must be 1..1000000 microseconds" + why)
            pause += a["us"]
        elif v.op == "invoke":
            compute += 1
        elif v.op == "send":
            check(0 < len(data) <= cap, "invalid send length" + why)
            tx += len(data)
            transfers += 1
        elif v.op == "repeat":
            check(0 < len(data) <= cap and count > 0, "use a nonempty repeated pattern" + why)
            tx += len(data) * count
            per = cap // len(data)
            transfers += (count + per - 1) // per
        elif v.op in ("transfer", "sendmem", "expect"):
            start = index.by[a["field"]].args[0]
            if v.op == "expect":
                count = len(a["pattern"])
                check(
                    0 < count <= cap and count == len(a["mask"]) and any(a["mask"]),
                    "use equally sized pattern and nonzero mask" + why,
                )
            else:
                check(0 < count <= cap - len(data), "invalid combined transaction length" + why)
                tx += len(data) if v.op == "transfer" else count
                rx += count if v.op == "transfer" else 0
                transfers += 1
            span = max(span, start + count)
        else:
            raise ValueError("unrecognized bus instruction" + why)
    check(span <= modules.MAX_SPAN, "bus buffer outside memory window")
    check(len(roles) <= MAX_ROLES and compute <= MAX_COMPUTE, "too many GPIO roles or computations")
    check(
        pause <= MAX_DELAY and tx + rx <= MAX_BYTES and transfers <= MAX_TRANSFERS,
        "bus stream exceeds 5 seconds of pauses, 2 MiB or 4096 transfers",
    )
    return dict(
        bus=name,
        config=cfg,
        roles=sorted(roles),
        span=span,
        operations=len(steps),
        transfers=transfers,
        write_bytes=tx,
        read_bytes=rx,
        pause_us=pause,
        invocations=compute,
    )


def transactions(step, cap, memory, location):
    """Yield the exact outbound chunks, never combine a command with its successor."""
    a = step.values()
    if step.op == "repeat":
        data = a["bytes"]
        remaining = a["count"]
        while remaining:
            n = min(remaining, cap // len(data))
            yield data * n, 0
            remaining -= n
    elif step.op == "sendmem":
        yield bytes(memory[location : location + a["count"]]), 0
    else:
        yield a["bytes"], a["count"] if step.op == "transfer" else 0


def _summary(data):
    out = {"hex": data[:64].hex()}
    if len(data) > 64:
        out.update(truncated=True, sha256=hashlib.sha256(data).hexdigest())
    return out


def run(
    index,
    name=None,
    a=0,
    b=0,
    hex=None,
    replies=None,
    start=0,
    limit=12,
    *,
    adapter=None,
    budget=None,
    charge=None,
    event=None,
    steps=MAX_STEPS,
):
    """Stop at a missing read. Never assume that unobserved hardware returned zero."""
    name = select(index, name)
    info = validate(index, name)
    check(
        type(start) is int
        and 0 <= start <= info["operations"]
        and type(limit) is int
        and 1 <= limit <= 128,
        "use start within stream and limit 1..128",
    )
    check(info["operations"], "selected bus has no operations")
    check(
        not index.opaque or not info["invocations"], "opaque functions cannot compute device data"
    )
    check(steps > 0 or not info["invocations"], "simulation step budget exceeded")
    a, b = modules.number(a), modules.number(b)
    replies = {} if replies is None else replies
    check(
        type(replies) is dict and not (adapter and replies),
        "use simulated replies only in dry runs",
    )
    check(
        replies.keys() <= {v.name for v in index.buses[name] if v.op == "transfer"},
        "provide simulated replies keyed by transfer path",
    )
    data = binary(hex, modules.MAX_SPAN) if hex else b""
    check(hex is None or type(hex) is str, "initial bytes must be hex")
    n = max(len(data), index.span)
    check(n <= modules.MAX_SPAN, "input too large")
    if charge:
        charge(n)
    memory = bytearray(n)
    memory[: len(data)] = data
    cap = PROTOCOLS[info["config"]["protocol"]][0]
    trace = []
    offset = 0
    pending = None
    spent = 0
    actual = 0
    if budget:
        budget.work(len(index.by))
    for pos, v in enumerate(index.buses[name]):
        if budget:
            budget.guard()
        include = start <= pos < start + limit
        row = dict(index=pos, path=v.name, op=v.op)
        values = v.values()
        loc = index.by[values["field"]].args[0] if "field" in values else 0
        if v.op == "pin":
            role, level = v.args[1:]
            row.update(role=role, level=level)
            if adapter is not None:
                adapter.pin(role, level)
        elif v.op == "pause":
            row["us"] = values["us"]
            if adapter is not None:
                time.sleep(values["us"] / 1_000_000)
        elif v.op == "invoke":
            if budget:
                budget.work(len(index.by))
            if charge:
                charge(n)
            check(steps > spent, "device computation exceeds simulation step budget")
            result = sim.simulate(
                index,
                a,
                b,
                bytes(memory),
                limit=steps - spent,
                entry=values["function"],
                charge=charge,
            )
            memory[:] = result["memory"]
            spent += result["steps"]
            row.update(
                function=values["function"], value=int(result["result"]), steps=result["steps"]
            )
        elif v.op == "expect":
            pattern = values["pattern"]
            mask = values["mask"]
            seen = memory[loc : loc + len(pattern)]
            ok = all(not ((x ^ y) & m) for x, y, m in zip(pattern, seen, mask))
            row.update(ok=ok, location=loc, observed=_summary(seen))
            check(
                ok, f"{v.name} masked check failed at memory byte {loc}, observed {seen[:16].hex()}"
            )
        else:
            first = offset
            reads = 0
            chunks = 0
            for payload, read in transactions(v, cap, memory, loc):
                chunks += 1
                reads += read
                offset += len(payload)
                if chunks == 1:
                    row.update(_summary(payload))
                if adapter is not None:
                    received = adapter.transfer(payload, read)
                    check(
                        type(received) is bytes and len(received) == read,
                        "short transfer at " + v.name,
                    )
                elif read:
                    if v.name not in replies:
                        pending = dict(path=v.name, bytes=read, index=pos)
                        break
                    received = binary(replies[v.name], cap)
                    check(len(received) == read, "wrong simulated reply length for " + v.name)
                if read:
                    memory[loc : loc + read] = received
                    row.update(location=loc, received=_summary(received))
                actual += 1
            row.update(
                write_offset=first, write_bytes=offset - first, read_bytes=reads, chunks=chunks
            )
            if v.op == "repeat":
                row["repetitions"] = values["count"]
        if event is not None:
            event(row)
        if include:
            trace.append(row)
        if pending:
            break
    reached = pos + 1
    return dict(
        **info,
        scope="hardware" if adapter is not None else "simulation",
        state="needs_reply" if pending else "complete",
        pending=pending,
        steps=spent,
        completed_transfers=actual,
        trace=trace,
        next=start + limit if start + limit < reached else None,
        memory=dict(size=n, **_summary(memory)),
    )

"""Bounded SWT5 service turns. The public scenario path never opens a provider."""

import json
import struct
from itertools import islice
from pathlib import Path

from . import images, modules, native, providers, sim, wire
from .model import check

MAX_EVENTS = 64
MAX_STEPS = 200_000
MAX_SCAN = 64 << 20
MAX_JSON = 1 << 20
MAX_MOCK = 256 << 10
PREVIEW = 256
CELL = struct.Struct("<II")


def _service(index, item):
    interface, method, event, field, capacity = item.args
    return dict(
        name=item.name,
        interface=interface,
        method=method,
        event=event,
        field=field,
        offset=index.by[field].args[0],
        capacity=capacity,
    )


def services(index, start=0, limit=12):
    """Page declarations in document order without exposing seeds or host bindings."""
    check(type(start) is int and 0 <= start <= modules.MAX_ITEMS, "invalid service start")
    check(type(limit) is int and 1 <= limit <= 16, "service page limit must be 1..16")
    total = len(index.services)
    return dict(
        total=total,
        start=start,
        next_start=start + limit if start + limit < total else None,
        items=[_service(index, v) for v in islice(index.services.values(), start, start + limit)],
        span=index.span,
        seed_count=len(index.seeds),
    )


def _validate(index, limit):
    check(type(limit) is int and 1 <= limit <= MAX_EVENTS, "service limit must be 1..64")
    check(index.services, "program has no services")
    check(not index.opaque and not index.physical, "services require structured, host-only code")
    check(0 < index.span <= modules.MAX_SPAN, "invalid service memory span")


def _answers(index, replies, limit):
    check(type(replies) is list and len(replies) <= limit, "expected a bounded reply array")
    result = []
    left = MAX_MOCK
    for row in replies:
        check(
            type(row) is dict and "event" in row and set(row) <= {"event", "status", "hex"},
            "expected a reply with event, optional status and optional hex",
        )
        event, status, text = row["event"], row.get("status", 0), row.get("hex", "")
        check(type(event) is int and event in index.services, "unknown mock service event")
        check(type(status) is int and 0 <= status <= providers.PROVIDER_ERROR, "invalid status")
        check(type(text) is str and (not status or not text), "failure replies must be empty")
        capacity = index.services[event].args[4]
        check(len(text) <= 2 * min(left, capacity), "reply exceeds capacity or mock byte budget")
        data = wire.binary(text, left) if text else b""
        left -= len(data)
        result.append((event, status, data))
    return result


def _initial(index):
    memory = bytearray(index.span)
    for seed in index.seeds:
        field, payload = seed.args
        offset = index.by[field].args[0]
        memory[offset : offset + len(payload)] = payload
    return bytes(memory)


def _turns(index, limit, answers=(), *, simulate=None, worker=None, host=None, reveal=False):
    """One entry call per turn. Check the entire native result before dispatch."""
    remaining = MAX_SCAN

    def charge(size):
        nonlocal remaining
        remaining -= size
        check(remaining >= 0, "service memory scan budget exceeded")

    memory = _initial(index)
    a = b = steps = calls = 0
    events = []
    pending = None
    while True:
        check(steps < MAX_STEPS, "service step budget exceeded")
        charge(index.span)
        if simulate is None:
            result = sim.simulate(index, a, b, memory, limit=MAX_STEPS - steps, charge=charge)
        else:
            # MCP's injected simulator also charges its shared tool-call budgets.
            result = simulate(index, a, b, memory)
        calls += 1
        steps += result["steps"]
        check(steps <= MAX_STEPS, "service step budget exceeded")
        event, out = int(result["result"]), result["memory"]
        check(type(out) is bytes and len(out) == index.span, "incorrect service memory result")
        if worker is not None:
            check(
                worker.send(a, b, memory) == (event, out),
                "native service result differs from simulation",
            )
        memory = out
        if not event:
            state = "done"
            break
        check(event in index.services, "entry requested an undeclared service event")
        item = index.services[event]
        interface, method, _, field, capacity = item.args
        offset = index.by[field].args[0]
        size, _ = CELL.unpack_from(memory, offset)
        check(size <= capacity, "service request exceeds declared capacity")
        body = offset + CELL.size
        if len(events) == limit or (host is None and len(events) == len(answers)):
            state = "limit" if len(events) == limit else "waiting"
            pending = dict(_service(index, item), request_bytes=size)
            if reveal:
                pending["request_hex"] = memory[body : body + min(size, PREVIEW)].hex()
                pending["truncated"] = size > PREVIEW
            break
        # Reserve enough work to deliver the answer before starting a host operation.
        check(steps < MAX_STEPS and remaining >= index.span, "service work budget exceeded")
        if host is None:
            expected, status, reply = answers[len(events)]
            check(event == expected, "mock reply does not match the next requested event")
        else:
            status, reply = host.call(
                interface, method, event, memory[body : body + size], capacity
            )
        check(
            type(status) is int
            and 0 <= status <= providers.PROVIDER_ERROR
            and type(reply) is bytes
            and len(reply) <= capacity
            and (not status or not reply),
            "invalid provider reply",
        )
        events.append(dict(event=event, request_bytes=size, status=status, reply_bytes=len(reply)))
        updated = bytearray(memory)
        CELL.pack_into(updated, offset, len(reply), status)
        updated[body : body + capacity] = reply.ljust(capacity, b"\0")
        memory = bytes(updated)
        a, b = event, len(reply)
    check(host is not None or len(events) == len(answers), "unused mock replies")
    report = dict(
        state=state,
        done=state == "done",
        calls=calls,
        steps=steps,
        events=events,
        pending=pending,
    )
    if reveal:
        report["memory"] = (
            memory.hex()
            if len(memory) <= PREVIEW
            else dict(
                bytes=len(memory), prefix_hex=memory[:PREVIEW].hex(), sha256=images.digest(memory)
            )
        )
    return report


def scenario(index, replies=None, limit=32, *, simulate=None):
    """Offline only. Stop at the first unanswered request or after limit replies."""
    _validate(index, limit)
    answers = _answers(index, [] if replies is None else replies, limit)
    return _turns(index, limit, answers, simulate=simulate, reveal=True)


def options(sub):
    q = sub.add_parser(
        "interact", help="replay service requests or apply exact local grants", allow_abbrev=False
    )
    q.add_argument("file", type=Path)
    q.add_argument("--limit", type=int, default=32, help="maximum answered requests, 1..64")
    q.add_argument("--replies", type=Path, help="ordered offline JSON array of mock replies")
    q.add_argument("--native", action="store_true", help="also cross-check mock turns on this CPU")
    q.add_argument("--grants", type=Path, help="preview a host-owned JSON grant table")
    q.add_argument("--apply", metavar="RECEIPT", help="apply the matching reviewed grants once")


def _json(path):
    def unique(items):
        result = {}
        for key, value in items:
            check(key not in result, "duplicate JSON key")
            result[key] = value
        return result

    try:
        # The same bounded regular-file check as document slots. Never open devices.
        with providers._reader(Path(path)) as stream:
            raw = stream.read(MAX_JSON + 1)
        check(len(raw) <= MAX_JSON, "file too large")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError, RecursionError):
        raise ValueError(
            "expected a regular UTF-8 JSON file up to 1 MiB with unique keys"
        ) from None


def _binding(c, grants, limit, target):
    check(type(grants) is dict and len(grants) <= MAX_EVENTS, "expected at most 64 grants")
    host = providers.Providers(grants)
    declared = {f"{v.args[0]}/{v.args[1]}" for v in c.index.services.values()}
    check(grants.keys() <= declared, "grant does not match a declared interface/method")
    options = dict(
        schema="sweat.interact.v1",
        kit=modules.VERSION,
        artifact=c.artifact,
        revision=c.revision,
        target=target,
        limit=limit,
    )
    # Only the digest of the complete table leaves this process. The review
    # summary deliberately does not contain paths, payloads or library hashes.
    binding = json.dumps(dict(options, grants=grants), sort_keys=True, separators=(",", ":"))
    receipt = images.digest(binding.encode())
    plan = dict(
        options,
        service_count=len(c.index.services),
        grants={
            name: {key: spec[key] for key in ("kind", "op") if key in spec}
            for name, spec in sorted(grants.items())
        },
    )
    return plan, receipt, host


def execute(a):
    check(a.apply is None or a.grants is not None, "--apply requires --grants")
    check(
        a.grants is None or (a.replies is None and not a.native),
        "--grants cannot be mixed with mock replies or --native",
    )
    try:
        c = native.extract(images.readfile(a.file))
    except OSError:
        raise ValueError("cannot read the SWT5 program") from None
    index = c.index
    _validate(index, a.limit)
    if a.grants is None:
        replies = [] if a.replies is None else _json(a.replies)
        answers = _answers(index, replies, a.limit)
        if not a.native:
            return dict(mode="simulation", **_turns(index, a.limit, answers, reveal=True))
        from . import hardware, runtime

        with runtime.Worker(index, hardware.probe()) as worker:
            return dict(
                mode="native", **_turns(index, a.limit, answers, worker=worker, reveal=True)
            )

    from . import hardware, runtime

    hw = hardware.probe()
    plan, receipt, host = _binding(c, _json(a.grants), a.limit, hw["target"])
    if a.apply is None:
        return dict(
            mode="preview",
            plan=plan,
            receipt=receipt,
            simulation=_turns(index, a.limit),
            notice="Review the grant file. Live replies can select different requests. No service called.",
        )
    check(
        a.apply == receipt, "service receipt mismatch, review this artifact and grant table again"
    )
    try:
        with runtime.Worker(index, hw) as worker, host:
            result = _turns(index, a.limit, worker=worker, host=host)
    except Exception:
        # Provider, loader and OS exceptions can contain paths or private content.
        raise ValueError(
            "service run stopped, earlier actions may have taken effect. No automatic retry."
        ) from None
    return dict(mode="applied", plan=plan, receipt=receipt, execution=result)

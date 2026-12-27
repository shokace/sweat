"""Measure direct and Code Mode MCP sensor previews. See bench/CODE_MODE.md."""

import argparse
import io
import json
import os
import sys
import tempfile
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from sweatkit import author, modules, native, sim
from sweatkit.starters import starter

FILE = "sensor.swt"
MIN_RECORDS = len(starter("sensor").items)
SINGLE = """gain = sw.get("scale.gain")["args"]["word"] + 1
sample = sw.get("meter.reading")["args"]["input"]
goal = int(sample, 16) * gain
sw.set("scale.gain", gain)
sw.put("meter.reading", "case", 0, 0, sample, goal, sample)
value = sw.sim(hex=sample)["value"]
assert value == goal
assert sw.test()["passed"] == 2
{"gain": gain, "value": value}"""
MULTIPLE = """gain = sw.get("scale.gain")["args"]["word"] + 1
rows = [["scale.gain", "const", gain]]
for path in sw.find(query="meter.reading", op="case"):
    sample = sw.get(path)["args"]["input"]
    rows.append([path, "case", 0, 0, sample, int(sample, 16) * gain, sample])
sw.edit({"put": rows})
value = sw.sim(hex="012c")["value"]
assert value == 300 * gain
assert sw.test()["passed"] == len(rows)
{"gain": gain, "value": value, "readings": len(rows) - 1}"""


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def fixture(size, readings):
    p = starter("sensor")
    items = list(p.items)
    for i in range(1, readings):
        x = 300 + i
        data = x.to_bytes(2, "big")
        items.append(modules.Item(f"meter.reading{i}", "case", (0, 0, data, x * 2, data)))
    items.extend(modules.Item(f"scale.pad{i}", "const", (i,)) for i in range(size - len(items)))
    # Replace starter's random project ID so the binary and digest tokens are reproducible.
    return replace(p, project=b"SweatBenchModeV1", items=tuple(items)).portable()


def tool(tool_name, description, **properties):
    schema = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return {"name": tool_name, "description": description, "inputSchema": schema}


STRING = {"type": "string"}
CATALOG = tool("catalog", "List SWT5 operators, argument order, types and bounds.")
CONTEXT = tool(
    "context",
    "Read a record and its immediate dependencies and consumers.",
    file=STRING,
    name=STRING,
)
READ = tool(
    "read",
    "Read matching records as positional rows.",
    file=STRING,
    prefixes={"type": "array", "items": STRING},
)
PREVIEW = tool(
    "preview",
    "Preview a put batch, check all cases and simulate one hex input.",
    file=STRING,
    put={"type": "array", "items": {"type": "array"}},
    hex=STRING,
)


def call(name, arguments, result):
    return {"request": {"name": name, "arguments": arguments}, "return": result}


def generic(carrier, readings):
    """Two modeled tool layouts using real Sweat record, context, edit and simulator APIs."""
    catalog = call("catalog", {}, modules.api())
    prefixes = ["scale.gain", "meter.reading"]
    names = [k for k in carrier.index.by if k.startswith(tuple(prefixes))]
    context = [
        call("context", {"file": FILE, "name": k}, author.context(carrier, name=k)) for k in names
    ]
    rows = [carrier.index.by[k].row() for k in names]
    read = call("read", {"file": FILE, "prefixes": prefixes}, rows)
    gain = rows[0][2] + 1
    sample = rows[1][4]
    selected = [q["return"]["records"][0] for q in context]
    if (
        [q["path"] for q in selected] != names
        or selected[0]["args"]["word"] != gain - 1
        or [q["args"]["input"] for q in selected[1:]] != [r[4] for r in rows[1:]]
    ):
        raise ValueError("context and row reads disagree")
    put = [["scale.gain", "const", gain]]
    for name, op, a, b, raw, _, after in rows[1:]:
        put.append([name, op, a, b, raw, int(raw, 16) * gain, after])
    changed = author.patch(carrier.p, {"put": put})
    index = modules.Index(changed)
    if len(index.cases) != readings + 1 or len(put) != readings + 1:
        raise ValueError("incorrect number of sensor vectors")
    for case in index.cases:
        a, b, data, result, after = case.args
        out = sim.simulate(index, a, b, data)
        if int(out["result"]) != result or out["memory"] != after:
            raise ValueError("case failed: " + case.name)
    value = int(sim.simulate(index, data=bytes.fromhex(sample))["result"])
    if (gain, value) != (3, 900):
        raise ValueError("calibration check failed")
    result = {"gain": gain, "value": value}
    if readings > 1:
        result["readings"] = readings
    preview = call("preview", {"file": FILE, "put": put, "hex": sample}, result)
    return (
        result,
        changed.revision(),
        {
            "catalog_context": ([CATALOG, CONTEXT, PREVIEW], [catalog], context + [preview]),
            "catalog_batch": ([CATALOG, READ, PREVIEW], [catalog], [read, preview]),
        },
    )


def discover(api, methods):
    tools = api.tools()
    if sorted(t["name"] for t in tools) != ["execute", "search"]:
        raise ValueError("expected exactly two Sweat tools")
    search = {"query": methods + " case const"}
    discovery = call("search", search, api.call("search", search))
    signatures = {r["name"]: r["signature"] for r in discovery["return"]["matches"]}
    names = ["sw." + k for k in methods.split()] + ["case", "const"]
    if not set(names) <= signatures.keys():
        raise ValueError("lookup did not return all required signatures")
    return tools, discovery, names, signatures


def sweat(api, expected, readings, source, check_revision):
    methods = "get set put sim test" if readings == 1 else "find get edit sim test"
    tools, discovery, names, signatures = discover(api, methods)
    projection = {
        "code": f"[r['signature'] for r in catalog if r['kind']!='SWT4' and r['name'] in {compact(names)}]"
    }
    lean = call("search", projection, api.call("search", projection))
    if sorted(lean["return"]["result"]) != sorted(signatures[k] for k in names):
        raise ValueError("projected lookup returned different signatures")
    execute = {"file": FILE, "code": SINGLE if readings == 1 else MULTIPLE}
    output = api.call("execute", execute)
    if (
        output["result"] != expected
        or output["status"] != "preview"
        or output["artifact"] != source
    ):
        raise ValueError(f"Sweat and generic paths disagree: {output!r}")
    if check_revision:
        # A separate correctness test, outside the measured workflow.
        check = {"file": FILE, "code": execute["code"] + '\nsw.info()["revision"]'}
        if api.call("execute", check)["result"] != check_revision:
            raise ValueError("staged revisions disagree")
    workflow = [call("execute", execute, output)]
    return {
        "code_mode": (tools, [discovery], workflow),
        "code_mode_signatures": (tools, [lean], workflow),
    }


def typed_and_prepared(direct, monty, expected, readings, source, check_revision):
    """Run the actual data-only server, then isolate the cost of a known patch.

    The fixture supplies the names, never the gain, sample bytes or expectations.
    A direct batch cannot multiply. Charge the client for reading every input and
    sending the literal edits back. The two prepared paths start *after* that read.
    """
    tools, discovery, _, _ = discover(direct, "get edit sim test")
    paths = ["meter.reading" + (str(i) if i else "") for i in range(readings)]

    def field(name, key, label):
        return {"call": "get", "args": [name], "pick": ["args", key], "as": label}

    get = [field("scale.gain", "word", "gain")]
    get.extend(field(path, "input", f"s{i}") for i, path in enumerate(paths))
    read = {"file": FILE, "ops": get}
    response = direct.call("execute", read)
    if response["status"] != "read" or response["artifact"] != source:
        raise ValueError("direct read changed the draft or inspected the wrong file")
    data = response["result"]
    gain = data["gain"] + 1
    rows = [["scale.gain", "const", gain]]
    for i, path in enumerate(paths):
        sample = data[f"s{i}"]
        rows.append([path, "case", 0, 0, sample, int(sample, 16) * gain, sample])
    tx = {"put": rows}
    ops = [
        ["edit", tx],
        {"call": "sim", "args": [0, 0, data["s0"]], "pick": ["value"], "as": "value"},
        {"call": "test", "pick": ["passed"], "as": "passed"},
    ]
    execute = {"file": FILE, "ops": ops}
    receipt = direct.call("execute", execute)
    result = receipt["result"]
    answer = {"gain": gain, "value": result["value"]}
    if readings > 1:
        answer["readings"] = result["passed"] - 1
    if (
        receipt["status"] != "preview"
        or receipt["artifact"] != source
        or result["passed"] != readings + 1
        or answer != expected
    ):
        raise ValueError(f"direct and reference previews disagree: {receipt!r}")

    # Same literal transaction and field selection, with no free arithmetic on
    # either side. Keep this distinct from the main recalibration benchmark.
    code = (
        f"sw.edit({compact(tx)})\n"
        f'{{"value":sw.sim(0,0,"{data["s0"]}")["value"],"passed":sw.test()["passed"]}}'
    )
    run = {"file": FILE, "code": code}
    other = monty.call("execute", run)
    if other != receipt:
        raise ValueError("prepared previews must return identical receipts")
    if check_revision:
        revision = {"call": "info", "pick": ["revision"], "as": "revision"}
        check = direct.call("execute", {"file": FILE, "ops": [*ops, revision]})
        replay = monty.call("execute", {"file": FILE, "code": code + '\nsw.info()["revision"]'})
        if check["result"]["revision"] != check_revision or replay["result"] != check_revision:
            raise ValueError("typed or literal draft differs from the reference revision")
    read_call = call("execute", read, response)
    edit_call = call("execute", execute, receipt)
    lookup = "edit sim test"
    return {
        "direct": (tools, [discovery], [read_call, edit_call]),
        "prepared_direct": (tools, [discover(direct, lookup)[1]], [edit_call]),
        "prepared_code_mode": (
            monty.tools(),
            [discover(monty, lookup)[1]],
            [call("execute", run, other)],
        ),
    }


def verify_stdio(api, tools, discovery, workflow):
    """Recheck the standard transcript against the actual modern stdio handler."""
    from sweatkit import mcp_stdio

    meta = {
        mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
        mcp_stdio.PREFIX + "clientCapabilities": {},
    }
    calls = discovery + workflow
    reader = io.BytesIO()
    for i, request in enumerate([{}] + [op["request"] for op in calls]):
        message = {
            "jsonrpc": "2.0",
            "id": i + 1,
            "method": "tools/call" if i else "tools/list",
            "params": {"_meta": meta, **request},
        }
        reader.write(compact(message).encode() + b"\n")
    reader.seek(0)
    writer = io.BytesIO()
    mcp_stdio.serve(api, reader, writer)
    replies = {r["id"]: r["result"] for r in map(json.loads, writer.getvalue().splitlines())}
    if replies[1]["tools"] != tools:
        raise ValueError("tool schemas differ over stdio")
    for i, op in enumerate(calls, 2):
        if replies[i]["content"][0]["text"] != compact(op["return"]):
            raise ValueError("tool result differs over stdio")
    return reader.tell() + writer.tell()


def measure(encoding, tools, discovery, workflow, transcript):
    """Count model-facing chunks separately, excluding transport headers and JSON-RPC wrappers."""

    def cost(values):
        chunks = [compact(v) for v in values]
        return {
            "bytes": sum(len(s.encode("utf-8")) for s in chunks),
            "tokens": sum(len(encoding.encode_ordinary(s)) for s in chunks),
        }

    def group(calls, include_list=False):
        requests = [q["request"] for q in calls]
        replies = [q["return"] for q in calls]
        all_chunks = ([tools] if include_list else []) + requests + replies
        return {
            "round_trips": len(calls) + int(include_list),
            "requests": cost(requests),
            "returns": cost(replies),
            "total": cost(all_chunks),
        }

    result = {
        "definitions": cost([tools]),
        "discovery": group(discovery),
        "warm": group(workflow),
        "known_api": group(workflow, True),
        "cold": group(discovery + workflow, True),
    }
    if transcript:
        result["transcript"] = {"tools": tools, "discovery": discovery, "workflow": workflow}
    return result


def run(size, readings, encoding, transcript, verify):
    from sweatkit.code_mode import API

    with tempfile.TemporaryDirectory(prefix="sweat-cost-", dir=BUILD) as d:
        root = Path(d)
        raw = fixture(size, readings)
        (root / FILE).write_bytes(raw)
        carrier = native.extract(raw)
        expected, revision, paths = generic(carrier, readings)
        checks = (expected, readings, carrier.artifact, revision if verify else None)
        wire = {}
        with API(root, write=True) as api, API(root, write=True, direct_only=True) as direct:
            paths.update(sweat(api, *checks))
            paths.update(typed_and_prepared(direct, api, *checks))
            if verify:
                for name, path in paths.items():
                    if not name.startswith("catalog_"):
                        server = direct if name.endswith("direct") else api
                        wire[name] = verify_stdio(server, *path)
        if (root / FILE).read_bytes() != raw:
            raise ValueError("preview modified the input")
        return {
            "records": len(carrier.p.items),
            "readings": readings,
            "bytes": len(raw),
            "artifact": carrier.artifact,
            "verified_preview_revision": revision if verify else None,
            "verified_code_mode_cold_stdio_bytes": wire.get("code_mode"),
            "verified_direct_cold_stdio_bytes": wire.get("direct"),
            "verified_cold_stdio_bytes": wire or None,
            "result": expected,
            "paths": {k: measure(encoding, *v, transcript) for k, v in paths.items()},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, nargs="+", help="total records including padding")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--readings",
        type=int,
        choices=range(1, 17),
        default=1,
        help="number of nonzero meter cases to recalibrate",
    )
    selection.add_argument(
        "--sweep", action="store_true", help="measure 1..16 readings at fixed size (default 30)"
    )
    parser.add_argument(
        "--transcript", action="store_true", help="include every counted JSON payload"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="also replay staged revisions and stdio outside the counts",
    )
    opts = parser.parse_args()
    counts = range(1, 17) if opts.sweep else [opts.readings]
    minimum = MIN_RECORDS + max(counts) - 1
    sizes = opts.records or ([minimum] if opts.sweep else [minimum, 2048, modules.MAX_ITEMS])
    if not all(minimum <= n <= modules.MAX_ITEMS for n in sizes):
        parser.error(f"--records must be between {minimum} and {modules.MAX_ITEMS}")
    BUILD.mkdir(exist_ok=True)
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(BUILD / "tiktoken"))
    import tiktoken

    encoding = tiktoken.get_encoding("o200k_base")
    report = {
        "python": sys.version.split()[0],
        "sweat": modules.VERSION,
        "tiktoken": version("tiktoken"),
        "monty": version("pydantic-monty"),
        "encoding": encoding.name,
        "runs": [
            run(n, readings, encoding, opts.transcript, opts.verify)
            for n in sizes
            for readings in counts
        ],
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

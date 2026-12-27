"""Write or verify the public operation index against the actual wire catalogs."""

import argparse
import re
from pathlib import Path

from sweatkit import mcp_catalog, model, modules, semantics, starters

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "OPERATIONS.md"


def cell(text):
    return str(text).replace("|", r"\|").replace("\n", " ").replace(";", ".")


def table(out, labels, rows):
    def row(values):
        return "| " + " | ".join(cell(v) for v in values) + " |"

    out.extend([row(labels), row(["---"] * len(labels))])
    out.extend(row(values) for values in rows)
    out.append("")


def make_index():
    catalog = mcp_catalog.catalog()
    methods = [d for d in catalog if d["name"].startswith("sw.")]
    common = [d for d in methods if d["kind"] == "api"]
    graph = [d for d in methods if d["kind"] == "SWT4"]
    distinct = len({d["name"] for d in methods})
    rows5 = modules.api()["operators"]
    rows4 = model.catalog()
    assert len(rows5) == len([d for d in catalog if d["kind"] == "SWT5"])
    assert len(rows4) == len([d for d in catalog if d["kind"] == "SWT4"]) - len(graph)

    out = [
        "# MCP and binary operation index",
        "",
        f"Sweat exposes two public MCP tools. The catalog contains **{distinct} distinct method names**, "
        f"{len(rows5)} SWT5 record types, {len(rows4)} SWT4 record types and {len(starters.TEMPLATES)} starting templates. "
        "Some method names have a second signature for graphs. A one-use device action is available separately.",
        "",
        "Return to the [feature guide](../FEATURES.md) or go to [commands](COMMANDS.md), "
        "[target coverage](PLATFORM-INDEX.md) or [workflow examples](../MCP.md).",
        "",
        "## Choose the right interface",
        "",
        "- `search` finds signatures, operands, templates and short explanations. "
        "The three guide keywords are `direct`, `selection` and `dossier`.",
        "- `execute` handles one transaction. In direct mode the first element in each operation is "
        "the method name without `sw.`. Supply positional arguments as a list, or use "
        "`call`, `args` and `kw` for a named request. `pick` selects a returned field. "
        "`as` names a result for reuse. The server returns the last result or the named results.",
        "- The optional interpreter accepts short, bounded plans using the signatures below. "
        "Use it when the operation depends on calculations or a loop over previous results.",
        "- The default session previews edits. Publishing requires explicit write access and a fresh "
        "artifact digest or the creation guard. Service, bus and device permissions are separate.",
        "",
        "## Starting templates",
        "",
        "Templates are editable starting points. Use `blank` for a new design. The agent can insert "
        "additional records, replace whole modules or work with an existing file.",
        "",
    ]
    table(
        out,
        ["Template", "What it starts with"],
        [(f"`{name}`", description) for name, description in starters.TEMPLATES.items()],
    )
    out.extend(
        [
            "## MCP methods",
            "",
            "The first group needs no program. An SVD call needs a map pinned at startup. "
            "A creation or adaptation call needs a new filename. Other file methods work on the selected draft.",
            "",
        ]
    )
    categories = (
        ("Workspace and lookup", mcp_catalog.GLOBAL),
        ("Record and byte inspection", mcp_catalog.BRIDGE),
        (
            "Program structure and edits",
            {
                "new",
                "adapt",
                "link",
                "put",
                "set",
                "bits",
                "edit",
                "get",
                "find",
                "context",
                "info",
                "chunk",
            },
        ),
        (
            "Simulation and target checks",
            {"machine", "sim", "test", "diff", "assess", "fit", "services", "scenario"},
        ),
        ("Device previews", {"io", "binding", "board", "ram"}),
    )
    seen = set()
    for title, names in categories:
        assert seen.isdisjoint(names)
        seen.update(names)
        out.extend(["### " + title, ""])
        subset = [d for d in common if d["name"][3:] in names]
        assert len(subset) == len(names)
        table(
            out, ["Signature", "Use"], [(f"`{d['signature']}`", d["description"]) for d in subset]
        )
    assert seen == mcp_catalog.ALLOWED
    out.extend(
        [
            "### Graph signatures",
            "",
            "The ten graph signatures add `init` and specialize nine shared methods. "
            "The format-aware byte and record bridge also understands SWT4.",
            "",
        ]
    )
    table(out, ["Signature", "Use"], [(f"`{d['signature']}`", d["description"]) for d in graph])
    out.extend(
        [
            "### Separate hardware action",
            "",
            "`apply_io` is available as the sole direct operation on a separately authorized "
            "`--io-once` server for the selected binding. It consumes the grant before attempting a "
            "real transaction. It is absent from ordinary sessions and cannot be combined with a file edit.",
            "",
            "## SWT5 binary records",
            "",
            "Read each row as a named path followed by its operation and ordered operands. "
            "The ID is the numeric opcode in the file. Word widths describe the project. Individual "
            "operands can have narrower limits. `describe` returns allowed values and side effects.",
            "",
            "These rows include declarations and adapter actions as well as native instructions. "
            "A complete record does not imply support on every platform. Floating point needs "
            "AArch64 or x86-64. Device cycles require the supported RV32IM or Xtensa counters. "
            "Raw native bodies are specific to their declared ISA. The [format guide](../FORMAT.md) "
            "defines byte layout and target restrictions.",
            "",
        ]
    )
    for first, last, name in (
        (0, 12, "Organization, panels, tests and native bodies"),
        (13, 35, "Registers and integer operations"),
        (36, 39, "Named fields and bytes"),
        (40, 52, "Branches, functions and ordering"),
        (53, 63, "Assets, arithmetic and floating point"),
        (64, 69, "Indexed multi-byte memory"),
        (70, 78, "Peripheral streams"),
        (79, 83, "Hardware registers and timing"),
        (84, 86, "Drawing and host services"),
    ):
        out.extend(["### " + name, ""])
        rows = []
        for i in range(first, last + 1):
            item = rows5[i]
            op = item["op"]
            d = semantics.describe("SWT5", op)
            assert i == d["opcode"] == item["id"]
            args = " ".join(item["args"])
            rows.append(
                (
                    i,
                    "`" + (op + " " + args).rstrip() + "`",
                    " / ".join(map(str, d["supported_bits"])),
                    d["description"],
                )
            )
        table(out, ["ID", "Record and operands", "Bits", "Behavior"], rows)
    assert len(rows5) == last + 1
    out.extend(
        [
            "## SWT4 graph operations",
            "",
            "Graph nodes use an integer ID, a label, an opcode, input IDs and an optional stored value. "
            "Input names below represent earlier nodes. A state node can refer forward because its "
            "next value is committed after evaluation. Graph arithmetic uses unsigned 64-bit words "
            "unless the operation specifies a different interpretation.",
            "",
        ]
    )
    rows = []
    for item in rows4:
        op = item["op"]
        d = semantics.describe("SWT4", op)
        assert item["opcode"] == d["opcode"]
        args = " ".join([op, *item["inputs"]])
        rows.append(
            (d["opcode"], f"`{args}`", "value" if item["immediate"] else "—", d["description"])
        )
    table(out, ["ID", "Operation and input IDs", "Stored", "Behavior"], rows)
    out.append(
        "Recreate this index with `python3 build_reference.py` or check it with `python3 build_reference.py --check`."
    )
    return "\n".join(out) + "\n"


def verify(guide):
    from argparse import _SubParsersAction
    from sweatkit import cli, platforms

    commands = next(
        action.choices for action in cli.parser()._actions if isinstance(action, _SubParsersAction)
    )
    commands_text = (ROOT / "docs" / "COMMANDS.md").read_text(encoding="utf-8")
    documented = re.findall(r"^### `sweat (\w+)`$", commands_text, re.M)
    if sorted(commands) != sorted(documented):
        raise SystemExit("Check command headings against the parser.")
    for name, sub in commands.items():
        section = commands_text.split(f"### `sweat {name}`", 1)[1].split("\n##", 1)[0]
        for action in sub._actions:
            for flag in action.option_strings:
                if flag.startswith("--") and flag != "--help" and flag not in section:
                    raise SystemExit(f"Missing option {name} {flag}")
    index = (ROOT / "docs" / "PLATFORM-INDEX.md").read_text(encoding="utf-8")
    routes = platforms.catalog(limit=64)
    missing = [p["name"] for p in routes["platforms"] if f"`{p['name']}`" not in index]
    if missing:
        raise SystemExit(f"Missing platforms {missing}")
    assert f"{len(commands)} commands" in guide
    assert f"{len(routes['platforms'])} named routes" in guide
    assert f"{len(modules.api()['operators'])} SWT5 record types" in guide
    assert f"{len(model.catalog())} SWT4 graph operations" in guide
    assert f"{len(starters.TEMPLATES)} starting templates" in guide
    assert f"{len(mcp_catalog.ALLOWED | mcp_catalog.GRAPH)} distinct method names" in guide


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare indexes to the checkout")
    args = parser.parse_args()
    expected = make_index()
    if args.check:
        if OUT.read_text(encoding="utf-8") != expected:
            raise SystemExit(
                "Operation guide has drifted. Regenerate with python3 build_reference.py"
            )
        verify((ROOT / "FEATURES.md").read_text(encoding="utf-8"))
        print("Commands, binary records, MCP methods and platform tags match the checkout.")
    else:
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(expected, encoding="utf-8")

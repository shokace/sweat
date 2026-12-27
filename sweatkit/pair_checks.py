"""Explicit checks for reviewed, local program pairs only. MCP never calls this."""

import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import pair
from .pair_format import require


def selftest():
    """Run a complete, already-authored native probe. There is no startup template."""
    target = pair.probe()["target"]
    p = pair.example(target)
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d).resolve()
        app, m = pair.paths(folder / "Probe.swt", target, "image")
        pair.publish(m, p, "new")
        original = pair.load(m)
        pair.verify(original)

        def execute():
            hidden = folder / "aside"
            m.rename(hidden)
            try:
                result = subprocess.run(
                    [app],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    check=False,
                    cwd=folder,
                    env=dict(os.environ, PATH=""),
                    timeout=15,
                )
                require(
                    not result.stdout and not result.stderr,
                    "unexpected standalone output",
                )
                return result.returncode
            finally:
                hidden.rename(m)

        require(execute() == 42, "standalone self-test failed")
        combine = pair.context(original, "math.combine")["ranges"][0]
        offset = combine["offset"]
        if target.endswith("-arm64"):
            offset, old, new = offset + 3, "0b", "4b"
        else:
            old, new = "01", "29"
        revised = dict(
            original.spec,
            checks=[dict(c, exit=28) for c in original.spec["checks"]],
            ranges=[
                dict(row, note="Subtract the second operand from the first")
                if row["name"] == "math.combine"
                else dict(row, note="The process exits with 35 minus 7")
                if row["name"] == "result"
                else row
                for row in original.spec["ranges"]
            ],
        )
        changed = pair.edit(
            original, [{"offset": offset, "expect": old, "hex": new}], revised
        )
        pair.publish(m, changed, p.artifact)
        fresh = pair.load(m)
        pair.verify(fresh)
        require(execute() == 28, "machine-byte self-test failed")
        report = pair.diff(original, fresh)
        require(report["changed_application_bytes"] == 1, "unexpected application diff")
        return {
            "verified": True,
            "target": target,
            "standalone": True,
            "changed_application_bytes": 1,
            "outputs": [42, 28],
            "kind": "image",
            "whole_file": True,
            "startup_added": False,
            "exit_statuses": [42, 28],
            "changed_file_bytes": report["changed_file_bytes"],
            "changed_signature_bytes": report["changed_signature_bytes"],
            "size": len(fresh.binary),
            "offset": offset,
        }


def _args(p, args):
    def integer(s):
        return re.fullmatch(r"[0-9]{1,20}", s) and int(s) < (1 << 64)

    if p.spec["kind"] == "image":
        require(not args, "image checks accept no arguments")
    elif p.spec["kind"] == "canvas":
        require(
            len(args) == 2
            and args[0] == "--frame"
            and integer(args[1])
            and 1 <= int(args[1]) <= 100000,
            "canvas checks need --frame N in 1..100000",
        )
    else:
        require(
            len(args) <= 2 and all(integer(x) for x in args),
            "only zero, one or two unsigned numeric inputs are allowed for console checks",
        )
    return args


def _capture(app, args, cap, timeout=15):
    """Bound capture before accumulating output. Native execution still needs trust."""
    from .pair_live import _child

    def collect(process):
        output = process.stdout.read(cap + 1)
        require(len(output) <= cap, "application output exceeds the test contract")
        return process.wait(), hashlib.sha256(output).hexdigest()

    with _child(app, args) as submit:
        return submit(collect, timeout=timeout, message="application check timed out")


def test(path, trust, name=None):
    """Run approved vectors, never shell commands or paths from map text."""
    from .pair_live import _snapshot, reviewed

    results = []
    p, original = reviewed(path, trust)
    cases = [c for c in p.spec["checks"] if name is None or c["name"] == name]
    require(
        0 < len(cases) <= 32,
        "select 1 to 32 checks. Use --case NAME for a single vector",
    )
    for case in cases:
        _args(p, case["args"])
    cap = 3 * p.spec["width"] * p.spec["height"] + 1024
    for case in cases:
        # A previous case may have changed files in its own working directory.
        with _snapshot(p, original, path) as app:
            status, digest = _capture(app, case["args"], cap)
            results.append(
                {
                    "name": case["name"],
                    "exit": status,
                    "stdout_sha256": digest,
                    "passed": status == case["exit"]
                    and digest == case["stdout_sha256"],
                }
            )
    return {
        "passed": all(c["passed"] for c in results),
        "cases": results,
        "artifact": trust,
    }

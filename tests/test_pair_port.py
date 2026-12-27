"""Portable behavior, target-specific bytes. The entire app is present as raw vectors.

Exercise the public AI workflow over stdio on each OS. The independent
arithmetic oracle is only used to assert the behavior of the supplied bytes.
"""

import hashlib
import json
import os
import random
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

from sweatkit import pair

ROOT = Path(__file__).resolve().parents[1]
# Blend is an unsigned 16-bit sensor filter. A carries weight 3, B weight 5.
# Each value is the whole native application, including its return instruction.
WIN = "488d0449488d1492488d44100448c1e803c3"
SYSV = "488d047f488d14b6488d44100448c1e803c3"
ARM = "0004008b2108018b0000018b0010009100fc43d3c0035fd6"
PROJECT = "971bd2ed5c685935abdda56edb13c084"
SAMPLES = [
    (10, 90),
    (65535, 0),
    (0, 65535),
    (0, 0),
    (65535, 65535),
    (1, 0),
    (0, 1),
    (4, 0),
]


def output(a, b, bias=4):
    return f"{(3 * a + 5 * b + bias) // 8}\n".encode("ascii")


def native(target):
    if target.endswith("-arm64"):
        return ARM
    return WIN if target.startswith("windows-") else SYSV


def description(target, bias=4):
    arm = target.endswith("-arm64")
    sizes = [4, 4, 8, 4, 4] if arm else [4, 4, 5, 4, 1]
    names = ["left", "right", "combine", "scale", "return"]
    notes = [
        "First unsigned sensor sample weighted by three",
        "Second unsigned sensor sample weighted by five",
        "Combine samples, add " + str(bias),
        "Divide the accumulated value by eight",
        "Return the unsigned reading to the caller",
    ]
    rows = [
        {
            "name": "blend",
            "kind": "function",
            "offset": 0,
            "size": sum(sizes),
            "note": "Combine two unsigned 16-bit readings",
            "links": names,
        }
    ]
    for i, label in enumerate(names):
        rows.append(
            {
                "name": label,
                "kind": "code",
                "offset": sum(sizes[:i]),
                "size": sizes[i],
                "note": notes[i],
            }
        )
    rows.extend(
        [
            {"name": "sensor.combine", "kind": "feature", "links": ["blend"]},
            {
                "name": "sensor.rounding",
                "kind": "feature",
                "links": ["combine", "scale"],
                "note": "Round half up" if bias else "Round down",
            },
        ]
    )
    checks = [
        {
            "name": f"sample.{a}.{b}",
            "args": [str(a), str(b)],
            "stdout_sha256": hashlib.sha256(output(a, b, bias)).hexdigest(),
            "links": ["sensor.combine", "sensor.rounding"],
        }
        for a, b in SAMPLES
    ]
    return dict(
        target=target,
        kind="console",
        ranges=rows,
        checks=checks,
        dependencies=[
            pair.abi(target)["convention"],
            "unsigned 16-bit sensor readings",
        ],
    )


class Connection:
    """No client SDK, shell, or app compiler."""

    def __init__(self, path, command=None):
        self.counter = 0
        self.child = sp.Popen(
            [
                *(command or [sys.executable, "-EB", "-S", str(ROOT / "sweat")]),
                "mcp",
                "--root",
                str(path),
                "--write",
            ],
            cwd=path,
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            env=dict(os.environ, PATH=""),
        )

    def close(self):
        self.child.stdin.close()
        try:
            self.child.wait(timeout=15)
        finally:
            if self.child.poll() is None:
                self.child.kill()
                self.child.wait()
            self.child.stdout.close()

    def request(self, method, **params):
        self.counter += 1
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        msg = {"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params}
        self.child.stdin.write(json.dumps(msg).encode() + b"\n")
        self.child.stdin.flush()
        result = json.loads(self.child.stdout.readline())
        if result.get("id") != self.counter or "error" in result:
            raise AssertionError(result)
        return result["result"]

    def call(self, tool="execute", **arguments):
        reply = self.request("tools/call", name=tool, arguments=arguments)
        if reply.get("isError"):
            raise AssertionError(reply)
        return json.loads(reply["content"][0]["text"])


class Port(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = pair.probe()["target"]

    def test_incoming_application_through_real_client(self):
        sender = "windows-x86_64" if self.target != "windows-x86_64" else "linux-x86_64"
        incoming = self.root / "Sender.swt"
        received = pair.create(
            bytes.fromhex(native(sender)), dict(description(sender), project=PROJECT)
        )
        pair.publish(incoming, received, "new")
        client = Connection(self.root)
        self.addCleanup(client.close)
        self.assertEqual(
            [x["name"] for x in client.request("tools/list")["tools"]],
            ["search", "execute"],
        )
        self.assertEqual(
            client.call(ops=[["hardware"]])["result"]["target"], self.target
        )
        planned = client.call(file=incoming.name, ops=[["plan"]])
        self.assertEqual(planned["result"]["action"], "author-port")
        self.assertEqual(planned["result"]["abi"]["target"], self.target)
        base = planned["artifact"]
        found = client.call("search", file=incoming.name, query="sensor.rounding")[
            "result"
        ]
        self.assertEqual(found["total"], 1)
        raw = client.call(file=incoming.name, ops=[["read", 0, 64]])["result"]["hex"]
        self.assertEqual(raw, native(sender))
        data = native(self.target)
        draft = client.call(
            file="Blend.swt",
            stage=True,
            ops=[
                ["port", incoming.name, base, data, description(self.target)],
                ["compare", incoming.name, base],
            ],
        )
        report = draft["result"]
        self.assertTrue(report["same_project"] and report["origin_matches_source"])
        self.assertEqual(report["features"]["unchanged"], 2)
        self.assertEqual(report["checks"]["unchanged"], len(SAMPLES))
        self.assertEqual(report["checks"]["changed_expectations"], 0)
        self.assertFalse(report["executed"])
        self.assertEqual(report["equivalence"], "unclaimed")
        self.assertFalse((self.root / "Blend.swt").exists())
        committed = client.call(
            file="Blend.swt", draft=draft["draft"], commit="new", ops=[["verify"]]
        )
        self.assertEqual(committed["artifact"], draft["preview"])
        path = self.root / "Blend.swt"
        p = pair.load(path)
        self.assertEqual(p.code.hex(), data)
        self.assertEqual(p.spec["origin"], received.artifact)
        self.assertEqual(pair.load(incoming), received)
        self.assertEqual(p.spec["project"], PROJECT)
        self.assertEqual(p.artifact, committed["artifact"])
        app, _ = pair.paths(path, self.target, "console")
        self.assertEqual(app.read_bytes()[p.start : p.start + p.length].hex(), data)
        result = json.loads(
            sp.check_output(
                [
                    sys.executable,
                    "-EB",
                    "-S",
                    str(ROOT / "sweat"),
                    "test",
                    path,
                    "--trust",
                    p.artifact,
                ],
                timeout=30,
                cwd=self.root,
            )
        )
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["cases"]), len(SAMPLES))
        path.rename(self.root / "held-away")
        rng = random.Random(165)
        for a, b in SAMPLES + [
            (rng.randrange(65536), rng.randrange(65536)) for _ in range(12)
        ]:
            actual = sp.check_output(
                [app, str(a), str(b)],
                cwd=self.root,
                timeout=5,
                env=dict(os.environ, PATH=""),
                stdin=sp.DEVNULL,
            )
            self.assertEqual(actual, output(a, b))

    def test_every_host_variant_and_port_identity(self):
        win = pair.create(
            bytes.fromhex(WIN), dict(description("windows-x86_64"), project=PROJECT)
        )
        self.assertTrue(win.binary.startswith(b"MZ"))
        for target in pair.TARGETS:
            if target == "windows-x86_64" or (
                target.startswith("macos-") and sys.platform != "darwin"
            ):
                continue
            with self.subTest(target=target):
                p = pair.port(win, bytes.fromhex(native(target)), description(target))
                self.assertEqual(p.spec["origin"], win.artifact)
                self.assertEqual(p.spec["project"], PROJECT)
                self.assertEqual(p.code.hex(), native(target))
                self.assertTrue(pair.verify(p)["verified"])
                self.assertEqual(pair.plan(p, target)["action"], "matching-target")
                self.assertEqual(pair.plan(win, target)["action"], "author-port")

    def test_map_does_not_replace_destination_bytes(self):
        p = pair.create(bytes.fromhex(WIN), description("windows-x86_64"))
        for code, spec in [
            (None, description("linux-arm64")),
            (p.code, description("linux-arm64")),
            (bytes.fromhex(ARM), {"target": "linux-arm64"}),
            (bytes.fromhex(ARM), dict(description("linux-arm64"), project="b" * 32)),
            (p.code, p.spec),
        ]:
            with self.assertRaises(ValueError):
                pair.port(p, code, spec)

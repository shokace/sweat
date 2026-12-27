"""MCP wire tests. The optional CLI smoke test uses mcp and Sweat's mcp.lock in a venv."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace

from sweatkit import mcp_stdio as mcp

ROOT = Path(__file__).resolve().parents[1]
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}
CLIENT = {"name": "client", "version": "1"}


def frame(method, ident=None, **params):
    value = {"jsonrpc": "2.0", "method": method, "params": params}
    if ident is not None:
        value["id"] = ident
    return json.dumps(value).encode() + b"\n"


def initialize(version="2025-11-25"):
    return frame("initialize", 1, protocolVersion=version, capabilities={}, clientInfo=CLIENT)


def call(ident, name="search", **arguments):
    return frame("tools/call", ident, name=name, arguments=arguments, _meta=META)


class API:
    def __init__(self):
        self.calls = []

    def tools(self):
        print("startup diagnostic")
        return [
            {
                "name": name,
                "inputSchema": {
                    "type": "object",
                    "properties": {k: {"type": "string"} for k in keys},
                    "required": keys,
                },
            }
            for name, keys in (("search", ["query"]), ("execute", ["file", "code"]))
        ]

    def call(self, name, arguments):
        print("diagnostic in callback")
        self.calls.append((name, arguments))
        if not arguments:
            raise ValueError("Missing argument")
        if arguments.get("query") == "crash":
            raise RuntimeError("private debug details")
        if arguments.get("query") == "large":
            return {"body": "x" * mcp.MAX_LINE}
        return arguments


class Transport(unittest.TestCase):
    def setUp(self):
        self.api = API()

    def exchange(self, *frames, reader=None):
        writer = BytesIO()
        with redirect_stdout(StringIO()) as log:
            mcp.serve(self.api, reader or BytesIO(b"".join(frames)), writer)
        self.assertEqual(log.getvalue(), "")
        self.assertNotIn(b"private debug details", writer.getvalue())
        replies = [json.loads(line) for line in writer.getvalue().splitlines()]
        for reply in replies:
            self.assertEqual(reply["jsonrpc"], "2.0")
            self.assertNotEqual("result" in reply, "error" in reply)
        return replies

    def test_modern_discovery_and_direct_calls(self):
        replies = self.exchange(
            call(1, query="💧\nwords"),
            frame("server/discover", "id", _meta=META),
            frame("tools/list", 2, _meta=META),
            call(3, "execute", file="demo.swt", code="go"),
        )
        self.assertEqual(len(replies), 4)
        results = {r["id"]: r["result"] for r in replies}
        for result in results.values():
            self.assertEqual(result["resultType"], "complete")
            self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "sweat")
        self.assertEqual(results["id"]["capabilities"], {"tools": {}})
        self.assertIn("2026-07-28", results["id"]["supportedVersions"])
        self.assertEqual(results[2]["cacheScope"], "private")
        self.assertGreaterEqual(results[2]["ttlMs"], 0)
        self.assertEqual([x["name"] for x in results[2]["tools"]], ["search", "execute"])
        self.assertEqual(
            results[1]["content"], [{"type": "text", "text": '{"query":"💧\\nwords"}'}]
        )
        self.assertNotIn("structuredContent", results[1])
        self.assertEqual(
            json.loads(results[3]["content"][0]["text"]), {"file": "demo.swt", "code": "go"}
        )
        self.assertEqual([name for name, _ in self.api.calls], ["search", "execute"])

    def test_legacy_handshake_and_version_selection(self):
        for version in (*mcp.LEGACY, "2025-03-26", "2099-01-01"):
            with self.subTest(version=version):
                replies = self.exchange(
                    frame("notifications/initialized"),
                    frame("tools/list", 0),
                    initialize(version),
                    frame("tools/list", 2),
                    frame("notifications/initialized"),
                    frame("tools/list", 3),
                    initialize(),
                    frame("ping", 4),
                    frame("notifications/whatever"),
                    frame("tools/call", 5, name="search", arguments={"query": "bytes"}),
                )
                self.assertEqual(len(replies), 7)
                self.assertEqual(replies[0]["error"]["code"], -32600)
                result = replies[1]["result"]
                expected = version if version in mcp.LEGACY else "2025-11-25"
                self.assertEqual(result["protocolVersion"], expected)
                self.assertEqual(result["capabilities"], {"tools": {}})
                self.assertIn("error", replies[2])
                self.assertEqual(set(replies[3]["result"]), {"tools"})
                self.assertIn("error", replies[4])
                self.assertEqual(replies[5]["result"], {})
                self.assertEqual(set(replies[6]["result"]), {"content"})

    def test_unsupported_version_and_invalid_requests_never_call_tool(self):
        replies = self.exchange(
            frame("server/discover", 1, _meta={**META, mcp.PREFIX + "protocolVersion": "unknown"}),
            frame(
                "tools/call", 2, _meta={mcp.PREFIX + "protocolVersion": mcp.MODERN}, name="execute"
            ),
            frame("initialize", 3, protocolVersion="2025-11-25"),
            frame("tools/list", 4, _meta=META, cursor="bad"),
            frame("tools/call", 5, name="execute", arguments=[], _meta=META),
            call(6, "unlisted"),
            frame("resources/list", 7, _meta=META),
            call(None, "execute", file="a.swt", code="bad"),
            frame("notifications/cancelled", requestId=[]),
            b'{"jsonrpc":"2.0","id":9,"result":{}}\n',
        )
        self.assertEqual([r["error"]["code"] for r in replies], [-32022] + [-32602] * 5 + [-32601])
        data = replies[0]["error"]["data"]
        self.assertIn(mcp.MODERN, data["supported"])
        self.assertEqual(data["requested"], "unknown")
        self.assertEqual(self.api.calls, [])

    def test_tool_error_is_actionable_but_internal_details_are_private(self):
        failed, crash, large, success = self.exchange(
            call(1), call(2, query="crash"), call(3, query="large"), call(4, query="ok")
        )
        self.assertTrue(failed["result"]["isError"])
        self.assertIn("Missing argument", failed["result"]["content"][0]["text"])
        for reply in (crash, large):
            self.assertEqual(reply["error"]["code"], -32603)
        self.assertEqual(success["id"], 4)

    def test_invalid_framing_is_bounded_and_recovers(self):
        bad = [
            b"\xff\n",
            b"{\n",
            b'{"id":1,"id":2}\n',
            b"1e500\n",
            b"NaN\n",
            b"[" * 5000 + b"\n",
            b"9" * 10000 + b"\n",
            b"x" * (mcp.MAX_LINE * 3) + call(10, query="discard"),
            call(11, query="\ud800"),
        ]
        replies = self.exchange(*bad, b"null\n", b"[]\n", frame("ping", True), frame("ping", "ok"))
        self.assertEqual(
            [r["error"]["code"] for r in replies[:-1]], [-32700] * len(bad) + [-32600] * 3
        )
        self.assertTrue(all("id" not in reply for reply in replies[:-1]))
        self.assertEqual(replies[-1]["id"], "ok")
        self.assertEqual(self.api.calls, [])

    def test_cancel_active_and_queued_edits_preserving_serial_order(self):
        started = threading.Event()
        release = threading.Event()
        observed = []

        def task(name, args):
            if args["code"] == "first":
                started.set()
                release.wait(timeout=5)
            observed.append((args["code"], mcp.cancelled()))
            return {}

        def messages():
            yield call(0, "execute", file="a.swt", code="first")
            self.assertTrue(started.wait(timeout=5))
            yield call(1, "execute", file="a.swt", code="queued")
            yield call(2, "execute", file="a.swt", code="last")
            yield frame("notifications/cancelled", requestId=1)
            yield frame("notifications/cancelled", requestId=0)
            yield frame("ping", 3)
            release.set()

        self.api.call = task
        stream = messages()
        reader = SimpleNamespace(readline=lambda limit: next(stream, b""))
        replies = self.exchange(reader=reader)
        self.assertEqual([r["id"] for r in replies], [3, 2])
        self.assertEqual(observed, [("first", True), ("last", False)])
        self.assertFalse(mcp.cancelled())

    def test_limit_queue_and_reject_duplicate_pending_ids(self):
        release = threading.Event()
        completed = []

        def task(name, args):
            release.wait(timeout=5)
            completed.append(args["query"])
            return {}

        def messages():
            for i in range(mcp.MAX_PENDING):
                yield call(i, query=str(i))
            yield call(0, query="duplicate")
            yield call("overflow", query="excess")
            release.set()

        self.api.call = task
        stream = messages()
        replies = self.exchange(reader=SimpleNamespace(readline=lambda limit: next(stream, b"")))
        self.assertEqual(replies[0]["error"]["code"], -32600)
        self.assertEqual(replies[1]["id"], "overflow")
        self.assertIn("error", replies[1])
        self.assertEqual(completed, [str(i) for i in range(mcp.MAX_PENDING)])

    def test_broken_stream_stops_processing(self):
        writer = BytesIO()
        writer.close()
        mcp.serve(self.api, BytesIO(frame("ping", 1) + call(2, query="ignored")), writer)
        self.assertEqual(self.api.calls, [])

    def test_optional_official_sdk(self):
        try:
            from mcp import Client, StdioServerParameters
        except ImportError:
            self.skipTest("Optional client requires mcp>=2")
        server = StdioServerParameters(
            command=sys.executable,
            cwd=ROOT,
            args=[
                "-c",
                (
                    "import sys; sys.path.insert(0,'tests'); "
                    "from test_mcp_stdio import mcp, API; mcp.serve(API())"
                ),
            ],
        )

        async def run():
            for mode in ("auto", "legacy", mcp.MODERN):
                async with Client(server, mode=mode, read_timeout_seconds=5) as client:
                    self.assertEqual(
                        client.protocol_version, mcp.LEGACY[0] if mode == "legacy" else mcp.MODERN
                    )
                    tools = await client.list_tools()
                    self.assertEqual([t.name for t in tools.tools], ["search", "execute"])
                    for name, args in [
                        ("search", {"query": "bytes"}),
                        ("execute", {"file": "a.swt", "code": "demo"}),
                    ]:
                        result = await client.call_tool(name, args)
                        self.assertFalse(result.is_error)
                        self.assertEqual(json.loads(result.content[0].text), args)

        asyncio.run(run())

    def test_optional_sdk_edits_native_sensor(self):
        from sweatkit import mcp_env, native

        if not mcp_env.ready():
            self.skipTest("Install sweatkit/mcp.lock in the client venv for live edits")
        try:
            import mcp as sdk
        except ImportError:
            self.skipTest("Optional client requires the official mcp package")

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        program = root / ("sensor.swt.exe" if os.name == "nt" else "sensor.swt")
        server = sdk.StdioServerParameters(
            command=sys.executable,
            args=["-E", "-s", str(ROOT / "sweat"), "mcp", "--root", str(root), "--write"],
            env={"SWEAT_HISTORY": "off", "SWEAT_TEST_TOKEN": "private-host-value"},
        )
        sim = "sw.sim(hex='012c')['value']"

        def change(gain):
            return (
                f"sw.set('scale.gain',{gain})\n"
                f"sw.put('meter.reading','case',0,0,'012c',{gain * 300},'012c')\n"
            )

        def verify(receipt, expected):
            raw = program.read_bytes()
            self.assertEqual(receipt["status"], "saved")
            self.assertEqual(receipt["result"], expected)
            self.assertEqual(receipt["bytes"], len(raw))
            self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt["artifact"])
            exact = native.verified(native.extract(raw))
            self.assertEqual(exact["revision"], receipt["revision"])
            self.assertEqual(exact["artifact"], receipt["artifact"])

        async def exercise(client):
            async def execute(code, commit=None, *, error=False, **options):
                args = {"file": program.name, "code": code}
                if commit is not None:
                    args["commit"] = commit
                reply = await client.call_tool("execute", args, **options)
                self.assertEqual(len(reply.content), 1)
                text = reply.content[0].text
                self.assertNotIn(str(root), text)
                self.assertNotIn("private-host-value", text)
                failed = reply.is_error if hasattr(reply, "is_error") else reply.isError
                self.assertEqual(failed, error, text)
                return json.loads(text)

            self.assertEqual(
                [t.name for t in (await client.list_tools()).tools], ["search", "execute"]
            )
            info = await client.call_tool("search", {"query": "sw.sim"})
            self.assertEqual(json.loads(info.content[0].text)["matches"][0]["name"], "sw.sim")
            initial = await execute("sw.new('sensor')\n" + sim, "new")
            verify(initial, 600)
            preview = await execute(change(3) + sim)
            self.assertEqual((preview["status"], preview["result"]), ("preview", 900))
            verify(initial, 600)
            saved = await execute(change(3) + sim, initial["artifact"])
            verify(saved, 900)
            self.assertNotEqual(initial["artifact"], saved["artifact"])
            stale = await execute(change(4) + sim, initial["artifact"], error=True)
            self.assertIn("stale", stale["error"])
            await execute("sw.set('scale.gain',4)\n0", saved["artifact"], error=True)
            await execute("import os\nos.getenv('SWEAT_TEST_TOKEN')", error=True)
            await execute("private_value=32\nprint(private_value)\nprivate_value")
            await execute("private_value", error=True)
            if hasattr(sdk, "Client"):
                # SDK v2 sends notifications/cancelled on timeout. v1 only stops waiting.
                from mcp.shared.exceptions import RequestTimeoutError

                slow = change(4) + "for i in range(2000000):\n    n=i*3\n" + sim
                with self.assertRaises(RequestTimeoutError):
                    await execute(slow, saved["artifact"], read_timeout_seconds=0.005)
            # The next call waits for the previous plan to leave the serial worker.
            read = await execute(sim)
            self.assertEqual((read["status"], read["result"]), ("read", 900))
            self.assertEqual(read["artifact"], saved["artifact"])
            verify(saved, 900)
            self.assertEqual(list(root.iterdir()), [program])

        async def run():
            if hasattr(sdk, "Client"):
                async with sdk.Client(server, read_timeout_seconds=10) as client:
                    await exercise(client)
            else:
                from mcp.client.stdio import stdio_client

                async with stdio_client(server) as streams, sdk.ClientSession(*streams) as client:
                    await client.initialize()
                    await exercise(client)

        asyncio.run(asyncio.wait_for(run(), timeout=45))
        value = subprocess.check_output([program, "--stdin"], input=b"\x01\x2c", timeout=10)
        self.assertEqual(int(value), 900)

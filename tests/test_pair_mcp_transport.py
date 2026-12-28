"""Wire-level tests against the native editor with no external MCP packages."""

import json
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from tearskit import VERSION, mcp_stdio, pair, pair_mcp

META = {
    mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
    mcp_stdio.PREFIX + "clientCapabilities": {},
}
NEW = {
    "file": "Counter.swt",
    "commit": "new",
    "ops": [["new", "b82a000000c3", {"target": "x86_64", "kind": "bare"}]],
}


def frame(method, ident=None, **params):
    obj = {"jsonrpc": "2.0", "method": method, "params": params}
    if ident is not None:
        obj["id"] = ident
    return json.dumps(obj).encode() + b"\n"


def call(ident, args):
    return frame("tools/call", ident, name="execute", arguments=args, _meta=META)


class Transport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)

    def serve(self, *messages, reader=None):
        output = BytesIO()
        mcp_stdio.serve(self.api, reader or BytesIO(b"".join(messages)), output)
        self.assertNotIn(str(self.root).encode(), output.getvalue())
        return [json.loads(v) for v in output.getvalue().splitlines()]

    def test_discovery_handshake_and_invalid_calls(self):
        replies = self.serve(
            frame("server/discover", 1, _meta=META),
            frame("tools/list", 2),
            frame(
                "initialize",
                3,
                protocolVersion="2025-11-25",
                clientInfo={"name": "client", "version": "1"},
                capabilities={},
            ),
            frame("notifications/initialized"),
            frame("tools/list", 4),
            frame("tools/call", 5, name="execute", arguments={"ops": [["files"]]}),
            frame("tools/call", 6, name="publish", arguments=NEW),
            frame(
                "tools/call",
                7,
                name="execute",
                arguments=NEW,
                _meta={**META, mcp_stdio.PREFIX + "protocolVersion": "unknown"},
            ),
            # A notification cannot invoke a tool, even in a write-enabled session.
            frame("tools/call", name="execute", arguments=NEW),
        )
        by_id = {r["id"]: r for r in replies}
        self.assertEqual(len(by_id), 7)
        self.assertEqual(by_id[1]["result"]["capabilities"], {"tools": {}})
        self.assertEqual(by_id[2]["error"]["code"], -32600)
        server = {"name": "tears", "version": VERSION}
        self.assertEqual(by_id[1]["result"]["_meta"][mcp_stdio.PREFIX + "serverInfo"], server)
        self.assertEqual(by_id[3]["result"]["serverInfo"], server)
        self.assertEqual([t["name"] for t in by_id[4]["result"]["tools"]], ["search", "execute"])
        self.assertEqual(json.loads(by_id[5]["result"]["content"][0]["text"])["result"], [])
        self.assertEqual(by_id[6]["error"]["code"], -32602)
        self.assertEqual(by_id[7]["error"]["code"], -32022)
        self.assertFalse(list(self.root.iterdir()))

    def test_bad_frames_are_bounded_and_do_not_desynchronize(self):
        bad = [
            b'{"a":1,"a":2}\n',
            b"\xff\n",
            b"1e500\n",
            b"NaN\n",
            b'["\\ud800"]\n',
            b"[" * 5000 + b"\n",
            b"x" * (mcp_stdio.MAX_LINE * 2) + call(8, NEW),
        ]
        rows = self.serve(*bad, frame("ping", 9))
        self.assertEqual(len(rows), len(bad) + 1)
        self.assertTrue(all(r["error"]["code"] == -32700 for r in rows[:-1]))
        self.assertEqual(rows[-1], {"jsonrpc": "2.0", "id": 9, "result": {}})
        self.assertFalse(list(self.root.iterdir()))

    def test_cancel_active_and_queued_saves_before_publication(self):
        started = threading.Event()
        proceed = threading.Event()
        original = pair.publish

        def blocked(*args, **kwargs):
            started.set()
            proceed.wait(5)
            return original(*args, **kwargs)

        def messages():
            yield call(1, NEW)
            try:
                self.assertTrue(started.wait(5))
                yield call(2, NEW)
                yield frame("notifications/cancelled", requestId=1)
                yield frame("notifications/cancelled", requestId=2)
                yield frame("ping", 3)
                yield call(4, {"ops": [["files"]]})
            finally:
                proceed.set()

        stream = messages()
        reader = type("Reader", (), {"readline": lambda self, n: next(stream, b"")})()
        with patch.object(pair, "publish", side_effect=blocked) as publish:
            replies = self.serve(reader=reader)
        self.assertEqual(publish.call_count, 1)
        self.assertEqual([r["id"] for r in replies], [3, 4])
        self.assertEqual(json.loads(replies[-1]["result"]["content"][0]["text"])["result"], [])
        self.assertFalse(list(self.root.iterdir()))

    def test_internal_errors_never_leak_or_publish(self):
        with patch.object(pair, "create", side_effect=RuntimeError("private diagnostic")):
            rows = self.serve(call(1, NEW))
        self.assertEqual(rows[0]["error"], {"code": -32603, "message": "Internal error"})
        self.assertFalse(list(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()

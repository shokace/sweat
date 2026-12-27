"""The same file through a UI, local services, CLI and native tuning."""

import contextlib
import http.client
import json
import os
import socket
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import author, hardware, native, runtime, tuning
from sweatkit.modules import Index
from sweatkit.network import HOST, LIMIT, accept_key, exchange, frame, read_frame, take
from sweatkit.starters import starter

HOME = Path(__file__).resolve().parents[1]
HW = hardware.probe()
TARGET = HW["target"]


class PlatformTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / ("test.swt.exe" if os.name == "nt" else "test.swt")
        env = patch.dict(os.environ, SWEAT_HISTORY_DIR=str(self.root / "history"))
        env.start()
        self.addCleanup(env.stop)

    def publish(self, p, previous=None):
        native.publish(self.path, p, TARGET, HW, old=previous)
        return native.extract(self.path.read_bytes())

    @contextlib.contextmanager
    def server(self, *args):
        process = sp.Popen(
            [sys.executable, HOME / "sweat", "serve", self.path, *args],
            stdout=sp.PIPE,
            stderr=sp.PIPE,
        )
        try:
            hello = process.stdout.readline()
            if not hello:
                self.fail(process.communicate(timeout=10))
            info = json.loads(hello)
            self.assertEqual(info["host"], HOST)
            yield info["port"]
            result, err = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, err)
            if "--limit" in args:
                self.assertEqual(
                    json.loads(result)["messages"], int(args[args.index("--limit") + 1])
                )
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()
            process.stderr.close()

    def http(self, port, path="/state", event=None, status=200, headers=None):
        conn = http.client.HTTPConnection(HOST, port, timeout=10)
        try:
            if event is None:
                conn.request("GET", path, headers=headers or {})
            else:
                conn.request(
                    "POST",
                    path,
                    body=json.dumps(event),
                    headers={"Content-Type": "application/json"},
                )
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw)
            return json.loads(raw) if status == 200 and path == "/state" else raw
        finally:
            conn.close()

    def test_browser_and_live_panel(self):
        c = self.publish(starter("panel"))
        with self.server("--panel", "--limit", "3") as port:
            self.assertIn(b"panel.js", self.http(port, "/"))
            self.assertIn(b"application/json", self.http(port, "/panel.js"))
            self.http(port, status=403, headers={"Origin": "https://example.invalid"})
            initial = self.http(port)
            self.assertEqual(initial["values"][:3], [3, 3, 21])
            self.assertEqual(self.http(port)["serial"], initial["serial"])
            self.http(port, event=dict(row=2, value=4), status=400)
            self.http(port, event=dict(row=0, value=0), status=400)
            update = self.http(port, event=dict(row=0, value=4))
            self.assertEqual(update["values"][2], 28)
            self.assertEqual(update["revision"], initial["revision"])
            self.assertEqual(update["serial"], initial["serial"] + 1)
            self.assertEqual(self.http(port), update)
            self.publish(author.modify(c.p, "calc.price", 11), c)
            changed = self.http(port)
            self.assertEqual(changed["values"][:3], [4, 4, 44])
            self.assertEqual(changed["swaps"], 1)
            self.assertEqual(self.http(port, event=dict(row=3, value=1))["values"][2], 11)

    def test_idle_browser_preconnection(self):
        self.publish(starter("panel"))
        with self.server("--panel", "--limit", "1") as port:
            # Browsers can open an extra TCP connection without sending a request.
            idle = socket.create_connection((HOST, port), timeout=2)
            self.addCleanup(idle.close)
            conn = http.client.HTTPConnection(HOST, port, timeout=2)
            self.addCleanup(conn.close)
            conn.request("GET", "/state")
            self.assertEqual(json.loads(conn.getresponse().read())["values"][2], 21)
            updated = self.http(port, event={"row": 0, "value": 5})
            self.assertEqual(updated["values"][2], 35)
            # Ending the service must interrupt an idle reader before its 5 s timeout.
            self.assertEqual(idle.recv(1), b"")

    def websocket(self, port):
        conn = socket.create_connection((HOST, port), timeout=2)
        self.addCleanup(conn.close)
        stream = conn.makefile("rb")
        self.addCleanup(stream.close)
        key = b"dGhlIHNhbXBsZSBub25jZQ=="
        conn.sendall(
            f"GET / HTTP/1.1\r\nHost: {HOST}:{port}\r\nConnection: Upgrade\r\n".encode()
            + b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
            + key
            + b"\r\n\r\n"
        )
        self.assertTrue(stream.readline().startswith(b"HTTP/1.1 101 "))
        self.assertEqual(http.client.parse_headers(stream)["Sec-WebSocket-Accept"], accept_key(key))
        return conn, stream

    def test_tcp_drains_last_reply(self):
        self.publish(starter("sum"))
        body = bytes(range(256)) * (LIMIT // 256)
        with self.server("--protocol", "tcp", "--limit", "1", "--raw") as port:
            idle = socket.create_connection((HOST, port), timeout=3)
            self.addCleanup(idle.close)
            partial = socket.create_connection((HOST, port), timeout=3)
            self.addCleanup(partial.close)
            partial.sendall((3).to_bytes(4, "big") + b"x")
            with (
                socket.create_connection((HOST, port), timeout=5) as conn,
                conn.makefile("rb") as f,
            ):
                conn.sendall(len(body).to_bytes(4, "big") + body)
                self.assertEqual(int.from_bytes(take(f, 4), "big"), LIMIT)
                # Defer reading until shutdown starts, to catch truncated writes.
                self.assertEqual(idle.recv(1), b"")
                self.assertEqual(partial.recv(1), b"")
                self.assertEqual(take(f, LIMIT), body)

    def test_websockets_share_one_live_counter(self):
        first = self.publish(starter("counter"))
        with self.server("--protocol", "ws", "--stateful", "--limit", "4") as port:
            left, a = self.websocket(port)
            right, b = self.websocket(port)
            left.sendall(frame(2, b"", True))
            right.sendall(frame(2, b"", True))
            replies = {read_frame(f, False) for f in (a, b)}
            self.assertEqual(replies, {(1, b"1"), (1, b"2")})
            self.publish(author.modify(first.p, "app.tick.step", 3), first)
            left.sendall(frame(2, b"", True))
            self.assertEqual(read_frame(a, False), (1, b"5"))
            right.sendall(frame(2, b"", True))
            self.assertEqual(read_frame(b, False), (1, b"8"))
            for f in (a, b):
                self.assertEqual(read_frame(f, False), (8, b"\x03\xe8"))

    @unittest.skipUnless(sys.platform == "darwin", "AppKit host")
    def test_appkit_panel(self):
        self.publish(starter("panel"))
        self.assertEqual(sp.check_output([self.path, "--ui-test"], timeout=20), b"7\n")

    def test_live_asset_get_does_not_run_stateful_code(self):
        def replace(p, body):
            return author.patch(p, dict(put=[["app.web", "asset", "/", "text/plain", body.hex()]]))

        c = self.publish(replace(starter("counter"), b"first"))
        with self.server("--stateful", "--limit", "2") as port:
            self.assertEqual(self.http(port, "/"), b"first")
            self.assertEqual(exchange("http", port, b""), b"1")
            self.publish(replace(c.p, b"edited"), c)
            self.assertEqual(self.http(port, "/"), b"edited")
            self.assertEqual(exchange("http", port, b""), b"2")

    def test_live_survives_worker_exit(self):
        self.publish(starter("counter"))
        with runtime.Live(self.path, HW) as live:
            self.assertEqual(live.send(0, 0)[0], 1)
            live.worker.p.kill()
            live.worker.p.wait()
            with self.assertRaises((ValueError, OSError)):
                live.send(0, 0)
            self.assertEqual(live.send(0, 0)[0], 2)

    def test_client_program(self):
        self.publish(starter("sensor"))
        client = self.path.with_name("sum" + self.path.name)
        native.publish(client, starter("sum"), TARGET, HW)
        with self.server("--protocol", "ws", "--limit", "1") as port:
            data = sp.check_output(
                [
                    sys.executable,
                    HOME / "sweat",
                    "request",
                    client,
                    "--protocol",
                    "ws",
                    "--port",
                    str(port),
                    "--hex",
                    "012c",
                ],
                timeout=15,
            )
            self.assertEqual(json.loads(data)["result"], "150")

    def test_variant_arithmetic(self):
        for variant in tuning.available(HW):
            for bits in (32, 64):
                path = self.root / (str(bits) + str(variant) + self.path.name)
                native.stage(path, Index(starter("sum", bits)), TARGET, variant)
                for n in (33, 63, 64, 65, 8191, 8192, 8193, 16385, (1 << 20) + 13):
                    data = b"\xff" * n
                    actual = sp.check_output([path, "--stdin"], input=data, timeout=10)
                    self.assertEqual(int(actual), n * 255, (bits, n, variant))

    def test_tuner_cache_scope_and_variant_guard(self):
        with patch.object(tuning, "CACHE", self.root):
            idx = Index(starter("sum"))
            self.assertEqual(native.selection(idx, TARGET, HW), 0)
            cache = tuning.cache_path(HW)
            cache.write_text('{"selected":-1}')
            self.assertIsNone(tuning.cached(HW))
            import time

            choice = tuning.available(HW)[-1]
            cache.write_text(json.dumps(dict(cache=cache.name, time=time.time(), selected=choice)))
            self.assertEqual(native.selection(idx, TARGET, HW), choice)
            self.assertEqual(native.selection(idx, "portable", HW), 0)
            self.assertEqual(native.selection(Index(starter("blank")), TARGET, HW), 0)
            self.assertIsNone(tuning.cached(dict(HW, processor="test CPU")))
            cache.write_text(json.dumps(dict(cache=cache.name, time=0, selected=choice)))
            self.assertIsNone(tuning.cached(HW))


class ReleaseContents(unittest.TestCase):
    def test_release_allowlist(self):
        from sweatkit import distribution as d

        self.assertEqual(set(d.MODULES), {p.stem for p in (HOME / "sweatkit").glob("*.py")})
        files = [*d.PYTHON, *d.DATA, *d.DOCS, *d.SKILL, *d.SOURCES, *d.RESULTS, *d.packs()[1]]
        self.assertEqual(len(files), len(set(files)))
        for f in files:
            self.assertFalse(f.lower().endswith((".swt", ".swt.exe")))
            self.assertEqual(d.relative(f), HOME / f)

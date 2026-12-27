"""Loopback development transports for native functions. No listener until explicitly started."""

import base64
import contextlib
import hashlib
import http.client
import io
import json
import os
import select
import socket
import socketserver
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler

from . import web_panel
from .modules import check
from .runtime import Live, Worker

HOST = "127.0.0.1"
LIMIT = 1 << 20
MAX_CLIENTS = 16
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Streams(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Bound the number of readers, including speculative browser connections."""

    request_queue_size = MAX_CLIENTS

    def __init__(self, address, handler):
        self.guard = threading.Lock()
        self.clients = set()
        self.stop_reader, self.stop_writer = socket.socketpair()
        super().__init__(address, handler)

    def verify_request(self, request, address):
        with self.guard:
            if len(self.clients) >= MAX_CLIENTS:
                return False
            self.clients.add(request)
            return True

    def shutdown_request(self, request):
        with self.guard:
            self.clients.discard(request)
        super().shutdown_request(request)

    def server_close(self):
        # EOF on this shared socket wakes every reader, including on Windows.
        # Leave client sockets writable until the handlers finish their replies.
        self.stop_writer.close()
        try:
            super().server_close()  # ThreadingMixIn joins all handlers.
        finally:
            self.stop_reader.close()


class Incoming(io.RawIOBase):
    """Wait for either incoming bytes or shutdown, even mid-header or mid-frame."""

    def __init__(self, conn, stop):
        self.conn = conn
        self.stop = stop

    def readable(self):
        return True

    def readinto(self, buf):
        ready, _, _ = select.select([self.conn, self.stop], [], [], self.conn.gettimeout())
        if self.stop in ready:
            return 0
        if not ready:
            raise socket.timeout("timed out")
        return self.conn.recv_into(buf)


class StreamInput:
    timeout = 5

    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile = io.BufferedReader(Incoming(self.connection, self.server.stop_reader))


def accept_key(key):
    check(len(base64.b64decode(key, validate=True)) == 16, "malformed key")
    return base64.b64encode(hashlib.sha1(key + GUID).digest()).decode("ascii")


def take(f, size):
    data = f.read(size)
    check(len(data) == size, "truncated frame")
    return data


def frame(op, data, mask=False):
    check(len(data) <= LIMIT, "message too large")
    n = len(data)
    count = n if n < 126 else 126 if n < 65536 else 127
    head = bytes([0x80 | op, count | (0x80 if mask else 0)])
    if n >= 126:
        head += n.to_bytes(2 if n < 65536 else 8, "big")
    if mask:
        key = os.urandom(4)
        head += key
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    return head + data


def read_frame(f, masked):
    first, count = take(f, 2)
    op = first & 15
    check(first & 0xF0 == 0x80 and op in (1, 2, 8, 9, 10), "expected a complete WebSocket message")
    check(bool(count & 128) == masked, "incorrect mask direction")
    n = count & 127
    check(op < 8 or n <= 125, "control frame too large")
    if n >= 126:
        extended = int.from_bytes(take(f, 2 if n == 126 else 8), "big")
        check(extended >= (126 if n == 126 else 65536), "noncanonical frame")
        n = extended
    check(n <= LIMIT, "message too large")
    key = take(f, 4) if masked else None
    data = take(f, n)
    if key:
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    if op == 1:
        data.decode("utf8")
    if op == 8:
        check(n != 1, "invalid close frame")
        if n > 2:
            data[2:].decode("utf8")
    return op, data


def serve(a, hw):
    check(0 <= a.port <= 65535 and a.limit >= 0, "invalid port or request limit")
    check(not a.file.is_symlink(), "use a regular program file")
    with Live(a.file, hw) as live:
        check(live.current.index.span <= LIMIT, "service memory window exceeds 1 MiB")
        if a.panel:
            check(
                a.protocol == "http"
                and live.current.index.controls
                and not a.raw
                and not a.stateful,
                "use --panel on an HTTP program with controls",
            )
            live.action()
        initial = live.count
        state_lock = threading.Lock()
        done = threading.Event()

        @contextlib.contextmanager
        def transaction():
            # One memory window and worker pipe. Keep all socket I/O outside.
            with state_lock:
                check(not done.is_set(), "request limit reached")
                try:
                    yield
                finally:
                    if a.limit and live.count - initial >= a.limit:
                        done.set()

        def panel_state(event=None):
            with transaction():
                if event is not None:
                    live.action(event["row"], event["value"])
                elif live.poll() is not live.current:
                    live.action()
                return web_panel.state(live)

        def call(data):
            with transaction():
                if a.stateful:
                    check(len(data) <= 8, "stateful request must fit one word")
                    word = int.from_bytes(data, "little")
                    check(word < 1 << live.current.p.bits, "stateful request exceeds word size")
                    n, buf = live.send(word, len(data))
                else:
                    check(
                        live.current.index.span <= len(data) <= LIMIT,
                        "request must cover all memory fields",
                    )
                    n, buf = live.send(0, 0, data)
            return buf if a.raw else str(n).encode("ascii")

        class UDP(socketserver.BaseRequestHandler):
            def handle(self):
                data, s = self.request
                try:
                    reply = call(data)
                    check(len(reply) <= 65507, "reply too large for UDP")
                    s.sendto(reply, self.client_address)
                except (ValueError, OSError) as exc:
                    print(json.dumps({"rejected": str(exc)}), file=sys.stderr, flush=True)

        class TCP(StreamInput, socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    n = int.from_bytes(take(self.rfile, 4), "big")
                    check(n <= LIMIT, "message too large")
                    data = call(take(self.rfile, n))
                    self.wfile.write(struct.pack(">I", len(data)) + data)
                except (ValueError, OSError) as exc:
                    if not done.is_set():
                        print(json.dumps({"rejected": str(exc)}), file=sys.stderr, flush=True)

        class HTTP(StreamInput, BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "Sweat"
            sys_version = ""

            def log_message(self, *args):
                pass

            def valid(self):
                host = f"{HOST}:{self.server.server_address[1]}"
                return (
                    all(
                        len(self.headers.get_all(k, [])) <= 1
                        for k in ("Host", "Origin", "Content-Length")
                    )
                    and self.headers.get("Host") == host
                    and self.headers.get("Origin", "http://" + host) == "http://" + host
                    and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin")
                    and not self.headers.get("Transfer-Encoding")
                )

            def reply(self, status, data, mime="text/plain"):
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", mime)
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
                )
                self.end_headers()
                self.close_connection = True
                self.wfile.write(data)

            def do_POST(self):
                if a.panel:
                    if (
                        not self.valid()
                        or self.path != "/state"
                        or self.headers.get_content_type() != "application/json"
                    ):
                        return self.reply(403, b"Local panel events only")
                    try:
                        size = int(self.headers.get("Content-Length", "-1"))
                        check(1 <= size <= 1024, "invalid event length")
                        event = json.loads(take(self.rfile, size))
                        check(
                            type(event) is dict
                            and set(event) == {"row", "value"}
                            and type(event["row"]) is int,
                            "supply row and value",
                        )
                        state = panel_state(event)
                    except (ValueError, OSError) as exc:
                        return self.reply(400, str(exc).encode())
                    return self.reply(200, state, "application/json")
                if not self.valid() or self.path != "/" or a.protocol != "http":
                    return self.reply(403, b"Local HTTP POST / only")
                try:
                    n = int(self.headers.get("Content-Length", "-1"))
                    check(0 <= n <= LIMIT, "invalid length")
                    out = call(take(self.rfile, n))
                except (ValueError, OSError) as err:
                    return self.reply(400, str(err).encode())
                self.reply(200, out, "application/octet-stream" if a.raw else "text/plain")

            def do_GET(self):
                if not self.valid():
                    return self.reply(403, b"Use the exact local address")
                if self.headers.get("Upgrade", "").lower() != "websocket":
                    if a.panel:
                        if self.path == "/state":
                            try:
                                state = panel_state()
                            except (ValueError, OSError) as exc:
                                return self.reply(503, str(exc).encode())
                            return self.reply(200, state, "application/json")
                        assets = web_panel.ASSETS
                    else:
                        with state_lock:
                            assets = live.poll().index.assets
                    if self.path in assets:
                        mime, body = assets[self.path]
                        return self.reply(200, body, mime)
                    return self.reply(404, b"Send bytes to /")
                try:
                    check(
                        a.protocol == "ws"
                        and self.path == "/"
                        and self.headers.get("Sec-WebSocket-Version") == "13"
                        and "upgrade"
                        in (
                            v.strip().lower() for v in self.headers.get("Connection", "").split(",")
                        ),
                        "WebSocket version 13 required",
                    )
                    accept = accept_key(self.headers.get("Sec-WebSocket-Key", "").encode("ascii"))
                except ValueError:
                    return self.reply(400, b"Invalid upgrade")
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.close_connection = True
                try:
                    while not done.is_set():
                        op, data = read_frame(self.rfile, True)
                        if op == 8:
                            self.wfile.write(frame(8, data))
                            return
                        if op == 9:
                            self.wfile.write(frame(10, data))
                        elif op != 10:
                            self.wfile.write(frame(2 if a.raw else 1, call(data)))
                except (ValueError, OSError):
                    pass
                with contextlib.suppress(OSError):
                    self.wfile.write(frame(8, b"\x03\xe8" if done.is_set() else b"\x03\xea"))

        server_type = socketserver.UDPServer if a.protocol == "udp" else Streams
        with server_type(
            (HOST, a.port), {"udp": UDP, "tcp": TCP, "http": HTTP, "ws": HTTP}[a.protocol]
        ) as server:
            server.max_packet_size = 65535
            # Recheck the limit when a worker finishes without a new connection.
            server.timeout = 0.05 if a.limit else 0.5
            print(
                json.dumps(
                    dict(
                        protocol=a.protocol,
                        host=HOST,
                        port=server.server_address[1],
                        revision=live.current.revision,
                    )
                ),
                flush=True,
            )
            try:
                while not done.is_set():
                    server.handle_request()
            finally:
                done.set()
        return dict(messages=live.count - initial, swaps=live.swaps)


def exchange(protocol, port, data):
    check(0 < port <= 65535 and len(data) <= LIMIT, "invalid port or request length")
    dest = (HOST, port)
    if protocol == "udp":
        check(len(data) <= 65507, "datagram too large")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(5)
            sock.connect(dest)
            sock.send(data)
            return sock.recv(65535)
    if protocol == "http":
        conn = http.client.HTTPConnection(*dest, timeout=5)
        try:
            conn.request("POST", "/", body=data)
            resp = conn.getresponse()
            check(resp.status == 200, "HTTP request refused")
            result = resp.read(LIMIT + 1)
            check(len(result) <= LIMIT, "reply too large")
            return result
        except http.client.HTTPException as e:
            raise ValueError("invalid HTTP response") from e
        finally:
            conn.close()
    with socket.create_connection(dest, timeout=5) as conn, conn.makefile("rb") as f:
        if protocol == "tcp":
            conn.sendall(struct.pack(">I", len(data)) + data)
            n = int.from_bytes(take(f, 4), "big")
            check(n <= LIMIT, "reply too large")
            return take(f, n)
        key = base64.b64encode(os.urandom(16))
        conn.sendall(
            (
                f"GET / HTTP/1.1\r\nHost: {HOST}:{port}\r\nConnection: Upgrade\r\n"
                f"Upgrade: websocket\r\nSec-WebSocket-Key: {key.decode()}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        check(f.readline(2048).startswith(b"HTTP/1.1 101 "), "upgrade failed")
        try:
            headers = http.client.parse_headers(f)
        except http.client.HTTPException as exc:
            raise ValueError("invalid upgrade") from exc
        check(headers.get("Sec-WebSocket-Accept") == accept_key(key), "invalid handshake")
        conn.sendall(frame(2, data, True))
        op, out = read_frame(f, False)
        check(op in (1, 2), "expected a WebSocket response")
        with contextlib.suppress(OSError):
            conn.sendall(frame(8, b"\x03\xe8", True))
        return out


def request(a, c, hw, data):
    with Worker(c.index, hw) as client:
        response = exchange(a.protocol, a.port, data)
        check(len(response) >= c.index.span, "reply is shorter than client layout")
        n, out = client.send(0, 0, response)
        return dict(protocol=a.protocol, response=response.hex(), result=str(n), memory=out.hex())

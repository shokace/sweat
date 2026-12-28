"""MCP over local stdio. One tool worker keeps binary edits serialized.

The reader remains available for cancellation and ping while a plan is running.
Modern requests carry their own version. Only legacy clients need a handshake.
"""

import json
import math
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout

from . import VERSION

MODERN = "2026-07-28"
# The intervening 2025-03-26 revision mandates JSON-RPC batch frames.
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")
SUPPORTED = (MODERN,) + LEGACY
PREFIX = "io.modelcontextprotocol/"
INFO = {"name": "tears", "version": VERSION}
CAPABILITIES = {"tools": {}}
MAX_LINE = 1 << 20
MAX_PENDING = 8
CACHE = {"cacheScope": "private", "ttlMs": 300000}
_BAD_FRAME = object()
_current = threading.local()


def cancelled():
    """True inside a tool call when its client has requested cancellation."""
    event = getattr(_current, "event", None)
    return event is not None and event.is_set()


def _integer(value):
    # Older Python versions lack the interpreter's integer conversion limit.
    if len(value) > 1024:
        raise ValueError
    return int(value)


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def parse_json(data):
    """Decode a strict UTF-8 data batch or a single JSON-RPC frame."""
    message = json.loads(
        data.decode("utf-8"),
        parse_int=_integer,
        parse_float=_number,
        parse_constant=_number,
        object_pairs_hook=_object,
    )
    # json.loads accepts unpaired escaped UTF-16 surrogates. Reject them
    # before a callback could publish edits we cannot describe in UTF-8.
    if b"\\ud" in data or b"\\uD" in data:
        _compact(message).encode()
    return message


def _frames(reader):
    while True:
        line = reader.readline(MAX_LINE + 1)
        if not line:
            return
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = reader.readline(MAX_LINE + 1)
            yield _BAD_FRAME
            continue
        try:
            message = parse_json(line)
        except (ValueError, RecursionError):
            yield _BAD_FRAME
        else:
            yield message


def _compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _error(code, message, **data):
    error = {"code": code, "message": message}
    if data:
        error["data"] = data
    return {"error": error}


def _result(modern, **fields):
    if modern:
        fields.update(resultType="complete", _meta={PREFIX + "serverInfo": INFO})
    return {"result": fields}


def _valid_id(value):
    return type(value) is int or (type(value) is str and len(value) <= 1024)


def _implementation(info):
    return isinstance(info, dict) and all(isinstance(info.get(k), str) for k in ("name", "version"))


class _Session:
    def __init__(self, api, writer, worker):
        self.api = api
        self.tools = api.tools()
        self.writer = writer
        self.worker = worker
        self.lock = threading.Lock()
        self.pending = {}
        self.legacy = None
        self.closed = False

    def close(self):
        # Called under the session lock when the transport is interrupted.
        self.closed = True
        for event in self.pending.values():
            event.set()

    def send(self, ident, response, finished=False):
        envelope = {"jsonrpc": "2.0"}
        # MCP omits IDs that could not be read, e.g. for malformed JSON.
        if ident is not None:
            envelope["id"] = ident
        try:
            line = _compact({**envelope, **response}).encode()
            if len(line) >= MAX_LINE:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            line = _compact(
                {**envelope, **_error(-32603, "Invalid or oversized response")}
            ).encode()
        # Check cancellation and publish a complete frame under the same lock.
        with self.lock:
            if finished and self.pending.pop(ident).is_set():
                return
            if not self.closed:
                try:
                    self.writer.write(line + b"\n")
                    self.writer.flush()
                except (OSError, ValueError):
                    self.close()

    def call(self, ident, modern, name, arguments, event):
        _current.event = event
        response = {}
        try:
            if cancelled():
                return
            try:
                value = self.api.call(name, arguments)
            except ValueError as exc:
                value = {"error": str(exc)[:2048]}
                status = {"isError": True}
            else:
                status = {}
            response = _result(
                modern, content=[{"type": "text", "text": _compact(value)}], **status
            )
        except Exception:  # noqa: BLE001 - never disclose callback internals over MCP
            response = _error(-32603, "Internal error")
        finally:
            del _current.event
            self.send(ident, response, finished=True)

    def notify(self, method, params):
        if method == "notifications/initialized" and self.legacy == "starting":
            self.legacy = "ready"
        elif method == "notifications/cancelled":
            ident = params.get("requestId")
            with self.lock:
                if _valid_id(ident) and ident in self.pending:
                    self.pending[ident].set()

    def request(self, ident, method, params):
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            return _error(-32602, "Invalid metadata")
        modern = PREFIX + "protocolVersion" in meta
        if modern:
            version = meta[PREFIX + "protocolVersion"]
            if not isinstance(version, str):
                return _error(-32602, "Invalid protocol version")
            if version != MODERN:
                return _error(
                    -32022, "Unsupported protocol version", requested=version, supported=SUPPORTED
                )
            if not isinstance(meta.get(PREFIX + "clientCapabilities"), dict):
                return _error(-32602, "Missing client capabilities")
            if PREFIX + "clientInfo" in meta and not _implementation(meta[PREFIX + "clientInfo"]):
                return _error(-32602, "Invalid client info")
            if method == "server/discover":
                return _result(
                    True, supportedVersions=SUPPORTED, capabilities=CAPABILITIES, **CACHE
                )
        elif method == "ping":
            return _result(False)
        elif method == "initialize":
            if self.legacy is not None:
                return _error(-32600, "Already initialized")
            version = params.get("protocolVersion")
            if (
                not isinstance(version, str)
                or not isinstance(params.get("capabilities"), dict)
                or not _implementation(params.get("clientInfo"))
            ):
                return _error(-32602, "Invalid initialize parameters")
            self.legacy = "starting"
            return _result(
                False,
                protocolVersion=version if version in LEGACY else LEGACY[0],
                capabilities=CAPABILITIES,
                serverInfo=INFO,
            )
        elif self.legacy != "ready":
            return _error(-32600, "Initialize first or include per-request MCP metadata")

        if method == "tools/list":
            if "cursor" in params:
                return _error(-32602, "Invalid cursor")
            return _result(modern, tools=self.tools, **(CACHE if modern else {}))
        if method != "tools/call":
            return _error(-32601, "Method not found")
        name, arguments = params.get("name"), params.get("arguments", {})
        if name not in ("search", "execute") or not isinstance(arguments, dict):
            return _error(-32602, "Invalid tool name or arguments")
        with self.lock:
            if self.closed:
                return
            if len(self.pending) >= MAX_PENDING:
                return _error(-1000, "Too many pending calls")
            event = self.pending[ident] = threading.Event()
        self.worker.submit(self.call, ident, modern, name, arguments, event)

    def accept(self, message):
        if message is _BAD_FRAME:
            return self.send(None, _error(-32700, "Parse error"))
        if not isinstance(message, dict):
            return self.send(None, _error(-32600, "Invalid request"))
        ident, method, params = message.get("id"), message.get("method"), message.get("params", {})
        if message.get("jsonrpc") != "2.0" or ("id" in message and not _valid_id(ident)):
            return self.send(ident if _valid_id(ident) else None, _error(-32600, "Invalid request"))
        if "result" in message or "error" in message:
            # This server never issues requests. Ignore unsolicited replies.
            return
        if not isinstance(method, str):
            return self.send(ident, _error(-32600, "Invalid request"))
        if "id" not in message:
            if isinstance(params, dict):
                self.notify(method, params)
            return
        with self.lock:
            duplicate = ident in self.pending
        if duplicate:
            return self.send(ident, _error(-32600, "Duplicate request ID"))
        if not isinstance(params, dict):
            return self.send(ident, _error(-32602, "Invalid parameters"))
        response = self.request(ident, method, params)
        if response is not None:
            self.send(ident, response)


def serve(api, reader=None, writer=None):
    """Serve newline-delimited UTF-8 JSON-RPC on binary streams until EOF."""
    reader = sys.stdin.buffer if reader is None else reader
    writer = sys.stdout.buffer if writer is None else writer
    # No prints from callbacks on the protocol stream, even during startup.
    with redirect_stdout(None), ThreadPoolExecutor(max_workers=1) as worker:
        session = _Session(api, writer, worker)
        try:
            for message in _frames(reader):
                session.accept(message)
                if session.closed:
                    break
        except (KeyboardInterrupt, OSError) as exc:
            with session.lock:
                session.close()
            if isinstance(exc, KeyboardInterrupt):
                raise

"""Exercise service permissions, transactions and an actual trusted test ABI."""

import ctypes
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sweatkit import providers as p
from sweatkit.providers import Providers

ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")


def table(interface, kind, ops, path=None):
    return {
        f"{interface}/{op}": {"kind": kind, "op": op, **({"path": str(path)} if path else {})}
        for op in ops
    }


def put(key, value):
    return struct.pack("<H", len(key)) + key + value


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.document = self.root / "output.bin"
        self.store = self.root / ("state ?#.db" if os.name != "nt" else "state #.db")
        self.docs = table("docs.local", "document", ("read", "create"), self.document)
        self.db = table("state.local", "sqlite", ("get", "put", "delete"), self.store)

    def test_strict_grants(self):
        correct = {"kind": "document", "op": "read", "path": str(self.document)}
        for spec in (
            [],
            None,
            True,
            {"kind": "shell"},
            {"kind": "native", "path": str(self.document)},
            {"kind": "native", "path": str(self.document), "sha256": "A" * 64},
            {"kind": "clock", "op": "wall", "path": "anything"},
            dict(correct, op="write"),
            dict(correct, path=42),
            dict(correct, path="relative"),
            dict(correct, path="socket://test"),
            dict(correct, path=str(self.root / ".." / "unrelated")),
            dict(correct, path="//network/share"),
            dict(correct, path=""),
            dict(correct, command="invalid"),
            dict(correct, op=None),
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                Providers({"docs.local/read": spec})
        for name in (
            "bad",
            "docs/*",
            "*/read",
            "docs//read",
            "docs.local/f.g",
            "docs./read",
            "/open",
            "x/",
            "m/" + "x" * 64,
            None,
            8,
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Providers({name: correct})

    def test_no_live_io_on_metadata_or_denied_calls(self):
        grants = dict(self.docs, **self.db)
        grants["test.bytes/tag"] = {
            "kind": "native",
            "path": str(self.document),
            "sha256": "0" * 64,
        }
        with (
            patch.object(Path, "lstat", side_effect=AssertionError),
            patch.object(os, "open", side_effect=AssertionError),
            patch.object(ctypes, "CDLL", side_effect=AssertionError),
            patch.object(sqlite3, "connect", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            host = Providers(grants)
            info = host.describe()
            self.assertNotIn(str(self.root), json.dumps(info))
            self.assertEqual(list(info["status"].values()), list(range(9)))
            self.assertEqual(host.call("docs.local", "read", 0, b"", 1), (p.DENIED, b""))
            with host:
                for interface, method in (
                    ("docs.local", "delete"),
                    ("docs", "read"),
                    ("Docs.local", "read"),
                    ("test.bytes", "other"),
                ):
                    self.assertEqual(host.call(interface, method, 0, b"", 1), (p.DENIED, b""))
                with self.assertRaises(ValueError):
                    host.__enter__()
            self.assertEqual(host.call("test.bytes", "tag", 0, b"", 8), (p.DENIED, b""))
            host.close()

    def test_invalid_or_oversized_request_never_creates_a_slot(self):
        with Providers(self.docs) as host:
            for interface, method, event, payload, cap in (
                ("bad/key", "create", 0, b"", 0),
                ("docs.local", "bad.field", 0, b"", 0),
                ("docs.local", "create", -1, b"", 0),
                ("docs.local", "create", 1 << 32, b"", 0),
                ("docs.local", "create", True, b"", 0),
                ("docs.local", "create", 1, bytearray(), 0),
                ("docs.local", "create", 0, b"", False),
                ("docs.local", "create", 0, b"", -1),
            ):
                self.assertEqual(
                    host.call(interface, method, event, payload, cap), (p.INVALID, b"")
                )
            for payload, cap in ((b"", p.MAX_BYTES + 1), (bytes(p.MAX_BYTES + 1), 0)):
                self.assertEqual(
                    host.call("docs.local", "create", 1, payload, cap), (p.TOO_LARGE, b"")
                )
        self.assertFalse(self.document.exists())

    def test_document_exact_slots_and_atomic_creation(self):
        payload = b"binary\x00\xff"
        host = Providers(self.docs)
        self.docs["docs.local/create"]["path"] = str(self.root / "different")
        with host:

            def call(op, data=b"", cap=0):
                return host.call("docs.local", op, 0xFFFFFFFF, data, cap)

            self.assertEqual(call("read"), (p.NOT_FOUND, b""))
            self.assertEqual(call("read", b"../../another"), (p.INVALID, b""))
            with patch.object(os, "fsync", side_effect=OSError("test interruption")):
                self.assertEqual(call("create", payload), (p.IO_ERROR, b""))
            self.assertEqual(list(self.root.iterdir()), [])
            self.assertEqual(call("create", payload), (p.OK, b""))
            self.assertEqual(call("create", b"new"), (p.EXISTS, b""))
            self.assertEqual(call("read", cap=len(payload) - 1), (p.TOO_LARGE, b""))
            self.assertEqual(call("read", cap=len(payload)), (p.OK, payload))
            self.assertEqual(list(self.root.iterdir()), [self.document])

    @unittest.skipUnless(os.name == "posix", "POSIX links and FIFOs")
    def test_links_and_nonregular_files(self):
        target = self.root / "other"
        target.write_bytes(b"untouched")
        self.document.symlink_to(target)
        self.store.symlink_to(target)
        with Providers({**self.docs, **self.db}) as host:
            self.assertEqual(host.call("docs.local", "read", 9, b"", 20), (p.DENIED, b""))
            self.assertEqual(host.call("docs.local", "create", 9, b"replace", 0), (p.EXISTS, b""))
            self.assertEqual(
                host.call("state.local", "put", 9, put(b"k", b"v"), 0), (p.DENIED, b"")
            )
            self.store.unlink()
            Path(str(self.store) + "-journal").symlink_to(target)
            self.assertEqual(
                host.call("state.local", "put", 9, put(b"k", b"v"), 0), (p.DENIED, b"")
            )
            self.document.unlink()
            os.mkfifo(self.document)
            with patch.object(os, "open", side_effect=AssertionError):
                self.assertEqual(host.call("docs.local", "read", 9, b"", 20), (p.DENIED, b""))
        self.assertEqual(target.read_bytes(), b"untouched")

    def test_clock_codes_and_minimum_capacity(self):
        clocks = table("system.time", "clock", ("unix_ns", "monotonic_ns"))
        with Providers(clocks) as host:
            for op, func in (("unix_ns", "time_ns"), ("monotonic_ns", "monotonic_ns")):
                with patch.object(p.time, func, return_value=0xFF01020304050607) as now:
                    self.assertEqual(host.call("system.time", op, 1, b"x", 8), (p.INVALID, b""))
                    self.assertEqual(host.call("system.time", op, 1, b"", 7), (p.TOO_LARGE, b""))
                    now.assert_not_called()
                    self.assertEqual(
                        host.call("system.time", op, 1, b"", 8),
                        (p.OK, bytes.fromhex("07060504030201ff")),
                    )
                    now.assert_called_once()

    def test_sqlite_commits_binary_keys_empty_values_and_deletes(self):
        key = b"\x00\xff' key"
        value = b"\0\xffvalue"
        with Providers(self.db) as host:

            def call(op, data, cap=0):
                return host.call("state.local", op, 0, data, cap)

            self.assertEqual(call("get", key), (p.NOT_FOUND, b""))
            self.assertEqual(call("delete", key), (p.NOT_FOUND, b""))
            self.assertFalse(self.store.exists())
            for op, data in (
                ("get", b""),
                ("delete", bytes(65536)),
                ("put", b"\x00"),
                ("put", b"\x00\x00value"),
                ("put", b"\x02\x00k"),
            ):
                self.assertEqual(call(op, data), (p.INVALID, b""))
            self.assertFalse(self.store.exists())
            self.assertEqual(call("put", put(key, value)), (p.OK, b""))
            self.assertEqual(call("get", key, len(value) - 1), (p.TOO_LARGE, b""))
            self.assertEqual(call("get", key, len(value)), (p.OK, value))
            self.assertEqual(call("put", put(key, b"")), (p.OK, b""))
            self.assertEqual(call("get", key), (p.OK, b""))
        with Providers({"state.local/get": self.db["state.local/get"]}) as reader:
            self.assertEqual(reader.call("state.local", "get", 1, key, 0), (p.OK, b""))
            self.assertEqual(reader.call("state.local", "delete", 1, key, 0), (p.DENIED, b""))
        with host:
            self.assertEqual(call("delete", key), (p.OK, b""))
            self.assertEqual(call("delete", key), (p.NOT_FOUND, b""))
            long_key = bytes(p.MAX_KEY)
            self.assertEqual(call("put", put(long_key, value)), (p.OK, b""))
            self.assertEqual(call("get", long_key, len(value)), (p.OK, value))
        self.assertEqual(list(self.root.iterdir()), [self.store])

    def test_foreign_sqlite_database_refused(self):
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("CREATE TABLE unrelated (k BLOB, v BLOB)")
        before = self.store.read_bytes()
        with Providers(self.db) as host:
            for op, data in (("put", put(b"k", b"v")), ("get", b"k"), ("delete", b"k")):
                self.assertEqual(host.call("state.local", op, 3, data, 32), (p.DENIED, b""))
        self.assertEqual(self.store.read_bytes(), before)

    def test_existing_journal_names_are_never_overwritten(self):
        with Providers(self.db) as host:
            for suffix in ("-journal", "-wal", "-shm"):
                with self.subTest(suffix=suffix):
                    other = Path(str(self.store) + suffix)
                    other.write_bytes(b"belongs to someone else")
                    status = host.call("state.local", "put", 1, put(b"k", b"v"), 0)
                    self.assertEqual(status, (p.BUSY, b""))
                    self.assertFalse(self.store.exists())
                    self.assertEqual(other.read_bytes(), b"belongs to someone else")
                    other.unlink()

    def test_busy_or_failed_mutation_does_not_change_value(self):
        with Providers(self.db) as host:
            self.assertEqual(
                host.call("state.local", "put", 1, put(b"k", b"before"), 0), (p.OK, b"")
            )
            with closing(sqlite3.connect(self.store)) as db:
                db.execute("BEGIN EXCLUSIVE")
                self.assertEqual(
                    host.call("state.local", "put", 1, put(b"k", b"after"), 0), (p.BUSY, b"")
                )
                db.rollback()
            original = p._transaction

            def interrupted(*args):
                original(*args)
                raise sqlite3.OperationalError("abort before commit")

            with patch.object(p, "_transaction", interrupted):
                self.assertEqual(host.call("state.local", "delete", 2, b"k", 0), (p.IO_ERROR, b""))
            self.assertEqual(host.call("state.local", "get", 3, b"k", 10), (p.OK, b"before"))

    def test_wrong_library_digest_never_invokes_loader(self):
        library = self.root / "example"
        library.write_bytes(b"diagnostic")
        grant = {"kind": "native", "path": str(library), "sha256": "0" * 64}
        with (
            Providers({"test.bytes/tag": grant}) as host,
            patch.object(ctypes, "CDLL", side_effect=AssertionError),
        ):
            self.assertEqual(host.call("test.bytes", "tag", 0, b"", 4), (p.DENIED, b""))

    @unittest.skipUnless(CC and os.name == "posix", "optional POSIX C compiler")
    def test_real_native_abi_lifetime_digest_and_bounds(self):
        library = self.root / ("fixture.dylib" if sys.platform == "darwin" else "fixture.so")
        flags = [
            "-dynamiclib" if sys.platform == "darwin" else "-shared",
            "-fvisibility=hidden",
            "-fPIC",
        ]
        subprocess.run(
            [
                CC,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                *flags,
                "-I",
                ROOT / "host",
                ROOT / "tests" / "service_caller.c",
                "-o",
                library,
            ],
            check=True,
            timeout=30,
        )
        expected = hashlib.sha256(library.read_bytes()).hexdigest()
        grant = {"kind": "native", "path": str(library), "sha256": expected}
        methods = ("tag", "count", "empty", "oversized", "failure", "unknown")
        host = Providers({"test.bytes/" + m: grant for m in methods})
        load = ctypes.CDLL
        snapshots = []

        def inspect(path, *args, **kw):
            file = Path(path)
            snapshots.append(file)
            self.assertNotEqual(file, library)
            library.write_bytes(b"replaced after verification")
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), expected)
            return load(path, *args, **kw)

        def call(method, data=b"", capacity=4):
            return host.call("test.bytes", method, 0xFE010203, data, capacity)

        with patch.object(ctypes, "CDLL", side_effect=inspect), host:
            self.assertEqual(call("ungranted"), (p.DENIED, b""))
            self.assertEqual(snapshots, [])
            self.assertEqual(call("tag", b"a\0\xff", 7), (p.OK, b"\x03\x02\x01\xfea\0\xff"))
            self.assertEqual(call("tag", b"a", 4), (p.TOO_LARGE, b""))
            self.assertEqual(call("count"), (p.OK, struct.pack("<I", 1)))
            self.assertEqual(call("count"), (p.OK, struct.pack("<I", 2)))
            self.assertEqual(call("empty", capacity=0), (p.OK, b""))
            self.assertEqual(call("oversized"), (p.TOO_LARGE, b""))
            self.assertEqual(call("failure"), (p.IO_ERROR, b""))
            self.assertEqual(call("unknown"), (p.PROVIDER_ERROR, b""))
        self.assertEqual(len(snapshots), 1)
        self.assertFalse(snapshots[0].exists())
        with host:
            self.assertEqual(call("tag"), (p.DENIED, b""))

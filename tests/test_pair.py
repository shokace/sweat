"""The executable is authoritative. The map is a bounded, typed description."""

import hashlib
import json
import os
import random
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import distribution as dist
from tearskit import pair, pair_checks, pair_host, pair_io
from tearskit import pair_format as fmt

ROOT = Path(__file__).resolve().parents[1]
APP = bytes.fromhex("b82a000000c3")
PROJECT = "4c95" * 8
SPEC = {
    "target": "linux-x86_64",
    "project": PROJECT,
    "span": 8,
    "ranges": [
        {
            "name": "body",
            "kind": "function",
            "offset": 0,
            "size": 6,
            "links": ["value", "state"],
        },
        {"name": "value", "kind": "data", "offset": 1, "size": 4, "note": "A constant"},
        {"name": "state", "kind": "memory", "offset": 0, "size": 8},
        {"name": "visible", "kind": "feature", "links": ["body"]},
    ],
    "dependencies": ["System V AMD64"],
    "checks": [
        {"name": "constant", "links": ["visible"], "stdout_sha256": fmt.sha(b"42\n")}
    ],
}
PATCH = [{"offset": 1, "expect": "2a", "hex": "2b"}]


def checksum(payload):
    return fmt.MAGIC + hashlib.sha256(payload).digest() + payload


class Description(unittest.TestCase):
    def setUp(self):
        self.p = pair.create(APP, SPEC)

    def test_canonical_map_only_and_no_hidden_program(self):
        p = self.p
        self.assertEqual(p.binary[:4], b"\x7fELF")
        self.assertEqual(p.binary[p.start : p.start + p.length], APP)
        self.assertEqual(p.sidecar[:16], fmt.MAGIC)
        self.assertEqual(fmt.sha(p.binary), p.sidecar[48:80].hex())
        self.assertNotIn(APP, p.sidecar)
        self.assertNotIn(fmt.MAGIC, p.binary)
        self.assertNotIn(b"visible", p.binary)
        self.assertEqual(pair.create(APP, p.spec), p)
        self.assertEqual(pair.parse(p.binary, p.sidecar), p)
        with patch.object(pair_host, "place", side_effect=AssertionError):
            update = pair.edit(
                p, [], dict(p.spec, dependencies=["Different description"])
            )
        self.assertEqual(update.binary, p.binary)
        self.assertNotEqual(update.artifact, p.artifact)
        self.assertTrue(pair.diff(p, update)["descriptions_changed"])
        modified = pair.edit(p, PATCH)
        # With unmodified descriptions only the binding and checksum change.
        self.assertEqual(p.sidecar[80:], modified.sidecar[80:])
        self.assertEqual(pair.diff(p, modified)["changed_file_bytes"], 1)
        self.assertEqual(modified.code.hex(), "b82b000000c3")

    def test_reject_crossed_files_corrupt_counts_rehashed_truncation_and_trailers(self):
        p = self.p
        q = pair.edit(p, PATCH)
        self.assertRaises(ValueError, pair.parse, p.binary, q.sidecar)
        self.assertRaises(ValueError, pair.parse, None, p.sidecar)
        self.assertRaises(ValueError, pair.parse, p.binary, p.binary)
        self.assertRaises(ValueError, pair.parse, p.sidecar, p.sidecar)
        self.assertRaises(
            ValueError,
            pair.parse,
            p.binary,
            p.sidecar[:-1] + bytes([p.sidecar[-1] ^ 1]),
        )
        payload = p.sidecar[48:]
        for n in range(len(payload)):
            self.assertRaises(ValueError, fmt.decode, checksum(payload[:n]))
        self.assertRaises(ValueError, fmt.decode, checksum(payload + b"x"))
        for index, value in [
            (3, 255),
            (4, 255),
            (5, 1),
            (6, 2**32 - 1),
            (7, 2**32 - 1),
            (8, 0),
            (9, 2**64 - 1),
            (13, 257),
            (14, 4097),
            (15, 65536),
        ]:
            v = list(fmt.FIXED.unpack_from(payload))
            v[index] = value
            bad = checksum(fmt.FIXED.pack(*v) + payload[fmt.FIXED.size :])
            self.assertRaises(ValueError, fmt.decode, bad)

    def test_os_envelope_is_immutable_even_with_a_rebound_map(self):
        p = self.p
        for position in [
            0,
            p.start - 1,
            p.start + p.length,
            p.start + 64,
            len(p.binary) - 1,
        ]:
            data = bytearray(p.binary)
            data[position] ^= 42
            rebound = fmt.encode(
                p.spec, len(data), p.start, p.length, p.address, fmt.sha(data)
            )
            self.assertRaises(ValueError, pair.parse, bytes(data), rebound)
        for start, address in [(p.start + 1, p.address), (p.start, p.address + 1)]:
            rebound = fmt.encode(
                p.spec, len(p.binary), start, p.length, address, fmt.sha(p.binary)
            )
            self.assertRaises(ValueError, pair.parse, p.binary, rebound)

    def test_validate_names_bounds_references_features_and_nonprogram_fields(self):
        def fn(name, off, size):
            return dict(name=name, offset=off, size=size, kind="code")

        entry = fn("x", 0, 6)
        for ranges in [
            [],
            [fn("x", 1, 5)],
            [fn("x", 0, 5)],
            [fn("x", 0, 7)],
            [fn("x", 0, 2), fn("y", 3, 3)],
            [entry, entry],
            [dict(entry, links=["missing"])],
            [dict(entry, links=["x"])],
            [dict(entry, offset=True)],
            [dict(entry, kind="unknown")],
            [
                entry,
                dict(name="f", kind="feature", links=["g"]),
                dict(name="g", kind="feature", links=["f"]),
            ],
            [entry, dict(name="f", kind="feature", links=[])],
            [entry, dict(name="m", kind="memory", offset=1, size=8)],
            [dict(entry, note="bad\nline")],
            [dict(entry, note="β" * 513)],
            [dict(entry, opcode="add")],
            [dict(entry, hex=APP.hex())],
        ]:
            self.assertRaises(ValueError, pair.create, APP, dict(SPEC, ranges=ranges))
        for bad in [
            dict(program=[]),
            dict(source="code"),
            dict(operations=[]),
            dict(names=[]),
            dict(dependencies=[1]),
            dict(dependencies=["a", "a"]),
            dict(span=fmt.MAX_CODE + 1),
            dict(kind="canvas", width=4, height=4),
            dict(load_address=1),
            dict(title="bad"),
            dict(project="short"),
            dict(origin="0" * 64),
            dict(kind="bare"),
            dict(checks=[dict(name="body", stdout_sha256=fmt.sha(b""))]),
            dict(checks=[dict(name="test", stdout_sha256="bad")]),
        ]:
            self.assertRaises(ValueError, pair.create, APP, dict(SPEC, **bad))
        self.assertRaises(ValueError, pair.create, b"", SPEC)
        self.assertRaises(ValueError, pair.create, bytes(fmt.SLOTS[-1] + 1), SPEC)
        self.assertRaises(ValueError, pair.create, "hex", SPEC)

    def test_guard_edits_and_revise_variable_length(self):
        p = self.p
        for changes in [
            [dict(PATCH[0], offset=-1)],
            [dict(PATCH[0], offset=True)],
            [dict(PATCH[0], hex="0")],
            [dict(PATCH[0], hex="0001")],
            [dict(PATCH[0], expect="99")],
            PATCH + PATCH,
            [
                dict(offset=1, expect="2a00", hex="2300"),
                dict(offset=2, expect="00", hex="01"),
            ],
        ]:
            self.assertRaises(ValueError, pair.edit, p, changes)
        self.assertRaises(
            ValueError, pair.edit, p, PATCH, dict(p.spec, project="1" * 32)
        )
        self.assertRaises(
            ValueError, pair.revise, p, APP, dict(SPEC, target="windows-x86_64")
        )
        self.assertRaises(ValueError, pair.revise, p, APP, {"span": 0})
        large = APP + bytes(4096)
        q = pair.revise(
            p,
            large,
            {
                "ranges": [
                    dict(name="entry", kind="code", offset=0, size=6),
                    dict(name="reserve", kind="data", offset=6, size=4096),
                ]
            },
        )
        self.assertEqual(q.code, large)
        self.assertEqual(q.spec["project"], p.spec["project"])
        self.assertEqual(pair.diff(p, q)["changed_application_bytes"], 4096)
        self.assertEqual(pair.revise(q, APP, p.spec), p)

    def test_context_addresses_link_closure_and_reversed_edges(self):
        p = self.p
        c = pair.context(p, "visible", depth=2)
        self.assertEqual(c["total"], 4)
        self.assertEqual(c["ranges"][2]["used_by"], ["body"])
        self.assertEqual(c["ranges"][2]["address"], p.address + 1)
        self.assertEqual(c["ranges"][2]["file_offset"], p.start + 1)
        self.assertEqual(c["ranges"][2]["hex"], "2a000000")
        self.assertNotIn("hex", c["ranges"][3])
        self.assertEqual(pair.context(p, offset=1)["total"], 2)
        self.assertEqual(pair.context(p, "value", depth=2)["total"], 4)
        self.assertEqual(pair.context(p, search="CoNsTanT")["total"], 1)
        self.assertRaises(ValueError, pair.context, p, "body", offset=0)
        self.assertRaises(ValueError, pair.context, p, offset=p.length)

    def test_direct_bare_images_are_identical_to_input(self):
        code = bytes(range(256)) * 8
        for target in pair.DEVICES:
            base = 0x10000
            p = pair.create(code, dict(kind="bare", target=target, load_address=base))
            self.assertEqual(p.binary, code)
            self.assertEqual((p.start, p.address), (0, base))
            self.assertEqual(pair.plan(p, target)["action"], "check-device")
            self.assertEqual(pair.context(p)["ranges"][0]["address"], base)
            self.assertTrue(pair.verify(p)["verified"])
            self.assertEqual(
                pair.paths("Image.swt", target, "bare")[0].name, "Image.bin"
            )
        self.assertRaises(
            ValueError,
            pair.create,
            code,
            dict(target="xtensa", kind="bare", load_address=2**32 - 1),
        )
        self.assertRaises(
            ValueError,
            pair.create,
            b"x" * (fmt.MAX_CODE + 1),
            dict(kind="bare", target="x86_64"),
        )

    def test_diff_matches_full_scan_across_page_growth_and_truncation(self):
        rng = random.Random(44)
        for n, m in [
            (0, 1),
            (1, 0),
            (4, 4),
            (8192, 8193),
            (8200, 8200),
            (32910, 32890),
        ]:
            old = bytes(n)
            new = bytearray(m)
            for i in [*range(8188, 8202), *[rng.randrange(m) for _ in range(80) if m]]:
                if i < m:
                    new[i] = 255
            spans = list(pair._different(old, new))
            expected = [i for i in range(max(n, m)) if old[i : i + 1] != new[i : i + 1]]
            self.assertEqual(
                [i for begin, end in spans for i in range(begin, end)], expected
            )
            self.assertTrue(all(b < c for (_, b), (c, _) in zip(spans, spans[1:])))

    def test_large_index_pagination_bounded(self):
        n = 10000
        p = pair.create(
            bytes(n),
            dict(
                target="rv32im",
                kind="bare",
                ranges=[
                    dict(
                        name=f"unit.{i}",
                        kind="data",
                        offset=i,
                        size=1,
                        links=[f"unit.{i - 1}"] if i else [],
                    )
                    for i in range(n)
                ],
            ),
        )
        result = pair.context(p, search="unit", start=n - 3, limit=2)
        self.assertEqual(result["next"], n - 1)
        self.assertEqual(result["total"], n)
        self.assertEqual(result["ranges"][1]["offset"], n - 2)
        self.assertEqual(len(pair.context(p, f"unit.{n - 1}", depth=4)["ranges"]), 5)
        self.assertLess(len(json.dumps(result)), 1800)


class Disk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.path = self.folder / "App.swt"
        self.app = self.folder / "App"
        self.p = pair.create(APP, SPEC)
        self.changed = pair.edit(self.p, PATCH)

    def command(self, *args, ok=True, data=b""):
        r = sp.run(
            [sys.executable, "-EB", "-S", str(ROOT / "tears"), *map(str, args)],
            cwd=self.folder,
            env=dict(os.environ, PATH=""),
            input=data,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(r.returncode, 0 if ok else 1, r.stderr)
        return json.loads(r.stdout if ok else r.stderr)

    def test_map_only_cannot_run_or_restore_a_companion(self):
        pair.publish(self.path, self.p, "new")
        self.app.unlink()
        report = self.command("inspect", self.path, "--map-only", "--spec")
        self.assertFalse(report["verified"])
        self.assertNotIn("code", report["spec"])
        self.assertIn(
            "missing companion", self.command("verify", self.path, ok=False)["error"]
        )
        self.assertFalse(self.app.exists())
        self.assertRaises(
            ValueError, pair.publish, self.path, self.changed, self.p.artifact
        )

    def test_transactions_guard_expected_hash_and_input_bytes(self):
        pair.publish(self.path, self.p, "new")
        self.assertRaises(ValueError, pair.publish, self.path, self.p, "new")
        pair.publish(self.path, self.changed, self.p.artifact)
        self.assertRaises(ValueError, pair.publish, self.path, self.p, self.p.artifact)
        self.assertEqual(pair.load(self.path), self.changed)
        self.app.write_bytes(b"modified")
        self.assertRaises(ValueError, pair.load, self.path)
        self.assertRaises(
            ValueError, pair.publish, self.path, self.p, self.changed.artifact
        )
        self.assertEqual(self.app.read_bytes(), b"modified")

    def test_failure_after_executable_publish_rolls_back_both(self):
        pair.publish(self.path, self.p, "new")
        actual = os.replace

        def fail_on_second(src, dest):
            if src.name == "map.next":
                self.assertRaises(ValueError, pair.load, self.path)
                raise OSError("interrupt")
            return actual(src, dest)

        with patch.object(os, "replace", fail_on_second):
            self.assertRaises(
                OSError, pair.publish, self.path, self.changed, self.p.artifact
            )
        self.assertEqual(pair.load(self.path), self.p)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_guard_rechecks_and_does_not_touch_unrelated_paths(self):
        theirs = b"unrelated"
        self.app.write_bytes(theirs)
        self.assertRaises(ValueError, pair.publish, self.path, self.p, "new")
        self.assertEqual(self.app.read_bytes(), theirs)
        self.app.unlink()

        def guard():
            if (self.folder / ".App.swt.sweat-lock").is_dir():
                raise ValueError("unapproved")

        self.assertRaises(ValueError, pair.publish, self.path, self.p, "new", guard)
        self.assertEqual(list(self.folder.iterdir()), [])
        for name in [
            "file.exe",
            "foo.swt.swt",
            "CON.swt",
            "Swt..bin.swt",
            "-file.swt",
            "a .swt",
            "file|bad.swt",
        ]:
            self.assertRaises(ValueError, pair.paths, name, "linux-x86_64", "console")

    def test_link_refusal_and_map_only_preserves_image(self):
        pair.publish(self.path, self.p, "new")
        other = self.folder / "Else"
        os.link(self.app, other)
        self.assertRaises(ValueError, pair.load, self.path)
        other.unlink()
        before = self.app.stat()
        q = pair.edit(self.p, [], dict(self.p.spec, dependencies=[]))
        pair.publish(self.path, q, self.p.artifact)
        self.assertEqual(self.app.stat().st_ino, before.st_ino)
        self.assertEqual(self.app.stat().st_mtime_ns, before.st_mtime_ns)
        if os.name != "nt":
            self.app.rename(other)
            self.app.symlink_to(other)
            self.assertRaises(ValueError, pair.load, self.path)

    def test_cli_addresses_preview_commit_and_pinned_port(self):
        created = self.command(
            "create",
            self.path,
            "--hex",
            APP.hex(),
            "--spec",
            "-",
            data=json.dumps(SPEC).encode(),
        )
        digest = created["artifact"]
        self.assertEqual(digest, self.p.artifact)
        self.assertTrue(
            self.command("verify", self.path, "--expect", digest)["verified"]
        )
        self.command("verify", self.path, "--expect", "0" * 64, ok=False)
        for flag, position in [
            ("--address", self.p.address + 1),
            ("--file-offset", self.p.start + 1),
            ("--offset", 1),
        ]:
            r = self.command("read", self.path, flag, hex(position), "--size", 1)
            self.assertEqual(r["hex"], "2a")
            c = self.command("context", self.path, flag, position)
            self.assertEqual(c["total"], 2)
            result = self.command(
                "patch",
                self.path,
                "--base",
                digest,
                flag,
                position,
                "--expect",
                "2a",
                "--hex",
                "2b",
                "--preview",
            )
            self.assertEqual(result["preview"], self.changed.artifact)
            self.assertEqual(pair.load(self.path), self.p)
        result = self.command(
            "patch", self.path, "--base", digest, data=json.dumps(PATCH).encode()
        )
        self.assertEqual(result["artifact"], self.changed.artifact)
        self.command(
            "patch",
            self.path,
            "--base",
            digest,
            data=json.dumps(PATCH).encode(),
            ok=False,
        )
        q = self.folder / "Other.swt"
        spec = json.dumps(
            {"ranges": [{"name": "body", "kind": "function", "offset": 0, "size": 8}]}
        ).encode()
        args = (
            "port",
            self.path,
            q,
            "--target",
            "linux-arm64",
            "--hex",
            "60058052c0035fd6",
            "--spec",
            "-",
            "--source",
        )
        self.command(*args, digest, data=spec, ok=False)
        self.assertFalse(q.exists())
        r = self.command(*args, self.changed.artifact, data=spec)
        self.assertEqual(r["origin"], self.changed.artifact)
        comparison = self.command(
            "compare", self.path, q, "--source", self.changed.artifact
        )
        self.assertTrue(comparison["origin_matches_source"])
        self.assertEqual(comparison["checks"]["missing"], 1)
        self.assertEqual(comparison["features"]["missing"], 1)
        report = self.command("plan", self.path, "--target", "macos-arm64")
        self.assertIn("isa", report["abi_changes"])
        self.assertTrue(report["requires_new_application_bytes"])
        self.assertFalse(report["execution_verified"])

    def test_cli_rejects_duplicate_keys_unexpected_flags_and_older_files(self):
        self.command(
            "create",
            self.path,
            "--spec",
            "-",
            "--hex",
            APP.hex(),
            data=b'{"target":"linux-x86_64","target":"linux-arm64"}',
            ok=False,
        )
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"SWT5:MODULES:v1!" + bytes(200))
        self.assertIn("0.7.1", self.command("inspect", self.path, ok=False)["error"])

    def test_native_selftest_and_authorized_checks(self):
        result = pair_checks.selftest()
        self.assertTrue(result["verified"] and result["standalone"])
        target = pair.probe()["target"]
        code = bytes.fromhex("40058052c0035fd6") if target.endswith("arm64") else APP
        spec = dict(
            target=target, checks=[{"name": "test", "stdout_sha256": fmt.sha(b"42\n")}]
        )
        p = pair.create(code, spec)
        pair.publish(self.path, p, "new")
        self.assertTrue(pair_checks.test(self.path, p.artifact)["passed"])
        self.assertRaises(ValueError, pair_checks.test, self.path, "a" * 64)
        self.assertRaises(
            ValueError, pair_checks.test, self.path, p.artifact, "missing"
        )
        q = pair.edit(
            p,
            [],
            dict(p.spec, checks=[{"name": "test", "stdout_sha256": fmt.sha(b"42")}]),
        )
        pair.publish(self.path, q, p.artifact)
        self.assertFalse(pair_checks.test(self.path, q.artifact)["passed"])
        r = pair.edit(
            q, [], dict(q.spec, checks=[dict(q.spec["checks"][0], args=["--session"])])
        )
        pair.publish(self.path, r, q.artifact)
        with patch.object(pair_checks, "_capture", side_effect=AssertionError):
            self.assertRaises(ValueError, pair_checks.test, self.path, r.artifact)

    @unittest.skipUnless(sys.platform == "darwin", "macOS signing and origin labels")
    def test_mac_signature_and_quarantine_survive_exact_edit(self):
        p = pair.create(bytes.fromhex("40058052c0035fd6"), {"target": "macos-arm64"})
        pair.publish(self.path, p, "new")
        value = "0081;00000000;Tears-test;"
        sp.run(
            ["/usr/bin/xattr", "-w", "com.apple.quarantine", value, str(self.app)],
            check=True,
        )
        q = pair.edit(p, [{"offset": 0, "expect": "40", "hex": "60"}])
        pair.publish(self.path, q, p.artifact)
        self.assertEqual(
            sp.check_output(["/usr/bin/xattr", "-p", "com.apple.quarantine", self.app])
            .decode()
            .strip(),
            value,
        )
        self.assertEqual(pair.verify(q)["signature"], "valid-local-ad-hoc")
        self.assertEqual(pair.diff(p, q)["changed_application_bytes"], 1)
        self.assertGreater(pair.diff(p, q)["changed_file_bytes"], 1)
        self.assertRaises(ValueError, pair_checks.test, self.path, q.artifact)


class Distribution(unittest.TestCase):
    def test_all_48_startup_files_without_toolchain(self):
        with (
            patch.object(sp, "run", side_effect=AssertionError),
            patch.object(sp, "Popen", side_effect=AssertionError),
        ):
            pair_host.template.cache_clear()
            self.assertEqual(set(dist.packs()[0]), set(fmt.TARGETS))
            p = pair.create(APP, SPEC)
            self.assertEqual(pair.edit(p, PATCH).code.hex(), "b82b000000c3")
            self.assertTrue(pair.verify(p)["verified"])
            self.assertEqual(
                pair.port(
                    p,
                    bytes.fromhex("60058052c0035fd6"),
                    dict(
                        target="linux-arm64",
                        ranges=[dict(name="result", kind="code", offset=0, size=8)],
                    ),
                ).length,
                8,
            )

    def test_release_inventory_and_physical_isolation(self):
        files = (
            dist.PYTHON
            + dist.DATA
            + dist.SKILL
            + dist.DOCS
            + dist.SOURCES
            + dist.RESULTS
            + dist.packs()[1]
        )
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(
            {p.stem for p in (ROOT / "tearskit").glob("*.py")},
            set(dist.MODULES) | {"distribution"},
        )
        for file in files:
            self.assertEqual(ROOT / file, dist.relative(file))
            self.assertFalse(file.startswith("compat/"))
            self.assertFalse(file.endswith((".trs", ".swt", ".exe", ".swt.exe")))
        self.assertFalse(
            set(dist.MODULES)
            & {"model", "machine", "translate", "modules", "native", "code_mode"}
        )
        self.assertRaises(ValueError, dist.relative, "../tears/tears")
        self.assertRaises(ValueError, dist.relative, "/etc/hosts")

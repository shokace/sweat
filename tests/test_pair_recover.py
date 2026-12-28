"""Lost-map workflows using the two MCP tools, without running any application."""

import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import pair, pair_cli, pair_host, pair_io, pair_mcp, pair_recover

ROOT = Path(__file__).resolve().parents[1]
BAD = "0" * 64


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.api = pair_mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)
        self.parser = pair_cli.parser()

    def cli(self, *args):
        return pair_cli.execute(self.parser.parse_args(list(map(str, args))))

    def call(self, name, ops, **kw):
        return self.api.call("execute", dict(file=name, ops=ops, **kw))

    def save(self, binary, name, **options):
        step = dict(call="recover", args=[binary], kw=options)
        before = self.call(name, [step])
        self.assertEqual(before["status"], "preview")
        self.assertFalse((self.root / name).exists())
        self.assertEqual(before, self.call(name, [step]))
        step["args"].append(before["binary_sha256"])
        saved = self.call(name, [step], commit=before["preview"])
        self.assertEqual(saved["artifact"], before["preview"])
        self.assertEqual(saved["status"], "saved")
        self.assertFalse(saved["result"]["executed"])
        self.assertEqual(saved["result"]["changed_bytes"], 0)
        return saved

    def test_all_bundled_maps_exact_and_only_maps_written(self):
        api = self.api
        self.assertEqual([t["name"] for t in api.tools()], ["search", "execute"])
        entries = api.call("search", dict(query="recover"))["matches"]
        self.assertEqual(entries[0]["name"], "recover")
        with patch.object(pair_host, "_codesign", side_effect=AssertionError), \
                patch.object(pair_host, "place", side_effect=AssertionError), \
                patch.object(pair_host, "seal", side_effect=AssertionError):
            for target in pair.TARGETS:
                with self.subTest(target=target):
                    original = pair.example(target)
                    binary, side = pair.paths(self.root / (target + ".swt"), target, "image")
                    binary.write_bytes(original.binary)
                    before = pair_io._revision(binary.stat())
                    saved = self.save(binary.name, side.name)
                    self.assertEqual(saved["result"]["method"], "bundled-example")
                    self.assertTrue(saved["result"]["editable_bytes"])
                    self.assertEqual(side.read_bytes(), original.sidecar)
                    self.assertEqual(pair.load(side), original)
                    self.assertEqual(pair_io._revision(binary.stat()), before)
                    self.assertEqual(self.cli("inspect", side)["artifact"], original.artifact)
                    with self.assertRaisesRegex(ValueError, "exists"):
                        self.cli("recover", binary)

    def test_existing_map_never_replaced_and_recovered_application_editable(self):
        original = pair.example("linux-x86_64")
        binary = self.root / "Probe"
        binary.write_bytes(original.binary)
        saved = self.save("Probe", "Probe.swt")
        request = [["patch", 266, "01", "29"], ["diff"]]
        preview = self.call("Probe.swt", request)
        self.assertEqual(preview["result"]["changed_bytes"], 1)
        self.assertEqual(binary.read_bytes(), original.binary)
        result = self.call("Probe.swt", request, commit=saved["artifact"])
        changed = pair.load(self.root / "Probe.swt")
        self.assertEqual(changed.artifact, result["artifact"])
        self.assertEqual(changed.binary[266], 0x29)
        self.assertEqual(sum(a != b for a, b in zip(original.binary, changed.binary)), 1)
        # Simulate a lost map with a surviving edited file and a separate backup.
        (self.root / "Probe.swt").rename(self.root / "Backup.swt")
        self.assertRaises(ValueError, self.call, "Probe.swt", [["recover", "Probe"]],
                          commit=saved["artifact"])
        plain = self.cli("recover", binary)
        self.assertEqual(plain["method"], "image")
        self.assertEqual(plain["checks"], 0)
        self.assertNotEqual(plain["project"], original.spec["project"])
        self.assertEqual(plain, self.cli("recover", binary))
        backup = self.save("Probe", "Probe.swt", backup="Backup.swt")
        self.assertEqual(backup["artifact"], changed.artifact)
        self.assertEqual(backup["result"]["method"], "backup")

    def test_host_and_recovery_identity_match_0_9_1(self):
        # These digests were recorded with 0.9.1, before the name change.
        raw = bytes.fromhex("b82a000000c3")
        spec = dict(
            target="linux-x86_64", kind="console", span=64, project="4c95" * 8,
            ranges=[dict(name="main", kind="code", offset=0, size=len(raw))],
        )
        original = pair.create(raw, spec)
        self.assertEqual(
            original.artifact,
            "64d4d9987c3fd83a27cff8f35ce177f63f5c4cbae1a64ed0578c7e9c96b5fb9e",
        )
        path = self.root / "console"
        path.write_bytes(original.binary)
        self.assertEqual(
            self.cli("recover", path)["preview"],
            "1ae9ed69558ebaff45a5937060b0c187442f2d6e295e825abb73b022ce4465cc",
        )

    def test_canvas_title_default_preserves_explicit_blank_and_old_maps(self):
        raw = bytes.fromhex("b82a000000c3")
        spec = dict(target="linux-x86_64", kind="canvas", width=4, height=3,
                    span=64, project="4c95" * 8)
        current = pair.create(raw, spec)
        self.assertEqual(current.spec["title"], "Tears")
        self.assertEqual(current, pair.create(raw, dict(spec, title="Tears")))
        old = pair.create(raw, dict(spec, title=""))
        self.assertEqual(pair.parse(old.binary, old.sidecar).spec["title"], "")
        path = self.root / "canvas"
        path.write_bytes(old.binary)
        self.assertEqual(pair_recover.preview(path).mapped.spec["title"], "")

    def test_hosted_and_bare_recovery(self):
        for kind in ("console", "canvas", "bare"):
            name = kind + ".swt"
            raw = "b82a000000c3"
            spec = dict(target="linux-x86_64", kind=kind, span=64)
            settings = {}
            if kind == "canvas":
                spec.update(width=4, height=3, title="My example")
            if kind == "bare":
                settings = dict(target="x86_64", load_address=0x1000)
                spec.update(settings)
            self.call(name, [["new", raw, spec]], commit="new")
            side = self.root / name
            original = pair.load(side)
            binary = pair.paths(side, spec["target"], kind)[0]
            side.rename(side.with_name("Old-" + name))
            if kind == "bare":
                self.assertEqual(self.cli("recover", binary)["method"], "observed")
                for args in (["--target", "x86_64"], ["--load-address", "0"]):
                    self.assertRaises(ValueError, self.cli, "recover", binary, *args)
            result = self.save(binary.name, name, **settings)
            p = pair.load(side)
            self.assertEqual(p.code, original.code)
            self.assertEqual(p.address, original.address)
            self.assertEqual(p.binary, original.binary)
            for key in ("width", "height", "title", "kind", "target"):
                self.assertEqual(p.spec[key], original.spec[key])
            self.assertEqual(p.spec["span"], 0 if kind == "bare" else 64)
            self.assertEqual(p.spec["origin"], "")
            self.assertNotEqual(p.spec["project"], original.spec["project"])
            self.assertEqual(p.spec["checks"], [])
            self.assertEqual(result["result"]["method"], "bare" if kind == "bare" else "host")

    def test_cli_and_mcp_agree_on_both_pins(self):
        file = self.root / "Example"
        file.write_bytes(pair.example("linux-arm64").binary)
        response = self.cli("recover", file)
        self.assertEqual(response["status"], "preview")
        preview, digest = response["preview"], response["binary_sha256"]
        self.assertEqual(preview, self.call("Example.swt", [["recover", "Example"]])["preview"])
        for args in (["--save", preview], ["--save", BAD, "--expect", digest],
                     ["--save", preview, "--expect", BAD]):
            self.assertRaises(ValueError, self.cli, "recover", file, *args)
        self.assertEqual(list(self.root.iterdir()), [file])
        result = self.cli("recover", file, "--expect", digest, "--save", preview)
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["artifact"], pair.load(self.root / "Example.trs").artifact)

    def test_unapproved_and_invalid_requests_are_read_only(self):
        file = self.root / "Sample"
        file.write_bytes(b"data")
        name = "Sample.swt"
        first = ["recover", "Sample"]
        result = self.call(name, [first])
        preview, digest = result["preview"], result["binary_sha256"]
        approved = [*first, digest]
        with pair_mcp.API(self.root) as api:
            self.assertRaises(ValueError, api.call, "execute",
                              dict(file=name, ops=[approved], commit=preview))
        for ops, kw in (
            ([first], {"commit": preview}), ([approved], {"commit": "new"}),
            ([approved], {"commit": BAD}), ([[*first, BAD]], {"commit": preview}),
            ([first], {"stage": True}), ([first], {"draft": "a" * 32}),
            ([first, ["verify"]], {}), ([["files"], first], {}),
            ([["recover", "../Sample"]], {}), ([["recover", str(file)]], {}),
            ([{"call": "recover", "args": ["Sample"], "kw": {"backup": "../Backup.swt"}}], {}),
            ([{"call": "recover", "args": approved[1:], "pick": ["missing"]}], {"commit": preview}),
            ([["recover", "Sample", {"$": ["digest"]}]], {"commit": preview}),
        ):
            with self.subTest(ops=ops, kw=kw):
                self.assertRaises(ValueError, self.call, name, ops, **kw)
        self.assertRaises(ValueError, self.api.call, "execute", {"ops": [first]})
        self.assertRaises(ValueError, self.call, "Other.swt", [first])
        with patch.object(pair_mcp, "MAX_RESULT", 50):
            self.assertRaises(ValueError, self.call, name, [approved], commit=preview)
        self.assertEqual(list(self.root.iterdir()), [file])
        self.assertFalse(self.api.drafts)

    def test_changes_during_and_after_review(self):
        file = self.root / "Raw"
        file.write_bytes(b"data")
        step = ["recover", "Raw"]
        first = self.call("Raw.swt", [step])
        file.write_bytes(b"DATA")
        self.assertRaises(ValueError, self.call, "Raw.swt",
                          [[*step, first["binary_sha256"]]], commit=first["preview"])
        for same in (True, False):
            proposal = pair_recover.preview(file)
            replacement = self.root / "other"
            replacement.write_bytes(file.read_bytes() if same else b"diff")
            os.replace(replacement, file)
            self.assertRaises(ValueError, proposal.save, proposal.source.digest, proposal.mapped.artifact)
        self.assertEqual(list(self.root.iterdir()), [file])

    def test_conflicting_writers(self):
        path = self.root / "Example"
        path.write_bytes(b"original")
        name = "Example.swt"
        result = self.call(name, [["recover", path.name]])

        def attempt(_):
            with pair_mcp.API(self.root, write=True) as api:
                try:
                    return api.call("execute", dict(file=name, commit=result["preview"],
                        ops=[["recover", path.name, result["binary_sha256"]]]))["status"]
                except ValueError:
                    return "refused"

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(4))), ["refused"] * 3 + ["saved"])
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(hashlib.sha256((self.root / name).read_bytes()).hexdigest(), result["preview"])

    def test_direct_and_stdio_preview_agree(self):
        path = self.root / "Sample"
        path.write_bytes(b"data")
        ops = [["recover", "Sample"]]
        cmd = [sys.executable, "-EB", "-s", str(ROOT / "tears")]
        response = subprocess.check_output(
            [*cmd, "direct", "--root", str(self.root), "--file", "Sample.swt"],
            input=json.dumps(ops).encode(), timeout=15,
        )
        self.assertEqual(json.loads(response), self.call("Sample.swt", ops))
        self.assertEqual(list(self.root.iterdir()), [path])

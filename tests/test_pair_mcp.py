"""Public SWT6 MCP behavior against real sibling files. No native launch."""

import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from tearskit import direct, mcp_stdio, pair, pair_workspace
from tearskit import pair_mcp as mcp

ROOT = Path(__file__).resolve().parents[1]
NAME = "Answer.swt"
# Return 42 on x86-64 or AArch64. Bare fixtures require no host installation.
X86 = "b82a000000c3"
ARM = "40058052c0035fd6"
SPEC = {
    "target": "x86_64",
    "kind": "bare",
    "load_address": 4096,
    "project": "12" * 16,
    "ranges": [
        {"name": "answer", "kind": "function", "offset": 0, "size": 6},
        {"name": "answer.n", "kind": "data", "offset": 1, "size": 4},
        {"name": "result", "kind": "feature", "links": ["answer", "answer.n"]},
    ],
}
OTHER = {"kind": "bare", "target": "aarch64", "load_address": 8192}
PORT_SPEC = {**OTHER, "ranges": [{"name": "answer", "kind": "function", "offset": 0, "size": 8}]}
CREATE = [["new", X86, SPEC]]
PATCH = [["patch", 1, "2a", "2b"]]
VERIFY = [["verify"]]


def sha(b):
    return hashlib.sha256(b).hexdigest()


class PairMCP(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / NAME
        self.binary, _ = pair.paths(self.path, "x86_64", "bare")
        self.api = mcp.API(self.root, write=True)
        self.addCleanup(self.api.close)

    def call(self, ops, file=NAME, **kw):
        return self.api.call("execute", {"file": file, "ops": ops, **kw})

    def save(self):
        return self.call(CREATE, commit="new")["artifact"]

    def test_only_two_tools_no_code_or_legacy_imports(self):
        for write in (False, True):
            with mcp.API(self.root, write) as api:
                discover, execute = api.tools()
                self.assertEqual([discover["name"], execute["name"]], ["search", "execute"])
                self.assertTrue(discover["annotations"]["readOnlyHint"])
                self.assertEqual(execute["annotations"]["readOnlyHint"], not write)
                props = execute["inputSchema"]["properties"]
                self.assertNotIn("code", props)
                self.assertEqual("commit" in props, write)
                for name in ("search", "execute"):
                    with self.assertRaises(ValueError):
                        api.call(name, {"code": "import os"})
        for method in (
            "run",
            "install",
            "eval",
            "open",
            "put",
            "set",
            "sim",
            "_execute",
            "publish",
        ):
            with self.subTest(method=method), self.assertRaises(ValueError):
                self.call([[method]], commit="new")
        self.assertFalse(list(self.root.iterdir()))
        program = (
            "from tearskit import pair_cli, pair_mcp; import sys, json; "
            "print(json.dumps(sorted(n for n in sys.modules if n.startswith('tearskit.'))))"
        )
        modules = json.loads(
            subprocess.check_output(
                [sys.executable, "-EB", "-S", "-c", program], cwd=ROOT, timeout=15
            )
        )
        blocked = {
            "code_mode",
            "model",
            "modules",
            "semantics",
            "mcp_graph",
            "mcp_binary",
            "mcp_catalog",
            "native",
            "machine",
            "translate",
            "mcp_env",
            "graph",
        }
        self.assertFalse(blocked.intersection(n.split(".")[-1] for n in modules))

    def test_catalog_paging_and_discovery(self):
        rows = mcp.search(limit=64)["matches"]
        self.assertTrue(set(mcp.OPS) <= {r["name"] for r in rows})
        for row in rows:
            found = self.api.call("search", {"query": row["name"]})
            self.assertEqual(found["matches"][0]["name"], row["name"])
            self.assertNotIn("(self", row["signature"])
        self.assertEqual(mcp.search(limit=2)["next"], 2)
        for kwargs in ({"limit": 0}, {"start": -1}, {"limit": True}, {"query": 1}, {"offset": 0}):
            with self.assertRaises(ValueError):
                self.api.call("search", kwargs)
        self.assertEqual(self.api.call("execute", {"ops": [["files"]]})["result"], [])
        self.save()
        self.assertEqual(self.api.call("execute", {"ops": [["files", "answer"]]})["result"], [NAME])
        for arg in ({"query": "answer"}, {"offset": 1}):
            found = self.api.call("search", {"file": NAME, **arg})
            self.assertIn("answer.n", json.dumps(found["result"]))
            self.assertEqual(found["status"], "read")

    def test_preview_guarded_save_and_literal_replacements(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError("unexpected child")),
            patch("socket.socket", side_effect=AssertionError("unexpected socket")),
        ):
            preview = self.call(CREATE)
            self.assertEqual((preview["status"], preview["artifact"]), ("preview", "new"))
            self.assertFalse(list(self.root.iterdir()))
            digest = self.save()
            self.assertEqual(digest, preview["preview"])
            self.assertEqual(digest, sha(self.path.read_bytes()))
            self.assertEqual(self.binary.read_bytes().hex(), X86)
            self.assertEqual(set(self.root.iterdir()), {self.path, self.binary})
            with self.assertRaises(ValueError):
                self.call(CREATE, commit="new")
            with mcp.API(self.root) as api:
                args = {"file": NAME, "ops": PATCH}
                self.assertEqual(api.call("execute", args)["status"], "preview")
                with self.assertRaisesRegex(ValueError, "preview only"):
                    api.call("execute", {**args, "commit": digest})
            change = PATCH + [["diff"]]
            report = self.call(change)
            self.assertEqual(report["artifact"], digest)
            self.assertEqual(report["result"]["changed_bytes"], 1)
            self.assertEqual(
                report["result"]["changes"], [{"offset": 1, "expect": "2a", "hex": "2b"}]
            )
            self.assertEqual(sha(self.path.read_bytes()), digest)
            saved = self.call(change, commit=digest)
            self.assertEqual(saved["status"], "saved")
            self.assertEqual(saved["artifact"], report["preview"])
            self.assertEqual(saved["binary_sha256"], sha(self.binary.read_bytes()))
            self.assertEqual(self.binary.read_bytes().hex(), "b82b000000c3")
            with self.assertRaisesRegex(ValueError, "stale"):
                self.call(PATCH, commit=digest)
            self.assertFalse(self.call(VERIFY)["result"]["executed"])

    def test_real_desktop_host_keeps_cpu_window_separate(self):
        result = self.call([["new", X86, {"target": "linux-x86_64"}]], commit="new")
        start = result["result"]["code_file_offset"]
        self.assertGreater(start, 0)
        at = self.call([["at", 1, 4]])["result"]
        self.assertEqual(at["file_offset"], start + 1)
        self.assertEqual(at["hex"], "2a000000")
        p = pair.load(self.path)
        self.assertEqual(p.binary[start : start + 6].hex(), X86)
        self.assertNotIn(bytes.fromhex(X86), p.sidecar)
        self.call(PATCH, commit=result["artifact"])
        after = pair.load(self.path)
        self.assertEqual(after.binary, p.binary[: start + 1] + b"\x2b" + p.binary[start + 2 :])

    def test_results_labels_get_find_read_and_pagination(self):
        self.save()
        ops = [
            {"call": "get", "args": ["answer.n"], "pick": ["offset"], "as": "n"},
            {"call": "read", "args": [{"$": ["n"]}, 4], "pick": ["hex"], "as": "bytes"},
            {"call": "spec", "args": ["ranges", 1, 1], "pick": ["items", 0, "name"], "as": "key"},
            ["info"],
        ]
        self.assertEqual(self.call(ops)["result"], {"n": 1, "bytes": "2a000000", "key": "answer.n"})
        n = self.call([["read", 0, 3]])["result"]
        self.assertEqual(n, {"offset": 0, "hex": "b82a00", "next": 3})
        self.assertEqual(self.call([["read", n["next"]]])["result"]["hex"], "0000c3")
        self.assertIn("result", json.dumps(self.call([["find", "result"]])["result"]))
        self.assertEqual(self.call([["spec"]])["result"]["ranges"], 3)
        self.assertEqual(self.call([["spec", "ranges", 0, 1]])["result"]["next"], 1)
        self.assertEqual(self.call([["get", "result"]])["result"]["links"], ["answer", "answer.n"])

    def test_preferred_address_and_single_abi(self):
        self.save()
        for address in ("0x1001", 4097, "4097"):
            located = self.call([{"call": "at", "kw": {"address": address, "size": 1}}])["result"]
            self.assertEqual(located["hex"], "2a")
            self.assertEqual(located["offset"], 1)
            self.assertEqual(located["address"], 4097)
            rows = self.api.call("search", {"file": NAME, "address": address})
            self.assertEqual(rows["result"]["total"], 2)
        for kwargs in (
            {"address": 0},
            {"address": "0x1006"},
            {"address": True},
            {"address": "0x1000", "offset": 0},
            {"address": []},
        ):
            with self.assertRaises(ValueError):
                self.call([{"call": "at", "kw": kwargs}])
        found = self.api.call("execute", {"ops": [["abi", "linux-x86_64"]]})
        self.assertEqual(found["result"]["result"], "rax")
        with self.assertRaises(ValueError):
            self.call([["new", X86, {**SPEC, "origin": "fe" * 32}]], file="Other.swt")
        big = 2**63 + 4096
        self.call([["new", X86, {**SPEC, "load_address": big}]], file="High.swt", commit="new")
        located = self.call([{"call": "at", "kw": {"address": hex(big)}}], file="High.swt")
        self.assertEqual(located["result"]["address"], str(big))
        self.assertEqual(located["result"]["offset"], 0)

    def test_high_degree_map_pages_and_consumer_lookup(self):
        names = [f"word{i}." + "a" * 175 for i in range(120)]
        rows = [
            {
                "name": n,
                "kind": "data",
                "offset": 0,
                "size": 4,
                "note": "n" * 600,
                "links": ["answer"],
            }
            for n in names
        ]
        feature = {"name": "high", "kind": "feature", "links": names}
        spec = {
            **SPEC,
            "ranges": [*SPEC["ranges"], feature, *rows],
            "checks": [{"name": "check.example", "links": ["high"], "stdout_sha256": sha(b"42")}],
        }
        self.call([["new", X86, spec]], commit="new")
        out = self.call([["get", "high"]])["result"]
        self.assertEqual(out["link_count"], 120)
        self.assertEqual(out["links_next"], 12)
        self.assertEqual(
            self.call([["links", "high", "checks"]])["result"]["items"], ["check.example"]
        )
        self.assertEqual(self.call([["links", "answer", "in"]])["result"]["total"], 121)
        self.assertEqual(self.call([["get", "check.example"]])["result"]["links"], ["high"])
        cursor, actual = 0, []
        while cursor is not None:
            data = self.call([["links", "high", "out", cursor, 64]])["result"]
            cursor = data["next"]
            actual.extend(data["items"])
        self.assertEqual(actual, names)
        context = self.call(
            [{"call": "context", "args": ["answer"], "kw": {"depth": 1, "limit": 64}}]
        )["result"]
        self.assertGreater(context["total"], len(context["ranges"]))
        self.assertEqual(context["next"], len(context["ranges"]))
        self.assertEqual(context["ranges"][0]["used_by_next"], 12)
        self.assertLessEqual(len(json.dumps(context, separators=(",", ":"))), mcp.MAX_RESULT)

    def test_map_only_then_batched_edits(self):
        digest = self.save()
        note = {"name": "visible", "kind": "feature", "links": ["result"], "note": "User view"}
        fields = {
            "dependencies": ["output protocol v1"],
            "checks": [{"name": "check.output", "links": ["visible"], "stdout_sha256": sha(b"42")}],
        }
        ops = [["map", [note], [], fields], ["diff"]]
        result = self.call(ops, commit=digest)
        self.assertEqual(result["result"]["changed_bytes"], 0)
        self.assertEqual(set(result["result"]["fields"]), {"ranges", "dependencies", "checks"})
        self.assertNotEqual(digest, result["artifact"])
        self.assertEqual(self.binary.read_bytes().hex(), X86)
        self.assertEqual(
            self.call([["spec", "dependencies"]])["result"]["items"], fields["dependencies"]
        )
        self.assertEqual(self.call(VERIFY)["result"]["checks"], 1)
        batch = PATCH + [
            ["edit", [{"offset": 4, "expect": "00", "hex": "01"}]],
            ["map", [], ["visible"], {"checks": []}],
            ["diff", 0, 1],
        ]
        with patch.object(pair, "edit", wraps=pair.edit) as edit:
            result = self.call(batch, commit=result["artifact"])
            self.assertEqual(edit.call_count, 1)
        self.assertEqual(result["result"]["changed_bytes"], 2)
        self.assertEqual(result["result"]["next"], 1)
        self.assertEqual(self.binary.read_bytes().hex(), "b82b000001c3")

    def test_failed_input_or_late_error_never_publishes(self):
        digest = self.save()
        for ops in (
            [["patch", 1, "00", "2b"]],
            [["patch", -1, "c3", "2b"]],
            [["patch", 6, "c3", "2b"]],
            [["patch", True, "2a", "2b"]],
            [["patch", 1, "", ""]],
            [["patch", 1, "2a", "0102"]],
            [["patch", 1, "2a ", "2b "]],
            [["patch", 1, "2a", "zz"]],
            [["edit", [{"offset": 1, "expect": "2a", "hex": "2b", "op": "ret"}]]],
            PATCH + PATCH,
            PATCH + [["unknown"]],
            PATCH + [["read", 0, 4097]],
            PATCH + [["map", [], ["answer"]]],
            PATCH + [{"call": "info", "pick": ["absent"]}],
            PATCH + [["map", [], [], {"target": "linux-arm64"}]],
            [{"call": "read", "args": [1, 1], "as": "r"}, ["patch", 1, {"$": ["r", "hex"]}, "2b"]],
            [{"call": "read", "args": [1, 1], "as": "r"}, ["patch", 1, "2a", {"$": ["r", "hex"]}]],
            [{"call": "read", "as": "r"}, {"call": "read", "as": "r"}],
            [{"call": "get", "kw": {"name": {"$": ["missing"]}}}],
            [["info"]] * 513,
        ):
            with self.subTest(ops=ops[:2]), self.assertRaises(ValueError):
                self.call(ops, commit=digest)
            self.assertEqual(self.binary.read_bytes().hex(), X86)
            self.assertEqual(sha(self.path.read_bytes()), digest)
        self.assertEqual(set(self.root.iterdir()), {self.path, self.binary})

    def test_failed_output_budget_and_cancelled_publication(self):
        raw = "00" * 8192
        digest = self.call([["new", raw, OTHER]], commit="new")["artifact"]
        change = [["patch", 0, "00", "01"]]
        too_large = [{"call": "read", "args": [0, 4096], "as": n} for n in ("a", "b")]
        with self.assertRaisesRegex(ValueError, "large|too much"):
            self.call(change + too_large, commit=digest)
        original = pair.publish

        def cancelled(*args, **kw):
            with patch.object(mcp_stdio, "cancelled", return_value=True):
                return original(*args, **kw)

        with (
            patch.object(pair, "publish", side_effect=cancelled),
            self.assertRaisesRegex(ValueError, "cancel"),
        ):
            self.call(change, commit=digest)
        self.assertEqual(pair.load(self.path).code.hex(), raw)
        self.assertEqual(sha(self.path.read_bytes()), digest)

    def test_stage_upload_lifecycle_and_retry(self):
        first = self.call([["begin", SPEC], ["append", X86[:4]]], stage=True)
        self.assertEqual(first["result"]["upload_bytes"], 2)
        self.assertFalse(list(self.root.iterdir()))
        token = first["draft"]
        for opts in ({"file": "Other.swt", "draft": token}, {"draft": token, "commit": "new"}):
            with self.assertRaises(ValueError):
                self.call([["info"]], **opts)
        with self.assertRaises(ValueError):
            self.call([["append", "ff"], ["unknown"]], draft=token)
        second = self.call([["append", X86[4:]], ["finish"], ["diff"]], draft=token)
        self.assertEqual(second["result"]["changed_bytes"], 6)
        self.assertNotEqual(token, second["draft"])
        with self.assertRaises(ValueError):
            self.call([["info"]], draft=token)
        self.assertFalse(list(self.root.iterdir()))
        saved = self.call(VERIFY, draft=second["draft"], commit="new")
        self.assertEqual(saved["artifact"], second["preview"])
        self.assertEqual(self.binary.read_bytes().hex(), X86)
        self.assertFalse(self.api.drafts)
        draft = self.call(PATCH, stage=True)["draft"]
        with self.assertRaises(ValueError):
            self.call([["patch", 1, "2a", "2c"]], draft=draft, commit=saved["artifact"])
        self.assertEqual(self.call([["discard"]], draft=draft)["status"], "discarded")
        self.assertFalse(self.api.drafts)
        self.assertEqual(self.binary.read_bytes().hex(), X86)

    def test_large_staged_upload_and_bounds(self):
        chunk = "01" * (100 << 10)
        state = self.call([["begin", OTHER], ["append", chunk]], stage=True)
        for _ in range(2):
            state = self.call([["append", chunk]], draft=state["draft"])
        self.call([["finish"]], draft=state["draft"], commit="new")
        self.assertEqual(pair.load(self.path).code.hex(), chunk * 3)
        with self.assertRaises(ValueError):
            self.call([["new", chunk * 2, OTHER]], file="Other.swt", commit="new")
        for i in range(pair_workspace.MAX_DRAFTS):
            self.call([["begin", OTHER]], file=f"D{i}.swt", stage=True)
        with self.assertRaisesRegex(ValueError, "storage"):
            self.call([["begin", OTHER]], file="extra.swt", stage=True)
        token = next(iter(self.api.drafts))
        old = self.api.drafts[token]
        self.api.drafts[token] = dataclasses.replace(old, expires=0)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.call([["info"]], file=old.file, draft=token)
        self.call([["begin", OTHER]], file="extra.swt", stage=True)
        self.api.close()
        self.assertFalse(self.api.drafts)

    def test_staged_edit_checks_original_on_every_call(self):
        digest = self.save()
        staged = self.call(PATCH, stage=True)
        self.call([["patch", 1, "2a", "2c"]], commit=digest)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.call(VERIFY, draft=staged["draft"])
        self.assertEqual(self.binary.read_bytes().hex(), "b82c000000c3")

    def test_source_pinned_port_and_provenance(self):
        digest = self.save()
        plan = self.call([["plan", "aarch64"]])["result"]
        self.assertTrue(plan["binary_required"])
        self.assertFalse(plan["compiler"])
        self.assertEqual(plan["project"], SPEC["project"])
        for src, sha256, code in (
            (NAME, "0" * 64, ARM),
            ("../Answer.swt", digest, ARM),
            (NAME, digest, X86),
        ):
            with self.assertRaises(ValueError):
                self.call([["port", src, sha256, code, PORT_SPEC]], file="Bad.swt", commit="new")
        dest = "Arm.swt"
        request = [["port", NAME, digest, ARM, PORT_SPEC]]
        staged = self.call(request, file=dest, stage=True)
        result = self.call(VERIFY, file=dest, draft=staged["draft"], commit="new")
        self.assertEqual(result["origin"], digest)
        p = pair.load(self.root / dest)
        self.assertEqual(p.spec["project"], SPEC["project"])
        self.assertEqual(p.spec["origin"], digest)
        self.assertEqual(p.code.hex(), ARM)
        self.assertEqual(self.binary.read_bytes().hex(), X86)
        self.assertEqual(sha(self.path.read_bytes()), digest)
        other = self.call(
            [["begin", PORT_SPEC, NAME, digest], ["append", ARM]], file="Other.swt", stage=True
        )
        self.call(PATCH, commit=digest)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.call([["finish"]], file="Other.swt", draft=other["draft"], commit="new")
        self.assertFalse((self.root / "Other.swt").exists())

    def test_orphans_mismatched_map_and_unknown_files_fail_closed(self):
        self.save()
        raw = self.path.read_bytes()
        self.binary.unlink()
        with self.assertRaises(ValueError):
            self.call([["info"]])
        self.assertEqual(self.path.read_bytes(), raw)
        self.binary.write_bytes(bytes.fromhex("b82b000000c3"))
        with self.assertRaises(ValueError):
            self.call(VERIFY)
        self.path.write_bytes(b"SWT5:MODULES:v1!")
        with self.assertRaises(ValueError):
            self.call([["info"]])
        self.path.unlink()
        with self.assertRaises(ValueError):
            self.call(CREATE, commit="new")
        self.assertEqual(self.binary.read_bytes().hex(), "b82b000000c3")

    def test_workspace_guards(self):
        for bad in (
            "",
            "one",
            "../bad.swt",
            "/root.swt",
            "x/y.swt",
            "x\\y.swt",
            "x..y.swt",
            "NUL.swt",
            "LPT2.swt",
            "COM1.foo.swt",
            "x.swt.exe",
            "x.swt.swt",
            "x .swt",
            "x:s.swt",
            "file\x00.swt",
            ".hidden.swt",
            "a" * 140 + ".swt",
            {},
            None,
        ):
            with self.subTest(file=bad), self.assertRaises(ValueError):
                self.call(CREATE, file=bad, commit="new")
        self.assertFalse(list(self.root.iterdir()))
        self.save()
        alias = self.root / "Alias.swt"
        for path in (self.path, self.binary):
            os.link(path, alias)
            with self.assertRaises(ValueError):
                self.call(VERIFY)
            alias.unlink()
        if os.name == "posix":
            for path in (self.path, self.binary):
                path.rename(alias)
                path.symlink_to(alias)
                with self.assertRaises(ValueError):
                    self.call(VERIFY)
                path.unlink()
                alias.rename(path)
        # Replacing the selected directory must not retarget an open connection.
        with tempfile.TemporaryDirectory(dir=self.root) as td:
            root = Path(td) / "workspace"
            root.mkdir()
            with mcp.API(root, True) as api:
                root.rename(Path(td) / "previous")
                root.mkdir()
                with self.assertRaisesRegex(ValueError, "workspace"):
                    api.call("execute", {"file": NAME, "ops": CREATE, "commit": "new"})
                self.assertFalse(list(root.iterdir()))

    def test_revision_growth_shrink_and_fresh_map(self):
        digest = self.save()
        code = X86 + "31c0c3"
        extra = {"name": "answer.zero", "kind": "function", "offset": 6, "size": 3}
        spec = {"ranges": [*SPEC["ranges"], extra], "load_address": 4096}
        for bad in (
            ["new", code, {**SPEC, **spec}],
            ["revise", code, {}],
            ["revise", code, {**spec, "target": "aarch64"}],
            ["revise", code, {**spec, "project": "fe" * 16}],
            ["revise", code, {**spec, "kind": "console"}],
            ["revise", {"$": ["earlier"]}, spec],
        ):
            with self.assertRaises(ValueError):
                self.call([bad], commit=digest)
        ops = [["get", "answer"], ["revise", code, spec], ["get", "answer.zero"], ["diff"]]
        staged = self.call(ops, stage=True)
        self.assertEqual(staged["result"]["old_bytes"], 6)
        self.assertEqual(staged["result"]["new_bytes"], 9)
        self.assertEqual(staged["result"]["changed_bytes"], 3)
        self.assertEqual(
            staged["result"]["changes"], [{"offset": 6, "expect": "", "hex": "31c0c3"}]
        )
        self.assertEqual(self.binary.read_bytes().hex(), X86)
        saved = self.call(VERIFY, draft=staged["draft"], commit=digest)
        self.assertEqual(saved["artifact"], staged["preview"])
        self.assertEqual(pair.load(self.path).spec["project"], SPEC["project"])
        self.assertEqual(self.binary.read_bytes().hex(), code)
        smaller = self.call([["revise", X86, SPEC], ["diff"]], commit=saved["artifact"])
        self.assertEqual(
            smaller["result"]["changes"], [{"offset": 6, "expect": "31c0c3", "hex": ""}]
        )
        self.assertEqual(smaller["artifact"], digest)

    def test_incremental_whole_revision(self):
        digest = self.save()
        chunk = "90" * 100000
        spec = {"ranges": [{"name": "new.entry", "kind": "function", "offset": 0, "size": 200001}]}
        first = self.call([["begin", spec], ["append", chunk]], stage=True)
        second = self.call([["append", chunk], ["append", "c3"], ["finish"]], draft=first["draft"])
        self.assertEqual(second["result"]["native_bytes"], 200001)
        self.assertEqual(self.binary.read_bytes().hex(), X86)
        saved = self.call(VERIFY, draft=second["draft"], commit=digest)
        self.assertEqual(saved["artifact"], second["preview"])
        self.assertEqual(self.binary.read_bytes().hex(), chunk + chunk + "c3")

    def test_cli_direct_and_server_config_without_site_packages(self):
        def cli(*args, data=b"", success=True):
            result = subprocess.run(
                [sys.executable, "-EB", "-S", str(ROOT / "tears"), *args],
                cwd=self.root,
                input=data,
                check=False,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(result.returncode == 0, success, result.stderr)
            return json.loads(result.stdout if success else result.stderr)

        args = ["direct", "--root", str(self.root), "--file", NAME]
        discovery = cli("direct", "--search", "patch")
        self.assertEqual(discovery["matches"][0]["name"], "patch")
        data = json.dumps(CREATE).encode()
        self.assertEqual(cli(*args, data=data)["status"], "preview")
        self.assertIn("error", cli(*args, "--commit", "new", data=data, success=False))
        self.assertFalse(list(self.root.iterdir()))
        digest = cli(*args, "--write", "--commit", "new", data=data)["artifact"]
        changed = cli(*args, "--write", "--commit", digest, data=json.dumps(PATCH).encode())
        self.assertEqual(changed["status"], "saved")
        self.assertEqual(self.binary.read_bytes().hex(), "b82b000000c3")
        cfg = cli("mcp", "--root", str(self.root), "--config", "--write")["mcpServers"]["tears"]
        self.assertIn("--direct", cfg["args"])
        self.assertIn("--write", cfg["args"])
        self.assertIn(str(self.root), cfg["args"])
        request = {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "_meta": {
                    mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
                    mcp_stdio.PREFIX + "clientCapabilities": {},
                },
                "name": "execute",
                "arguments": {"file": NAME, "ops": [["read"]]},
            },
        }
        line = json.dumps(request).encode() + b"\n"
        reply = subprocess.check_output(
            [cfg["command"], *cfg["args"]], cwd=self.root, input=line, timeout=15
        )
        out = json.loads(json.loads(reply)["result"]["content"][0]["text"])
        self.assertEqual(out["result"]["hex"], "b82b000000c3")
        self.assertEqual(out["artifact"], changed["artifact"])

    def test_documented_batches_in_order(self):
        guide = next(p for p in (ROOT / "PAIR_MCP.md", ROOT / "MCP.md") if p.is_file())
        fences = re.findall(
            r"```json\n(.*?)\n```", guide.read_text(encoding="utf-8"), flags=re.DOTALL
        )
        token = digest = ""
        seen = []
        for example in fences:
            data = json.loads(
                example.replace("DRAFT_TOKEN", token)
                .replace("ORIGINAL_ARTIFACT", digest)
                .replace("SOURCE_ARTIFACT", digest)
            )
            if "ops" not in data:
                continue
            result = self.api.call("execute", data)
            if result["status"] == "saved":
                digest = result["artifact"]
            token = result.get("draft", "")
            op = data["ops"][0]
            seen.append(op[0] if type(op) is list else op["call"])
            if seen[-1] == "port":
                self.assertEqual(result["result"]["features"]["modified"], 1)
                self.assertEqual(result["result"]["checks"]["unchanged"], 1)
                self.call(VERIFY, file=data["file"], draft=token, commit="new")
                comparison = subprocess.check_output(
                    [
                        sys.executable,
                        "-EB",
                        "-S",
                        str(ROOT / "tears"),
                        "compare",
                        "Count.trs",
                        "CountArm.trs",
                        "--source",
                        digest,
                    ],
                    cwd=self.root,
                    timeout=15,
                )
                self.assertEqual(json.loads(comparison), result["result"])
            if seen[-1] == "revise":
                self.call(VERIFY, file=data["file"], draft=token, commit=digest)
        self.assertTrue({"new", "patch", "port", "revise"} <= set(seen))
        arm = pair.load(self.root / "CountArm.trs")
        desktop = pair.load(self.root / "Count.trs")
        self.assertEqual(arm.spec["origin"], digest)
        self.assertEqual(arm.code.hex(), "60058052c0035fd6")
        self.assertEqual(desktop.code.hex(), "b82a000000ffc0c3")
        for p in (arm, desktop):
            self.assertEqual(p.spec["checks"][0]["stdout_sha256"], sha(b"43\n"))

    def test_strict_direct_json_and_stdio(self):
        for data in (
            b'[{"call":"read","call":"info"}]',
            b"[NaN]",
            b"[1e700]",
            b'["\\ud800"]',
            b"\xff",
            b"[" * 5000,
            b" " * (direct.MAX_BATCH + 1),
        ):
            with self.assertRaises(ValueError):
                mcp.direct(self.root, NAME, "new", True, data=data)
        digest = mcp.direct(self.root, NAME, "new", True, data=json.dumps(CREATE).encode())[
            "artifact"
        ]
        meta = {
            mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
            mcp_stdio.PREFIX + "clientCapabilities": {},
        }
        calls = [
            ("tools/list", {}),
            ("tools/call", {"name": "search", "arguments": {"query": "patch"}}),
            (
                "tools/call",
                {"name": "execute", "arguments": {"file": NAME, "ops": PATCH, "commit": digest}},
            ),
            ("tools/call", {"name": "execute", "arguments": {"file": NAME, "ops": [["read"]]}}),
            ("tools/call", {"name": "execute", "arguments": {"file": NAME, "code": "exit()"}}),
        ]
        frames = [
            {"jsonrpc": "2.0", "id": i, "method": method, "params": {"_meta": meta, **params}}
            for i, (method, params) in enumerate(calls)
        ]
        reader = BytesIO(b"".join(json.dumps(f).encode() + b"\n" for f in frames))
        writer = BytesIO()
        mcp_stdio.serve(self.api, reader, writer)
        self.assertNotIn(str(self.root).encode(), writer.getvalue())
        records = [json.loads(line) for line in writer.getvalue().splitlines()]
        results = {r["id"]: r["result"] for r in records}
        self.assertEqual([t["name"] for t in results[0]["tools"]], ["search", "execute"])
        payload = [json.loads(results[i]["content"][0]["text"]) for i in range(1, 5)]
        self.assertEqual(payload[0]["matches"][0]["name"], "patch")
        self.assertEqual(payload[1]["status"], "saved")
        self.assertEqual(payload[2]["result"]["hex"], "b82b000000c3")
        self.assertTrue(results[4]["isError"])


if __name__ == "__main__":
    unittest.main()

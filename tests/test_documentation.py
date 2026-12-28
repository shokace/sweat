"""Exercise the documentation that ships in the source and managed kits."""

import hashlib
import json
import posixpath
import re
import shlex
import tempfile
import unittest
from pathlib import Path

from tearskit import VERSION, distribution as dist, mcp_stdio, pair_cli, pair_mcp


def read(name):
    return dist.relative(name).read_text(encoding="utf-8")


def examples(name):
    blocks = re.findall(r"```json\n(.*?)\n```", read(name), re.S)
    return [json.loads(block) for block in blocks]


class Documentation(unittest.TestCase):
    def test_links_in_each_distribution(self):
        """An existing checkout file may be absent after installation."""
        installed = [*dist.PYTHON, *dist.DATA, *dist.SKILL, *dist.DOCS, *dist.packs()[1]]
        source = [*installed, *dist.SOURCES, *dist.RESULTS]
        for files in (source, installed, dist.SKILL):
            for name in files:
                if not name.endswith(".md"):
                    continue
                for url in re.findall(r"\]\(([^)]+)\)", read(name)):
                    if url.startswith("https://"):
                        continue
                    path, _, anchor = url.partition("#")
                    base = posixpath.dirname(name)
                    target = posixpath.normpath(posixpath.join(base, path)) if path else name
                    with self.subTest(guide=name, link=url, inventory=len(files)):
                        if path.endswith("/"):
                            self.assertTrue(any(f.startswith(target + "/") for f in files))
                        else:
                            self.assertIn(target, files)
                        if anchor:
                            titles = re.findall(r"^#+ (.+)$", read(target), re.M)
                            slugs = [
                                re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                                for title in titles
                            ]
                            self.assertIn(anchor, slugs)

    def test_release_references(self):
        self.assertIn("tears " + VERSION + " (SWT6 executable + map)", read("README.md"))
        self.assertIn("install-" + VERSION + ".py", read("RELEASE.md"))
        for name in dist.DOCS:
            if name.endswith(".md"):
                for tag in re.findall(r"github\.com/shokace/tears/blob/v([^/]+)/", read(name)):
                    self.assertEqual(tag, VERSION, name)

    def test_command_examples(self):
        """Parse the documented commands without executing them."""
        parser = pair_cli.parser()
        for name in [*dist.DOCS, *dist.SKILL, "support/README.md"]:
            if not name.endswith(".md"):
                continue
            body = read(name)
            commands = re.findall(r"`tears ([a-z][^`\n]*)`", body)
            for block in re.findall(r"```sh\n(.*?)\n```", body, re.S):
                commands.extend(re.findall(r"(?:^| )tears ([a-z].*)", block, re.M))
            for command in commands:
                with self.subTest(guide=name, command=command):
                    args = ["1" if x == "N" else x for x in shlex.split(command)]
                    parser.parse_args(args)

    def test_recovery_and_copy_examples(self):
        """Follow the same copy example in both documents using inert fixture data."""
        source = b"-" * 512 + b"Hello"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            api = pair_mcp.API(root, write=True)
            try:
                (root / "Original").write_bytes(source)
                args = {"file": "Original.swt", "ops": [["recover", "Original"]]}
                preview = api.call("execute", args)
                self.assertTrue(preview["result"]["patch_copy"])
                args["ops"][0].append(preview["binary_sha256"])
                saved = api.call("execute", dict(args, commit=preview["preview"]))
                for doc in ("MCP.md", "skills/tears/references/pair_mcp.md"):
                    request, = re.findall(r'`(\{"file":"Edited\.swt","ops":\[\["patch_copy",.*?\})`', read(doc))
                    request = json.loads(request.replace("SOURCE_ARTIFACT", saved["artifact"]))
                    reply = api.call("execute", request)
                    self.assertEqual(reply["status"], "preview")
                    self.assertFalse(reply["result"]["executed"])
                    self.assertFalse((root / "Edited").exists())
                api.call("execute", dict(request, commit=reply["preview"]))
                self.assertEqual((root / "Edited").read_bytes(), source[:512] + b"World")
                self.assertEqual((root / "Original").read_bytes(), source)
            finally:
                api.close()

    def test_release_log_is_append_only(self):
        import web_release

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "releases.json"
            path.write_text('{"1.0.0":{}}')
            data = {"version": "1.0.1", "sha256": "a" * 64}
            note = web_release.recorded(path, data, b"installer", "Release", ["A verified change."])
            path.write_bytes(note)
            self.assertIsNone(web_release.recorded(path, data, b"installer"))
            for record, payload in ((data, b"different"), (dict(data, sha256="b" * 64), b"installer"),
                                    (dict(data, version="0.9.9"), b"installer")):
                with self.assertRaises(SystemExit):
                    web_release.recorded(path, record, payload, "Release", ["Change."])
            self.assertEqual(path.read_bytes(), note)

    def test_count_walkthroughs(self):
        """Review and save the exact drafts. Do not launch either target."""
        wire, create, save, inspect, change, update, plan, port, revise = examples("MCP.md")
        search = wire["params"]
        version = search["_meta"][mcp_stdio.PREFIX + "protocolVersion"]
        self.assertEqual(version, mcp_stdio.MODERN)
        skill = "skills/tears/references/pair_mcp.md"
        new, lookup, patch, address = examples(skill)
        first, second = re.findall(r'`(\{"file":"Count.swt","draft":.*?\})`', read(skill))
        for guide, requests in (
            ("MCP.md", (create, save, inspect, change, update)),
            (skill, (new, json.loads(first), lookup, patch, json.loads(second))),
        ):
            with self.subTest(guide=guide), tempfile.TemporaryDirectory() as tmp:
                with pair_mcp.API(Path(tmp).resolve(), write=True) as api:
                    methods = api.call(search["name"], search["arguments"])
                    self.assertTrue(methods["matches"])
                    start, publish, query, edit, commit = requests
                    preview = api.call("execute", start)
                    window = preview["result"].get("window", preview["result"])
                    self.assertEqual(window["hex"], "b82a000000c3")
                    saved = api.call("execute", dict(publish, draft=preview["draft"]))
                    self.assertEqual(saved["artifact"], preview["preview"])
                    self.assertFalse(saved["result"]["executed"])
                    old = api.call("execute", query)["result"]
                    self.assertEqual(old["pos"], 1)
                    self.assertEqual(old.get("before", old.get("bytes")), "2a000000")
                    self.assertEqual(old["checks"], ["prints"])
                    self.check_output(api, 42)

                    draft = api.call("execute", edit)
                    self.assertEqual(draft["result"]["changed_bytes"], 1)
                    self.assertEqual(draft["result"]["fields"], ["checks"])
                    approved = dict(commit, draft=draft["draft"], commit=saved["artifact"])
                    result = api.call("execute", approved)
                    self.assertEqual(result["artifact"], draft["preview"])
                    self.assertFalse(result["result"]["executed"])
                    self.check_output(api, 43)
                    after = api.call("execute", address)["result"]
                    self.assertEqual(after["addr"], window["address"] + 1)
                    self.assertEqual(after["bytes"], "2b000000")
                    if guide == "MCP.md":
                        action = api.call("execute", plan)["result"]["action"]
                        self.assertEqual(action, "author-port")
                        source = result["artifact"]
                        request = json.dumps(port).replace("SOURCE_ARTIFACT", source)
                        delta = api.call("execute", json.loads(request))["result"]
                        self.assertTrue(delta["same_project"])
                        self.assertTrue(delta["origin_matches_source"])
                        revision = api.call("execute", revise)["result"]
                        self.assertEqual(revision["new_bytes"], 8)

    def check_output(self, api, number):
        request = {"file": "Count.swt", "ops": [["get", "prints"]]}
        check = api.call("execute", request)["result"]
        self.assertEqual(check["exit"], 0)
        expected = hashlib.sha256(f"{number}\n".encode()).hexdigest()
        self.assertEqual(check["stdout_sha256"], expected)

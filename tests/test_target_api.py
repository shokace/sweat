"""Follow the same binary and pinned register map through CLI, direct and MCP."""

import hashlib
import json
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

from sweatkit import images, starters
from sweatkit.code_mode import API


MAP = b"""<device schemaVersion="1.3"><name>Example</name>
<cpu><name>CM3</name><endian>little</endian></cpu>
<addressUnitBits>8</addressUnitBits><width>32</width><size>32</size>
<access>read-write</access><peripherals><peripheral><name>PORT</name>
<baseAddress>0x40000000</baseAddress><registers>
<register><name>CONTROL</name><addressOffset>4</addressOffset>
<fields><field><name>READY</name><bitOffset>3</bitOffset><bitWidth>1</bitWidth></field></fields>
</register></registers></peripheral></peripherals></device>"""


class TargetAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.svd = self.root / "example input.svd"
        self.svd.write_bytes(MAP)
        self.path = self.root / "meter.swt"
        self.original = starters.starter("sensor").portable()
        self.path.write_bytes(self.original)

    def cli(self, *args, data=b""):
        return sp.check_output(
            [sys.executable, "-E", "-S", str(images.HOME / "sweat"), *args],
            input=data,
            cwd=self.root,
            timeout=30,
        )

    def test_platform_without_sdk_or_output(self):
        with API(self.root, direct_only=True) as api:
            names = [tool["name"] for tool in api.tools()]
            self.assertEqual(names, ["search", "execute"])
            found = api.call("execute", {"ops": [["platforms", "android"]]})["result"]
            self.assertIn("android-arm64", {item["name"] for item in found["platforms"]})
            profile = api.call("execute", {"ops": [["platform", "android-arm64"]]})["result"]
            self.assertEqual(profile["abi"], "AAPCS64")
            row = api.call("execute", {"file": self.path.name, "ops": [["fit", profile["name"]]]})
            self.assertTrue(row["result"]["fits"])
            blocked = api.call(
                "execute", {"file": self.path.name, "ops": [["fit", "esp-idf-xtensa"]]}
            )
            self.assertFalse(blocked["result"]["fits"])
            self.assertIn("CALL0", blocked["result"]["blockers"][0])
            self.assertEqual(self.path.read_bytes(), self.original)
        result = json.loads(self.cli("platform", "android-arm64", "--file", self.path.name))
        self.assertEqual(result["fit"], row["result"])
        self.assertEqual(set(self.root.iterdir()), {self.svd, self.path})
        exported = json.loads(
            self.cli("handoff", self.path.name, "--platform", "android-arm64", "--out", "demo")
        )
        self.assertTrue(exported["fits"])
        self.assertEqual((self.root / "demo" / "program.swt").read_bytes(), self.original)

    def test_pinned_input_lives_outside_the_guest(self):
        with API(self.root, direct_only=True) as api:
            with self.assertRaisesRegex(ValueError, "--svd"):
                api.call("execute", {"ops": [["svd", str(self.svd)]]})
        with API(self.root, direct_only=True, svd=self.svd) as api:
            self.svd.unlink()
            result = api.call(
                "execute",
                {
                    "ops": [
                        {"call": "svd", "kw": {"address": 0x40000004}, "as": "found"},
                        {
                            "call": "svd",
                            "kw": {"path": "PORT.CONTROL.READY", "value": 8},
                            "as": "bit",
                        },
                        {
                            "call": "register_plan",
                            "args": ["PORT.CONTROL", "port.control", 16],
                            "as": "plan",
                        },
                    ]
                },
            )["result"]
            plan = result["plan"]
            self.assertTrue(plan["ready"], plan)
            self.assertEqual(plan["source_sha256"], hashlib.sha256(MAP).hexdigest())
            self.assertEqual(plan["source_sha256"], result["found"]["map"]["sha256"])
            self.assertEqual(result["bit"]["value"], 1)
            self.assertEqual(plan["address"], 0x40000004)
            self.assertEqual(self.path.read_bytes(), self.original)
            with self.assertRaises(ValueError):
                api.call("execute", {"ops": [{"call": "svd", "kw": {"file": str(self.path)}}]})

    def test_evidence_and_native_candidate(self):
        body = (
            (images.HOME / "TARGETS.md")
            .read_text(encoding="utf-8")
            .split("~~~json")[1]
            .split("~~~")[0]
        )
        profile = json.loads(body)
        path = self.root / "profile.json"
        path.write_text(body, encoding="utf-8")
        with API(self.root, direct_only=True) as api:
            result = api.call("execute", {"ops": [["profile", profile]]})["result"]
            checked = api.call("execute", {"file": self.path.name, "ops": [["assess", profile]]})[
                "result"
            ]
            self.assertFalse(result["evidence_verified"])
            self.assertFalse(checked["physical_verified"])
            self.assertGreater(checked["image"]["text_bytes"], 0)
            self.assertEqual(json.loads(self.cli("assess", path.name)), result)
            self.assertEqual(
                json.loads(self.cli("assess", path.name, "--file", self.path.name)), checked
            )
            self.assertEqual(self.path.read_bytes(), self.original)
        path.write_text('{"schema":"A","schema":"B"}')
        with self.assertRaises(sp.CalledProcessError):
            self.cli("assess", path.name)

    def test_service_declarations_and_seed_bounds(self):
        with API(self.root, direct_only=True) as api:
            rows = [
                ["r", "module"],
                ["r.length", "field", 0, "u32"],
                ["r.inner", "field", 4, "u32"],
                ["r.event", "service", "os.library", "read", 9, "r.length", 16],
                ["r.initial", "seed", "r.length", "0000000000000000"],
                ["r.entry", "fn"],
                ["r.entry.end", "ret", "r0"],
            ]

            def preview(extra):
                ops = [
                    ["new", "blank", 32, "portable"],
                    ["edit", {"replace": True, "entry": "r.entry", "put": rows + extra}],
                    ["explain", "r.event"],
                ]
                return api.call("execute", {"ops": ops, "file": "service.swt"})["result"]

            self.assertEqual(preview([])["binding"]["service_key"], "os.library/read")
            for row in (
                ["r.fail", "service", "os.library", "copy", 9, "r.length", 16],
                ["r.fail", "service", "os.library", "read", 7, "r.inner", 8],
                ["r.fail", "service", "os.library", "copy", 0, "r.length", 0],
                ["r.fail", "seed", "r.inner", "ff"],
            ):
                with self.subTest(row=row), self.assertRaises(ValueError):
                    preview([row])
            self.assertFalse((self.root / "service.swt").exists())

    def test_mcp_direct_config_and_cli_agree(self):
        args = ["--root", str(self.root), "--svd", str(self.svd)]
        config = json.loads(self.cli("mcp", "--config", "--direct", *args))
        argv = config["mcpServers"]["sweat"]["args"]
        self.assertEqual(argv[argv.index("--svd") + 1], str(self.svd))
        ops = [{"call": "svd", "kw": {"path": "PORT.CONTROL", "value": 8}}]
        direct = json.loads(self.cli("direct", *args, data=json.dumps(ops).encode()))["result"]
        self.assertEqual(direct["fields"][0]["value"], 1)
        self.assertEqual(
            direct,
            json.loads(self.cli("svd", str(self.svd), "--path", "PORT.CONTROL", "--value", "8")),
        )

        def frame(method, identifier=None, **params):
            obj = {"jsonrpc": "2.0", "method": method, "params": params}
            if identifier is not None:
                obj["id"] = identifier
            return json.dumps(obj).encode() + b"\n"

        data = (
            frame(
                "initialize",
                1,
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo={"name": "test", "version": "1"},
            )
            + frame("notifications/initialized")
            + frame("tools/list", 2)
            + frame("tools/call", 3, name="execute", arguments={"ops": ops})
        )
        replies = [
            json.loads(line) for line in self.cli("mcp", "--direct", *args, data=data).splitlines()
        ]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], ["search", "execute"])
        self.assertEqual(json.loads(replies[2]["result"]["content"][0]["text"])["result"], direct)

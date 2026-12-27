"""MCP boundary, transaction semantics and actual controlled Monty plans."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import code_mode as cm
from sweatkit import mcp_catalog, mcp_env, model, modules, native, starters


class Boundary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        history = patch.dict(os.environ, SWEAT_HISTORY_DIR=str(self.root / "history"))
        history.start()
        self.addCleanup(history.stop)
        self.file = "sensor.swt"
        self.path = self.root / self.file
        self.raw = starters.starter("sensor").portable()
        self.path.write_bytes(self.raw)
        self.digest = cm.images.digest(self.raw)
        self.api = cm.API(self.root, True)
        self.addCleanup(self.api.close)

    def plan(self, code, **kw):
        return self.api.call("execute", dict(file=self.file, code=code, **kw))

    def test_selective_catalog_and_tool_shape(self):
        tools = self.api.tools()
        self.assertEqual(["search", "execute"], [t["name"] for t in tools])
        self.assertIn("commit", tools[1]["inputSchema"]["properties"])
        self.assertFalse(tools[1]["annotations"]["readOnlyHint"])
        with cm.API(self.root) as readonly:
            self.assertNotIn("commit", readonly.tools()[1]["inputSchema"]["properties"])
            with self.assertRaisesRegex(ValueError, "preview only"):
                readonly.call("execute", dict(code="sw.new()", file="new.swt", commit="new"))
        wire = json.dumps(tools)
        with patch.dict(modules.SIG, {"extra" + str(i): [] for i in range(5000)}):
            self.assertEqual(json.dumps(self.api.tools()), wire)
        catalog = mcp_catalog.catalog()
        self.assertEqual({r["name"] for r in catalog if r["kind"] == "SWT5"}, set(modules.OPS))
        self.assertEqual(
            {r["name"] for r in catalog if r["kind"] == "SWT4" and not r["name"].startswith("sw.")},
            set(model.OPS),
        )
        for query, want in (
            ("get set sim", {"sw.get", "sw.set", "sw.sim"}),
            ("SWT4 circle", {"circle"}),
            ("template sensor", {"sensor"}),
        ):
            result = self.api.call("search", dict(query=query))
            self.assertEqual({v["name"] for v in result["matches"]}, want)

    def test_listing_regular_files_without_sandbox(self):
        (self.root / "more.swt.exe").write_bytes(self.raw)
        (self.root / "ignored").write_text("private")
        r = cm.Request(self.api)
        self.assertEqual(r.files(), ["more.swt.exe", "sensor.swt"])
        self.assertEqual(r.files(query="SENSOR"), ["sensor.swt"])
        self.assertEqual(r.files(start=1, limit=1), ["sensor.swt"])

    def test_workspace_scope(self):
        for name in (
            "..",
            "../table.swt",
            "a/b.swt",
            r"c:\file.swt",
            "/tmp/test.swt",
            ".foo.swt",
            "a.swt\0.txt",
            "NUL.swt",
            "Lpt1 .abc.swt",
            "CON.swt.exe",
            "a.txt",
            "  x.swt",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.api.call("execute", dict(code="1", file=name))
        if os.name != "nt":
            (self.root / "link.swt").symlink_to(self.path)
            os.mkfifo(self.root / "pipe.swt")
            for name in ("link.swt", "pipe.swt"):
                with self.assertRaises(ValueError):
                    cm.Request(self.api).read(name)
        os.link(self.path, self.root / "hard.swt")
        with self.assertRaises(ValueError):
            cm.Request(self.api).read(self.file)
        self.assertEqual(cm.Request(self.api).files(), [])

    def test_replaced_directory(self):
        sub = self.root / "sub"
        sub.mkdir()
        with cm.API(sub) as api:
            sub.rename(self.root / "moved")
            sub.mkdir()
            with self.assertRaisesRegex(ValueError, "workspace was replaced"):
                cm.Request(api).read(self.file)

    def test_sanitization_and_artifact_gate(self):
        for value in (float("nan"), {1: 42}, [["x" * 100] * 100] * 100, 1 << 512):
            with self.assertRaises(ValueError):
                cm.clean(value, cm.MAX_RETURN)
        with self.assertRaisesRegex(ValueError, "stale artifact"):
            self.plan("sw.set('scale.gain',3)", commit="0" * 64)
        with self.assertRaisesRegex(ValueError, "stale artifact"):
            self.plan("sw.new()", commit="new")
        with self.assertRaises(ValueError):
            self.plan("ignored", commit=None)
        with self.assertRaises(ValueError):
            self.plan("x" * (cm.MAX_CODE + 1))
        self.assertEqual(self.path.read_bytes(), self.raw)


UPDATE = """sw.bits('scale.gain',0,1,1)
gain=sw.get('scale.gain')['args']['word']
for name in sw.find(op='case'):
    sample=sw.get(name)['args']['input']
    sw.put(name,'case',0,0,sample,int(sample,16)*gain,sample)
assert sw.sim(hex='012c')['value']==900
sw.test()
"""


@unittest.skipUnless(mcp_env.ready(), "optional Code Mode venv")
class Plans(unittest.TestCase):
    setUp = Boundary.setUp
    plan = Boundary.plan

    def test_programmatic_discovery_and_preview(self):
        result = self.api.call(
            "search",
            dict(
                code="[i['signature'] for i in catalog if i['kind']=='SWT5' and i['name']=='sum8']"
            ),
        )
        self.assertEqual(result["result"], ["sw.put(path, 'sum8', dst)"])
        with self.assertRaises(ValueError):
            self.api.call("search", dict(code="sw.files()"))
        out = self.plan(UPDATE + "sw.diff()")
        self.assertEqual(out["status"], "preview")
        self.assertEqual(out["artifact"], self.digest)
        self.assertEqual(out["result"]["records"], ["meter.reading", "scale.gain"])
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse((self.root / "history").exists())

    def test_one_commit_one_revision_and_stale_rejection(self):
        out = self.plan(UPDATE, commit=self.digest)
        self.assertEqual(out["status"], "saved")
        self.assertEqual(out["result"], dict(passed=2, scope="simulator"))
        c = native.extract(self.path.read_bytes())
        self.assertEqual(c.artifact, out["artifact"])
        self.assertEqual(c.revision, out["revision"])
        self.assertEqual(c.index.by["scale.gain"].args, (3,))
        self.assertEqual(len(native.timeline(self.path, c.p)), 2)
        with self.assertRaisesRegex(ValueError, "stale artifact"):
            self.plan(UPDATE, commit=self.digest)

    def test_conditional_edit_rollback(self):
        for code in (
            "assert False",
            "1/0",
            "sw.put('bad','ret','r0')",
            "'a'*20000",
            "sw.edit({'drop':['scale.gain']})",
            "sw.set('scale.gain',4)",
            "try:\n    sw.set('app.unknown', 0)\nexcept Exception:\n    pass\n1",
            "sw.put('scale.convert.bad','native','aarch64','00000000')",
            "float('nan')",
            "sw.publish()",
            "sw.link('../x.swt','scale')",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.plan(UPDATE + code, commit=self.digest)
            self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse((self.root / "history").exists())

    def test_cancellation_between_validation_and_publish(self):
        state = []
        original = native.stage

        def stage(*args, **kwargs):
            result = original(*args, **kwargs)
            state.append(True)
            return result

        with (
            patch.object(cm.mcp_stdio, "cancelled", side_effect=lambda: bool(state)),
            patch.object(native, "stage", stage),
        ):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                self.plan(UPDATE, commit=self.digest)
        self.assertTrue(state)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse((self.root / "history").exists())

    def test_blocked_access_time_memory_and_reset(self):
        self.plan("my_secret = 'x'")
        for expression in (
            "my_secret",
            "open('sensor.swt')",
            "import socket",
            "import os\nos.getenv('PATH')",
            "import subprocess",
            "sw.__dict__['publish']()",
            "while True: pass",
            "[1]*1000000000",
            "[sw.files() for i in range(513)]",
        ):
            with self.subTest(code=expression), self.assertRaises(ValueError):
                self.plan(expression)
        self.assertEqual(self.plan("print('test')\nsw.files()")["result"], ["sensor.swt"])
        self.assertEqual(self.plan("2**63")["result"], str(2**63))

    def test_full_workflow_device_and_link(self):
        result = self.api.call(
            "execute",
            dict(
                file="arm.swt",
                code="""
sw.adapt('sensor.swt','thumbv7m')
sw.test()
sw.machine('meter.decode','thumbv7m')""",
                commit="new",
            ),
        )
        arm = native.extract((self.root / "arm.swt").read_bytes())
        self.assertEqual(arm.target, "thumbv7m")
        self.assertEqual(arm.revision, native.extract(self.raw).revision)
        self.assertTrue(arm.image.data.hex().startswith(result["result"]["hex"]))
        linked = self.api.call(
            "execute",
            dict(
                file="combined.swt",
                code="""
sw.new(bits=32,target='portable')
sw.link('arm.swt','scale','gain')
sw.edit({'entry':'gain.convert'})
sw.sim(7)['value']""",
                commit="new",
            ),
        )
        self.assertEqual(linked["result"], 14)

    def test_watch_images_only_rebuilt_on_host(self):
        if not (native.NATIVE_PACKS / (self.api.hw["target"] + "-0")).exists():
            self.skipTest("local host pack")
        result = self.api.call(
            "execute",
            dict(file="ready.swt", code="sw.adapt('sensor.swt')\nsw.test()", commit="new"),
        )
        c = native.extract((self.root / "ready.swt").read_bytes())
        native.verified(c)
        out = self.api.call(
            "execute",
            dict(
                file="ready.swt",
                code=UPDATE + "sw.context('scale.gain')['records'][0]",
                commit=result["artifact"],
            ),
        )
        fresh = native.extract((self.root / "ready.swt").read_bytes())
        self.assertEqual(out["artifact"], fresh.artifact)
        self.assertEqual(out["result"]["used_by"], ["scale.convert.factor"])
        raw = bytearray(fresh.raw)
        raw[fresh.text_offset()] ^= 1
        (self.root / "ready.swt").write_bytes(raw)
        with self.assertRaises(ValueError):
            self.api.call(
                "execute",
                dict(
                    file="ready.swt",
                    commit=cm.images.digest(raw),
                    code="sw.put('meter.pad','const',0)",
                ),
            )
        self.assertEqual((self.root / "ready.swt").read_bytes(), raw)

    def test_graph_creation_with_visual_record(self):
        code = """sw.init('sky',320,200)
sw.set('sky',0x4488ee)
sw.edit({'put':[{'id':2,'op':'clear','inputs':[1]}],'output':2})
sw.test()"""
        r = self.api.call("execute", dict(file="night.swt", code=code, commit="new"))
        self.assertTrue(r["result"]["valid"])
        self.assertEqual(r["bytes"], 32768)
        nxt = self.api.call(
            "execute",
            dict(
                file="night.swt", code="sw.set('sky',0)\nsw.get(1)['value']", commit=r["artifact"]
            ),
        )
        self.assertEqual(nxt["result"], 0)

    def test_simulation_limits_and_asset_bits(self):
        with self.assertRaisesRegex(ValueError, "scan budget"):
            self.api.call(
                "execute",
                dict(
                    file="big.swt",
                    code="""
sw.new('sum',target='portable')
sw.edit({'drop':['data.check'],'put':[['data.end','field',8388607,'u8']]})
[sw.sim()['value'] for i in range(5)]""",
                ),
            )
        out = self.plan("""sw.put('meter.web','asset','/','text/plain','00'*16)
sw.bits('meter.web',7,64,2**64-1)
sw.chunk('meter.web')['hex']""")
        self.assertEqual(out["result"], ((2**64 - 1) << 7).to_bytes(16, "little").hex())
        self.assertEqual(self.path.read_bytes(), self.raw)

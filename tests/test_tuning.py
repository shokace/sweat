"""Project calibration must never affect unrelated programs or invent a new revision."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sweatkit import hardware, native, runtime, tuning
from sweatkit.modules import MAX_SPAN, Index
from sweatkit.starters import starter

HW = hardware.probe()
TARGET = HW["target"]


class ProjectTuning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / ("sum.swt.exe" if os.name == "nt" else "sum.swt")
        for change in (
            patch.object(tuning, "CACHE", self.root / "tuning"),
            patch.dict(
                os.environ, SWEAT_HISTORY_DIR=str(self.root / "history"), SWEAT_HISTORY="on"
            ),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.p = starter("sum")

    def initial(self):
        native.publish(self.path, self.p, TARGET, HW, variant=0)
        return native.extract(self.path.read_bytes())

    def args(self, c):
        return SimpleNamespace(
            base=c.revision, artifact=c.artifact, file=self.path, watch=None, sample_bytes=1024
        )

    def test_scoped_cache_and_limits(self):
        unrelated = starter("sum")
        alternative = tuning.available(HW)[-1]
        key = tuning.cache_path(HW, self.p.project).name
        value = dict(selected=alternative, cache=key, time=time.time())
        tuning.remember(value, HW, self.p.project)
        self.assertEqual(native.selection(Index(self.p), TARGET, HW), alternative)
        self.assertEqual(native.selection(Index(unrelated), TARGET, HW), 0)
        self.assertIsNone(tuning.cached(HW))
        with self.assertRaisesRegex(ValueError, "target changed"):
            tuning.remember(value, HW, unrelated.project)
        for n in (False, 0, -1, MAX_SPAN + 1):
            with self.assertRaisesRegex(ValueError, "sample size"):
                tuning.measure(HW, 3, sample_bytes=n)
        self.assertEqual(tuning.cached(HW, self.p.project), value)

    def test_host_workload_and_revision(self):
        c = self.initial()
        response = tuning.optimize(self.args(c), c, HW)
        report = response["calibration"]
        self.assertEqual(report["bytes_per_call"], 1024)
        self.assertEqual(report["sum"], 130560)
        self.assertEqual(report["calls"], 2 << 20)
        self.assertEqual(report["applies_to"], "project")
        self.assertEqual(report["previous"], 0)
        self.assertEqual(tuning.cached(HW, c.p.project), report)
        self.assertIsNone(tuning.cached(HW))
        edited = native.extract(self.path.read_bytes())
        self.assertEqual(edited.revision, c.revision)
        self.assertEqual(edited.image.variant, report["selected"])
        self.assertEqual(runtime.local_variant(edited, HW), report["selected"])
        self.assertEqual(len(native.timeline(self.path, c.p)), 1)

    def test_concurrent_edit_discards_calibration(self):
        c = self.initial()

        def edit(*args, **kwargs):
            self.path.write_bytes(b"new")
            return dict(selected=0)

        with patch.object(tuning, "measure", side_effect=edit):
            with self.assertRaisesRegex(ValueError, "file changed"):
                tuning.optimize(self.args(c), c, HW)
        self.assertEqual(self.path.read_bytes(), b"new")
        self.assertIsNone(tuning.cached(HW, self.p.project))

    @unittest.skipUnless(len(tuning.available(HW)) > 1, "needs multiple runnable variants")
    def test_live_variant_only_replacement(self):
        c = self.initial()
        selected = tuning.available(HW)[-1]
        with runtime.Live(self.path, HW) as live:
            self.assertEqual(live.worker.variant, 0)
            self.assertEqual(live.send(0, 0, b"ABC")[0], 198)
            native.publish(self.path, c.p, TARGET, HW, old=c, variant=selected)
            self.assertEqual(live.send(0, 0, b"ABC")[0], 198)
            self.assertEqual(live.current.revision, c.revision)
            self.assertEqual(live.swaps, 1)
            self.assertEqual(live.worker.variant, selected)

    def test_incompatible_variant_uses_local_hardware(self):
        variant = 1 if TARGET.endswith("-arm64") else 2
        raw = native.assemble(Index(self.p), TARGET, variant)[0]
        self.assertIsNone(runtime.local_variant(native.extract(raw), dict(HW, features=[])))
        self.assertIsNone(runtime.local_variant(native.extract(self.p.portable()), HW))


if __name__ == "__main__":
    unittest.main()

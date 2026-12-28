"""Portable requirements, in-place checks, candidate identity and benchmark evidence."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import pair, pair_cli, pair_live, pair_mcp, pair_profile as profile
from tearskit import pair_format as fmt, pair_tune

HOST = dict(
    target="linux-x86_64",
    features=["avx2", "fma"],
    processor="Example",
    cpu_details={"stepping": 1},
    gpus=[dict(name="Example", backend="vulkan")],
    ram_bytes=8192,
    logical_cpus=8,
    os_version="6",
)
RULES = dict(min_ram_bytes=8192, min_cpus=8, features=["fma", "avx2"], gpu="vulkan")


def fixture():
    return pair.example(HOST["target"])


def artifact(p):
    return dict(
        binary_sha256=fmt.sha(p.binary),
        artifact=p.artifact,
        median_ns=1000,
        mad_ns=15,
        wins=3,
    )


def measurement(p):
    report = dict(
        results=[artifact(p), artifact(pair.variant(p))],
        target=HOST["target"],
        rounds=9,
        selected=0,
    )
    return profile.attach(p, report, HOST)


def winning_challenger(p):
    origin = fmt.sha(b"synthetic baseline map")
    q = pair.create(p.binary, dict(p.spec, origin=origin, requires=RULES))
    report = pair_tune._decision(
        [[1000] * 9, [850] * 9],
        [fmt.sha(b"synthetic baseline binary"), fmt.sha(q.binary)],
    )
    report["results"][0]["artifact"] = origin
    report["results"][1]["artifact"] = q.artifact
    report.update(
        target=HOST["target"],
        project=q.spec["project"],
        kind=q.spec["kind"],
        cases=len(q.spec["checks"]),
        class_id=profile.classes(HOST)["class_id"],
    )
    return q, report


class Requirements(unittest.TestCase):
    def test_stable_group_not_a_machine_id(self):
        ref = profile.classes(HOST)
        self.assertFalse(ref["physical_unit_verified"])
        self.assertTrue(ref["recommend_remeasure"])
        volatile = dict(
            HOST,
            features=["fma", "avx2"],
            available_estimate_bytes=12,
            serial="never",
            gpus=[dict(HOST["gpus"][0], in_use_by_probe_bytes=2324)],
        )
        self.assertEqual(ref, profile.classes(volatile))
        other = profile.classes(dict(HOST, cpu_details={"stepping": 2}))
        self.assertNotEqual(ref["cpu_class"], other["cpu_class"])
        self.assertNotEqual(ref["class_id"], other["class_id"])
        self.assertNotEqual(
            ref["class_id"], profile.classes(dict(HOST, ram_bytes=4096))["class_id"]
        )

    def test_bind_and_check_requirements(self):
        p = fixture()
        self.assertEqual(pair.create(p.binary, p.spec).sidecar, p.sidecar)
        q = pair.edit(p, [], dict(p.spec, requires=RULES))
        self.assertEqual(q.binary, p.binary)
        self.assertNotEqual(p.sidecar, q.sidecar)
        self.assertEqual(q.spec["requires"]["features"], ["avx2", "fma"])
        self.assertTrue(profile.eligibility(q, HOST)["allowed"])
        for field in ("target", "features", "gpus", "ram_bytes", "logical_cpus"):
            incomplete = dict(HOST)
            del incomplete[field]
            self.assertFalse(profile.eligibility(q, incomplete)["allowed"])
        incomplete = dict(HOST, features=["fma"])
        plan = pair.plan(q, hw=incomplete)
        self.assertEqual(plan["action"], "review-requirements")
        self.assertEqual(plan["local_eligibility"]["missing_features"], ["avx2"])
        self.assertIsNone(pair.plan(q, "windows-arm64")["local_eligibility"])
        exclusion = dict(
            exclude_cpu=[profile.classes(HOST)["cpu_class"]],
            note="Observed failure on fixture set 01",
        )
        candidate = pair.edit(q, [], dict(q.spec, requires=exclusion))
        self.assertFalse(profile.eligibility(candidate, HOST)["allowed"])

    def test_reject_ambiguous_requirements(self):
        for req in (
            None,
            {"unknown": True},
            {"gpu": ""},
            {"features": ["a", "a"]},
            {"features": ["A"]},
            {"features": []},
            {"features": ["a"] * 65},
            {"exclude_cpu": ["f" * 64]},
            {"exclude_cpu": ["invalid"], "note": "test"},
            {"min_ram_bytes": 1 << 65},
            {"min_cpus": True},
            {"min_cpus": 0},
            {"note": "\n"},
        ):
            with self.subTest(req=req), self.assertRaises(ValueError):
                profile.requirements(req)

    def test_calibration_only_for_measured_bytes(self):
        p = fixture()
        q = measurement(p)
        self.assertEqual(q.binary, p.binary)
        self.assertEqual(q.spec["origin"], p.artifact)
        self.assertTrue(profile.eligibility(q, HOST)["previous_class_match"])
        self.assertFalse(
            profile.eligibility(q, dict(HOST, os_version="7"))["previous_class_match"]
        )
        self.assertEqual(pair.edit(q, []).artifact, q.artifact)
        self.assertNotIn("calibration", pair.variant(q).spec)
        self.assertNotIn(
            "calibration", pair.edit(q, [], dict(q.spec, dependencies=["changed"])).spec
        )
        self.assertNotIn(
            "calibration", pair.edit(q, [dict(offset=266, expect="01", hex="29")]).spec
        )
        with self.assertRaises(ValueError):
            pair.create(p.binary, q.spec)
        with self.assertRaises(ValueError):
            pair.edit(
                q,
                [],
                dict(q.spec, calibration=dict(q.spec["calibration"], median_ns=12)),
            )
        invalid = bytearray(q.sidecar)
        invalid[-profile.CALIB.size + 32] ^= 1
        invalid[16:48] = hashlib.sha256(invalid[48:]).digest()
        with self.assertRaisesRegex(ValueError, "different bytes"):
            pair.parse(q.binary, bytes(invalid))

    def test_identical_binary_cannot_win(self):
        p = fixture()
        q = pair.variant(p)
        results = [dict(artifact(p), wins=0), dict(artifact(q), median_ns=850, wins=9)]
        report = dict(results=results, target=HOST["target"], rounds=9, selected=1)
        with self.assertRaisesRegex(ValueError, "identical binary"):
            profile.attach(q, report, HOST)
        kept = profile.attach(p, dict(report, selected=0), HOST)
        self.assertEqual(kept.spec["calibration"]["selected"], 0)

    def test_selected_measurement_provenance(self):
        q, report = winning_challenger(fixture())
        for key, value in (
            ("selected", len(report["results"])),
            ("project", "f" * 32),
            ("kind", "console"),
            ("cases", report["cases"] + 1),
            ("class_id", "f" * 64),
            ("decisive", False),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                profile.attach(q, dict(report, **{key: value}), HOST)
        baseline, row = report["results"]
        for invalid, error in (
            (dict(baseline, artifact="f" * 64), "origin"),
            (dict(baseline, binary_sha256="bad"), "baseline digest"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                profile.attach(q, dict(report, results=[invalid, row]), HOST)

    def test_selected_measurement_and_truncation(self):
        p = fixture()
        q, report = winning_challenger(p)
        selected = profile.attach(q, report, HOST)
        self.assertEqual(selected.binary, q.binary)
        self.assertEqual(selected.spec["origin"], q.spec["origin"])
        self.assertEqual(selected.spec["calibration"]["median_ns"], 850)
        self.assertEqual(selected.spec["requires"], q.spec["requires"])
        with self.assertRaises(ValueError):
            profile.attach(p, report, HOST)
        for end in (-1, -8, -profile.CALIB.size, -profile.CALIB.size - 1):
            raw = selected.sidecar[:end]
            with self.assertRaises(ValueError):
                fmt.decode(raw[:16] + hashlib.sha256(raw[48:]).digest() + raw[48:])


class Control(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.original = self.root / "Base.swt"
        self.other = self.root / "Variant.swt"
        self.spare = self.root / "Chosen.swt"
        self.base = pair.example(pair.probe()["target"])
        pair.publish(self.original, self.base, "new")

    def cli(self, *args):
        return pair_cli.execute(pair_cli.parser().parse_args(list(map(str, args))))

    def test_only_reviewed_capable_hardware_before_execution(self):
        p = self.base
        q = pair.edit(
            p, [], dict(p.spec, requires={"features": ["unknown-feature-name"]})
        )
        pair.publish(self.original, q, p.artifact)
        with patch.object(pair_live, "_snapshot") as launch:
            with self.assertRaisesRegex(ValueError, "ineligible"):
                self.cli("test", self.original, "--trust", q.artifact)
            launch.assert_not_called()

    def test_variant_and_real_tune(self):
        base = self.base.artifact
        with self.assertRaises(ValueError):
            self.cli("variant", self.original, self.other, "--source", "0" * 64)
        candidate = self.cli("variant", self.original, self.other, "--source", base)
        self.assertEqual(candidate["origin"], base)
        self.assertEqual(candidate["binary_sha256"], fmt.sha(self.base.binary))
        args = (
            "tune",
            self.original,
            self.other,
            "--trust",
            base,
            "--trust",
            candidate["artifact"],
            "--rounds",
            5,
            "--save",
            self.spare,
        )
        result = self.cli(*args)
        self.assertFalse(result["decisive"])
        self.assertEqual(result["selected"], 0)
        self.assertEqual(result["saved"]["calibration"]["class_id"], result["class_id"])
        self.assertEqual(pair.load(self.spare).binary, self.base.binary)
        self.assertEqual(pair.load(self.original), self.base)
        self.assertEqual(pair.load(self.other).artifact, candidate["artifact"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.cli(*args)

    def test_mcp_variant_select_and_source_guard(self):
        with pair_mcp.API(self.root, True) as api:
            request = dict(
                file=self.other.name,
                stage=True,
                ops=[
                    ["variant", self.original.name, self.base.artifact],
                    {"call": "map", "kw": {"fields": {"requires": {"min_cpus": 1}}}},
                    {
                        "call": "select",
                        "kw": {"where": {"prefix": "math.combine"}, "fields": ["name"]},
                    },
                ],
            )
            result = api.call("execute", request)
            self.assertEqual(result["result"]["items"], [{"name": "math.combine"}])
            self.assertFalse(self.other.exists())
            commit = dict(
                file=self.other.name,
                draft=result["draft"],
                commit="new",
                ops=[["verify"]],
            )
            with patch.object(pair_live, "_origin", side_effect=ValueError("marked")):
                with self.assertRaisesRegex(ValueError, "marked"):
                    api.call("execute", commit)
            self.assertFalse(self.other.exists())
            saved = api.call("execute", commit)
            self.assertEqual(saved["origin"], self.base.artifact)
            self.assertEqual(pair.load(self.other).spec["requires"], {"min_cpus": 1})
            self.assertEqual(len(api.tools()), 2)

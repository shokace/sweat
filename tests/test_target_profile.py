"""Data-only target audits, including a pinned Pico 2 SDK example."""

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import cli, modules, platforms, register_maps, starters
from sweatkit import target_profile as tp
from sweatkit.code_mode import API, MAX_RETURN, clean


def claim(fact, value):
    return {"fact": fact, "value": value, "source": "sheet", "section": "Table 2"}


def profile(**changes):
    values = {
        "abi": "RISC-V ILP32 soft-float",
        "format": "elf",
        "arch": "rv32im",
        "endian": "little",
        "cpu": "RV32IM",
        "text_base": "0x10000000",
        "text_bytes": 4096,
        "data_base": "0x20000000",
        "data_bytes": 4096,
    }
    return {
        "id": "test",
        "device": "Example rev 1",
        "platform": "rv32im",
        "schema": tp.SCHEMA,
        "sources": [
            {"id": "sheet", "url": "https://docs.example.org/manual/1.0.pdf", "sha256": "c" * 64}
        ],
        "claims": [claim(k, v) for k, v in values.items()],
        **changes,
    }


def program(rows):
    return modules.Index(
        modules.Program.new(
            32,
            "m.run",
            [
                ["m", "module"],
                ["m.run", "fn"],
                *rows,
                ["m.run.done", "ret", "r0"],
            ],
        )
    )


class TargetProfiles(unittest.TestCase):
    def setUp(self):
        self.index = modules.Index(starters.starter("sensor"))

    def test_in_memory_object_snapshot_and_no_authority(self):
        data = profile()
        unchanged = copy.deepcopy(data)
        route = platforms.fit(self.index, "rv32im")
        with (
            patch("builtins.open", side_effect=AssertionError),
            patch("os.open", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch("subprocess.run", side_effect=AssertionError),
        ):
            summary = tp.inspect(data)
            report = tp.assess(self.index, data)
        self.assertEqual(summary["status"], "described")
        self.assertIsNone(summary["image"])
        self.assertEqual(report["status"], "candidate")
        self.assertEqual(report["image"]["object"], route["files"][route["object"]])
        self.assertEqual(report["image"]["text_bytes"], route["map"]["text_bytes"])
        self.assertEqual(report["image"]["revision"], self.index.p.revision())
        self.assertEqual(report["memory"]["windows"]["data"]["required"], 2)
        for key in ("evidence_verified", "sdk_verified", "physical_verified"):
            self.assertFalse(report[key])
        self.assertEqual(data, unchanged)
        self.assertEqual(report, json.loads(json.dumps(report)))
        data["claims"][0]["section"] = "page 23"
        self.assertNotEqual(tp.inspect(data)["profile_sha256"], report["profile_sha256"])

    def test_pico2_document_example_and_local_digests(self):
        path = Path(__file__).resolve().parents[1] / "TARGETS.md"
        data = json.loads(path.read_text().split("~~~json\n", 1)[1].split("\n~~~", 1)[0])
        report = tp.assess(self.index, data)
        self.assertEqual(report["status"], "incomplete")
        self.assertIn("Cite endian", report["gaps"])
        self.assertEqual(report["conflicts"], [])
        self.assertEqual(report["memory"]["windows"]["text"]["bytes"], 4194304)
        self.assertEqual(report["memory"]["windows"]["data"]["bytes"], 524288)
        self.assertEqual(report["image"]["object"]["bytes"], 512)
        self.assertEqual(report["image"]["text_bytes"], 64)
        self.assertEqual(
            report["image"]["object"]["sha256"],
            "d1876b1b6463961cf1795687149ce19b9f57f430748d14a8d44484e1f9d3e80e",
        )
        sdk = os.environ.get("PICO_SDK_PATH")
        if (
            sdk
            and (Path(sdk) / "pico_sdk_version.cmake").is_file()
            and "PICO_SDK_VERSION_MINOR 2" in (Path(sdk) / "pico_sdk_version.cmake").read_text()
        ):
            # These paths are fixed test fixtures. Never turn citation URLs into paths.
            docs = [
                "cmake/preload/toolchains/pico_riscv_gcc.cmake",
                "src/rp2_common/pico_crt0/rp2350/memmap_default.ld",
                "src/rp2_common/pico_standard_link/pico_flash_region.template.ld",
                "src/boards/include/boards/pico2.h",
            ]
            for row, name in zip(data["sources"], docs):
                self.assertEqual(
                    hashlib.sha256((Path(sdk) / name).read_bytes()).hexdigest(), row["sha256"]
                )
            checked = tp.audit_local(
                data,
                [f"{row['id']}={Path(sdk) / name}" for row, name in zip(data["sources"], docs)],
                self.index,
            )
            self.assertEqual(
                checked["source_check"]["matched"], ["compiler", "ram", "flash", "board"]
            )
            self.assertEqual(checked["status"], "incomplete")
            self.assertEqual(checked["gaps"], report["gaps"])

    def test_conflicting_sources_and_open_questions(self):
        data = profile(unknowns=["Confirm oscillator speed"])
        self.assertEqual(tp.inspect(data)["status"], "incomplete")
        data["sources"].append({**data["sources"][0], "id": "new", "sha256": "0" * 64})
        data["claims"].append({**claim("arch", "arm64"), "source": "new"})
        report = tp.inspect(data)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("digests", report["conflicts"][0])
        self.assertIn("disagree", report["conflicts"][1])
        self.assertEqual(report["unknowns"], data["unknowns"])

    def test_invalid_contract_no_silent_fallback(self):
        for name in (
            "future-hardware",
            "raspberry-pi-pico",
            "esp-idf-xtensa",
            "linux-kernel",
            {"id": "my-board", "base": "rv32im", "arch": "rv32im", "abi": "wrong", "format": "elf"},
        ):
            with (
                self.subTest(name=name),
                patch.object(platforms, "fit", side_effect=AssertionError),
            ):
                report = tp.assess(self.index, profile(platform=name))
                self.assertEqual(report["status"], "blocked")
                self.assertTrue(report["conflicts"])
                self.assertTrue(report["checks"])
                self.assertNotIn("object", report["image"])
        data = profile()
        for row in data["claims"][:4]:
            row["value"] = "big" if row["fact"] == "endian" else "wrong"
        self.assertEqual(tp.inspect(data)["conflict_count"], 4)
        large = modules.Index(starters.starter("blank", 64))
        self.assertEqual(tp.assess(large, profile())["status"], "blocked")

    def test_declared_platform_and_host_sdk_gaps(self):
        p = {
            "id": "my-board",
            "base": "rv32im",
            "arch": "rv32im",
            "abi": "RISC-V ILP32 soft-float",
            "format": "elf",
        }
        self.assertEqual(
            tp.assess(self.index, profile(platform=p))["contract"]["kind"], "declaration"
        )
        host = profile(platform="android-arm64", claims=[])
        report = tp.assess(self.index, host)
        self.assertIn("Cite sdk", report["gaps"])
        self.assertIn("Cite os", report["gaps"])
        self.assertEqual(report["memory"]["address_bits"], 64)
        self.assertEqual(report["image"]["word_bits"], 32)
        report = tp.assess(self.index, profile(platform="esp32c3", claims=[]))
        self.assertEqual(report["image"]["status"], "ram-candidate")
        self.assertNotIn("object", report["image"])
        self.assertEqual(report["status"], "incomplete")

    def test_window_overflow_collision_padding_and_exact_end(self):
        data = profile()
        values = {r["fact"]: r for r in data["claims"]}
        values["text_bytes"]["value"] = 64
        values["data_base"]["value"] = "0xfffffffc"
        values["data_bytes"]["value"] = 4
        self.assertEqual(tp.assess(self.index, data)["status"], "candidate")
        values["text_base"]["value"] = "0x10000001"
        values["data_bytes"]["value"] = 5
        report = tp.assess(self.index, data)
        self.assertEqual(report["memory"]["windows"]["text"]["remaining"], -15)
        self.assertEqual(report["conflict_count"], 2)
        values["text_base"]["value"] = "0x10000000"
        values["data_base"]["value"] = "0x1000003c"
        self.assertIn("Overlapping", tp.inspect(data)["conflicts"][0])
        values["data_base"]["value"] = "0x10000040"
        values["data_bytes"]["value"] = 1
        self.assertIn("short", tp.assess(self.index, data)["conflicts"][0])

    def test_mmio_evidence_bound_to_actual_register(self):
        index = program(
            [
                ["m.mem", "field", 0, "u32"],
                ["m.status", "register", "m.mem", 0x40000000, "read-only", "none", "none"],
                ["m.run.load", "rdio", "r0", "m.status"],
            ]
        )
        data = profile()
        self.assertEqual(tp.assess(index, data)["status"], "incomplete")
        record = {
            "name": "m.status",
            "address": "0x40000000",
            "bytes": 4,
            "access": "read-only",
            "read_action": "none",
            "write_action": "none",
        }
        data["claims"].append(claim("mmio", record))
        self.assertEqual(tp.assess(index, data)["status"], "candidate")
        record.update(address=0x40000004, bytes=2, read_action="clear")
        self.assertEqual(tp.assess(index, data)["conflict_count"], 3)
        data["claims"].pop()
        data["claims"][-2]["value"] = "0x40000000"
        self.assertIn("Program register", tp.assess(index, data)["conflicts"][0])

    def test_bus_evidence_roles_and_clock(self):
        index = program(
            [
                ["m.lcd", "bus", "i2c", 39, 100000, 0],
                ["m.rst", "pin", "m.lcd", "reset", 0],
                ["m.send", "send", "m.lcd", "80"],
            ]
        )
        record = {
            "name": "m.lcd",
            "protocol": "i2c",
            "address": 39,
            "max_hz": 100000,
            "mode": 0,
            "roles": ["reset"],
        }
        data = profile()
        data["claims"].append(claim("bus", record))
        self.assertEqual(tp.assess(index, data)["status"], "candidate")
        record.update(address=46, max_hz=99000, roles=[])
        self.assertEqual(tp.assess(index, data)["conflict_count"], 3)
        linux = profile(platform="linux-i2c", claims=[])
        result = tp.assess(index, linux)
        self.assertEqual(result["image"]["status"], "needs-binding")
        self.assertNotIn("object", result["image"])

    def test_hostile_sources_never_opened(self):
        for url in (
            "file:///tmp/x",
            "http://example.org/a",
            "https://user:pass@example.org/document",
            "https://example.org/doc?q=key",
            "https://example.org:44/doc",
            "https://127.0.0.1/x",
            "https://x.local/x",
            "https://example.org/a#token",
            "https://example.org/a/../b",
            "https://example.org/a%20b",
        ):
            data = profile()
            data["sources"][0]["url"] = url
            with self.subTest(url=url), self.assertRaises(ValueError):
                tp.inspect(data)

    def test_hostile_shapes_and_excessive_content(self):
        row = profile()["sources"][0]
        malformed = [
            None,
            {},
            [],
            profile(sources=[]),
            profile(sources=[row, row]),
            profile(sources=[{**row, "sha256": "x" * 64}]),
            profile(unknowns=["x\n"]),
            profile(unknowns=["?"] * 13),
            profile(claims=[claim("arch", True)]),
            profile(claims=[claim("abi", "a")] * 65),
            profile(claims=[claim("text_bytes", -1)]),
            profile(claims=[claim("text_bytes", 1 << 64)]),
            profile(claims=[claim("mmio", [])]),
            profile(claims=[claim("custom_code", "no")]),
            profile(claims=[claim("arch", "x" * 100000)]),
            profile(run="not-an-option"),
        ]
        loop = profile()
        loop["claims"].append(loop)
        malformed.append(loop)
        for i, data in enumerate(malformed):
            with self.subTest(i=i), self.assertRaises(ValueError):
                tp.inspect(data)
        data = profile(unknowns=["💡" * 96] * 12)
        report = tp.assess(self.index, data)
        clean(report, MAX_RETURN, final=True)


class LocalSourceChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.manual = self.root / "manual rev=1.pdf"
        self.data = b"%PDF-1.6\r\n" + bytes(range(256)) * 1025
        self.manual.write_bytes(self.data)
        self.profile = profile()
        self.profile["sources"][0]["sha256"] = hashlib.sha256(self.data).hexdigest()
        self.binding = "sheet=" + str(self.manual)
        self.dossier = self.root / "profile.json"
        self.program = self.root / "sensor.swt"
        self.program.write_bytes(starters.starter("sensor").portable())

    def run_cli(self, *args):
        self.dossier.write_text(json.dumps(self.profile), encoding="utf-8")
        return cli.execute(cli.parser().parse_args(["assess", str(self.dossier), *args]))

    def add_board(self):
        path = self.root / "board.h"
        path.write_bytes(b"#define RAM_BYTES 4096\r\n")
        self.profile["sources"].append(
            {
                "id": "board",
                "url": "https://docs.example.org/sdk/board.h",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
        self.profile["claims"][-1]["source"] = "board"
        return "board=" + str(path)

    def test_cli_matches_bytes_without_elevating_trust_or_altering_image(self):
        board = self.add_board()
        args = ["--file", str(self.program)]
        raw = self.program.read_bytes()
        base = self.run_cli(*args)
        self.assertNotIn("source_check", base)
        with patch("socket.socket", side_effect=AssertionError):
            report = self.run_cli(*args, "--source", board, "--source", self.binding)
        self.assertEqual(report["status"], "candidate")
        self.assertEqual(report["profile_sha256"], base["profile_sha256"])
        self.assertEqual(report["image"], base["image"])
        self.assertFalse(
            report["evidence_verified"] or report["sdk_verified"] or report["physical_verified"]
        )
        result = report["source_check"]
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["matched"], ["sheet", "board"])
        self.assertEqual(result["unbound"] + result["mismatched"], [])
        self.assertFalse(result["claims_verified"] or result["provenance_verified"])
        digest = hashlib.sha256(self.data).hexdigest()
        self.assertEqual(
            result["files"][0],
            {
                "id": "sheet",
                "bytes": len(self.data),
                "sha256": digest,
                "expected_sha256": digest,
            },
        )
        self.assertNotIn(self.manual.name, json.dumps(report))
        self.assertEqual(self.program.read_bytes(), raw)
        self.assertEqual(self.manual.read_bytes(), self.data)

    def test_unbound_and_one_bit_change_preserve_all_issues(self):
        self.add_board()
        report = self.run_cli("--source", self.binding)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["source_check"]["status"], "partial")
        self.assertEqual(report["source_check"]["unbound"], ["board"])
        self.assertEqual(report["gap_count"], 1)
        self.manual.write_bytes(self.data[:-1] + bytes([self.data[-1] ^ 1]))
        changed = self.run_cli("--source", self.binding)
        self.assertEqual(changed["status"], "blocked")
        self.assertEqual(changed["conflict_count"], 1)
        self.assertIn("sheet", changed["conflicts"][0])
        self.assertEqual(changed["gaps"], report["gaps"])
        result = changed["source_check"]
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["mismatched"], ["sheet"])
        self.assertEqual(result["matched"], [])
        self.assertEqual(result["unbound"], ["board"])
        self.assertNotEqual(result["files"][0]["sha256"], result["files"][0]["expected_sha256"])

    def test_real_bytes_cannot_fix_bad_claims_or_enable_unknown_backend(self):
        self.profile["claims"].append(claim("arch", "impossible"))
        for name in ("rv32im", "future-device"):
            self.profile["platform"] = name
            original = tp.inspect(self.profile)
            report = tp.audit_local(self.profile, [self.binding])
            self.assertEqual(report["source_check"]["status"], "matched")
            self.assertEqual(report["status"], "blocked")
            self.assertEqual(report["conflicts"], original["conflicts"])

    def test_svd_digest_links_register_plan_to_exact_snapshot(self):
        source = self.root / "example.svd"
        source.write_bytes(b"""<device><name>Example</name>
            <cpu><name>CM0+</name><endian>little</endian></cpu>
            <addressUnitBits>8</addressUnitBits><width>32</width><size>32</size>
            <access>read-write</access><peripherals><peripheral><name>PORT</name>
            <baseAddress>0x40000000</baseAddress><registers>
            <register><name>CTRL</name><addressOffset>4</addressOffset></register>
            </registers></peripheral></peripherals></device>""")
        pinned = register_maps.Map(source)
        plan = pinned.register_plan("PORT.CTRL", target="thumbv7m")
        self.assertFalse(plan["ready"])
        self.profile = profile(platform="thumbv7m", claims=[claim("cpu", "CM0+")])
        self.profile["sources"][0].update(
            url="https://docs.example.org/example.svd", sha256=plan["source_sha256"]
        )
        args = ["--source", "sheet=" + str(source)]
        report = self.run_cli(*args)
        self.assertEqual(report["source_check"]["status"], "matched")
        self.assertEqual(report["status"], "blocked")
        # An operator's existing snapshot stays pinned after the on-disk XML changes.
        source.write_bytes(source.read_bytes() + b"\n")
        self.assertEqual(self.run_cli(*args)["source_check"]["status"], "mismatch")
        self.assertEqual(pinned.register_plan("PORT.CTRL")["source_sha256"], plan["source_sha256"])

    def test_duplicate_unknown_and_nonlocal_rejected_before_io(self):
        with (
            patch.object(Path, "lstat", side_effect=AssertionError),
            patch("os.open", side_effect=AssertionError),
        ):
            for args in (
                [self.binding, self.binding],
                [self.binding, "unknown=missing"],
                [self.binding] * 13,
                ["sheet"],
                ["sheet="],
                ["sheet=-"],
                ["sheet=bad\x00name"],
                ["sheet=https://host.invalid/file"],
                ["sheet=file:///missing"],
                ["sheet=//server/share/manual"],
                [r"sheet=\\server\share\manual"],
            ):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    tp.audit_local(self.profile, args)

    def test_special_files_and_size_limits_checked_before_open(self):
        board = self.add_board()
        empty = self.root / "empty"
        empty.touch()
        candidates = [self.root / "missing", self.root, empty]
        if os.name == "posix":
            link = self.root / "link"
            link.symlink_to(self.manual)
            pipe = self.root / "pipe"
            os.mkfifo(pipe)
            candidates.extend((link, pipe))
        with patch("os.open", side_effect=AssertionError):
            for path in candidates:
                with self.subTest(path=path), self.assertRaises(ValueError) as err:
                    tp.audit_local(self.profile, [self.binding, "board=" + str(path)])
                self.assertNotIn(str(path), str(err.exception))
            with (
                patch.object(tp, "MAX_SOURCE_BYTES", len(self.data) - 1),
                self.assertRaisesRegex(ValueError, "size"),
            ):
                tp.audit_local(self.profile, [self.binding])
            with (
                patch.object(tp, "MAX_TOTAL_SOURCE_BYTES", len(self.data)),
                self.assertRaisesRegex(ValueError, "combined"),
            ):
                tp.audit_local(self.profile, [self.binding, board])

    def test_replacement_at_open_closes_descriptor(self):
        replacement = self.root / "new"
        replacement.write_bytes(self.data)
        original_open = os.open
        opened = []

        def swap(path, flags):
            os.replace(replacement, path)
            opened.append(original_open(path, flags))
            return opened[-1]

        with patch("os.open", side_effect=swap), self.assertRaisesRegex(ValueError, "changed"):
            tp.audit_local(self.profile, [self.binding])
        self.assertEqual(len(opened), 1)
        with self.assertRaises(OSError):
            os.fstat(opened[0])

    def test_path_and_handle_change_times_are_checked_independently(self):
        from types import SimpleNamespace

        before = self.manual.lstat()

        def snapshot(shift):
            return SimpleNamespace(
                st_ctime_ns=before.st_ctime_ns + shift,
                st_mtime_ns=before.st_mtime_ns,
                st_mode=before.st_mode,
                st_dev=before.st_dev,
                st_ino=before.st_ino,
                st_size=before.st_size,
            )

        # A stable handle clock can disagree with the path clock on Windows.
        with patch.object(tp.os, "name", "nt"):
            with patch("os.fstat", return_value=snapshot(100)):
                self.assertEqual(
                    tp._source_digest("sheet", self.manual, before),
                    hashlib.sha256(self.data).hexdigest(),
                )
            with (
                patch("os.fstat", side_effect=[snapshot(100), snapshot(101)]),
                self.assertRaisesRegex(ValueError, "changed"),
            ):
                tp._source_digest("sheet", self.manual, before)
            with (
                patch.object(Path, "lstat", return_value=snapshot(1)),
                self.assertRaisesRegex(ValueError, "changed"),
            ):
                tp._source_digest("sheet", self.manual, before)

    def test_short_reads_truncation_growth_and_io_errors(self):
        original_read = os.read
        with patch("os.read", side_effect=lambda fd, size: original_read(fd, min(size, 4096))):
            self.assertEqual(
                tp.audit_local(self.profile, [self.binding])["source_check"]["status"], "matched"
            )

        def extra_byte(fd, size):
            return original_read(fd, size) or b"x"

        for read in ([b""], extra_byte, OSError(str(self.manual))):
            with (
                self.subTest(read=read),
                patch("os.read", side_effect=read),
                self.assertRaises(ValueError) as err,
            ):
                tp.audit_local(self.profile, [self.binding])
            self.assertNotIn(str(self.manual), str(err.exception))

    def test_mcp_rejects_all_guest_file_bindings(self):
        injected = copy.deepcopy(self.profile)
        injected["sources"][0]["path"] = str(self.manual)
        with (
            API(self.root, direct_only=True) as api,
            patch("sweatkit.hardware.probe", return_value={}),
            patch.object(tp, "audit_local", side_effect=AssertionError) as host,
            patch("socket.socket", side_effect=AssertionError),
        ):
            for method in ("profile", "assess"):
                scope = {"file": self.program.name} if method == "assess" else {}
                report = api.call("execute", {**scope, "ops": [[method, self.profile]]})["result"]
                self.assertNotIn("source_check", report)
                for op in (
                    [method, injected],
                    [method, self.profile, [self.binding]],
                    {"call": method, "args": [self.profile], "kw": {"bindings": [self.binding]}},
                    ["audit_local", self.profile, [self.binding]],
                ):
                    with self.subTest(method=method, op=op), self.assertRaises(ValueError):
                        api.call("execute", {**scope, "ops": [op]})
            host.assert_not_called()

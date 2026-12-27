"""Exercise data-only CMSIS-SVD proposals and the real SWT5 shadow simulator."""

import hashlib
import json
import os
import unittest
from pathlib import Path

from sweatkit import modules, sim
from sweatkit.svd import MAX_BYTES, Svd
from sweatkit.svd_bind import propose


def field(name, low=0, bits=1, props=""):
    return f"""<field><name>{name}</name><bitOffset>{low}</bitOffset>
      <bitWidth>{bits}</bitWidth>{props}</field>"""


def chip(
    fields="",
    *,
    bits=32,
    access="read-write",
    base="0x40000000",
    props="",
    unit=8,
    cpu="CM3",
    endian="little",
    width=32,
    extra="",
):
    rights = f"<access>{access}</access>" if access else ""
    name = f"<name>{cpu}</name>" if cpu else ""
    order = f"<endian>{endian}</endian>" if endian else ""
    bus = f"<width>{width}</width>" if width else ""
    children = f"<fields>{fields}</fields>" if fields else ""
    return Svd(
        f"""<device schemaVersion="1.3"><name>Demo</name><cpu>{name}{order}</cpu>
      <addressUnitBits>{unit}</addressUnitBits>{bus}<size>{bits}</size>{rights}
      <peripherals><peripheral><name>P</name><baseAddress>{base}</baseAddress><registers>
      <register><name>CTRL</name><description>Do not copy this untrusted description</description>
      <addressOffset>0</addressOffset>{props}{children}</register>{extra}
      </registers></peripheral></peripherals></device>""".encode()
    )


def bind(svd, path="P.CTRL", name="device.ctrl", offset=4, target=None):
    return propose(svd, path, name=name, offset=offset, target=target)


def project(proposal, steps=()):
    rows = [
        proposal["module_row"],
        *proposal["rows"],
        ["application", "module"],
        ["application.start", "fn"],
        *steps,
        ["application.start.end", "ret", "r0"],
    ]
    program = modules.Program.new(proposal["required_bits"], "application.start", rows)
    return modules.Index(modules.Program.decode(program.encode()))


class ProposalTests(unittest.TestCase):
    def assert_blocked(self, proposal, cause):
        self.assertFalse(proposal["ready"])
        self.assertIn(cause, proposal["blockers"])
        self.assertIn(cause, proposal["blocked_at"])
        self.assertEqual(proposal["rows"], [])
        self.assertIsNone(proposal["module_row"])

    def test_selecting_a_field_preserves_complete_register_and_shadow_effects(self):
        src = chip(
            field("FLAG", 0, 1, "<access>read-only</access><readAction>clear</readAction>")
            + field("ACK", 1, 2, "<modifiedWriteValues>oneToClear</modifiedWriteValues>")
            + field("HIGH", 3, 5, "<access>read-only</access>"),
            bits=8,
        )
        out = bind(src, "P.CTRL.ACK", target="thumbv7m")
        self.assertTrue(out["ready"])
        self.assertEqual(out["rows"], bind(src)["rows"])
        self.assertEqual(out["blockers"], [])
        self.assertEqual(out["module_row"], ["device", "module"])
        self.assertEqual(
            [x[1] for x in out["rows"]], ["field", "register", "bitfield", "bitfield", "bitfield"]
        )
        self.assertEqual(out["rows"][0], ["device.ctrl_shadow", "field", 4, "u8"])
        self.assertEqual(
            out["rows"][1][2:7], ["device.ctrl_shadow", 0x40000000, "read-write", "none", "none"]
        )
        self.assertEqual(
            out["rows"][3][2:8], ["device.ctrl", 1, 2, "read-write", "none", "oneToClear"]
        )
        self.assertIn(src.info()["sha256"], out["rows"][1][-1]["note"])
        self.assertNotIn("untrusted", json.dumps(out))
        self.assertEqual(out["source_sha256"], src.info()["sha256"])
        self.assertEqual(out["unmapped_mask"], 0)
        self.assertFalse(project(out).physical)
        # Only the test contributes executable steps. The simulator owns the bytes.
        index = project(
            out,
            [
                ["application.start.write", "wrio", "device.ctrl", "r0"],
                ["application.start.read", "rdio", "r0", "device.ctrl"],
            ],
        )
        result = sim.simulate(index, 2, data=b"ABCD\xff", trace=3)
        self.assertEqual(result["result"], "253")
        self.assertEqual(result["memory"], b"ABCD\xfc")
        self.assertEqual(result["trace"][0]["address"], 0x40000000)

    def test_bounded_complete_paging_and_stable_unique_names(self):
        # The shadow label, a flattened subscript and a long segment collide by design.
        fields = field("shadow", 0) + field("N[0]", 1) + field("N_0", 2) + field("X" * 96, 3)
        fields += "".join(field("V" + str(i), i) for i in range(4, 64))
        src = chip(fields, bits=64, width=64, cpu="AArch64")
        for name in ("board.port", "board." + "R" * 63):
            proposal = bind(src, name=name, offset=0, target="aarch64")
            self.assertTrue(proposal["ready"])
            self.assertEqual(proposal, bind(src, name=name, offset=0, target="aarch64"))
            self.assertEqual(len(proposal["rows"]), 66)
            self.assertEqual(len({r[0] for r in proposal["rows"]}), 66)
            self.assertEqual(len(project(proposal).registers[name]), 64)
        src = chip(
            fields + field("BAD", 63, 1, "<readAction>modify</readAction>"),
            bits=64,
            width=64,
            cpu="AArch64",
        )
        proposal = bind(src, offset=0)
        self.assert_blocked(proposal, "overlapping_fields")
        self.assertEqual(proposal["blocked_at"]["unsupported_read_action"], "P.CTRL.BAD")

    def test_unknowns_aliases_privilege_and_unrepresentable_behaviors_block_all_rows(self):
        alias = "<register><name>OTHER</name><addressOffset>2</addressOffset></register>"
        cases = [
            (chip(access=None), "unspecified_access"),
            (chip(props="<protection>s</protection>"), "unsupported_protection"),
            (
                chip(props="<writeConstraint><writeAsRead>true</writeAsRead></writeConstraint>"),
                "unsupported_write_constraint",
            ),
            (
                chip(field("X", props="<readAction>modifyExternal</readAction>")),
                "unsupported_read_action",
            ),
            (
                chip(props="<modifiedWriteValues>modify</modifiedWriteValues>"),
                "unsupported_write_action",
            ),
            (
                chip(field("X", props="<access>write-only</access>"), access="read-only"),
                "field_access_exceeds_register",
            ),
            (
                chip(access="write-only", props="<readAction>set</readAction>"),
                "read_action_without_read_access",
            ),
            (
                chip(access="read-only", props="<modifiedWriteValues>set</modifiedWriteValues>"),
                "write_action_without_write_access",
            ),
            (chip(field("X") + field("Y")), "overlapping_fields"),
            (chip(extra=alias), "ambiguous_address"),
            (chip(unit=32), "non_byte_addressing"),
            (chip(base=2), "misaligned_register"),
            (chip(width=16), "bus_width_too_small"),
            (chip(width=None), "unspecified_bus_width"),
            (chip(endian="big"), "unsupported_endian"),
            (chip(endian=None), "unspecified_endian"),
        ]
        for src, reason in cases:
            with self.subTest(reason=reason):
                self.assert_blocked(bind(src), reason)

    def test_shadow_offsets_and_invalid_arguments(self):
        src = chip()
        self.assert_blocked(bind(src, offset=1), "misaligned_shadow")
        self.assert_blocked(bind(src, offset=modules.MAX_SPAN), "shadow_span")
        self.assertEqual(project(bind(src, offset=modules.MAX_SPAN - 4)).span, modules.MAX_SPAN)
        self.assertEqual(bind(src, offset="0x10")["offset"], 16)
        for args in (
            {"offset": False},
            {"offset": -1},
            {"offset": "x"},
            {"target": 1},
            {"path": "P.missing"},
            {"name": "reg"},
            {"name": "m.n.o"},
            {"name": "a.!bad"},
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                bind(src, **args)
        with self.assertRaises(ValueError):
            bind(None)

    def test_targets_and_large_unsigned_addresses(self):
        for target, cpu in (
            ("thumbv7m", "CM3"),
            ("rv32im", "RV32IMC"),
            ("xtensa", "Xtensa LX7"),
            ("aarch64", "AArch64"),
            ("x86_64", "x86_64"),
        ):
            with self.subTest(target=target):
                out = bind(chip(cpu=cpu), target=target)
                self.assertTrue(out["ready"])
                self.assertEqual(project(out).p.bits, 32)
        self.assert_blocked(bind(chip(), target="linux-arm64"), "unsupported_device_target")
        self.assert_blocked(bind(chip(cpu=None), target="thumbv7m"), "unspecified_cpu")
        self.assert_blocked(bind(chip(cpu="CM0PLUS"), target="thumbv7m"), "unverified_cpu_target")
        self.assert_blocked(bind(chip(base=1 << 32), target="thumbv7m"), "target_word_too_small")
        addr = (1 << 64) - 8
        out = bind(chip(bits=64, base=addr, width=64, cpu="AMD64"), offset=0, target="x86_64")
        self.assertTrue(out["ready"])
        self.assertEqual(out["required_bits"], 64)
        self.assertEqual(out["rows"][1][3], str(addr))
        self.assertEqual(project(out).by["device.ctrl"].args[1], addr)

    def test_declared_set_clear_toggle_and_write_once(self):
        for action in (
            "oneToClear",
            "oneToSet",
            "oneToToggle",
            "zeroToClear",
            "zeroToSet",
            "zeroToToggle",
            "clear",
            "set",
        ):
            src = chip(props=f"<modifiedWriteValues>{action}</modifiedWriteValues>")
            with self.subTest(action=action):
                self.assertEqual(project(bind(src)).by["device.ctrl"].args[-1], action)
        src = chip(access="read-writeOnce", props="<readAction>set</readAction>")
        self.assertEqual(
            project(bind(src)).by["device.ctrl"].args[-3:], ("read-writeOnce", "set", "none")
        )

    def test_installed_rp2040_registers(self):
        path = (
            Path(os.environ.get("PICO_SDK_PATH", Path.home() / "pico/pico-sdk"))
            / "src/rp2040/hardware_regs/RP2040.svd"
        )
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            self.skipTest("local Pico SDK unavailable")
        raw = path.read_bytes()
        if (
            hashlib.sha256(raw).hexdigest()
            != "49f53398e0496b6de0849faf17a9f4e58565af311b98b727e4ebeee964619bc6"
        ):
            self.skipTest("different Pico SDK revision")
        source = Svd(raw)
        out = bind(source, "TIMER.INTR.ALARM_0")
        self.assertEqual((out["address"], out["field_count"]), (0x40054034, 4))
        self.assertTrue(
            all(v.args[-1] == "oneToClear" for v in project(out).registers["device.ctrl"])
        )
        self.assert_blocked(bind(source, "UART0.UARTDR.DATA"), "unsupported_read_action")
        self.assert_blocked(bind(source, "TIMER.INTR", target="thumbv7m"), "unverified_cpu_target")
        # Round-trip every proposal, not just the hand-picked examples.
        start = ready = blocked = 0
        while start is not None:
            page = source.find(limit=64, start=start)
            for record in page["records"]:
                out = bind(source, record["path"], offset=0)
                if out["ready"]:
                    index = project(out)
                    self.assertFalse(index.physical)
                    self.assertEqual(index.span, record["bytes"])
                    self.assertEqual(len(index.registers["device.ctrl"]), record["field_count"])
                    ready += 1
                else:
                    self.assert_blocked(out, "unsupported_read_action")
                    blocked += 1
            start = page["next"]
        self.assertEqual((ready, blocked), (1133, 49))


if __name__ == "__main__":
    unittest.main()

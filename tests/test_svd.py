"""CMSIS-SVD metadata only. The optional SDK checks never install or fetch maps."""

import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from sweatkit import svd


def device(
    regs,
    *,
    props="",
    defaults="<size>32</size><access>read-write</access>",
    unit=8,
    periph="",
    extra="",
    base="0x40010000",
):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
        <device schemaVersion="1.3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
          xsi:noNamespaceSchemaLocation="CMSIS-SVD.xsd">
        <name>Laboratory</name><version>1.0</version>{props}
        <addressUnitBits>{unit}</addressUnitBits><width>32</width>{defaults}
        <peripherals><peripheral><name>P</name><baseAddress>{base}</baseAddress>{periph}
        <registers>{regs}</registers></peripheral>{extra}</peripherals></device>""".encode()


def reg(name="CTRL", fields="", off=4, props="", derive=""):
    attr = f' derivedFrom="{derive}"' if derive else ""
    children = f"<fields>{fields}</fields>" if fields else ""
    return f"""<register{attr}><name>{name}</name><addressOffset>{off}</addressOffset>
        {props}{children}</register>"""


def field(name="MODE", low=4, bits=3, props=""):
    return f"""<field><name>{name}</name><bitOffset>{low}</bitOffset>
        <bitWidth>{bits}</bitWidth>{props}</field>"""


def dim(n, step=4, labels=""):
    return f"<dim>{n}</dim><dimIncrement>{step}</dimIncrement>" + (
        f"<dimIndex>{labels}</dimIndex>" if labels else ""
    )


def enum(name, value=None):
    arg = "<isDefault>true</isDefault>" if value is None else f"<value>{value}</value>"
    return f"<enumeratedValue><name>{name}</name>{arg}</enumeratedValue>"


def block(offset, size, usage="registers", protection=""):
    return (
        f"<addressBlock><offset>{offset}</offset><size>{size}</size><usage>{usage}</usage>"
        + (f"<protection>{protection}</protection>" if protection else "")
        + "</addressBlock>"
    )


class MapTests(unittest.TestCase):
    def test_exact_width_offsets_inheritance_and_side_effects(self):
        pattern = """<writeConstraint><range><minimum>1</minimum><maximum>3</maximum>
            </range></writeConstraint>"""
        fields = (
            field(props=pattern)
            + """
            <field><name>READY</name><bitRange>[7:7]</bitRange><access>read-only</access>
            <readAction>clear</readAction></field>
            <field><name>DONE</name><lsb>8</lsb><msb>9</msb><access>writeOnce</access>
            <modifiedWriteValues>oneToClear</modifiedWriteValues></field>"""
        )
        xml = device(
            reg(fields=fields, props="<description>Action &amp; status</description>"),
            periph="<size>16</size><protection>p</protection><resetValue>0x120</resetValue><resetMask>0x3ff</resetMask>",
        )
        s = svd.Svd(xml)
        info = s.info()
        self.assertEqual(info["sha256"], hashlib.sha256(xml).hexdigest())
        self.assertEqual(
            (info["schema"], info["peripherals"], info["registers"], info["fields"]),
            ("sweat.svd.v1", 1, 1, 3),
        )
        r = s.get("P.CTRL")
        self.assertEqual(
            (r["base"], r["address"], r["offset"], r["bytes"], r["mask"]),
            (0x40010000, 0x40010004, 4, 2, 0xFFFF),
        )
        self.assertEqual(r["unmapped_mask"], 0xFC0F)
        self.assertEqual(r["description"], "Action & status")
        self.assertEqual(r["fields"], ["P.CTRL.MODE", "P.CTRL.READY", "P.CTRL.DONE"])
        f = s.get("P.CTRL.MODE")
        self.assertEqual(
            (f["lsb"], f["bits"], f["register_bits"], f["mask"], f["bytes"]), (4, 3, 16, 0x70, 2)
        )
        self.assertEqual(
            (f["resetValue"], f["resetMask"], f["protection"], f["access"]),
            (2, 7, "p", "read-write"),
        )
        self.assertEqual(f["writeConstraint"], {"minimum": 1, "maximum": 3})
        self.assertTrue(f["read_side_effect"] and f["write_side_effect"])
        self.assertEqual(
            set(f["warnings"]),
            {"mixed_access", "write_once", "write_constraint", "read_action", "modified_write"},
        )
        self.assertEqual(s.find("oNeToClear")["records"][0]["path"], "P.CTRL.DONE")
        self.assertEqual(s.find("writeOneToClear")["records"][0]["path"], "P.CTRL.DONE")
        self.assertEqual(s.find("readClear")["records"][0]["path"], "P.CTRL.READY")
        self.assertEqual(s.find("action status")["total"], 1)
        self.assertEqual(s.find(address="0x40010005")["total"], 1)
        self.assertEqual(s.find(address="0x40010006")["total"], 0)
        self.assertEqual(
            s.find("bit:7", address="0x40010004")["records"][0]["path"], "P.CTRL.READY"
        )
        self.assertEqual(s.find("bit:3", address="0x40010004")["total"], 0)
        self.assertEqual(s.decode("P.CTRL.MODE", "0x110")["value"], 1)
        self.assertEqual([x["value"] for x in s.decode("P.CTRL", 0x3A0)["fields"]], [2, 1, 3])
        json.dumps((info, r, f, s.find(), s.decode("P.CTRL", 0xCC)))

    def test_arrays_clones_and_qualified_references(self):
        fields = field("BIT%s", 0, 1, dim(2, 3, "A-B"))
        cluster = (
            f"<cluster><name>BANK[%s]</name>{dim(2, 0x20)}<addressOffset>0x80</addressOffset>"
            + reg("DATA%s", fields, 4, dim(2, 4, "5-6"))
            + "</cluster>"
        )
        base = reg(
            "CTRL",
            field()
            + '<field derivedFrom="MODE"><name>OTHER</name><bitRange>[15:13]</bitRange></field>',
        )
        copy = reg("CLONE", derive="CTRL", off=8)
        extra = (
            '<peripheral derivedFrom="P"><name>Q</name><baseAddress>0x60000000</baseAddress></peripheral>'
            "<peripheral><name>E</name><baseAddress>0x70000000</baseAddress><registers>"
            + reg("SHARED", off=0, derive="P.CTRL")
            + "</registers></peripheral>"
        )
        s = svd.Svd(device(cluster + base + copy, extra=extra))
        self.assertEqual(
            (s.info()["peripherals"], s.info()["registers"], s.info()["fields"]), (3, 13, 26)
        )
        f = s.get("Q.BANK[1].DATA6.BITB")
        self.assertEqual(
            (f["base"], f["address"], f["offset"], f["lsb"], f["mask"]),
            (0x60000000, 0x600000A8, 0xA8, 3, 8),
        )
        self.assertEqual(s.get("Q.CLONE.OTHER")["mask"], 0xE000)
        self.assertEqual(s.get("E.SHARED.MODE")["address"], 0x70000000)
        s = svd.Svd(
            device(reg("A%s", props=dim(2, 8, "LEFT,RIGHT")), periph=dim(2, 0x1000)).replace(
                b"<name>P</name>", b"<name>P%s</name>"
            )
        )
        self.assertEqual(s.get("P1.ARIGHT")["address"], 0x4001100C)

    def test_ambiguity_keeps_all_names_and_bit_intersections(self):
        fields = field("BOTH", 4, 2) + field("OTHER", 5, 3)
        regs = (
            reg(
                "ALIAS",
                fields,
                4,
                "<alternateGroup>read</alternateGroup><readAction>modifyExternal</readAction>",
            )
            + reg(
                "ALIAS",
                field("LOW", 5, 1),
                4,
                "<alternateGroup>write</alternateGroup><modifiedWriteValues>zeroToToggle</modifiedWriteValues>",
            )
            + reg("HIGH", "", 6, "<size>16</size>")
        )
        s = svd.Svd(device(regs))
        self.assertEqual(s.find(address=0x40010004)["total"], 2)
        self.assertEqual(s.find(address=0x40010007)["total"], 3)
        self.assertEqual(s.find("bit:5", address=0x40010004)["total"], 3)
        r = s.get("P.ALIAS@read")
        self.assertEqual(r["aliases"], ["P.ALIAS@write", "P.HIGH"])
        self.assertIn("ambiguous_address", r["warnings"])
        self.assertIn("overlapping_fields", s.get("P.ALIAS@read.BOTH")["warnings"])
        self.assertTrue(s.get("P.HIGH")["read_side_effect"])
        self.assertTrue(s.get("P.HIGH")["write_side_effect"])

    def test_enumerations_directions_defaults_aliases_and_wildcards(self):
        read = (
            "<enumeratedValues><name>Modes</name><usage>read</usage>"
            + enum("Low", "#01x")
            + enum("AlsoLow", 3)
            + enum("Unknown")
            + "</enumeratedValues>"
        )
        write = (
            "<enumeratedValues><usage>write</usage>"
            + enum("Stop", 1)
            + enum("Go")
            + "</enumeratedValues>"
        )
        copy = '<enumeratedValues derivedFrom="P.CTRL.MODE.Modes"/>'
        s = svd.Svd(device(reg(fields=field(props=read + write) + field("COPY", 8, 3, copy))))
        m = s.decode("P.CTRL.MODE", 0x30)
        self.assertEqual(m["match_count"], 3)
        self.assertEqual([v["name"] for v in m["matches"]], ["Low", "AlsoLow", "Go"])
        self.assertEqual(
            s.decode("P.CTRL.COPY", 0x200)["matches"], [{"name": "Low", "usage": "read"}]
        )
        self.assertEqual(
            s.decode("P.CTRL.COPY", 0x700)["matches"], [{"name": "Unknown", "usage": "read"}]
        )
        v = s.get("P.CTRL.MODE", limit=1)
        self.assertEqual((v["enumerations"][0]["mask"], v["next"], v["total"]), (6, 1, 5))
        self.assertEqual(s.find("ALSOLOW")["total"], 2)
        self.assertEqual(s.find("copy alsolow")["records"][0]["path"], "P.CTRL.COPY")

    def test_constraint_references_and_declared_access_override(self):
        readings = "<enumeratedValues><usage>write</usage>" + enum("Set", 1) + "</enumeratedValues>"
        props = "<writeConstraint><useEnumeratedValues>true</useEnumeratedValues></writeConstraint>"
        fields = field(props=readings + props + "<access>write-only</access>")
        s = svd.Svd(device(reg(fields=fields)))
        r = s.get("P.CTRL.MODE")
        self.assertEqual((r["access"], r["register_access"]), ("write-only", "read-write"))
        self.assertEqual(r["writeConstraint"], {"useEnumeratedValues": True})
        self.assertEqual(r["enum_count"], 1)
        for invalid in ("", readings * 2, readings.replace("write", "read")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                svd.Svd(device(reg(fields=field(props=props + invalid))))

    def test_nonbyte_address_units_advisory_only(self):
        s = svd.Svd(device(reg(), unit=32, props="<cpu><endian>little</endian></cpu>"))
        self.assertEqual(s.info()["endian"], "little")
        self.assertFalse(s.info()["byte_addressable"])
        self.assertEqual(s.find(address=0x40010005)["total"], 0)
        self.assertEqual(s.find(address=0x40010004)["total"], 1)
        self.assertIn("non_byte_addressing", s.get("P.CTRL")["warnings"])
        self.assertEqual(s.get("P.CTRL")["address"], 0x40010004)

    def test_permissions_are_not_guessed_and_bit_63_is_unsigned(self):
        s = svd.Svd(device(reg(fields=field("HIGH", 63, 1)), defaults="<size>64</size>"))
        row = s.get("P.CTRL.HIGH")
        self.assertIsNone(row["access"])
        self.assertIn("unspecified_access", row["warnings"])
        self.assertEqual(row["mask"], 1 << 63)
        self.assertEqual(s.find("bit:63")["total"], 1)
        self.assertEqual(s.decode("P.CTRL.HIGH", "0xffffffffffffffff")["value"], 1)

    def test_pagination_and_result_copying(self):
        args = "<writeConstraint><writeAsRead>true</writeAsRead></writeConstraint>"
        fields = field(
            "A", 0, 1, args + "<enumeratedValues>" + enum("Set", 1) + "</enumeratedValues>"
        ) + field("B", 1, 1)
        s = svd.Svd(device(reg("R%s", fields, 0, dim(24))))
        self.assertEqual(s.find()["next"], 12)
        self.assertEqual(s.find(start=12)["next"], None)
        self.assertEqual(s.get("P.R0", limit=1, start=1)["fields"], ["P.R0.B"])
        self.assertEqual(s.decode("P.R0", 3, limit=1, start=1)["fields"][0]["path"], "P.R0.B")
        a = s.get("P.R0.A")
        a["warnings"].clear()
        a["writeConstraint"].clear()
        a["enumerations"][0].clear()
        s.find("P.R0.A")["records"][0].clear()
        b = s.get("P.R0.A")
        self.assertEqual(
            (b["warnings"], b["writeConstraint"], b["enumerations"][0]["name"]),
            (["write_constraint"], {"writeAsRead": True}, "Set"),
        )

    def test_address_blocks_and_register_level_constraints(self):
        args = "<writeConstraint><writeAsRead>true</writeAsRead></writeConstraint>"
        s = svd.Svd(device(reg(fields=field(), props=args), periph=block(4, 4, protection="s")))
        row = s.get("P.CTRL.MODE")
        self.assertEqual(row["protection"], "s")
        self.assertEqual(row["register_writeConstraint"], {"writeAsRead": True})
        row["register_writeConstraint"].clear()
        self.assertEqual(s.get("P.CTRL")["writeConstraint"], {"writeAsRead": True})
        mismatch = svd.Svd(device(reg(), unit=32, periph=block(0, 4)))
        self.assertIn("address_block_mismatch", mismatch.get("P.CTRL")["warnings"])


class ValidationTests(unittest.TestCase):
    def assert_rejected(self, samples):
        for i, sample in enumerate(samples):
            with self.subTest(case=i), self.assertRaises(ValueError):
                svd.Svd(sample)

    def test_denies_unsafe_xml_and_unsupported_extensions(self):
        xml = device(reg())
        body = xml[xml.index(b"<device") :]
        self.assert_rejected(
            [
                b"",
                b"<no/>",
                xml[:-1],
                xml.decode().encode("utf-16"),
                b"<!DOCTYPE device>" + body,
                b'<!DOCTYPE device [<!ENTITY x SYSTEM "file:///never">]>'
                + body.replace(b"Laboratory", b"&x;"),
                b'<!DOCTYPE device [<!ENTITY x "x"><!ENTITY y "&x;&x;">]>' + body,
                b'<?xml-stylesheet href="file:never"?>' + body,
                xml.replace(b"UTF-8", b"ISO-8859-1"),
                xml.replace(b'schemaVersion="1.3"', b'schemaVersion="2.0"'),
                xml.replace(
                    b"<width>",
                    b'<x:include xmlns:x="http://www.w3.org/2001/XInclude" href="file:never"/><width>',
                ),
                device(reg(props="<unknownAccess>rw</unknownAccess>")),
                device(reg(props="<name>dup</name>")),
                device(reg(props="<access>irrelevant</access>")),
                device(reg(props="<readAction>inert</readAction>")),
                device(reg(props="<modifiedWriteValues>same</modifiedWriteValues>")),
                device(reg(props="<protection>secure</protection>")),
                device(reg(props="<displayName><inject/></displayName>")),
                device(reg(props="unexpected text")),
                device(reg(props="<fields/>")),
                device(reg(), props="<cpu><name>CM3</name><name>CM0PLUS</name></cpu>"),
                device(reg(), props="<cpu><sauRegionsConfig/></cpu>"),
                device(reg(props="<description>" + ("z" * 65537) + "</description>")),
                device(reg(), props="<cpu><endian>mystery</endian></cpu>"),
                b"<a>" * 34 + b"</a>" * 34,
                b" " * (svd.MAX_BYTES + 1),
            ]
        )

    def test_missing_sizes_field_widths_and_out_of_bound_values(self):
        self.assert_rejected(
            [
                device(""),
                device(reg(), defaults=""),
                device(reg(), unit=0),
                device(reg(props="<size>12</size>")),
                device(reg(off=-1)),
                device(reg(), base="0xffffffffffffffff"),
                device(reg(off=0), base="0xfffffffffffffffe"),
                device(reg(props="<size>8</size><resetValue>256</resetValue>")),
                device(reg(props="<resetMask>0x100000000</resetMask>")),
                device(reg(), defaults="<size>32</size><resetMask>0x100000000</resetMask>"),
                device(
                    reg(props="<size>8</size>"),
                    defaults="<size>32</size><resetValue>256</resetValue>",
                ),
                device(reg(fields=field(low=31, bits=2))),
                device(reg(fields=field(bits=0))),
                device(reg(fields=field(props="<msb>7</msb>"))),
                device(reg(fields="<field><name>A</name><lsb>0</lsb></field>")),
                device(reg(fields="<field><name>A</name><bitRange>[0:7]</bitRange></field>")),
                device(
                    reg(
                        fields=field(
                            props="<enumeratedValues>" + enum("Bad", 8) + "</enumeratedValues>"
                        )
                    )
                ),
                device(
                    reg(
                        fields=field(
                            props="<enumeratedValues>"
                            + enum("Bad", "#1xxx")
                            + "</enumeratedValues>"
                        )
                    )
                ),
                device(
                    reg(
                        fields=field(
                            props="<enumeratedValues>"
                            + enum("A")
                            + enum("B")
                            + "</enumeratedValues>"
                        )
                    )
                ),
                device(
                    reg(
                        fields=field(
                            props="<writeConstraint><range><minimum>5</minimum><maximum>9</maximum></range></writeConstraint>"
                        )
                    )
                ),
                device(reg(), periph=block(0, 4)),
                device(reg(), periph=block(4, 4, "reserved")),
                device(reg(), periph=block(4, 4, "registers", "mystery")),
                device(reg(), periph=block(4, 0)),
                device(reg(), periph=block(0, 8) + block(4, 8)),
            ]
        )

    def test_arrays_inheritance_and_budgets_fail_closed(self):
        self.assert_rejected(
            [
                device(reg("Z%s", props=dim(0))),
                device(reg("Z%s", props=dim(100000000))),
                device(reg("Z%s", props=dim(2, 0))),
                device(reg("Z%s", props=dim(3, 4, "0-1"))),
                device(reg("Z%s", props=dim(2, 4, "A,A"))),
                device(reg("Z%s", props=dim(2, 4, "0-4294967295"))),
                device(reg("Z%s", props=dim(2)) + reg("Z1")),
                device(reg("A", derive="B") + reg("B", derive="A")),
                device(reg("A", derive="Missing")),
                device(reg("A") + '<register derivedFrom="A"><name>NO_OFFSET</name></register>'),
                device(
                    reg(), extra='<peripheral derivedFrom="P"><name>NO_BASE</name></peripheral>'
                ),
                device(reg("A", field()) + reg("B", field("NEW"), derive="A")),
                device(reg(fields=field(props='<enumeratedValues derivedFrom="Missing"/>'))),
                device(
                    "<cluster><name>A</name><addressOffset>0</addressOffset>"
                    '<cluster derivedFrom="P.A"><name>B</name><addressOffset>8</addressOffset></cluster></cluster>'
                ),
                device("".join(reg("R" + str(i), off=0) for i in range(65))),
            ]
        )
        with patch.object(svd, "MAX_ROWS", 4):
            self.assert_rejected([device(reg("R%s", props=dim(5)))])
        with patch.object(svd, "MAX_NODES", 8):
            self.assert_rejected([device(reg())])

    def test_query_paths_and_values_are_bounded(self):
        s = svd.Svd(device(reg(fields=field())))
        for args in (
            {"query": "bit:64"},
            {"query": "bit:1 bit:2"},
            {"query": " " * 129},
            {"query": "w " * 9},
            {"query": None},
            {"address": True},
            {"address": -1},
            {"start": -1},
            {"limit": 0},
            {"limit": 65},
            {"limit": False},
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                s.find(**args)
        for value in (True, 1.0, -1, 1 << 32, "0x100000000", "1" * 69, "#210", "1 << 2", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                s.decode("P.CTRL.MODE", value)
        with self.assertRaises(ValueError):
            s.get("P.ctrl")
        with self.assertRaises(ValueError):
            s.decode("P.CTRL.MODE", 0, limit=0)


class OptionalInstalledSDKTests(unittest.TestCase):
    """Spot checks pinned to local vendor files, independent of internet availability."""

    ESP = Path(
        os.environ.get(
            "SWEAT_ESP32_SVD_DIR",
            Path.home()
            / "Library/Arduino15/packages/esp32/hardware/esp32/4.0.0/tools/ide-debug/svd",
        )
    )
    RP = (
        Path(os.environ.get("PICO_SDK_PATH", Path.home() / "pico/pico-sdk"))
        / "src/rp2040/hardware_regs/RP2040.svd"
    )

    def pinned(self, path, digest):
        if not path.is_file() or path.stat().st_size > svd.MAX_BYTES:
            self.skipTest("local SDK map unavailable")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            self.skipTest("different SDK map revision")
        return data

    def assert_advisory_only(self, source):
        from sweatkit.svd_bind import propose

        start = count = 0
        while start is not None:
            page = source.find(limit=64, start=start)
            for record in page["records"]:
                result = propose(source, record["path"], name="board.port", offset=0)
                self.assertFalse(result["ready"])
                self.assertEqual(result["rows"], [])
                self.assertIn("non_byte_addressing", result["blockers"])
                self.assertIn("unspecified_access", result["blockers"])
                count += 1
            start = page["next"]
        self.assertEqual(count, source.info()["registers"])

    def test_rp2040(self):
        s = svd.Svd(
            self.pinned(self.RP, "49f53398e0496b6de0849faf17a9f4e58565af311b98b727e4ebeee964619bc6")
        )
        self.assertEqual((s.info()["registers"], s.info()["fields"]), (1182, 5800))
        gpio = s.get("SIO.GPIO_OUT.GPIO_OUT")
        self.assertEqual((gpio["address"], gpio["mask"]), (0xD0000010, 0x3FFFFFFF))
        self.assertEqual(s.get("UART1.UARTDR.DATA")["address"], 0x40038000)
        self.assertEqual(s.get("UART0.UARTDR.DATA")["readAction"], "modify")
        self.assertEqual(s.get("TIMER.INTR.ALARM_0")["modifiedWriteValues"], "oneToClear")
        self.assertEqual(
            s.find("i2c0_sda", address=0x40014004)["records"][0]["path"],
            "IO_BANK0.GPIO0_CTRL.FUNCSEL",
        )
        self.assertEqual(
            s.decode("IO_BANK0.GPIO0_CTRL.FUNCSEL", 3)["matches"][0]["name"], "i2c0_sda"
        )

    def test_esp32c3(self):
        s = svd.Svd(
            self.pinned(
                self.ESP / "esp32c3.svd",
                "2905cec484a3a622a5aae8b7558bccc0d3d3cd5e5c887d1f76da564d43e8bc99",
            )
        )
        self.assertEqual((s.info()["registers"], s.info()["fields"]), (4477, 5044))
        gpio = s.get("GPIO.OUT.DATA_ORIG")
        self.assertEqual((gpio["address"], gpio["mask"]), (0x60004004, 0x3FFFFFF))
        self.assertFalse(gpio["byte_addressable"])
        self.assertEqual(s.get("GPIO.PIN21")["address"], 0x600040C8)
        self.assert_advisory_only(s)

    def test_esp32s3(self):
        s = svd.Svd(
            self.pinned(
                self.ESP / "esp32s3.svd",
                "bdc4c25c50593f946cc4905919dc1a8ea55fdf72d3239a9925abde80ac9c1202",
            )
        )
        self.assertEqual((s.info()["registers"], s.info()["fields"]), (7949, 11727))
        self.assertFalse(s.info()["byte_addressable"])
        self.assert_advisory_only(s)

    def test_classic_esp32_invalid_vendor_field(self):
        data = self.pinned(
            self.ESP / "esp32.svd",
            "fe4cc29a9b2ef1494961638c8879348a4e0f2993a03f3a2a77da2656509698fc",
        )
        with self.assertRaisesRegex(ValueError, "field outside register"):
            svd.Svd(data)


if __name__ == "__main__":
    unittest.main()

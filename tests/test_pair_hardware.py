"""Probe the current OS, then exercise other providers with read-only data."""

import ctypes
import json
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

from tearskit import hardware as hw, pair_profile


def cache(level, kind, size, ways, sets, shared):
    return dict(level=str(level), type=kind, size=size, ways_of_associativity=str(ways),
                number_of_sets=str(sets), coherency_line_size="64", shared_cpu_list=shared)


def win_record(relation, mask, *, efficiency=0, group=0):
    """One documented logical-processor relationship record with a group mask."""
    start = 32 if relation == 0 else 40
    fmt = "<QH6x" if ctypes.sizeof(ctypes.c_void_p) == 8 else "<IH6x"
    row = bytearray(start + struct.calcsize(fmt))
    struct.pack_into("<II", row, 0, relation, len(row))
    if relation == 0:
        row[9] = efficiency
    else:
        struct.pack_into("<BBHII", row, 8, 2, 8, 64, 1 << 20, 0)
    struct.pack_into("<H", row, start - 2, 1)
    struct.pack_into(fmt, row, start, mask, group)
    return bytes(row)


class Hardware(unittest.TestCase):
    def setUp(self):
        self.proc, self.sysfs = Path("proc"), Path("sys")
        self.files = {}

        def read(path, limit=4096):
            return self.files.get(path.as_posix(), "")[:limit].strip()

        self.read = read

    def test_real_probe_is_small_and_preserves_earlier_keys(self):
        actual = hw.probe()
        self.assertTrue({
            "target", "os_version", "translated_probe", "processor", "logical_cpus",
            "performance_cores", "features", "ram_bytes", "available_estimate_bytes",
            "gpus", "cpu_worker_budget", "ram_budget_bytes", "gpu_budget_bytes",
            "graphics", "budget_policy", "cpu_details",
        }.issubset(actual))
        self.assertEqual(actual["features"], sorted(set(actual["features"])))
        self.assertLess(len(json.dumps(actual)), 6 << 10)
        self.assertGreater(actual["logical_cpus"], 0)
        self.assertGreater(actual["ram_bytes"], 0)
        self.assertLessEqual(actual["gpu_budget_bytes"], actual["ram_budget_bytes"])
        self.assertLessEqual(actual["ram_budget_bytes"], actual["ram_bytes"] // 4)
        self.assertLessEqual(actual["cpu_worker_budget"], actual["logical_cpus"])
        self.assertIn("defects", actual["observation_limits"])
        self.assertNotIn("serial", json.dumps(actual["cpu_details"]).lower())

    def test_mac_heterogeneous_caches_and_translation(self):
        values = {
            "sysctl.proc_translated": "1", "hw.optional.avx2_0": "1",
            "hw.optional.neon": "1", "hw.optional.arm.FEAT_DotProd": "1",
            "hw.optional.arm.FEAT_BF16": "0", "hw.optional.arm.FEAT_AEStype": "1",
            "hw.nperflevels": "2", "hw.physicalcpu": "8", "hw.logicalcpu": "8",
            "hw.perflevel0.name": "Performance", "hw.perflevel0.physicalcpu": "4",
            "hw.perflevel0.l2cachesize": "12582912", "hw.perflevel0.cpusperl2": "4",
            "hw.perflevel1.name": "Efficiency", "hw.perflevel1.physicalcpu": "4",
            "hw.perflevel1.l2cachesize": "4194304", "hw.cpufamily": "458787763",
            "hw.memsize": str(8 << 30), "machdep.cpu.brand_string": "Apple M1",
            "hw.serial": "redacted",
        }
        gpu = dict(name="Test", backend="metal", working_set_bytes=8 << 30,
                   max_buffer_bytes=1 << 30, unified=True)
        vm = "page size of 16384 bytes\nPages free: 32768.\nPages inactive: 65536."
        with patch.object(hw, "_mac_values", return_value=values), patch.object(
            hw, "_metal", return_value=gpu
        ), patch.object(hw, "_run", return_value=vm), patch.object(
            hw.platform, "system", return_value="Darwin"
        ), patch.object(hw.platform, "machine", return_value="x86_64"):
            data = hw.probe()
        self.assertEqual(data["target"], "macos-arm64")
        self.assertTrue(data["translated_probe"])
        self.assertEqual(data["features"], ["dotprod", "neon"])
        self.assertEqual(data["cpu_details"]["manufacturer"], "Apple")
        self.assertEqual(data["cpu_details"]["model"], "M1")
        first, second = data["cpu_details"]["clusters"]
        self.assertEqual(first["l2_bytes"], 12 << 20)
        self.assertEqual(second["l2_bytes"], 4 << 20)
        self.assertEqual(first["cpus_per_l2"], 4)
        self.assertEqual(data["gpu_budget_bytes"], (32768 + 65536) * 16384 // 4)
        self.assertNotIn("redacted", json.dumps(data))

    def test_mac_intel_feature_aliases_and_missing_metal(self):
        values = {
            "machdep.cpu.vendor": "GenuineIntel", "machdep.cpu.model": "123",
            "machdep.cpu.stepping": "4", "machdep.cpu.microcode_version": "50",
            "hw.optional.sse4_2": "1", "hw.optional.avx2_0": "1", "hw.memsize": "4096",
        }
        with patch.object(hw, "_mac_values", return_value=values), patch.object(
            hw, "_metal", return_value={}
        ), patch.object(hw, "_run", return_value=""):
            data = hw._darwin("x86_64")
        self.assertTrue({"avx2", "sse4.2"}.issubset(data["features"]))
        self.assertEqual(data["cpu_details"]["microcode"], 50)
        self.assertEqual(data["cpu_details"]["manufacturer"], "Intel")
        self.assertEqual(data["gpus"], [])

    def add_caches(self, cpu, *entries):
        for i, fields in enumerate(entries):
            prefix = f"sys/devices/system/cpu/cpu{cpu}/cache/index{i}/"
            self.files.update({prefix + k: v for k, v in fields.items()})

    def linux_cpu(self, allowed):
        indexes = {
            Path(name).parent for name in self.files if "/cache/index" in name
        }

        def glob(folder, pattern):
            return [p for p in indexes if p.parent.parent == folder and p.match(pattern)]

        with patch.object(hw, "_read", self.read), patch.object(Path, "glob", glob):
            return hw._linux_cpu(self.proc, self.sysfs, allowed)

    def test_linux_intersects_permitted_cores_and_deduplicates_smt(self):
        self.files["proc/cpuinfo"] = "\n\n".join(
            f"processor : {i}\nmodel name : Desktop\nvendor_id : GenuineIntel\n"
            f"physical id : 0\ncore id : {i // 2}\ncpu family : 6\nmodel : 150\nstepping : 3\n"
            f"microcode : 0x103\nflags : {flags}\nSerial : private\ncpu MHz : 4000"
            for i, flags in enumerate(["sse", "sse4_2 avx2 avx512f", "sse4_2 avx2", "avx2 sse4_2"])
        )
        self.add_caches(1, cache(2, "Unified", "2M", 16, 2048, "0-1,4,8-9"))
        data = self.linux_cpu({1, 2, 3})
        self.assertEqual(data["features"], {"sse4_2", "sse4.2", "avx2"})
        self.assertEqual(data["logical_cpus"], 3)
        info = data["cpu_details"]
        self.assertEqual(info["physical_cores"], 2)
        self.assertEqual(info["microcode"], "0x103")
        self.assertEqual((info["family"], info["model"], info["stepping"]), (6, 150, 3))
        self.assertEqual(info["caches"][0], dict(
            level=2, type="unified", bytes=2 << 20, line_bytes=64, ways=16, sets=2048,
            shared_logical_cpus=5,
        ))
        self.assertNotIn("cache_domains", info)
        self.assertNotIn("private", str(data))
        self.assertNotIn("4000", str(data))
        self.assertEqual(self.linux_cpu({1, 2, 7})["features"], set())
        self.assertEqual(self.linux_cpu(None)["features"], set())

    def test_linux_cache_domains_follow_affinity_without_exposing_cpu_lists(self):
        self.files["proc/cpuinfo"] = "\n\n".join(
            f"processor : {i}\nphysical id : 0\ncore id : {i // 2}" for i in range(8)
        )
        for i in range(8):
            prefix = f"sys/devices/system/cpu/cpu{i}/"
            first = (i // 2) * 2
            siblings = f"{first}-{first + 1}"
            self.files[prefix + "topology/cluster_id"] = "65535"
            self.files[prefix + "topology/cluster_cpus_list"] = siblings
            self.add_caches(
                i, cache(2, "Unified", "1M", 8, 2048, siblings),
                cache(3, "Unified", "8M", 16, 8192, "0-3" if i < 4 else "4-7"),
            )

        same, split = self.linux_cpu({0, 2}), self.linux_cpu({0, 4})
        self.assertEqual(same, self.linux_cpu({4, 6}))
        self.assertNotEqual(
            pair_profile.classes(same)["cpu_class"], pair_profile.classes(split)["cpu_class"]
        )
        self.assertEqual(same["cpu_details"]["cache_domains"], {"l2": 2, "l3": 1})
        info = split["cpu_details"]
        self.assertEqual(info["cache_domains"], {"l2": 2, "l3": 2})
        self.assertEqual(info["clusters"][0]["cluster_count"], 2)
        self.assertEqual(info["clusters"][0]["l3_bytes"], 8 << 20)
        self.assertEqual(info["caches"], same["cpu_details"]["caches"])
        self.assertEqual(info["caches"][1]["shared_logical_cpus"], 4)
        self.assertNotIn("65535", json.dumps(info))
        self.assertNotIn("0-3", json.dumps(info))
        self.assertEqual(self.linux_cpu({0, 1})["cpu_details"]["clusters"][0]["cluster_count"], 1)
        incomplete = self.linux_cpu({0, 8})["cpu_details"]
        self.assertTrue(incomplete["truncated"])
        self.assertNotIn("cache_domains", incomplete)

    def test_linux_omits_unverified_domains_independently(self):
        self.files["proc/cpuinfo"] = "\n\n".join(
            f"processor : {i}\nphysical id : 0\ncore id : {i}" for i in range(2)
        )
        for i in range(2):
            prefix = f"sys/devices/system/cpu/cpu{i}/"
            self.files[prefix + "cpu_capacity"] = str(512 * (i + 1))
            self.files[prefix + "topology/cluster_id"] = "65535"
            self.add_caches(
                i, cache(1, "Data", "32K", 8, 64, str(i)),
                cache(1, "Instruction", "32K", 8, 64, "0-1" if i == 0 else "0,1"),
            )
        info = self.linux_cpu(None)["cpu_details"]
        self.assertEqual(info["cache_domains"], {"l1d": 2, "l1i": 1})
        self.assertTrue(all("cluster_count" not in c for c in info["clusters"]))
        for invalid in ("", "0", "1", "1-", "1-0", "0-1,1"):
            with self.subTest(shared=invalid):
                self.files["sys/devices/system/cpu/cpu1/cache/index1/shared_cpu_list"] = invalid
                info = self.linux_cpu({0, 1})["cpu_details"]
                self.assertEqual(info["cache_domains"], {"l1d": 2})

        # Do not mix a partial cluster list with numeric IDs.
        for i in range(2):
            prefix = f"sys/devices/system/cpu/cpu{i}/"
            self.files[prefix + "cpu_capacity"] = "512"
            self.files[prefix + "topology/cluster_id"] = "0"
        self.files["sys/devices/system/cpu/cpu0/topology/cluster_cpus_list"] = "0-1"
        self.assertNotIn("cluster_count", self.linux_cpu(None)["cpu_details"]["clusters"][0])

    def test_linux_arm_preserves_aliases_and_distinguishes_core_classes(self):
        self.files["proc/cpuinfo"] = "\n\n".join(
            f"processor : {i}\nCPU architecture : 8\nCPU implementer : 0x41\n"
            f"CPU part : {part}\nCPU revision : 1\nCPU variant : 0x2\nFeatures : {flags}"
            for i, (part, flags) in enumerate([
                ("0xd03", "asimd asimddp atomics"), ("0xd09", "asimd asimddp atomics sve")
            ])
        )
        for i in range(2):
            prefix = f"sys/devices/system/cpu/cpu{i}/"
            self.files[prefix + "cpu_capacity"] = str(512 * (i + 1))
            self.files[prefix + "topology/physical_package_id"] = "0"
            self.files[prefix + "topology/core_id"] = str(i)
            self.files[prefix + "topology/cluster_id"] = str(10 + i)
        data = self.linux_cpu({0, 1})
        self.assertEqual(data["features"], {"neon", "asimd", "asimddp", "dotprod", "lse", "atomics"})
        info = data["cpu_details"]
        self.assertEqual(info["implementer"], "0x41")
        self.assertEqual(info["architecture_revision"], "8")
        self.assertEqual(info["physical_cores"], 2)
        self.assertNotIn("part", info)
        self.assertEqual([r["capacity"] for r in info["clusters"]], [512, 1024])
        self.assertEqual([r["cluster_count"] for r in info["clusters"]], [1, 1])
        self.assertEqual([r["part"] for r in info["clusters"]], ["0xd03", "0xd09"])

    def test_linux_nested_limits_old_and_new_cgroups(self):
        self.files = {
            "proc/meminfo": "MemTotal: 1048576 kB\nMemAvailable: 524288 kB",
            "proc/self/cgroup": "0::/parent/child\n8:memory:/old\n4:cpu:/other\n",
            "sys/fs/cgroup/memory.max": "max",
            "sys/fs/cgroup/parent/memory.max": "8192",
            "sys/fs/cgroup/parent/memory.current": "8000",
            "sys/fs/cgroup/parent/child/memory.max": "4096",
            "sys/fs/cgroup/parent/child/memory.current": "1024",
            "sys/fs/cgroup/memory/old/memory.limit_in_bytes": "2048",
            "sys/fs/cgroup/memory/old/memory.usage_in_bytes": "1024",
        }
        with patch.object(hw, "_read", self.read):
            data = hw._linux_memory(self.proc, self.sysfs)
        self.assertEqual(data, dict(physical_ram_bytes=1 << 30, ram_bytes=2048,
                                    available_estimate_bytes=192))

    def test_linux_drm_card_reports_do_not_include_connector_or_bus_paths(self):
        self.files = {
            "sys/class/drm/card1/device/vendor": "0x1002",
            "sys/class/drm/card1/device/device": "0xaaaa",
            "sys/class/drm/card1/device/mem_info_vram_total": str(1 << 30),
            "sys/class/drm/card1/device/serial": "private",
        }
        cards = [Path("sys/class/drm/card1"), Path("sys/class/drm/card1-HDMI-A-1")]
        with patch.object(hw, "_read", self.read), patch.object(Path, "glob", return_value=cards):
            gpus = hw._linux_gpus(self.sysfs)
        self.assertEqual(gpus, [dict(name="0x1002:0xaaaa", backend="drm", vram_bytes=1 << 30)])

    def test_windows_group_masks_cache_records_and_core_classes(self):
        rows = b"".join([
            win_record(0, 0b11, efficiency=8),
            win_record(0, 0b100),
            win_record(0, 0b1, group=1),
            win_record(2, 0b11),
            win_record(2, 0b100),
            struct.pack("<II", 300, 8),
        ])
        self.assertEqual(hw._win_topology(rows)["physical_cores"], 3)
        details = hw._win_topology(rows, {0: 0b101})
        self.assertEqual(details["physical_cores"], 2)
        self.assertEqual([c["logical_cpus"] for c in details["clusters"]], [1, 1])
        self.assertEqual([c["efficiency_class"] for c in details["clusters"]], [8, 0])
        self.assertEqual(details["caches"][0]["instances"], 2)
        self.assertEqual(details["caches"][0]["bytes"], 1 << 20)
        self.assertEqual(hw._win_topology(rows[:20]), {})
        self.assertEqual(hw._win_topology(bytes(80)), {})

    def test_windows_architecture_and_registry_allowlist(self):
        class Api:
            @staticmethod
            def IsProcessorFeaturePresent(index):
                return index in (19, 38, 40, 43)

        self.assertEqual(hw._win_features(Api, "arm64"), {"neon", "dotprod"})
        self.assertEqual(hw._win_features(Api, "x86_64"), {"sse4.2", "avx2"})
        cpu = hw._win_cpu({
            "VendorIdentifier": "AuthenticAMD",
            "Identifier": "AMD64 Family 25 Model 80 Stepping 2, private",
            "Update Revision": bytes.fromhex("0000000001000000"),
            "UniqueId": "private",
        })
        self.assertEqual(cpu, dict(manufacturer="AMD", family=25, model=80, stepping=2,
                                   microcode_registry_hex="0000000001000000"))
        self.assertEqual(hw._win_cpu({"Identifier": "ARMv8 Revision 4"}),
                         dict(architecture_revision="8", revision=4))

    def test_extreme_inventory_is_capped_independently_of_dynamic_memory(self):
        def probe(free):
            return dict(
                processor="CPU", logical_cpus=4096, features=hw._ISA,
                cpu_details={"caches": [{"sets": n, "type": "instruction"} for n in range(120)],
                             "clusters": [{"name": "E" * 24} for _ in range(6)]},
                ram_bytes=1 << 40, available_estimate_bytes=free,
                gpus=[{"name": "GPU" * 1000, "backend": "display-class", "vram_bytes": 1 << 36}
                      for _ in range(128)],
            )

        with patch.object(hw.platform, "system", return_value="Linux"), patch.object(
            hw, "_linux", side_effect=[probe(1 << 38), probe(0)]
        ):
            first, second = hw.probe(), hw.probe()
        self.assertEqual(first["cpu_details"], second["cpu_details"])
        self.assertTrue(first["cpu_details"]["truncated"])
        self.assertEqual(first["gpu_count"], 128)
        self.assertEqual(len(first["gpus"]), 3)
        self.assertTrue(first["gpus_truncated"])
        self.assertLess(len(json.dumps(first)), 6 << 10)


if __name__ == "__main__":
    unittest.main()

"""Read-only host capabilities. No serials, chip IDs, instruction probes or bus scans.

Feature names describe OS reports. A capability never proves that an arbitrary
application is safe or that a given implementation will be faster.
"""

import ctypes as C
import json
import os
import platform
import re
import struct
import subprocess as sp
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

# Only return known ISA names, never arbitrary strings from the CPU flags field.
# Keep the original Linux spellings as well as portable aliases used by editors.
_ISA = frozenset("""
    neon asimd dotprod asimddp fp fp16 fphp asimdhp crc32 pmull aes sha1 sha2
    sha256 sha3 sha512 lse lse2 atomics rdm asimdrdm fhm asimdfhm fcma jscvt
    lrcpc lrcpc2 dcpop dcpodp flagm flagm2 frintts i8mm bf16 bti pauth
    sve sve2 sve2p1 sveaes svebf16 svei8mm svepmull svesha3 svesm4
    sme sme2 sme2p1 sme_i8i32 sme_f32f32 armv8 armv8_crypto
    mmx sse sse2 sse3 ssse3 sse4_1 sse4_2 sse4.1 sse4.2
    avx avx2 f16c fma avx_vnni avx512f avx512dq avx512cd avx512bw avx512vl
    avx512_vnni avx512_bf16 avx512_fp16 bmi1 bmi2 lzcnt popcnt erms
    pclmulqdq sha_ni vaes vpclmulqdq gfni movbe adx
""".split())
_ALIASES = {
    "asimd": "neon", "asimddp": "dotprod", "sse4_1": "sse4.1", "sse4_2": "sse4.2",
    "pni": "sse3", "atomics": "lse", "avx1.0": "avx", "avx2.0": "avx2",
}
_MAX_GPUS = 3


def _features(names):
    result = set()
    for raw in names:
        key = raw.lower()
        result.add(key)
        result.add(_ALIASES.get(key, key))
    return result & _ISA


def _label(value, limit=80):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).encode("ascii", "replace").decode()[:limit]


def _number(value):
    text = str(value).strip()
    if re.fullmatch(r"[0-9]{1,20}", text):
        return int(text)
    return None


def _hex_or_decimal(value, limit=24):
    if isinstance(value, str) and re.fullmatch(r"(?:0x)?[0-9a-fA-F]+", value):
        return value[:limit]
    return None


def _present(**values):
    return {k: v for k, v in values.items() if v is not None and v != "" and v != []}


def _vendor(name):
    name = _label(name, 32)
    return {"GenuineIntel": "Intel", "AuthenticAMD": "AMD"}.get(name, name)


def _bounded(details):
    # Bound stable components independently, so changing available RAM or GPU
    # allocations cannot change which CPU information fits in the report.
    for field in ("caches", "clusters"):
        while details.get(field) and len(json.dumps(details)) > 2100:
            details[field].pop()
            details["truncated"] = True
    return _present(**details)


def _run(*args):
    try:
        return sp.check_output(args, text=True, timeout=5, stderr=sp.DEVNULL).strip()
    except (OSError, sp.SubprocessError, UnicodeError):
        return ""


def _metal():
    """Default Metal device only. Check selectors before querying optional properties."""
    try:
        api = C.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
        objc = C.CDLL("/usr/lib/libobjc.A.dylib")
        pointer = C.c_void_p
        api.MTLCreateSystemDefaultDevice.restype = pointer
        device = api.MTLCreateSystemDefaultDevice()
        if not device:
            return {}
        selector = objc.sel_registerName
        selector.argtypes = [C.c_char_p]
        selector.restype = pointer
        responds = C.CFUNCTYPE(C.c_bool, pointer, pointer, pointer)(("objc_msgSend", objc))

        def get(obj, name, kind):
            return C.CFUNCTYPE(kind, pointer, pointer)(("objc_msgSend", objc))(
                obj, selector(name)
            )

        try:
            label = get(get(device, b"name", pointer), b"UTF8String", C.c_char_p)
            gpu = dict(name=_label(label.decode(errors="replace")), backend="metal")
            for key, name, kind in [
                ("unified", b"hasUnifiedMemory", C.c_bool),
                ("low_power", b"isLowPower", C.c_bool),
                ("headless", b"isHeadless", C.c_bool),
                ("removable", b"isRemovable", C.c_bool),
                ("working_set_bytes", b"recommendedMaxWorkingSetSize", C.c_uint64),
                ("in_use_by_probe_bytes", b"currentAllocatedSize", C.c_uint64),
                ("max_buffer_bytes", b"maxBufferLength", C.c_size_t),
                ("max_threadgroup_bytes", b"maxThreadgroupMemoryLength", C.c_size_t),
            ]:
                if responds(device, selector(b"respondsToSelector:"), selector(name)):
                    gpu[key] = get(device, name, kind)
            return gpu
        finally:
            get(device, b"release", None)
    except (AttributeError, OSError, ValueError):
        return {}


def _mac_values():
    # sysctl -i omits unknown keys. Never ask for a complete system dump.
    fields = (
        "sysctl.proc_translated machdep.cpu.brand_string machdep.cpu.vendor "
        "machdep.cpu.family machdep.cpu.model machdep.cpu.stepping "
        "machdep.cpu.microcode_version hw.memsize hw.physicalcpu hw.logicalcpu "
        "hw.cpufamily hw.cpusubfamily hw.cpusubtype hw.cachelinesize hw.nperflevels "
        "hw.l1icachesize hw.l1dcachesize hw.l2cachesize hw.l3cachesize "
        "hw.optional.arm64 hw.optional.neon hw.optional.arm"
    ).split()
    fields.extend("hw.perflevel%d" % i for i in range(6))
    fields.extend(
        "hw.optional." + f for f in
        "mmx sse sse2 sse3 ssse3 sse4_1 sse4_2 avx1_0 avx2_0 fma bmi1 bmi2 "
        "avx512f avx512cd avx512dq avx512bw avx512vl aes popcnt".split()
    )
    output = _run("/usr/sbin/sysctl", "-i", *fields)
    return dict(line.split(": ", 1) for line in output.splitlines() if ": " in line)


def _darwin(arch):
    values = _mac_values()

    def num(key):
        return _number(values.get(key))

    translated = num("sysctl.proc_translated") == 1
    if translated or num("hw.optional.arm64") == 1:
        arch = "arm64"
    cpu = _label(values.get("machdep.cpu.brand_string")) or arch
    vendor = _vendor(values.get("machdep.cpu.vendor"))
    model = num("machdep.cpu.model")
    if cpu.startswith("Apple ") and arch == "arm64":
        vendor = "Apple"
        model = cpu.removeprefix("Apple ")
    groups = []
    for i in range(min(6, num("hw.nperflevels") or 0)):
        p = f"hw.perflevel{i}."
        row = _present(
            name=_label(values.get(p + "name"), 24),
            physical_cores=num(p + "physicalcpu"),
            logical_cpus=num(p + "logicalcpu"),
            l1i_bytes=num(p + "l1icachesize"), l1d_bytes=num(p + "l1dcachesize"),
            l2_bytes=num(p + "l2cachesize"), cpus_per_l2=num(p + "cpusperl2"),
            l3_bytes=num(p + "l3cachesize"), cpus_per_l3=num(p + "cpusperl3"),
        )
        if row:
            groups.append(row)
    details = _present(
        manufacturer=vendor, family=num("machdep.cpu.family") or num("hw.cpufamily"),
        model=model, stepping=num("machdep.cpu.stepping"),
        microcode=num("machdep.cpu.microcode_version"),
        cpu_subtype=num("hw.cpusubtype"), cpu_subfamily=num("hw.cpusubfamily"),
        physical_cores=num("hw.physicalcpu"), cache_line_bytes=num("hw.cachelinesize"),
        clusters=groups,
    )
    if not groups:
        details.update(_present(
            l1i_bytes=num("hw.l1icachesize"), l1d_bytes=num("hw.l1dcachesize"),
            l2_bytes=num("hw.l2cachesize"), l3_bytes=num("hw.l3cachesize"),
        ))
    flags = []
    for key, value in values.items():
        if value == "1" and key.startswith("hw.optional."):
            name = key[12:]
            if arch == "arm64":
                if name.startswith("arm."):
                    name = name[4:].removeprefix("FEAT_")
                elif name != "neon":
                    continue
            flags.append({"avx1_0": "avx", "avx2_0": "avx2"}.get(name, name))
    vm = _run("/usr/bin/vm_stat")
    pages = re.search(r"page size of (\d+)", vm)
    free = int(pages[1]) * sum(
        int(n) for n in re.findall(r"Pages (?:free|inactive):\s+(\d+)", vm)
    ) if pages else 0
    gpu = _metal()
    return dict(
        arch=arch, processor=cpu, cpu_details=details, translated_probe=translated,
        logical_cpus=num("hw.logicalcpu"), performance_cores=num("hw.perflevel0.physicalcpu"),
        features=_features(flags), feature_scope="system",
        ram_bytes=num("hw.memsize") or 0, available_estimate_bytes=free,
        gpus=[gpu] if gpu else [],
    )


def _read(path, limit=4096):
    try:
        with path.open("r", encoding="utf-8", errors="replace") as src:
            return src.read(limit).strip()
    except OSError:
        return ""


def _linux_memory(proc, sysfs):
    mem = {
        k: int(v) * 1024
        for k, v in re.findall(r"^(\w+):\s+(\d+) kB", _read(proc / "meminfo", 65536), re.M)
    }
    installed = total = mem.get("MemTotal", 0)
    free = mem.get("MemAvailable", mem.get("MemFree", 0))
    cgroup = sysfs / "fs/cgroup"
    groups = [(cgroup, "memory.max", "memory.current"),
              (cgroup / "memory", "memory.limit_in_bytes", "memory.usage_in_bytes")]
    for line in _read(proc / "self/cgroup", 65536).splitlines():
        fields = line.split(":", 2)
        if len(fields) != 3:
            continue
        _, controllers, name = fields
        if controllers and "memory" not in controllers.split(","):
            continue
        path = PurePosixPath(name)
        if not path.is_absolute() or ".." in path.parts or "\\" in name:
            continue
        base, maximum, current = groups[1 if controllers else 0]
        for part in path.parts[1:33]:
            base = base / part
            groups.append((base, maximum, current))
    for folder, maximum, current in groups:
        limit = _number(_read(folder / maximum))
        if limit is not None and limit <= installed:
            total = min(total, limit)
            used = _number(_read(folder / current))
            free = min(free, max(0, limit - (used or 0)))
    return dict(ram_bytes=total, physical_ram_bytes=installed, available_estimate_bytes=free)


def _linux_gpus(sysfs):
    result = []
    for card in sorted((sysfs / "class/drm").glob("card[0-9]*")):
        if not re.fullmatch("card[0-9]+", card.name):
            continue
        dev = card / "device"
        vendor, model = _read(dev / "vendor"), _read(dev / "device")
        if not all(re.fullmatch(r"0x[0-9a-fA-F]{4}", s) for s in (vendor, model)):
            continue
        # These are model codes shared by all cards of this kind.
        gpu = dict(name=vendor + ":" + model, backend="drm",
                   vram_bytes=_number(_read(dev / "mem_info_vram_total")))
        gpu.update(_present(
            visible_vram_bytes=_number(_read(dev / "mem_info_vis_vram_total")),
            gtt_bytes=_number(_read(dev / "mem_info_gtt_total")),
        ))
        result.append(gpu)
    return result


def _cache_bytes(text):
    value = re.fullmatch(r"(\d{1,12})([KMG]?)B?", text.upper())
    if value:
        return int(value[1]) << {"": 0, "K": 10, "M": 20, "G": 30}[value[2]]


def _cpu_ranges(text):
    # Normalize sorted kernel CPU lists without expanding arbitrary ranges.
    if len(text) >= 4096:  # _read may have cut off the final range.
        return ()
    ranges = []
    for group in text.split(","):
        start, sep, end = group.partition("-")
        lo, hi = _number(start), _number(end if sep else start)
        if lo is None or hi is None or hi < lo or (ranges and lo <= ranges[-1][1]):
            return ()
        if ranges and lo == ranges[-1][1] + 1:
            lo = ranges.pop()[0]
        ranges.append((lo, hi))
    return tuple(ranges)


def _domain_count(lists):
    # Every CPU must report itself, and distinct sharing groups must be disjoint.
    for cpu, ranges in lists.items():
        if not any(lo <= cpu <= hi for lo, hi in ranges):
            return None
    groups = set(lists.values())
    spans = sorted(span for group in groups for span in group)
    if any(a[1] >= b[0] for a, b in zip(spans, spans[1:])):
        return None
    return len(groups)


def _linux_cluster_count(group):
    lists = {cpu: _read(folder / "topology/cluster_cpus_list") for cpu, folder, _ in group}
    if any(lists.values()):
        return _domain_count({cpu: _cpu_ranges(text) for cpu, text in lists.items()})
    # Older kernels may only supply package-relative IDs. 65535 can mean unknown.
    ids = set()
    for _, folder, (package, _) in group:
        cluster = _number(_read(folder / "topology/cluster_id"))
        if package is None or cluster in (None, 65535):
            return None
        ids.add((package, cluster))
    return len(ids)


def _linux_caches(folder, sample):
    for index in sorted(folder.glob("cache/index[0-9]*"))[:8]:
        level = _number(_read(index / "level"))
        kind = _read(index / "type").lower()
        if not level or kind not in ("data", "instruction", "unified"):
            continue
        suffix = {"unified": "", "data": "d", "instruction": "i"}[kind]
        shared = _cpu_ranges(_read(index / "shared_cpu_list"))
        size = _cache_bytes(_read(index / "size")) if sample else None
        cache = None
        if size:
            cache = _present(
                level=level, type=kind, bytes=size,
                line_bytes=_number(_read(index / "coherency_line_size")),
                ways=_number(_read(index / "ways_of_associativity")),
                sets=_number(_read(index / "number_of_sets")),
                shared_logical_cpus=sum(hi - lo + 1 for lo, hi in shared) or None,
            )
        yield f"l{level}{suffix}", shared, cache


def _linux_cpu(proc, sysfs, allowed):
    records = {}
    for block in re.split(r"\n\s*\n", _read(proc / "cpuinfo", 16 << 20)):
        fields = {}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            fields[key.strip().lower()] = value.strip()
        index = _number(fields.get("processor"))
        if index is not None and (allowed is None or index in allowed):
            records[index] = fields
    flags = None
    physical = set()
    classes = defaultdict(list)
    for index, row in sorted(records.items()):
        own = _features((row.get("flags") or row.get("features", "")).split())
        flags = own if flags is None else flags & own
        folder = sysfs / ("devices/system/cpu/cpu%d" % index)
        package = _number(row.get("physical id"))
        core = _number(row.get("core id"))
        if package is None or core is None:
            package = _number(_read(folder / "topology/physical_package_id"))
            core = _number(_read(folder / "topology/core_id"))
        physical.add((package, core))
        key = (
            _hex_or_decimal(row.get("cpu part")), _number(row.get("model")),
            _number(_read(folder / "cpu_capacity")), _number(_read(folder / "topology/core_type")),
            _hex_or_decimal(row.get("cpu variant")), _number(row.get("cpu revision")),
            _number(row.get("stepping")), _hex_or_decimal(row.get("microcode")),
        )
        classes[key].append((index, folder, (package, core)))
    complete = allowed is None or records.keys() == allowed
    if not complete:
        flags = set()  # Never assume that unseen cores share a feature.
    caches, clusters = [], []
    sharing = defaultdict(dict)
    for key, group in list(classes.items())[:6]:
        part, model, capacity, kind, variant, revision, stepping, microcode = key
        cores = {core for _, _, core in group}
        summary = _present(
            part=part, model=model, capacity=capacity, core_type=kind,
            variant=variant, revision=revision, stepping=stepping, microcode=microcode,
            cluster_count=_linux_cluster_count(group) if complete else None,
            logical_cpus=len(group), physical_cores=len(cores) if all(
                None not in core for core in cores
            ) else None,
        )
        for position, (cpu, folder, _) in enumerate(group):
            for name, shared, cache in _linux_caches(folder, sample=position == 0):
                # Multiple entries for one CPU at the same level/type are ambiguous.
                lists = sharing[name]
                lists[cpu] = shared if cpu not in lists else ()
                if not cache:
                    continue
                if cache not in caches:
                    caches.append(cache)
                summary[name + "_bytes"] = cache["bytes"]
        clusters.append(summary)

    # Count domains touched by allowed CPUs across core classes, independently
    # of the sampled cache sizes and full hardware sharing widths.
    cache_domains = {}
    for name, lists in sharing.items():
        if not complete or lists.keys() != records.keys():
            continue
        count = _domain_count(lists)
        if count:
            cache_domains[name] = count

    def common(key):
        values = {row.get(key) for row in records.values()}
        return values.pop() if len(values) == 1 else None

    details = _present(
        manufacturer=_vendor(common("vendor_id")),
        implementer=_hex_or_decimal(common("cpu implementer")),
        family=_number(common("cpu family")), model=_number(common("model")),
        part=_hex_or_decimal(common("cpu part")), variant=_hex_or_decimal(common("cpu variant")),
        architecture_revision=_label(common("cpu architecture"), 16),
        revision=_number(common("cpu revision")), stepping=_number(common("stepping")),
        microcode=_hex_or_decimal(common("microcode")),
        physical_cores=len(physical) if complete and physical and all(
            None not in core for core in physical
        ) else None,
        clusters=clusters if len(classes) > 1 or any(
            "capacity" in c or "cluster_count" in c for c in clusters
        ) else [],
        caches=caches, cache_scope="one sample per core class" if caches else None,
        cache_domains=cache_domains or None,
    )
    if len(classes) > 6 or not complete:
        details["truncated"] = True
    cpu = _label(common("model name") or common("hardware"))
    return dict(
        processor=cpu, cpu_details=details, features=flags or set(),
        feature_scope="allowed CPU intersection" if allowed else "visible CPU intersection",
        logical_cpus=len(allowed) if allowed is not None else len(records),
    )


def _linux():
    proc, sysfs = Path("/proc"), Path("/sys")
    try:
        allowed = os.sched_getaffinity(0)
    except (AttributeError, OSError):
        allowed = None
    return dict(
        **_linux_cpu(proc, sysfs, allowed), **_linux_memory(proc, sysfs),
        gpus=_linux_gpus(sysfs),
    )


def _win_features(api, arch):
    # IsProcessorFeaturePresent exposes system-wide support, with separate
    # constants for each architecture. Do not mix emulated and native ISAs.
    feature_numbers = {
        "x86_64": {
            3: "mmx", 6: "sse", 10: "sse2", 13: "sse3", 36: "ssse3",
            37: "sse4.1", 38: "sse4.2", 39: "avx", 40: "avx2",
            41: "avx512f", 42: "erms",
        },
        "arm64": {
            19: "neon", 29: "armv8", 30: "armv8_crypto", 31: "crc32", 34: "lse",
            43: "dotprod", 44: "jscvt", 45: "lrcpc", 46: "sve", 47: "sve2",
            48: "sve2p1", 49: "sveaes", 50: "svepmull", 52: "svebf16",
            55: "svesha3", 56: "svesm4", 57: "svei8mm",
        },
    }
    return {f for n, f in feature_numbers.get(arch, {}).items() if api.IsProcessorFeaturePresent(n)}


def _win_topology(data, allowed=None):
    """Read SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX, respecting each record size."""
    classes = defaultdict(list)
    caches = Counter()
    offset = 0
    mask = struct.Struct("<QH6x" if C.sizeof(C.c_void_p) == 8 else "<IH6x")
    while offset + 8 <= len(data):
        relation, size = struct.unpack_from("<II", data, offset)
        if size < 8 or offset + size > len(data):
            return {}
        row = data[offset:offset + size]
        offset += size
        if relation not in (0, 2):
            continue
        start = 32 if relation == 0 else 40
        if len(row) < start + mask.size:
            return {}
        count = struct.unpack_from("<H", row, start - 2)[0] or 1
        if start + count * mask.size > len(row):
            return {}
        threads = 0
        for i in range(count):
            bits, group = mask.unpack_from(row, start + i * mask.size)
            if allowed is not None:
                bits &= allowed.get(group, 0)
            threads += bin(bits).count("1")
        if not threads:
            continue
        if relation == 0:
            classes[row[9]].append(threads)
        else:
            level, ways, line, capacity, kind = struct.unpack_from("<BBHII", row, 8)
            if kind < 3 and capacity:
                caches[level, kind, capacity, line, ways] += 1
    levels = sorted(classes, reverse=True)
    return _present(
        truncated=True if len(levels) > 6 or len(caches) > 12 else None,
        physical_cores=sum(len(v) for v in classes.values()) or None,
        clusters=[
            dict(efficiency_class=n, physical_cores=len(classes[n]), logical_cpus=sum(classes[n]))
            for n in levels[:6]
        ],
        caches=[
            _present(level=level, type=("unified", "instruction", "data")[kind],
                     bytes=size, line_bytes=line or None, instances=n,
                     ways=ways if 0 < ways < 255 else None)
            for (level, kind, size, line, ways), n in sorted(caches.items())[:12]
        ],
    )


def _win_geometry(api):
    try:
        allowed = None
        if api.GetActiveProcessorGroupCount() == 1:
            process, system = C.c_size_t(), C.c_size_t()
            if api.GetProcessAffinityMask(C.c_void_p(-1), C.byref(process), C.byref(system)):
                allowed = {0: process.value}
        query = api.GetLogicalProcessorInformationEx
        n = C.c_uint32()
        query(0xffff, None, C.byref(n))
        if 0 < n.value <= 16 << 20:
            data = C.create_string_buffer(n.value)
            if query(0xffff, data, C.byref(n)):
                return _win_topology(data.raw[:n.value], allowed)
    except (AttributeError, OSError):
        pass
    return {}


def _win_registry(registry, key, fields):
    result = {}
    try:
        with registry.OpenKey(registry.HKEY_LOCAL_MACHINE, key) as handle:
            for field in fields:
                try:
                    result[field] = registry.QueryValueEx(handle, field)[0]
                except OSError:
                    pass
    except OSError:
        pass
    return result


def _win_cpu(values):
    # Parse only known family/model/revision fields. Never expose registry blobs.
    fields = _label(values.get("Identifier")).lower()
    details = _present(manufacturer=_vendor(values.get("VendorIdentifier")))
    for name in ("family", "model", "stepping", "revision"):
        match = re.search(r"\b" + name + r"\s+(\d{1,8})\b", fields)
        if match:
            details[name] = int(match[1])
    match = re.search(r"\barmv(\d{1,2})", fields)
    if match:
        details["architecture_revision"] = match[1]
    revision = values.get("Update Revision")
    if type(revision) is bytes and len(revision) in (4, 8) and any(revision):
        details["microcode_registry_hex"] = revision.hex()
    return details


def _windows(arch):
    import winreg

    api = C.windll.kernel32
    # MEMORYSTATUSEX and SYSTEM_INFO. Only consume documented fixed offsets.
    memory = C.create_string_buffer(64)
    struct.pack_into("<I", memory, 0, C.sizeof(memory))
    if not api.GlobalMemoryStatusEx(memory):
        raise OSError("cannot measure available RAM")
    total, free, commit, free_commit = struct.unpack_from("<4Q", memory, 8)
    info = C.create_string_buffer(64)
    api.GetNativeSystemInfo(info)
    native = {9: "x86_64", 12: "arm64"}.get(struct.unpack_from("<H", info)[0], arch)
    values = _win_registry(
        winreg, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ("VendorIdentifier", "ProcessorNameString", "Identifier", "Update Revision"),
    )
    details = dict(**_win_cpu(values), **_win_geometry(api))
    clusters = details.get("clusters", [])
    gpus = []
    for i in range(32):
        adapter = _win_registry(
            winreg,
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            + chr(92) + f"{i:04d}",
            ("DriverDesc", "HardwareInformation.qwMemorySize", "DriverVersion", "ProviderName"),
        )
        label = _label(adapter.get("DriverDesc"))
        if label:
            gpu = dict(name=label, backend="display-class",
                       vram_bytes=_number(adapter.get("HardwareInformation.qwMemorySize")))
            gpu.update(_present(driver_version=_label(adapter.get("DriverVersion"), 32),
                                provider=_label(adapter.get("ProviderName"), 32)))
            gpus.append(gpu)
    return dict(
        arch=native, translated_probe=arch != native,
        processor=_label(values.get("ProcessorNameString")),
        cpu_details=details, logical_cpus=sum(c["logical_cpus"] for c in clusters),
        performance_cores=clusters[0]["physical_cores"] if len(clusters) > 1 else None,
        features=_win_features(api, native), feature_scope="system",
        ram_bytes=total, available_estimate_bytes=free, commit_limit_bytes=commit,
        available_commit_bytes=free_commit, gpus=gpus,
    )


def probe():
    system = platform.system()
    arch = platform.machine().lower()
    arch = {"aarch64": "arm64", "amd64": "x86_64"}.get(arch, arch)
    if system == "Darwin":
        name, result = "macos", _darwin(arch)
    elif system == "Linux":
        name, result = "linux", _linux()
    elif system == "Windows":
        name, result = "windows", _windows(arch)
    else:
        raise ValueError("unsupported operating system")
    arch = result.pop("arch", arch)
    cores = result.get("logical_cpus") or os.cpu_count() or 1
    fast = result.get("performance_cores") or None
    free = min(result["available_estimate_bytes"], result["ram_bytes"])
    budget = min(result["ram_bytes"] // 4, free // 2, result.get("available_commit_bytes", free))
    gpus = result["gpus"]
    if len(gpus) > _MAX_GPUS:
        result.update(gpu_count=len(gpus), gpus_truncated=True)
    summaries = []
    for gpu in gpus[:_MAX_GPUS]:
        if len(json.dumps(gpu)) > 400:
            gpu = _present(name=_label(gpu.get("name")), backend=_label(gpu.get("backend"), 24),
                           vram_bytes=_number(gpu.get("vram_bytes")), truncated=True)
        summaries.append(gpu)
    result["gpus"] = summaries
    gpu_limit = 0
    if gpus and gpus[0].get("backend") == "metal":
        gpu_limit = min(gpus[0].get("working_set_bytes", 0) // 4,
                        gpus[0].get("max_buffer_bytes", 0), budget // 2)
    result.update(
        target=name + "-" + arch, os_version=_label(platform.release()),
        translated_probe=result.get("translated_probe", False),
        processor=result.get("processor") or arch, logical_cpus=cores, performance_cores=fast,
        cpu_details=_bounded(result["cpu_details"]), features=sorted(result["features"]),
        observation_limits="Manufacturing lot and physical defects are unknown.",
        available_estimate_bytes=free, cpu_worker_budget=min(cores, fast or max(1, cores - 1)),
        ram_budget_bytes=budget, gpu_budget_bytes=gpu_limit,
        graphics="metal" if gpu_limit else "cpu",
        budget_policy="Half estimated available memory, capped at one quarter of total. GPU budget is included.",
    )
    return result

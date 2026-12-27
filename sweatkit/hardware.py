"""Detect actual hardware. Budgets are advisory, never a reservation."""

import ctypes as C
import os
import platform
import re
import subprocess as sp
from pathlib import Path


def _run(*args):
    try:
        return sp.check_output(args, text=True, timeout=5, stderr=sp.DEVNULL).strip()
    except (OSError, sp.SubprocessError):
        return ""


def _sysctl(name):
    return _run("/usr/sbin/sysctl", "-n", name)


def _metal():
    # Query the default device. Avoid collecting serial numbers and device IDs.
    try:
        api = C.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
        objc = C.CDLL("/usr/lib/libobjc.A.dylib")
        api.MTLCreateSystemDefaultDevice.restype = C.c_void_p
        dev = api.MTLCreateSystemDefaultDevice()
        if not dev:
            return {}
        objc.sel_registerName.argtypes = [C.c_char_p]
        objc.sel_registerName.restype = C.c_void_p

        def msg(p, key, kind=C.c_uint64):
            return C.CFUNCTYPE(kind, C.c_void_p, C.c_void_p)(("objc_msgSend", objc))(
                p, objc.sel_registerName(key.encode())
            )

        return dict(
            name=msg(msg(dev, "name", C.c_void_p), "UTF8String", C.c_char_p).decode(),
            backend="metal",
            unified=bool(msg(dev, "hasUnifiedMemory", C.c_bool)),
            working_set_bytes=msg(dev, "recommendedMaxWorkingSetSize"),
            in_use_by_probe_bytes=msg(dev, "currentAllocatedSize"),
            max_buffer_bytes=msg(dev, "maxBufferLength"),
        )
    except (AttributeError, OSError, ValueError):
        return {}


def _linux():
    values = {
        k: int(v) * 1024
        for k, v in re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)
    }
    total = values["MemTotal"]
    free = values.get("MemAvailable", values.get("MemFree", 0))
    for folder, maximum, current in [
        ("/sys/fs/cgroup", "memory.max", "memory.current"),
        ("/sys/fs/cgroup/memory", "memory.limit_in_bytes", "memory.usage_in_bytes"),
    ]:
        try:
            limit = int((Path(folder) / maximum).read_text())
            used = int((Path(folder) / current).read_text())
            total = min(total, limit)
            free = min(free, max(0, limit - used))
        except (OSError, ValueError):
            pass
    gpu = []
    for d in Path("/sys/class/drm").glob("card[0-9]*/device"):
        try:
            name = (d / "vendor").read_text().strip() + ":" + (d / "device").read_text().strip()
            size = d / "mem_info_vram_total"
            gpu.append(dict(name=name, vram_bytes=int(size.read_text()) if size.exists() else None))
        except (ValueError, OSError):
            pass
    return total, free, gpu


def _windows():
    class Memory(C.Structure):
        _fields_ = [("length", C.c_uint32), ("load", C.c_uint32)] + [
            (n, C.c_uint64)
            for n in (
                "physical",
                "available",
                "page",
                "free_page",
                "virtual",
                "free_virtual",
                "extra",
            )
        ]

    m = Memory()
    m.length = C.sizeof(m)
    if not C.windll.kernel32.GlobalMemoryStatusEx(C.byref(m)):
        raise OSError("cannot measure available RAM")
    import winreg

    gpus = []
    for i in range(32):
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
                + chr(92)
                + f"{i:04d}",
            ) as k:
                name = winreg.QueryValueEx(k, "DriverDesc")[0]
                try:
                    size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                except OSError:
                    size = None
                gpus.append(
                    dict(name=str(name), vram_bytes=size if isinstance(size, int) else None)
                )
        except OSError:
            pass
    return int(m.physical), int(m.available), gpus


def probe():
    system = platform.system()
    name = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(system, system.lower())
    arch = platform.machine().lower()
    cpu = platform.processor() or arch
    cores = os.cpu_count() or 1
    flags = []
    accelerated = False
    translated = False
    fast = 0
    if system == "Darwin":
        translated = _sysctl("sysctl.proc_translated") == "1"
        if translated or _sysctl("hw.optional.arm64") == "1":
            arch = "arm64"
        cpu = _sysctl("machdep.cpu.brand_string") or cpu
        total = int(_sysctl("hw.memsize"))
        fast = int(_sysctl("hw.perflevel0.physicalcpu") or 0)
        vm = _run("/usr/bin/vm_stat")
        pages = re.search(r"page size of (\d+)", vm)
        free = (
            (
                int(pages[1])
                * sum(int(n) for n in re.findall(r"Pages (?:free|inactive):\s+(\d+)", vm))
            )
            if pages
            else 0
        )
        gpu = _metal()
        gpus = [gpu] if gpu else []
        accelerated = bool(gpu)
        features = {
            "neon": "neon",
            "dotprod": "arm.FEAT_DotProd",
            "avx2": "avx2_0",
            "sse4.2": "sse4_2",
        }
        flags = [k for k, v in features.items() if _sysctl("hw.optional." + v) == "1"]
    elif system == "Linux":
        total, free, gpus = _linux()
        if hasattr(os, "sched_getaffinity"):
            cores = len(os.sched_getaffinity(0))
        text = Path("/proc/cpuinfo").read_text()
        model = re.search(r"^(?:model name|Hardware)\s*:\s*(.*)", text, re.M)
        if model:
            cpu = model[1]
        flags = sorted(set(text.split()) & {"asimd", "asimddp", "avx2", "sse4_2", "sve", "avx512f"})
    elif system == "Windows":
        total, free, gpus = _windows()
        arch = os.getenv("PROCESSOR_ARCHITEW6432", arch).lower()
        if C.windll.kernel32.IsProcessorFeaturePresent(40):
            flags.append("avx2")
        if arch == "arm64":
            flags.append("neon")
    else:
        raise ValueError("unsupported operating system")
    arch = {"aarch64": "arm64", "amd64": "x86_64"}.get(arch, arch)
    budget = min(total // 4, free // 2)
    gpu_limit = 0
    if accelerated:
        gpu_limit = min(gpu["working_set_bytes"] // 4, gpu["max_buffer_bytes"], budget // 2)
    return dict(
        target=name + "-" + arch,
        os_version=platform.release(),
        translated_probe=translated,
        processor=cpu,
        logical_cpus=cores,
        performance_cores=fast or None,
        features=flags,
        ram_bytes=total,
        available_estimate_bytes=free,
        gpus=gpus,
        cpu_worker_budget=min(cores, fast or max(1, cores - 1)),
        ram_budget_bytes=budget,
        gpu_budget_bytes=gpu_limit,
        graphics="metal" if gpu_limit else "cpu",
        budget_policy="Half estimated available memory, capped at one quarter of total. GPU budget is included.",
    )

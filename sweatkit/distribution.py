"""Shared release allowlist. No program, workspace, cache or history traversal."""

from . import images, native
from .modules import SIZES, TARGETS, check

MODULES = (
    "__init__",
    "address",
    "author",
    "bus",
    "cli",
    "code_mode",
    "device",
    "device_compute",
    "direct",
    "distribution",
    "esp_bus",
    "esp_gpio",
    "esp_map",
    "esp_entry",
    "esp_probe",
    "esp_ram",
    "hardware",
    "history",
    "images",
    "inverse",
    "linux_bus",
    "machine",
    "mcp_binary",
    "mcp_catalog",
    "mcp_env",
    "mcp_graph",
    "mcp_stdio",
    "micro",
    "mmio",
    "model",
    "modules",
    "native",
    "native_cli",
    "network",
    "objects",
    "onboard",
    "peripherals",
    "platforms",
    "portable_abi",
    "providers",
    "reactor",
    "register_maps",
    "runtime",
    "semantics",
    "session",
    "sim",
    "starters",
    "svd",
    "svd_bind",
    "target_profile",
    "translate",
    "tuning",
    "updates",
    "vault",
    "web_panel",
    "wire",
    "xtensa",
    "xtensa_inverse",
)
PYTHON = ["sweat", *["sweatkit/" + n + ".py" for n in MODULES]]
DATA = ["sweatkit/mcp.lock", "sweatkit/esp.lock"]
SKILL = [
    "skills/sweat/" + n
    for n in (
        "SKILL.md",
        "agents/openai.yaml",
        "references/mcp.md",
        "references/devices.md",
        "references/platforms.md",
        "references/modules.md",
        "references/graphs.md",
    )
]
LICENSES = ["LICENSE", "NOTICE"]
DOCS = [
    *LICENSES,
    "README.md",
    "FEATURES.md",
    "RELEASE.md",
    "docs/COMMANDS.md",
    "docs/OPERATIONS.md",
    "docs/PLATFORM-INDEX.md",
    "ARCHITECTURE.md",
    "MCP.md",
    "FORMAT.md",
    "VALIDATION.md",
    "DEVICES.md",
    "DEVICE_MAPS.md",
    "PLATFORMS.md",
    "CANVAS.md",
    "PROVIDERS.md",
    "TARGETS.md",
    "bench/CODE_MODE.md",
    "bench/NATIVE.md",
]
SOURCES = [
    "build_reference.py",
    "build_hosts.py",
    "build_devices.py",
    "build_native.py",
    "web_release.py",
    "install.py",
    "package.py",
    "tests/panel-browser.cjs",
    "tests/bridge.cpp",
    "tests/device_compute.cpp",
    "tests/device_runner.cpp",
    "host/SweatBridge/README.md",
    "host/native_canvas.h",
    "host/sweat_service.h",
    "tests/service_caller.c",
    "host/SweatBridge/SweatBridge.ino",
    "host/SweatBridge/bridge.h",
    "host/SweatBridge/esp_hardware.h",
    "host/SweatDevice/SweatDevice.ino",
    "host/SweatDevice/runner.h",
    "host/SweatDevice/compute.h",
    "host/SweatDevice/partitions.csv",
    "tests/reference/esp_ram/xtensa.S",
    "tests/reference/esp_ram/rv32im.S",
    *[
        "host/" + name
        for name in (
            "standalone.c",
            "linux_io.h",
            "window.h",
            "kernel32.def",
            "controls.h",
            "native.S",
            "native.c",
        )
    ],
    *[
        "tests/" + name + ".py"
        for name in (
            "test_address",
            "test_direct",
            "test_devices",
            "test_device_compute",
            "test_device_runner",
            "test_esp_bus",
            "test_inverse",
            "test_linux_bus",
            "test_peripherals",
            "test_semantics",
            "test_environment",
            "test_modules",
            "emulated_hosts",
            "emulated_native",
            "test_code_mode",
            "test_mcp_graph",
            "test_mcp_stdio",
            "test_platforms",
            "test_platform_catalog",
            "test_portable_abi",
            "test_svd",
            "test_svd_bind",
            "test_register_maps",
            "test_target_api",
            "test_native_canvas",
            "test_providers",
            "test_reactor",
            "test_target_profile",
            "test_avx",
            "test_tuning",
            "test_updates",
            "test_xtensa",
            "test_xtensa_inverse",
            "test_esp_ram",
            "test_esp_gpio",
            "test_esp_entry",
            "test_esp_flash",
        )
    ],
    *[
        "bench/" + name
        for name in (
            "run.py",
            "code_mode.py",
            "measure.c",
            "compare.c",
            "compare.rs",
            "hand_arm64.S",
            "hand_x86_64.S",
        )
    ],
]
RESULTS = (
    [
        "bench/results/esp32-letterboard.json",
        "bench/results/esp32-gpio2.json",
        "bench/results/esp32-loop.json",
        "bench/results/esp32-loop-fast.json",
    ]
    + ["bench/results/linux-epyc-" + name + ".json" for name in ("avx2", "two-way", "unrolled")]
    + ["bench/results/apple-m1-" + name + ".json" for name in ("pairwise", "baseline", "dotprod")]
)


def relative(name):
    path = images.HOME / name
    check(path.is_file() and path.resolve() == path, "unavailable or redirected kit input " + name)
    return path


def packs(require_all=False):
    found = []
    inputs = ["packs/manifest.json", "packs/native/manifest.json"]
    for target in TARGETS:
        if not (images.PACKS / target).is_file():
            check(not require_all, "missing " + target)
            continue
        images.template(target)
        found.append(target)
        inputs.append("packs/" + target)
        for size in range(len(SIZES)):
            native.template(target, size)
            inputs.append(f"packs/native/{target}-{size}")
            canvas = f"packs/native/{target}-{size}-canvas"
            if require_all or (images.HOME / canvas).is_file():
                native.template(target, size, True)
                inputs.append(canvas)
    check(found, "prepare both blank host families before packaging")
    return found, inputs

"""Release allowlist for the direct native editor. No user programs or compatibility kit."""

from pathlib import Path

from . import pair_host, pair_image
from .pair_format import SLOTS, TARGETS, require, sha

HOME = Path(__file__).resolve().parents[1]
MODULES = (
    "__init__",
    "direct",
    "hardware",
    "mcp_stdio",
    "pair",
    "pair_checks",
    "pair_cli",
    "pair_env",
    "pair_format",
    "pair_host",
    "pair_image",
    "pair_io",
    "pair_live",
    "pair_mcp",
    "pair_profile",
    "pair_review",
    "pair_select",
    "pair_tune",
    "pair_workspace",
    "updates",
)
PYTHON = ["sweat", *["sweatkit/" + name + ".py" for name in MODULES]]
DATA = []
SKILL = [
    "skills/sweat/" + name
    for name in (
        "SKILL.md",
        "agents/openai.yaml",
        "references/pairs.md",
        "references/pair_mcp.md",
    )
]
LICENSES = ["LICENSE", "NOTICE"]
DOCS = [
    *LICENSES,
    "README.md",
    "FEATURES.md",
    "RELEASE.md",
    "ARCHITECTURE.md",
    "MCP.md",
    "FORMAT.md",
    "VALIDATION.md",
]
SOURCES = [
    "support/README.md",
    "install.py",
    "package.py",
    "web_release.py",
    "sweatkit/distribution.py",
    "tests/release_check.py",
    *[
        "host/" + name
        for name in (
            "native_canvas.h",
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
            "test_documentation",
            "test_pair",
            "test_pair_env",
            "test_pair_select",
            "test_pair_guard",
            "test_pair_hardware",
            "test_pair_profile",
            "test_pair_tune",
            "test_pair_image",
            "test_pair_live",
            "test_pair_mcp",
            "test_pair_mcp_review",
            "test_pair_mcp_transport",
            "test_pair_port",
            "test_updates",
        )
    ],
]
RESULTS = []


def relative(name):
    path = HOME / name
    require(
        HOME in path.parents and path.is_file() and path.resolve() == path,
        "unavailable or redirected kit input " + name,
    )
    return path


def packs(require_all=True):
    path = "support/hosts-v1.zip"
    require(
        sha(relative(path).read_bytes()) == pair_host.BANK_SHA256,
        "startup bank digest mismatch",
    )
    for target in TARGETS:
        for capacity in SLOTS:
            for kind in ("console", "canvas"):
                pair_host.template(target, kind, capacity)
    samples = "support/probes-v1.zip"
    require(
        sha(relative(samples).read_bytes()) == pair_image.PROBES_SHA256,
        "example digest mismatch",
    )
    for target in TARGETS:
        pair_image.example(target)
    return list(TARGETS), [path, samples]

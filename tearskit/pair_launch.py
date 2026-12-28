"""Explicit CLI execution of an independently trusted native Linux ELF.

This command replaces the CLI process. No recovery, map operation or MCP
request calls it. It does not confer trust or provide a sandbox.
"""

import os
import platform
import stat
import sys

from . import pair_io, recover_elf, recover_record
from .pair_format import require, sha, MAX_MAP
from .recover_file import ScanLimit, sibling


def _execute(fd, argv):
    os.execve(fd, argv, os.environ)


def launch(binary, artifact, expected, args):
    require(sys.platform == "linux" and os.execve in os.supports_fd,
            "launch requires Linux with file descriptor execution")
    architecture = {"x86_64": "x86_64", "aarch64": "arm64"}.get(platform.machine())
    require(architecture is not None, "launch requires Linux x86-64 or ARM64")
    require(not binary.name.lower().endswith(pair_io.MAP_SUFFIXES + (".bin", ".exe")),
            "select a native Linux executable")
    path, _ = sibling(binary)
    if not pair_io._exists(path) and pair_io._exists(pair_io.other_map(path)):
        path = pair_io.other_map(path)
    pair_io.check_map_slot(path)
    raw = pair_io.read(path, MAX_MAP)
    require(sha(raw) == artifact, "unexpected map artifact")
    require(raw.startswith(recover_record.MAGIC), "launch requires a descriptive SWTR1 map")
    values = recover_record.decode(raw)
    require(values["suffix"] == "", "unexpected binary suffix")
    require(values["sha256"] == expected, "unexpected binary SHA-256")
    source = recover_record.load(path, raw, None).binary
    require(source.path == binary, "unexpected binary path")

    # Recompute platform and entry from the executable, never from supplied labels.
    try:
        with source.metadata() as data:
            elf = recover_elf.describe(data) if (
                data[:7] == b"\x7fELF\x02\x01\x01" and data[7:8] in (b"\0", b"\x03")
            ) else None
    except ScanLimit:
        raise ValueError("ELF metadata exceeds inspection limits") from None
    require(elf and elf["architecture"] == architecture and elf["entry"] is not None,
            "expected a native Linux ELF with an executable entry")
    require(values["format"] == "ELF" and values["architecture"] == architecture
            and values["entry"] == elf["entry"], "map does not describe this ELF entry")
    require(os.access(binary, os.X_OK), "executable permission is required")
    with source._open() as stream:
        fd = stream.fileno()
        mode = os.fstat(fd).st_mode
        require(not mode & (stat.S_ISUID | stat.S_ISGID)
                and "security.capability" not in os.listxattr(fd),
                "privileged executables are not supported")
        require(pair_io.read(path, MAX_MAP) == raw, "map changed before launch")
        pair_io.check_map_slot(path)
        source.check()
        source._check(os.fstat(fd))
        # The kernel runs this descriptor. No shell, command string or map arguments.
        _execute(fd, [str(binary.absolute()), *args])

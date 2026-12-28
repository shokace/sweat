"""Install the public Tears kit or explicitly check, apply or roll back an update.

The release builder inserts a single pinned manifest to make install.py. Keep
this module standalone so a first installation only needs CPython and curl.
"""

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile
from pathlib import Path

BOOT = None
BASE = "https://tears-lang.org/downloads/"
SCHEMA = "tears.release.v1"
MAX_BYTES = 64 << 20
MARKER = "Tears managed launcher"
WINDOWS = os.name == "nt"
ABI = f"cp{sys.version_info.major}{sys.version_info.minor}"
ENTRY = b"""# Tears managed launcher, v2. The installer atomically switches current.json.
import json, re, runpy, sys
from pathlib import Path
root = Path(__file__).resolve().parent
active = json.loads((root / "current.json").read_bytes())["current"]
name = active["folder"]
if not re.fullmatch(r"kit-[a-zA-Z0-9_-]+", name):
    raise SystemExit("Invalid Tears install location")
if active["abi"] != "cp%d%d" % sys.version_info[:2]:
    raise SystemExit("Python has changed. Run the current Tears installer again.")
kit = root / name
sys.path.insert(0, str(kit))
sys.dont_write_bytecode = True
runpy.run_path(str(kit / "tears"), run_name="__main__")
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def version(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", value),
        "Invalid release version",
    )
    return tuple(map(int, value.split(".")))


def manifest(value):
    require(
        type(value) is dict
        and set(value) == {"schema", "version", "size", "sha256", "archive"}
        and value["schema"] == SCHEMA,
        "Unrecognized release format. Review the current installation guide.",
    )
    version(value["version"])
    digest = value["sha256"]
    require(
        isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest),
        "Invalid release digest",
    )
    require(value["archive"] == "tears-" + digest[:16] + ".zip", "Invalid archive name")
    require(
        type(value["size"]) is int and 0 < value["size"] <= MAX_BYTES,
        "Invalid release size",
    )
    return value


def fetch(name, limit):
    # No redirects or user curl settings. Both paths are local constants or
    # derived from a checked digest, never arbitrary URLs supplied by a project.
    require(
        name == "latest.json" or re.fullmatch(r"tears-[a-f0-9]{16}\.zip", name),
        "Invalid download",
    )
    cmd = [
        str(Path(os.environ["SystemRoot"]) / "System32" / "curl.exe") if WINDOWS else "curl",
        "-q",
        "--proto",
        "=https",
        "--fail",
        "--silent",
        "--show-error",
        "--connect-timeout",
        "12",
        "--max-time",
        "90",
        "--max-filesize",
        str(limit),
        "--write-out",
        "%{response_code}",
        BASE + name,
    ]
    reply = sp.check_output(cmd, timeout=100)
    require(reply[-3:] == b"200" and len(reply) <= limit + 3, "Incomplete download")
    return reply[:-3]


def latest():
    return manifest(json.loads(fetch("latest.json", 4096)))


def atomic(path, data, mode=0o600):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Unexpected install path " + str(path))
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, path)
    finally:
        if tmp is not None:
            Path(tmp.name).unlink(missing_ok=True)


def launcher(prefix):
    return prefix / "bin" / ("tears.cmd" if WINDOWS else "tears")


def launch_text(root):
    command = [sys.executable, "-IB", str(root / "launch.py")]
    if WINDOWS:
        args = ('"' + command[0] + '" -IB "' + command[2] + '"').replace("%", "%%")
        return (
            "@echo off\r\nrem "
            + MARKER
            + "\r\nsetlocal DisableDelayedExpansion\r\n"
            + args
            + " %*\r\n"
        ).encode("mbcs")
    return ("#!/bin/sh\n# " + MARKER + "\nexec " + shlex.join(command) + ' "$@"\n').encode()


def read(path):
    require(
        not path.is_symlink() and (not path.exists() or path.is_file()),
        "Unsafe path " + str(path),
    )
    return path.read_bytes() if path.exists() else None


def state(root):
    data = read(root / "current.json")
    if data is None:
        return None
    pair = json.loads(data)
    require(
        type(pair) is dict and set(pair) == {"current", "previous"},
        "Invalid install state",
    )
    for item in (pair["current"], pair["previous"]):
        if item is None and pair["current"] is not None:
            continue
        require(
            type(item) is dict
            and set(item) == {"folder", "abi", "release", "tree"}
            and isinstance(item["folder"], str)
            and re.fullmatch(r"kit-[a-zA-Z0-9_-]{1,48}", item["folder"])
            and isinstance(item["abi"], str)
            and re.fullmatch(r"cp3[0-9]{1,2}", item["abi"])
            and isinstance(item["tree"], str)
            and re.fullmatch("[0-9a-f]{64}", item["tree"]),
            "Invalid installation receipt",
        )
        manifest(item["release"])
    return pair


def inventory(folder):
    digest = hashlib.sha256()
    require(folder.is_dir() and not folder.is_symlink(), "Missing installation")
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "Unexpected link in installation")
        if not path.is_dir():
            require(path.is_file(), "Unexpected file in installation")
            digest.update(path.relative_to(folder).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_download(data, release):
    require(
        len(data) == release["size"] and hashlib.sha256(data).hexdigest() == release["sha256"],
        "The download failed its integrity check. Nothing installed.",
    )


def unpack(data, folder):
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            require(len(archive.infolist()) <= 1024, "Unexpected number of archive entries")
            for item in archive.infolist():
                name = item.filename
                require(
                    name in ("tears", "LICENSE", "NOTICE", "packs/hosts-v1.zip", "packs/probes-v1.zip")
                    or re.fullmatch(r"tearskit/[a-z_]+\.py", name)
                    or name.startswith("skills/tears/"), "Invalid bundle path"
                )
                require(
                    all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", s) for s in name.split("/"))
                    and not stat.S_ISLNK(item.external_attr >> 16),
                    "Invalid bundle path",
                )
                total += item.file_size
                require(total <= 128 << 20, "Oversized bundle")
                target = folder / name
                require(folder in target.resolve().parents, "Invalid bundle path")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(archive.read(item))
    except zipfile.BadZipFile as err:
        raise ValueError("Invalid archive") from err
    for name in ("tears", "LICENSE", "NOTICE", "skills/tears/SKILL.md"):
        require((folder / name).is_file(), "Missing " + name)


def test(folder, expected):
    cmd = [sys.executable, "-EB", "-s", str(folder / "tears")]
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        env = dict(os.environ, TEARS_HISTORY="off", TEARS_HISTORY_DIR=tmp, TEARS_CACHE=tmp)

        def run(*args, data=None):
            return sp.check_output(args, cwd=tmp, input=data, timeout=30, env=env)

        require(
            run(*cmd, "--version").split()[:2] == [b"tears", expected.encode()],
            "Wrong kit version",
        )
        run(*cmd, "targets")
        probe = json.loads(run(*cmd, "selftest"))
        require(probe.get("verified") and probe.get("standalone") and
                probe.get("changed_application_bytes") == 1 and
                probe.get("outputs") == [42, 28], "Native pair test failed")


def describe(root, current, action):
    return {
        "status": action,
        "version": current["release"]["version"],
        "sha256": current["release"]["sha256"],
        "launcher": str(launcher(root.parent.parent)),
        "skill": str(root / current["folder"] / "skills/tears/SKILL.md"),
        "restart": "Restart your MCP connection. Refresh any separately copied agent skill.",
    }


def switch(root, expected, current, previous):
    require(
        state(root) == expected,
        "Another update finished. Check the installed version again.",
    )
    payload = (
        json.dumps({"current": current, "previous": previous}, sort_keys=True).encode() + b"\n"
    )
    atomic(root / "current.json", payload)


def install(prefix, release, archive=None, expected=None):
    release = manifest(release)
    root = prefix / "share" / "tears"
    exe = launcher(prefix)
    entry = root / "launch.py"
    prior = read(exe)
    require(
        prior is None
        or prior.splitlines()[:2]
        in (
            [b"#!/bin/sh", b"# " + MARKER.encode()],
            [b"@echo off", b"rem " + MARKER.encode()],
        ),
        "A different command already exists at " + str(exe) + ". Choose another --prefix.",
    )
    require(
        root.resolve() == root and exe.parent.resolve() == exe.parent,
        "Use a direct installation path",
    )
    require(read(entry) in (None, ENTRY), "Another version already occupies this prefix. Use a fresh --prefix for this Tears kit.")
    before = state(root)
    require(before is not None or prior is None, "A different installation occupies this prefix. Use a new --prefix.")
    require(expected is None or expected == before, "Installation changed. Check again.")
    old = before["current"] if before else None
    if old:
        require(
            version(release["version"]) >= version(old["release"]["version"]),
            "Use update --rollback to downgrade",
        )
        if old["release"]["version"] == release["version"]:
            require(
                old["release"] == release,
                "Release contents changed without a new version",
            )
    if archive:
        require(
            archive.is_file() and archive.stat().st_size == release["size"],
            "Archive failed its integrity check",
        )
    data = archive.read_bytes() if archive else fetch(release["archive"], release["size"])
    check_download(data, release)
    if (
        old
        and old["release"] == release
        and old["abi"] == ABI
        and prior == launch_text(root)
        and read(entry) == ENTRY
        and (root / old["folder"]).is_dir()
        and inventory(root / old["folder"]) == old["tree"]
    ):
        test(root / old["folder"], release["version"])
        return describe(root, old, "current")
    root.mkdir(parents=True, exist_ok=True)
    exe.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="kit-", dir=root))
    try:
        unpack(data, folder)
        test(folder, release["version"])
        current = {"folder": folder.name, "release": release, "abi": ABI, "tree": inventory(folder)}
        lock = root / ".switch"
        lock.mkdir()
        try:
            require(
                read(exe) == prior and state(root) == before,
                "Installation changed. Check again.",
            )
            if read(entry) is None:
                atomic(entry, ENTRY)
            if old and old["abi"] != ABI:
                old = None
            switch(root, before, current, old)
            try:
                if prior != launch_text(root):
                    atomic(exe, launch_text(root), 0o755)
            except BaseException:
                if before:
                    atomic(root / "current.json", json.dumps(before).encode())
                else:
                    (root / "current.json").unlink()
                raise
        finally:
            lock.rmdir()
    except BaseException:
        if (
            not (root / "current.json").exists()
            or folder.name.encode() not in (root / "current.json").read_bytes()
        ):
            shutil.rmtree(folder, ignore_errors=True)
        raise
    return describe(root, current, "updated" if old else "installed")


def stable_entry(path):
    entry = Path(path)
    if entry.name == "tears" and entry.parent.name.startswith("kit-"):
        boot = entry.parent.parent / "launch.py"
        if read(boot) == ENTRY:
            return str(boot)
    return path


def update(home, installed, check=False, rollback=False, expect=None):
    managed = (home / "tears").is_file() and home.name.startswith("kit-") and read(home.parent / "launch.py") == ENTRY
    if not managed:
        require(
            check,
            "Source installations are maintained from their checkout. See https://tears-lang.org/install/",
        )
    root = home.parent
    before = state(root) if managed else None
    if managed:
        require(
            before
            and before["current"]["folder"] == home.name
            and read(root / "launch.py") == ENTRY
            and read(launcher(root.parent.parent)) == launch_text(root),
            "Run the command from the active managed installation",
        )
        active = before["current"]
        require(
            active["abi"] == ABI and active["release"]["version"] == installed,
            "Inconsistent installation",
        )
    if rollback:
        old = before["previous"]
        require(old and old["abi"] == ABI, "No earlier compatible installation")
        folder = root / old["folder"]
        require(
            inventory(folder) == old["tree"],
            "Earlier installation changed. Rollback stopped.",
        )
        test(folder, old["release"]["version"])
        lock = root / ".switch"
        lock.mkdir()
        try:
            switch(root, before, old, active)
        finally:
            lock.rmdir()
        return describe(root, old, "rolled-back")
    release = latest()
    available = version(release["version"]) > version(installed)
    require(
        expect is None or release["sha256"] == expect,
        "The release changed. Check again.",
    )
    if managed and release["version"] == installed:
        require(
            active["release"] == release,
            "Release contents changed without a new version",
        )
    if check or not available:
        return {
            "status": "available" if available else "current",
            "installed": installed,
            "latest": release["version"],
            "managed": managed,
            "sha256": release["sha256"],
            "size": release["size"],
        }
    return install(root.parent.parent, release, expected=before)


def main():
    parser = argparse.ArgumentParser(
        description="Install the Tears CLI, native hosts and agent skill."
    )
    parser.add_argument("--prefix", type=Path, default=Path.home() / ".local")
    parser.add_argument("--archive", type=Path, help="Local copy of the exact release archive")
    args = parser.parse_args()
    require(
        sys.implementation.name == "cpython" and (3, 9) <= sys.version_info[:2] <= (3, 14),
        "Use CPython 3.9 through 3.14.",
    )
    require(
        BOOT is not None,
        "Use the published installer at https://tears-lang.org/install.py",
    )
    prefix = args.prefix.expanduser().resolve()
    result = install(prefix, BOOT, args.archive)
    print("Installed Tears", result["version"], "at", result["launcher"])
    print("Agent skill:", result["skill"])
    if WINDOWS:
        print("Add", prefix / "bin", "to PATH in your user environment.")
    else:
        print("For this shell run: export PATH=" + shlex.quote(str(prefix / "bin")) + ':"$PATH"')
    print("Check the installation with tears hardware and tears update --check.")
    print(
        "In your project folder, print a preview configuration with tears mcp --direct --root . --config"
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as err:
        sys.exit("Installation failed: " + str(err))

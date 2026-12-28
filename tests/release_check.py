"""Verify already packaged kits and exercise both installers in temporary prefixes."""

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

from tearskit import VERSION, distribution as dist, mcp_stdio, pair, updates
from tearskit.pair_format import require, sha


def _inputs(names):
    require(len(names) == len(set(names)), "duplicate release input")
    return {name: dist.relative(name).read_bytes() for name in names}


def _checksum(path, digest, filename):
    require(
        path.read_text(encoding="ascii") == f"{digest}  {filename}\n",
        "incorrect checksum file " + path.name,
    )


def _source_kit(destination, expected):
    archive = ROOT / "releases" / "tears.tar.gz"
    digest = sha(archive.read_bytes())
    _checksum(archive.with_suffix(".gz.sha256"), digest, archive.name)
    with tarfile.open(archive, "r:gz") as tar:
        require(
            tar.getnames() == ["tears/" + name for name in sorted(expected)],
            "unexpected source kit inventory",
        )
        for item in tar.getmembers():
            name = item.name.removeprefix("tears/")
            data = expected[name]
            require(
                item.isfile()
                and item.size == len(data)
                and item.mode == (0o755 if name == "tears" else 0o644),
                "unexpected source file " + name,
            )
            # Only materialize verified regular files at allowlisted paths.
            with tar.extractfile(item) as stream:
                content = stream.read()
            require(content == data, "source kit differs from checkout at " + name)
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(content)
            path.chmod(item.mode)
    return digest


def _web_kit(expected):
    public = ROOT / "build" / "public"
    downloads = public / "downloads"
    release = updates.manifest(json.loads((downloads / "latest.json").read_bytes()))
    require(release["version"] == VERSION, "wrong web kit version")
    archive = downloads / release["archive"]
    updates.check_download(archive.read_bytes(), release)
    _checksum(downloads / "checksums.txt", release["sha256"], archive.name)
    with zipfile.ZipFile(archive) as kit:
        require(kit.namelist() == sorted(expected), "unexpected web kit inventory")
        for item in kit.infolist():
            name = item.filename
            require(
                item.external_attr >> 16 == (0o100755 if name == "tears" else 0o100644)
                and item.file_size == len(expected[name])
                and kit.read(item) == expected[name],
                "web kit differs from checkout at " + name,
            )
    for name in dist.LICENSES:
        require(
            (downloads / (name + ".txt")).read_bytes() == expected[name],
            "incorrect web license " + name,
        )
    template = dist.relative("tearskit/updates.py").read_text(encoding="utf-8")
    keys = ("schema", "version", "size", "sha256", "archive")
    pin = {key: release[key] for key in keys}
    installer = public / "install.py"
    data = installer.read_bytes()
    require(
        data == template.replace("BOOT = None", "BOOT = " + repr(pin)).encode()
        and data == (downloads / f"install-{VERSION}.py").read_bytes(),
        "starter installer differs from the pinned release",
    )
    _checksum(downloads / "installer.sha256", sha(data), installer.name)
    return installer, archive, release


def _runner(home):
    home.mkdir()
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYTHON", "TEARS", "VIRTUAL_ENV"))
    }
    locations = "HOME USERPROFILE APPDATA LOCALAPPDATA TMP TEMP TMPDIR"
    for key in locations.split():
        env[key] = str(home)
    env.update(PATH="", PYTHONDONTWRITEBYTECODE="1")

    def run(*command, data=b"", expect=0):
        result = subprocess.run(
            command, input=data, cwd=home, env=env, capture_output=True, timeout=90
        )
        if result.returncode != expect:
            detail = result.stderr.decode("utf-8", "replace")
            raise RuntimeError(
                f"unexpected exit {result.returncode} for {command!r} {detail}"
            )
        return result

    return run


def _mcp(run, config, entry, home, artifact, filename):
    server = config["mcpServers"]["tears"]
    args = server["args"]
    require(
        Path(server["command"]).samefile(sys.executable)
        and args == ["-EB", "-s", str(entry), "mcp", "--direct", "--root", str(home)],
        "unexpected MCP launcher or workspace",
    )

    def message(number, method, **params):
        params["_meta"] = {
            mcp_stdio.PREFIX + "protocolVersion": mcp_stdio.MODERN,
            mcp_stdio.PREFIX + "clientCapabilities": {},
        }
        obj = dict(jsonrpc="2.0", id=number, method=method, params=params)
        return json.dumps(obj).encode() + b"\n"

    payload = message(1, "tools/list") + message(
        2,
        "tools/call",
        name="execute",
        arguments={"file": filename, "ops": [["info"]]},
    )
    result = run(server["command"], *args, data=payload)
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    require(len(replies) == 2, "unexpected MCP response count")
    by_id = {r["id"]: r["result"] for r in replies}
    tools = [tool["name"] for tool in by_id[1]["tools"]]
    info = json.loads(by_id[2]["content"][0]["text"])["result"]
    require(
        tools == ["search", "execute"] and info["artifact"] == artifact,
        "installed MCP could not inspect the approved example",
    )


def _prior_installation(prefix):
    """Both installers may share a user prefix with a pre-rename release."""
    launcher = prefix / "bin" / ("sweat.cmd" if os.name == "nt" else "sweat")
    previous = prefix / "share" / "sweat"
    launcher.parent.mkdir(parents=True)
    previous.mkdir(parents=True)
    launcher.write_bytes(b"previous launcher")
    (previous / "current.json").write_bytes(b"previous receipt")
    return launcher, previous, updates.inventory(previous)


def _exercise(run, home, prefix, entry, example, previous):
    old_launcher, old_home, old_digest = previous
    require(
        old_launcher.read_bytes() == b"previous launcher"
        and updates.inventory(old_home) == old_digest,
        "installer changed the previous installation",
    )
    command = [updates.launcher(prefix)]
    if os.name == "nt":
        cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
        command = [cmd, "/d", "/c", *command]

    def cli(*args):
        return json.loads(run(*command, *args).stdout)

    version = run(*command, "--version").stdout.split()[:2]
    require(
        version == [b"tears", VERSION.encode()], "installed launcher version differs"
    )
    saved = cli("create", "Probe.trs", "--example")
    path = home / "Probe.trs"
    require(
        saved["artifact"] == example.artifact and pair.load(path) == example,
        "installed example differs from its release pair",
    )
    verified = cli("verify", "Probe.trs", "--expect", example.artifact)
    require(verified["verified"] is True, "installed example failed verification")
    config = cli("mcp", "--direct", "--config", "--root", ".")
    _mcp(run, config, entry, home, example.artifact, path.name)
    legacy = path.with_suffix(".swt")
    path.rename(legacy)
    require(cli("verify", legacy.name, "--expect", example.artifact)["verified"],
            "legacy map verification failed")
    _mcp(run, config, entry, home, example.artifact, legacy.name)
    legacy.rename(path)
    report = cli("test", "Probe.trs", "--trust", example.artifact)
    require(report["passed"] is True, "approved example failed its check")
    require(pair.load(path) == example, "approved check changed its input")
    app, _ = pair.paths(path, example.spec["target"], "image")
    path.rename(home / "withheld")
    child = run(app, expect=42)
    require(not child.stdout and not child.stderr, "unexpected standalone output")


def _installed(folder, expected):
    digest = updates.inventory(folder)
    names = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    require(names == set(expected), "unexpected installed files")
    for name, data in expected.items():
        require(
            (folder / name).read_bytes() == data, "installed file differs at " + name
        )
    return digest


def main():
    _, packs = dist.packs()
    common = [*dist.PYTHON, *dist.DATA, *dist.SKILL]
    source = _inputs([*common, *dist.DOCS, *packs])
    archive = _inputs([*common, *dist.DOCS, *dist.SOURCES, *dist.RESULTS, *packs])
    web = _inputs([*common, *dist.LICENSES])
    for name in packs:
        web["packs/" + Path(name).name] = source[name]
    installer, download, release = _web_kit(web)
    example = pair.example(pair.probe()["target"])
    with tempfile.TemporaryDirectory(prefix="swt-release-") as temp:
        root = Path(temp).resolve()
        extracted = root / "source kit"
        digest = _source_kit(extracted, archive)
        home, prefix = root / "source-user", root / "source prefix"
        run = _runner(home)
        previous = _prior_installation(prefix)
        receipt = run(
            sys.executable, "-EB", "-S", extracted / "install.py", "--prefix", prefix
        )
        folder = Path(json.loads(receipt.stdout)["home"])
        require(
            folder.parent == prefix / "share/tears", "source install escaped prefix"
        )
        _exercise(run, home, prefix, folder / "tears", example, previous)
        _installed(folder, source)

        home, prefix = root / "web-user", root / "web prefix"
        run = _runner(home)
        previous = _prior_installation(prefix)
        command = [sys.executable, "-IB", installer, "--prefix", prefix, "--archive"]
        corrupt = root / "damaged.zip"
        altered = bytearray(download.read_bytes())
        altered[-1] ^= 1
        corrupt.write_bytes(altered)
        failed = run(*command, corrupt, expect=1)
        require(
            b"integrity check" in failed.stderr
            and not updates.launcher(prefix).exists(),
            "damaged archive reached installation",
        )
        run(*command, download)
        managed = prefix / "share/tears"
        current = updates.state(managed)["current"]
        require(
            current["release"] == release, "active receipt differs from web manifest"
        )
        _exercise(run, home, prefix, managed / "launch.py", example, previous)
        tree = _installed(managed / current["folder"], web)
        require(current["tree"] == tree, "installed tree differs from receipt")
    print(
        json.dumps(
            dict(
                version=VERSION,
                target=example.spec["target"],
                offline=True,
                source_sha256=digest,
                web_sha256=release["sha256"],
                example=example.artifact,
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()

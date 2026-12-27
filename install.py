"""Install a self-contained editor and trusted host packs for the current user."""

import argparse
import json
import os
import shlex
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path

from sweatkit.distribution import DATA, DOCS, PYTHON, SKILL, packs, relative
from sweatkit.hardware import probe


def install(prefix):
    hw = probe()
    available, hosts = packs()
    if hw["target"] not in available:
        raise SystemExit("Build both host families for the current machine first")
    root = prefix / "share" / "sweat"
    scripts = prefix / "bin"
    root.mkdir(parents=True, exist_ok=True)
    scripts.mkdir(parents=True, exist_ok=True)
    windows = os.name == "nt"
    exe = scripts / ("sweat.cmd" if windows else "sweat")
    marker = "Sweat managed launcher"
    if exe.is_symlink() or (exe.exists() and marker.encode() not in exe.read_bytes()):
        raise SystemExit(f"Unmanaged launcher at {exe}. Choose a different --prefix.")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "kit"
        stage.mkdir()
        for file in [*PYTHON, *DATA, *SKILL, *DOCS, *hosts]:
            dest = stage / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(relative(file), dest)
        runner = [sys.executable, "-E", "-s", str(stage / "sweat")]
        sp.run([*runner, "targets"], check=True, stdout=sp.DEVNULL)
        test = Path(tmp) / ("sanity.swt.exe" if windows else "sanity.swt")
        sp.run(
            [*runner, "init", test],
            check=True,
            stdout=sp.DEVNULL,
            env=dict(os.environ, SWEAT_HISTORY_DIR=tmp),
        )
        if sp.check_output([test, "123"]) != b"123\n":
            raise SystemExit("installation self-test failed")
        sensor = Path(tmp) / ("meter.swt.exe" if windows else "meter.swt")
        sp.run(
            [*runner, "new", str(sensor), "--template", "sensor"],
            check=True,
            stdout=sp.DEVNULL,
            env=dict(os.environ, SWEAT_HISTORY_DIR=tmp),
        )
        if sp.check_output([sensor, "--stdin"], input=b"\x01\x2c", timeout=10) != b"600\n":
            raise SystemExit("SWT5 native installation self-test failed")
        sp.run([*runner, "verify", str(sensor)], check=True, stdout=sp.DEVNULL)
        dest = root / ("kit-" + Path(tmp).name)
        stage.rename(dest)
        entry = dest / "sweat"
        if windows:
            text = f'@echo off\nrem {marker}\n"{sys.executable}" -E -s "{entry}" %*\n'
        else:
            text = f'#!/bin/sh\n# {marker}\nexec {shlex.quote(sys.executable)} -E -s {shlex.quote(str(entry))} "$@"\n'
        with tempfile.NamedTemporaryFile(mode="w", dir=scripts, delete=False) as f:
            f.write(text)
        Path(f.name).chmod(0o755)
        os.replace(f.name, exe)
    print(
        json.dumps(
            dict(
                launcher=str(exe),
                home=str(dest),
                target=hw["target"],
                packs=available,
                skill=str(dest / "skills" / "sweat"),
                architecture=str(dest / "ARCHITECTURE.md"),
            )
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--prefix", type=Path, default=Path.home() / ".local")
    install(p.parse_args().prefix.expanduser().resolve())

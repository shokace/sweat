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

from tearskit.distribution import DATA, DOCS, PYTHON, SKILL, packs, relative
from tearskit.hardware import probe


def install(prefix):
    hw = probe()
    available, hosts = packs()
    if hw["target"] not in available:
        raise SystemExit("No native desktop startup support for this machine")
    root = prefix / "share" / "tears"
    scripts = prefix / "bin"
    root.mkdir(parents=True, exist_ok=True)
    scripts.mkdir(parents=True, exist_ok=True)
    windows = os.name == "nt"
    exe = scripts / ("tears.cmd" if windows else "tears")
    marker = "Tears managed launcher"
    if (root / "current.json").exists():
        raise SystemExit(
            "This prefix uses the website updater. Choose a separate --prefix for source."
        )
    if exe.is_symlink() or (exe.exists() and marker.encode() not in exe.read_bytes()):
        raise SystemExit(f"Unmanaged launcher at {exe}. Choose a different --prefix.")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "kit"
        stage.mkdir()
        for file in [*PYTHON, *DATA, *SKILL, *DOCS, *hosts]:
            dest = stage / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(relative(file), dest)
        runner = [sys.executable, "-EB", "-s", str(stage / "tears")]
        sp.run([*runner, "targets"], check=True, stdout=sp.DEVNULL)
        check = json.loads(sp.check_output([*runner, "selftest"], timeout=45))
        if (
            not check.get("verified")
            or not check.get("standalone")
            or check.get("outputs") != [42, 28]
        ):
            raise SystemExit("Native pair self-test failed")
        dest = root / ("kit-" + Path(tmp).name)
        stage.rename(dest)
        entry = dest / "tears"
        if windows:
            text = f'@echo off\nrem {marker}\n"{sys.executable}" -EB -s "{entry}" %*\n'
        else:
            text = f'#!/bin/sh\n# {marker}\nexec {shlex.quote(sys.executable)} -EB -s {shlex.quote(str(entry))} "$@"\n'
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
                skill=str(dest / "skills" / "tears"),
                architecture=str(dest / "ARCHITECTURE.md"),
            )
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--prefix", type=Path, default=Path.home() / ".local")
    install(p.parse_args().prefix.expanduser().resolve())

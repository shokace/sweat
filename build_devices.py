"""Build the reusable ESP32 board hosts. Never attaches to or flashes a board.

Requires arduino-cli with the esp32:esp32 core already installed. Once these
empty hosts exist, making and updating application images is a binary operation.
"""

import argparse
import json
import os
import shutil
import subprocess as sp
import tempfile
from pathlib import Path

from sweatkit import images, onboard
from sweatkit.model import check

ROOT = Path(__file__).resolve().parent
BRIDGE = ("SweatBridge.ino", "bridge.h", "esp_hardware.h")
DEVICE = ("SweatDevice.ino", "runner.h", "compute.h", "partitions.csv")


def enable(folder, files):
    """Update only a managed board pack, with its manifest installed last."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = folder / "manifest.json"
    previous = {}
    if metadata.is_file() and not metadata.is_symlink():
        previous = json.loads(metadata.read_text())
        check(previous.get("schema") == onboard.SCHEMA, "unrecognized board manifest")
    elif any(folder.iterdir()):
        raise ValueError("choose a new board pack folder")
    for name in files:
        dest = folder / name
        check(
            not dest.is_symlink()
            and (
                not dest.exists()
                or images.digest(dest.read_bytes()) == previous.get("files", {}).get(name)
            ),
            "preserve an unrecognized or modified board pack",
        )
    manifest = dict(schema=onboard.SCHEMA, files={k: images.digest(v) for k, v in files.items()})
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        for name, data in [
            *files.items(),
            ("manifest.json", (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()),
        ]:
            temp_file = Path(temp) / name
            temp_file.write_bytes(data)
            os.replace(temp_file, folder / name)
    return manifest


def build(dest, cli):
    files = {}
    with tempfile.TemporaryDirectory(prefix="sweat-boards-") as tmp:
        for kind, sources in (("device", DEVICE), ("bridge", BRIDGE)):
            host = "Sweat" + kind.title()
            stage = Path(tmp) / host
            stage.mkdir()
            for item in sources:
                shutil.copyfile(ROOT / "host" / host / item, stage / item)
            if kind == "device":
                for item in BRIDGE[1:]:
                    shutil.copyfile(ROOT / "host" / "SweatBridge" / item, stage / item)
            for chip in onboard.CHIPS.values():
                out = Path(tmp) / ("out-" + chip + "-" + kind)
                fqbn = "esp32:esp32:" + chip
                print(f"Preparing {host} for {fqbn}", flush=True)
                sp.run(
                    [
                        cli,
                        "compile",
                        "--fqbn",
                        fqbn,
                        "--jobs",
                        "3",
                        "--build-path",
                        str(out),
                        str(stage),
                    ],
                    check=True,
                    timeout=900,
                )
                data = (out / (host + ".ino.merged.bin")).read_bytes()
                if kind == "device":
                    onboard.checked_host(data, chip)
                else:
                    check(
                        len(data) == onboard.FLASH_SIZE and data[0x10000] == 0xE9,
                        "bad bridge image",
                    )
                files[f"{chip}-{kind}.bin"] = data
    return enable(dest, files)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=onboard.host_folder())
    p.add_argument("--arduino-cli", default="arduino-cli")
    a = p.parse_args()
    print(json.dumps(dict(path=str(a.out), **build(a.out, a.arduino_cli)), indent=2))

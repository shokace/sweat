"""Opt-in ESP ROM connection. No serial dependency for offline generation.

Only a local CLI invocation can perform a reset or RAM launch. The managed
venv is shared by installed kits with the same lock file and Python ABI.
"""

import contextlib
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path

from . import esp_ram, images, native, objects
from .model import check

PIN = "5.3.1"
LOCK = Path(__file__).with_name("esp.lock")
PORT = re.compile(r"(?:COM[1-9][0-9]{0,3}|/dev/(?:cu\.[A-Za-z0-9_.-]+|tty(?:USB|ACM)[0-9]+))")


def options(sub):
    q = sub.add_parser("esp", help="set up the optional ESP ROM link or identify one board")
    g = q.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--setup",
        action="store_true",
        help="install the pinned serial adapter in a private environment",
    )
    g.add_argument(
        "--identify",
        metavar="PORT",
        help="reset one ESP for ROM identification, no RAM application",
    )
    q = sub.add_parser(
        "ram", help="prepare a volatile ESP32 computation test or run a reviewed trial"
    )
    q.add_argument("file", type=Path)
    q.add_argument("--chip", choices=esp_ram.CHIPS, required=True)
    q.add_argument(
        "--repeat", action="store_true", help="repeat a reviewed GPIO program in RAM until reset"
    )
    q.add_argument(
        "--gpio", type=int, help="bind a reviewed single-pad output trial on classic ESP32"
    )
    q.add_argument(
        "--link",
        choices=("uart", "usb"),
        default="uart",
        help="USB-UART adapter or native USB Serial/JTAG",
    )
    q.add_argument("--case", help="use a named case's arguments, input and expected return")
    q.add_argument("--a")
    q.add_argument("--b")
    q.add_argument("--hex")
    g = q.add_mutually_exclusive_group()
    g.add_argument("--record", help="show corresponding CPU addresses")
    g.add_argument("--address", help="locate a loaded byte in DRAM or IRAM")
    g.add_argument("--offset", help="locate any byte in the ESP transfer image")
    g = q.add_mutually_exclusive_group()
    g.add_argument("--out", type=Path, help="write a fresh ROM-loadable .bin offline")
    g.add_argument(
        "--check-report",
        type=Path,
        help="compare a prior capture with the selected program offline",
    )
    g.add_argument("--port", help="preview a physical reset and load on one specific local port")
    q.add_argument("--apply", metavar="RECEIPT", help="reset, launch in RAM, verify and restart")


def managed():
    digest = hashlib.sha256(LOCK.read_bytes()).hexdigest()
    name = f"{sys.implementation.cache_tag}-{platform.machine()}-{PIN}-{digest[:12]}"
    env = Path.home() / ".local" / "share" / "sweat" / "esp" / name
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return env, python, env / ".sweat-esp", digest


def setup():
    check(
        sys.implementation.name == "cpython" and (3, 11) <= sys.version_info[:2] <= (3, 14),
        "ESP setup needs CPython 3.11–3.14",
    )
    env, python, marker, digest = managed()
    env.parent.mkdir(parents=True, exist_ok=True)
    check(not env.is_symlink() and not marker.is_symlink(), "invalid ESP environment")
    created = not env.exists()
    if created:
        env.mkdir(mode=0o700)
    try:
        if created:
            sp.run([sys.executable, "-I", "-m", "venv", str(env)], check=True, stdout=sys.stderr)
            sane = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
            sane["PIP_CONFIG_FILE"] = os.devnull
            sp.run(
                [
                    str(python),
                    "-I",
                    "-m",
                    "pip",
                    "--isolated",
                    "--disable-pip-version-check",
                    "install",
                    "--no-input",
                    "--require-hashes",
                    "--only-binary=:all:",
                    "--no-binary=esptool",
                    "--index-url",
                    "https://pypi.org/simple",
                    "-r",
                    str(LOCK),
                ],
                env=sane,
                check=True,
                stdout=sys.stderr,
            )
        else:
            check(marker.is_file() and marker.read_text() == digest, "unrecognized ESP environment")
        sp.run(
            [
                str(python),
                "-I",
                "-c",
                "import esptool,serial,sys; assert esptool.__version__==sys.argv[1]",
                PIN,
            ],
            check=True,
        )
        if created:
            marker.write_text(digest)
    except BaseException:
        if created:
            shutil.rmtree(env, ignore_errors=True)
        raise
    return dict(environment=str(env), runtime="esptool", version=PIN, created=created)


def _environment():
    try:
        if sys.prefix != sys.base_prefix and importlib.metadata.version("esptool") == PIN:
            return None
    except importlib.metadata.PackageNotFoundError:
        pass
    env, python, marker, digest = managed()
    check(
        Path(sys.prefix).resolve() != env.resolve()
        and not env.is_symlink()
        and python.is_file()
        and marker.is_file()
        and not marker.is_symlink()
        and marker.read_text() == digest,
        "run sweat esp --setup before opening a port",
    )
    cmd = [str(python), "-E", "-s", str(Path(sys.argv[0]).resolve(strict=True)), *sys.argv[1:]]
    if os.name == "nt":
        return sp.call(cmd)
    os.execv(cmd[0], cmd)


def _port(name):
    check(
        type(name) is str
        and PORT.fullmatch(name)
        and not re.search("bluetooth|debug-console|wlan-debug", name, re.I),
        "choose one local USB serial port, e.g. /dev/cu.usbserial-01, /dev/ttyUSB0 or COM4",
    )
    return name


def _reply(port, trial, data=b""):
    result = trial.decode(data)
    if result is not None:
        return result
    port.timeout = 0.1
    end = time.monotonic() + (3 + trial.pad.wait / 24_000_000 if trial.pad else 3)
    while time.monotonic() < end and len(data) < 8192:
        data += port.read(min(128, max(1, port.in_waiting)))
        result = trial.decode(data)
        if result is not None:
            return result
    raise ValueError("no complete Sweat reply. Inspect the console link before retrying")


def _load(tool, esp, trial):
    # The ROM's final SLIP ACK and our frame can arrive in one USB packet.
    # esptool's generator retains bytes past the ACK. Keep a bounded copy
    # during the handoff so those bytes can be joined to the next read.
    port = esp._port
    original = port.read
    tail = bytearray()

    def read(*args, **kwargs):
        buf = original(*args, **kwargs)
        tail.extend(buf)
        del tail[:-1024]
        return buf

    port.read = read
    try:
        tool.load_ram(esp, trial.raw)
    finally:
        port.read = original
    return _reply(port, trial, bytes(tail))


def _identify(esp):
    chip = esp.CHIP_NAME.lower().replace("-", "")
    link = "usb" if esp.uses_usb_jtag_serial() else "otg" if esp.uses_usb_otg() else "uart"
    info = dict(chip=chip, link=link, ram_available=False)
    if chip not in esp_ram.CHIPS:
        return dict(info, blocker="unsupported chip")
    if esp.IS_STUB or esp.secure_download_mode:
        return dict(info, blocker="requires the ordinary ROM downloader")
    if esp.get_secure_boot_enabled() or esp.get_flash_encryption_enabled():
        return dict(info, blocker="protected device")
    info["model"] = esp.get_chip_description()
    if link == "otg":
        return dict(info, blocker="use UART0 or USB Serial/JTAG")
    return dict(info, ram_available=True)


def _boot_status(port):
    """Keep only the ROM boot classification, never the owner's application log."""
    data = b""
    try:
        port.timeout = 0.1
        end = time.monotonic() + 1.1
        while time.monotonic() < end and len(data) < 2048:
            data += port.read(128)
            if b"SPI_FAST_FLASH_BOOT" in data and b"entry " in data:
                return "flash entry observed"
            if b"waiting for download" in data or b"wait uart0 download" in data:
                return "download mode"
    except OSError:
        pass
    return "flash boot observed" if b"SPI_FAST_FLASH_BOOT" in data else "unconfirmed"


def _session(tool, port, trial=None, *, stream=None, native_usb=False, flow=False):
    """The adapter accepts generated trials only. It never accepts an external image."""
    _port(port)
    check(trial is None or type(trial) is esp_ram.Trial, "expected a structured computation trial")
    try:
        connection = tool.detect_chip(
            port=stream if stream is not None else port, baud=115200, connect_attempts=7
        )
    except BaseException:
        # A failed ROM sync can leave a board waiting for a download. Retain
        # ownership of the stream across the handshake so it can be restarted.
        if stream is not None and stream.is_open:
            tool.reset.HardReset(stream, uses_usb=native_usb, flow_control=flow)()
        raise
    keep_running = False
    with connection as esp:
        try:
            result = _identify(esp)
            if trial is not None:
                check(result["ram_available"], result.get("blocker", "unavailable"))
                check(result["chip"] == trial.chip, "chip differs from the reviewed image")
                check(result["link"] == trial.link, "console type differs from the reviewed image")
            if result["chip"] == "esp32s3" and result["ram_available"]:
                # The S3 can latch a forced downloader reset. Follow the
                # vendor's hard_reset sequence before the ROM stops listening.
                mask = esp.RTC_CNTL_FORCE_DOWNLOAD_BOOT_MASK
                if esp.read_reg(esp.RTC_CNTL_OPTION1_REG) & mask:
                    esp.write_reg(esp.RTC_CNTL_OPTION1_REG, 0, mask)
            if trial is not None:
                result["observation"] = _load(tool, esp, trial)
                if trial.repeat:
                    result["second_cycle"] = _reply(esp._port, trial)
                    if os.name == "posix" and stream is not None:
                        import termios

                        attrs = termios.tcgetattr(stream.fileno())
                        attrs[2] &= ~termios.HUPCL
                        termios.tcsetattr(stream.fileno(), termios.TCSANOW, attrs)
                    keep_running = True
        finally:
            # Use only the adapter reset lines. The RAM entry is no longer
            # listening for downloader requests when the test returns.
            if not keep_running:
                tool.reset.HardReset(
                    esp._port,
                    uses_usb=esp.uses_usb_jtag_serial(),
                    flow_control=esp.uses_hardware_flow_control(),
                )()
        if keep_running:
            return dict(
                result,
                reset_requested=False,
                flash_written=False,
                state="running in RAM until reset",
            )
        result["restart"] = _boot_status(esp._port) if result["link"] == "uart" else "unconfirmed"
    return dict(result, reset_requested=True, flash_written=False)


def _physical(port, trial=None):
    _port(port)
    status = _environment()
    if status is not None:
        return status
    import esptool
    import esptool.reset
    import serial.tools.list_ports

    check(esptool.__version__ == PIN, "unsupported esptool version")
    known = [
        p for p in serial.tools.list_ports.comports() if p.device == port and p.vid is not None
    ]
    check(len(known) == 1, "expected one enumerated local USB serial device")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            stream = serial.Serial(port=None, baudrate=9600, exclusive=True, timeout=1)
            stream.port = port
            if os.name == "nt":
                stream.rts = stream.dtr = False
            usb = (known[0].vid, known[0].pid) == (0x303A, 0x1001)
            flow = (
                known[0].vid,
                known[0].pid,
            ) in esptool.loader.ESPLoader.HARDWARE_FLOW_CONTROL_VID_PIDS
            with stream:
                return _session(esptool, port, trial, stream=stream, native_usb=usb, flow=flow)
    except esptool.FatalError as exc:
        raise ValueError(f"ESP ROM link failed. Check the board and reset state. {exc}") from exc


def check_report(trial, saved):
    """Reproduce a hardware trial, without trusting the claimed source of a report."""
    check(
        type(saved) is dict
        and saved.get("active") is True
        and all(
            type(saved.get(k)) is type(v) and saved.get(k) == v for k, v in trial.report.items()
        ),
        "report does not describe this program, trial and image",
    )
    hw = saved.get("hardware")
    check(
        type(hw) is dict and hw.get("chip") == trial.chip and hw.get("link") == trial.link,
        "unexpected hardware report",
    )
    record = hw.get("observation")
    if trial.repeat:
        second = hw.get("second_cycle")
        check(
            type(record) is dict
            and type(second) is dict
            and all(
                second.get(k) == record.get(k)
                for k in ("verified", "result", "memory_hex", "window_fnv1a", "checked_bytes")
            ),
            "second observation does not match the first",
        )
    check(
        type(record) is dict
        and record.get("verified") is True
        and type(record.get("result")) is int
        and record["result"] == trial.value
        and record.get("memory_hex") == trial.sample.hex()
        and record.get("checked_bytes") == len(trial.sample)
        and record.get("window_fnv1a") == f"{trial.fingerprint:08x}",
        "reported output differs from regenerated computation",
    )
    return dict(
        matched=True,
        scope="reproduced image, return, sample and checksum only. Origin and timing are unverified.",
    )


def execute(a):
    if a.cmd == "esp":
        return setup() if a.setup else _physical(a.identify)
    check(a.apply is None or a.port, "--apply requires --port")
    c = native.extract(images.readfile(a.file))
    trial = esp_ram.Trial(
        c.index, a.chip, a.link, a.case, a.a, a.b, a.hex, gpio=a.gpio, repeat=a.repeat, carrier=c
    )
    report = trial.locate(a.record, a.address, a.offset)
    report.update(artifact=c.artifact, active=False)
    if a.check_report is not None:
        check(
            a.check_report.is_file() and not a.check_report.is_symlink(),
            "expected a regular report file",
        )
        with a.check_report.open("rb") as f:
            data = f.read(65537)
        check(len(data) <= 65536, "report exceeds 64 KiB")
        try:
            report["comparison"] = check_report(trial, json.loads(data))
        except RecursionError as exc:
            raise ValueError("report exceeds nesting limit") from exc
    if a.out:
        check(a.out.suffix.lower() == ".bin", "use .bin for volatile test images")
        objects.save(a.out, trial.raw)
        report["file"] = str(a.out)
    if a.port is not None:
        plan = dict(
            schema=esp_ram.SCHEMA,
            artifact=c.artifact,
            port=_port(a.port),
            image=report["sha256"],
            operation="reset-load-ram-check-restart",
            tool=PIN,
        )
        if trial.pad:
            plan.update(gpio=a.gpio, operation="reset-drive-one-pin-check-release-restart")
        if trial.repeat:
            plan.update(operation="reset-drive-one-pin-repeat-until-reset")
        receipt = images.digest(json.dumps(plan, sort_keys=True).encode())
        report.update(plan=plan, receipt=receipt)
        if a.apply is not None:
            check(a.apply == receipt, "RAM test changed. Review a new preview")
            actual = _physical(a.port, trial)
            if type(actual) is int:
                return actual
            report.update(active=True, hardware=actual)
    return report

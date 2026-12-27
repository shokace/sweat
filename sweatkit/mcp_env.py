"""Explicit, user-local setup and dispatch. No automatic installs at server startup."""

import hashlib
import importlib.metadata
import os
import platform
import shutil
import subprocess as sp
import sys
from pathlib import Path

from .model import check
from .modules import DEVICES

PIN = "1.7.0"
LOCK = Path(__file__).with_name("mcp.lock")
WINDOWS = os.name == "nt"


def options(sub):
    for name, description in (
        ("mcp", "serve two local Sweat tools over stdio"),
        ("direct", "execute one batch of binary operations from a JSON array on stdin"),
        ("code", "exercise one isolated Code Mode request from stdin"),
    ):
        q = sub.add_parser(name, help=description)
        q.add_argument("--root", type=Path, help="existing workspace of trusted Sweat programs")
        q.add_argument(
            "--svd", type=Path, metavar="FILE", help="pin one offline CMSIS-SVD register map"
        )
        q.add_argument(
            "--device",
            choices=DEVICES,
            help="permit opaque instruction edits for this freestanding target only",
        )
        q.add_argument(
            "--write", action="store_true", help="permit guarded commits in this directory"
        )
        if name != "direct":
            q.add_argument("--env", type=Path, help="use a specific private Sweat MCP environment")
        if name == "mcp":
            q.add_argument(
                "--direct",
                action="store_true",
                help="expose only data calls, never start a sandbox",
            )
            q.add_argument(
                "--io-once",
                metavar="RECEIPT",
                help="authorize one exact reviewed bus transaction on this server only",
            )
            group = q.add_mutually_exclusive_group()
            group.add_argument(
                "--setup", action="store_true", help="install the pinned sandbox in a separate venv"
            )
            group.add_argument(
                "--config", action="store_true", help="print client JSON for this workspace"
            )
        else:
            q.add_argument("--file", help="one .swt filename within --root")
            q.add_argument(
                "--commit", help="new or an exact artifact digest. Also requires --write"
            )
            q.add_argument("--search", help="query the API catalog without opening files")


def default_env():
    lock = hashlib.sha256(LOCK.read_bytes()).hexdigest()[:12]
    name = f"{sys.implementation.cache_tag}-{platform.machine()}-{PIN}-{lock}"
    return Path.home() / ".local" / "share" / "sweat" / "mcp" / name


def executable(env, name):
    return env / "Scripts" / (name + ".exe") if WINDOWS else env / "bin" / name


def ready():
    try:
        return (
            Path(sys.prefix) != Path(sys.base_prefix)
            and executable(Path(sys.prefix), "monty").is_file()
            and all(
                importlib.metadata.version(dist) == PIN
                for dist in ("pydantic-monty", "pydantic-monty-runtime", "pydantic-monty-client")
            )
        )
    except importlib.metadata.PackageNotFoundError:
        return False


def setup(env):
    check(not env.is_symlink(), "use a dedicated environment directory")
    env.parent.mkdir(parents=True, exist_ok=True)
    python = executable(env, "python")
    lock_hash = hashlib.sha256(LOCK.read_bytes()).hexdigest()
    marker = env / ".sweat-mcp"
    installed = env.exists()
    if installed:
        check(
            marker.is_file() and marker.read_text() == lock_hash and python.is_file(),
            "environment already exists and is not this Sweat MCP version, choose a fresh --env",
        )
    else:
        env.mkdir(mode=0o700)
    try:
        if not installed:
            sp.run([sys.executable, "-I", "-m", "venv", str(env)], check=True, stdout=sys.stderr)
            # Ignore user pip config and the invoking project's Python paths.
            pip_env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
            pip_env["PIP_CONFIG_FILE"] = os.devnull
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
                    "--only-binary=:all:",
                    "--require-hashes",
                    "--index-url",
                    "https://pypi.org/simple",
                    "-r",
                    str(LOCK),
                ],
                env=pip_env,
                check=True,
                stdout=sys.stderr,
            )
        sp.run(
            [
                str(python),
                "-I",
                "-c",
                "import pydantic_monty as m,sys,importlib.metadata as md\n"
                "assert md.version('pydantic-monty')==sys.argv[2]\n"
                "with m.Monty(binary_path=sys.argv[1],max_processes=1) as pool:\n"
                " with pool.checkout() as s: assert s.feed_run('6*7')==42",
                str(executable(env, "monty")),
                PIN,
            ],
            check=True,
        )
        if not installed:
            marker.write_text(lock_hash)
    except BaseException:
        if not installed:
            shutil.rmtree(env, ignore_errors=True)
        raise
    return dict(environment=str(env), runtime="pydantic-monty", version=PIN, created=not installed)


def execute(a):
    io_once = getattr(a, "io_once", None)
    if io_once is not None:
        check(
            not a.config and not a.setup and not a.write and not a.device and not a.svd,
            "run --io-once separately without editing, setup or config flags",
        )
    direct_only = a.cmd == "direct" or getattr(a, "direct", False) or io_once is not None
    if direct_only:
        check(
            not getattr(a, "env", None) and not getattr(a, "setup", False),
            "direct mode has no sandbox environment",
        )
    env = a.env.expanduser().absolute() if getattr(a, "env", None) else default_env()
    search = getattr(a, "search", None)
    compatible = sys.implementation.name == "cpython" and (3, 11) <= sys.version_info[:2] <= (3, 14)
    if a.cmd == "mcp" and not a.setup and not a.env and not direct_only:
        # A fresh kit has all data operations. Only opt in to a previously installed sandbox.
        direct_only = not compatible or (not ready() and not (env / ".sweat-mcp").is_file())
    check(
        direct_only or compatible or search is not None,
        "Code Mode needs CPython 3.11–3.14, try sweat direct",
    )
    if getattr(a, "setup", False):
        check(not a.write and not a.root and not a.device and not a.svd, "use --setup separately")
        return setup(env)
    check(search is None or not a.svd, "catalog search does not open files")
    check(a.root or search is not None, "supply --root with a dedicated Sweat directory")
    root = a.root.expanduser().resolve(strict=True) if a.root else Path.cwd()
    check(root.is_dir(), "the workspace must be an existing directory")
    entry = str(Path(sys.argv[0]).resolve(strict=True))
    if getattr(a, "config", False):
        from .updates import stable_entry

        entry = stable_entry(entry)
        args = ["-E", "-s", entry, "mcp", "--root", str(root)]
        if a.env:
            args += ["--env", str(env)]
        if direct_only:
            args.append("--direct")
        if a.device:
            args.extend(["--device", a.device])
        if a.svd:
            args.extend(["--svd", str(a.svd.expanduser().absolute())])
        if a.write:
            args.append("--write")
        return dict(mcpServers={"sweat": dict(command=sys.executable, args=args)})
    if (
        not direct_only
        and search is None
        and (not ready() or (a.env and Path(sys.prefix).resolve() != env.resolve()))
    ):
        python = executable(env, "python")
        check(
            Path(sys.prefix).resolve() != env.resolve()
            and python.is_file()
            and not env.is_symlink()
            and (env / ".sweat-mcp").is_file()
            and (env / ".sweat-mcp").read_text() == hashlib.sha256(LOCK.read_bytes()).hexdigest(),
            "run sweat mcp --setup once with the same --env, then retry",
        )
        command = [str(python), "-E", "-s", entry, *sys.argv[1:]]
        if WINDOWS:
            return sp.call(command)
        os.execv(command[0], command)
    from . import code_mode, direct, mcp_stdio

    with code_mode.API(
        root,
        write=a.write,
        direct_only=direct_only,
        device=a.device,
        io_once=io_once,
        svd=a.svd.expanduser().absolute() if a.svd else None,
    ) as api:
        if a.cmd == "mcp":
            return mcp_stdio.serve(api)
        if search is not None:
            check(not a.file and not a.commit, "catalog search does not open files")
            return api.call("search", {"query": search})
        if direct_only:
            args = {"ops": direct.parse(sys.stdin.buffer.read(direct.MAX_BATCH + 1))}
        else:
            code = sys.stdin.buffer.read(code_mode.MAX_CODE + 1).decode("utf-8")
            args = {"code": code}
        if a.file is not None:
            args["file"] = a.file
        if a.commit is not None:
            args["commit"] = a.commit
        return api.call("execute", args)

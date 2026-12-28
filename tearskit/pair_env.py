"""Optional, package-free interpreter for the same two data-only MCP tools.

This isolates Python imports. It offers no application or operating-system sandbox.
"""

import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

WINDOWS = os.name == "nt"
PYTHON = Path("Scripts/python.exe" if WINDOWS else "bin/python")
MARK = ".tears-mcp-v1"
CHILD = "tears_mcp_child"
ENTRY = Path(__file__).resolve().parents[1] / "tears"


def _require(ok, message="Changed or unmanaged MCP environment. Choose a new --env path."):
    if not ok:
        raise ValueError(message)


def _location(env):
    if env is None:
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        env = Path.home() / ".local/share/tears/mcp" / ("pairs-py" + version)
    path = Path(env).expanduser().absolute()
    _require(
        path.name
        and ".." not in path.parts
        and str(path).isprintable()
        and os.pathsep not in str(path)
        and not (
            WINDOWS
            and (
                path.drive.startswith("\\\\")
                or any(":" in p or p.endswith((" ", ".")) for p in path.parts[1:])
            )
        ),
        "Use a plain local path for the MCP environment",
    )
    return path


def _plain(st):
    return not (
        stat.S_ISLNK(st.st_mode)
        or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(path, private=False):
    st = path.lstat()
    _require(_plain(st) and stat.S_ISDIR(st.st_mode), "Unsafe MCP environment path")
    if not WINDOWS:
        if private:
            _require(st.st_uid == os.geteuid() and not st.st_mode & 0o077)
        else:
            _require(not st.st_mode & 0o002 or st.st_mode & stat.S_ISVTX)


def _exists(root, create=False):
    for parent in reversed(root.parents):
        try:
            _directory(parent)
        except FileNotFoundError:
            if not create:
                return False
            parent.mkdir(mode=0o700)
            _directory(parent)
    try:
        _directory(root)
    except FileNotFoundError:
        return False
    return True


def _regular(path):
    st = path.lstat()
    _require(_plain(st) and stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
    if not WINDOWS:
        _require(st.st_uid == os.geteuid() and not st.st_mode & 0o022)
    return st


def _base():
    base = Path(sys._base_executable)
    # CPython 3.9 and 3.10 can report a copied venv binary as its own base.
    # Recover the installed interpreter from the standard-library prefix.
    if sys.prefix != sys.base_prefix and base == Path(sys.executable):
        name = "python.exe" if WINDOWS else "bin/python%d.%d" % sys.version_info[:2]
        base = Path(sys.base_prefix) / name
    return base.resolve(strict=True)


def _configuration():
    home = _base().parent
    _require(str(home).isprintable(), "Unexpected Python location")
    return (
        f"home = {home}\ninclude-system-site-packages = false\n"
        f"version = {sys.version.split()[0]}\n"
    ).encode()


def _marker(root):
    location = os.fsencode(os.path.normcase(root))
    return b"Tears MCP v1 " + hashlib.sha256(location + _configuration()).hexdigest().encode()


def _originals():
    if not WINDOWS:
        return [_base()]
    # CPython uses a dedicated venv launcher on Windows. The filenames changed
    # across Python releases. Only compare with this installation's own copies.
    nt = Path(venv.__file__).resolve().parent / "scripts/nt"
    return [nt / name for name in ("python.exe", "venvlauncher.exe", "venvlaunchert.exe")]


def _interpreter(exe):
    st = _regular(exe)
    _require(os.access(exe, os.X_OK))
    for original in _originals():
        if original.is_file() and st.st_size == original.stat().st_size:
            with exe.open("rb") as copy, original.open("rb") as source:
                _require(os.path.samestat(st, os.fstat(copy.fileno())))
                while True:
                    block = source.read(256 << 10)
                    if block != copy.read(256 << 10):
                        break
                    if not block:
                        return
    raise ValueError("MCP interpreter differs from this Python installation")


def _verified(root):
    # Require the complete minimal layout. In particular no .pth, local DLLs,
    # packages, adjacent configuration overrides or redirected launchers.
    _directory(root, private=True)
    exe = root / PYTHON
    _require(os.path.lexists(root / MARK))
    _require({p.name for p in root.iterdir()} == {MARK, "pyvenv.cfg", exe.parent.name})
    _directory(exe.parent, private=True)
    _require(list(exe.parent.iterdir()) == [exe])
    for path, data in [(root / MARK, _marker(root)), (root / "pyvenv.cfg", _configuration())]:
        _require(_regular(path).st_size == len(data) and path.read_bytes() == data)
    _interpreter(exe)
    return str(exe)


class _Builder(venv.EnvBuilder):
    def setup_scripts(self, context):
        """No shell activators or package tools."""

    def create_configuration(self, context):
        # A stable base path lets the child check the same configuration.
        cfg = Path(context.env_dir) / "pyvenv.cfg"
        cfg.write_bytes(_configuration())
        if not WINDOWS:
            cfg.chmod(0o600)


def setup(env=None):
    """Create on explicit request only. Never upgrade or clear an existing path."""
    root = _location(env)
    created = not _exists(root, create=True)
    if created:
        with tempfile.TemporaryDirectory(dir=root.parent) as temp:
            stage = Path(temp)
            _Builder(with_pip=False, clear=False, symlinks=False).create(stage)
            _interpreter(stage / PYTHON)
            # Reserve the name exclusively, then publish only the interpreter,
            # its configuration and a final marker. Ignore all optional aliases.
            root.mkdir(mode=0o700)
            (root / PYTHON.parent).mkdir(mode=0o700)
            for name in [PYTHON, "pyvenv.cfg"]:
                (stage / name).rename(root / name)
            with (root / MARK).open("xb") as receipt:
                receipt.write(_marker(root))
                if not WINDOWS:
                    os.fchmod(receipt.fileno(), 0o600)
    return dict(
        environment=str(root),
        python=_verified(root),
        created=created,
        isolated=True,
        sandbox=False,
        packages=[],
    )


def select(env=None, direct=False):
    """Select without launching or writing anything."""
    if direct:
        _require(env is None, "Choose either --direct or --env")
        return sys.executable
    root = _location(env)
    if not _exists(root) or not os.path.lexists(root / MARK):
        _require(env is None, "Missing managed MCP environment. Use mcp --setup --env PATH.")
        return sys.executable
    return _verified(root)


def dispatch(selected, argv):
    """Return None to serve here, or the private child's stdio exit status."""
    if Path(selected) == Path(sys.executable):
        return None
    root = Path(selected).parent.parent
    _require(select(root) == selected)
    if Path(sys.prefix) == root:
        return None
    _require(CHILD not in sys._xoptions, "MCP interpreter did not enter the requested environment")
    _require(len(argv) > 1 and argv[1] == "mcp", "Expected an MCP command")
    entry = ENTRY.lstat()
    _require(_plain(entry) and stat.S_ISREG(entry.st_mode))
    # argv[0] may be a Windows .cmd wrapper. Always enter this same Python kit.
    command = [selected, "-EB", "-s", "-X", CHILD, str(ENTRY), *argv[1:]]
    return subprocess.call(command)

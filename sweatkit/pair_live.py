"""Local, explicitly trusted desktop tests and live previews of native pairs.

A running child sees exactly one reviewed executable. Replacements need their
own full artifact digest on stdin. The preview owns the application buffer and
hands it to a new child only after checking the target and memory layout.
This is normal native execution with the caller's privileges, not a sandbox.
"""

import contextlib
import errno
import json
import os
import queue
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as CallTimeout
from pathlib import Path

from . import pair
from .pair_format import SHA, number, require, sha

CALL_TIMEOUT = 5
BUTTONS = {
    "Left": 1,
    "Right": 2,
    "Up": 4,
    "Down": 8,
    "space": 16,
    "w": 32,
    "s": 64,
    "a": 128,
    "d": 256,
    "Return": 512,
}


def _origin(path):
    """Refuse marked inputs before making any executable copy."""
    if sys.platform == "darwin":
        import ctypes as c

        get = c.CDLL(None, use_errno=True).getxattr
        get.argtypes = [
            c.c_char_p,
            c.c_char_p,
            c.c_void_p,
            c.c_size_t,
            c.c_uint32,
            c.c_int,
        ]
        get.restype = c.c_ssize_t
        n = get(os.fsencode(path), b"com.apple.quarantine", None, 0, 0, 1)
        require(n < 0, "cannot preview a quarantined download")
        require(c.get_errno() == errno.ENOATTR, "cannot check macOS download origin")
    elif os.name == "nt":
        try:
            with Path(str(path) + ":Zone.Identifier").open("rb"):
                raise ValueError("cannot preview a file with a Windows download marker")
        except FileNotFoundError:
            pass


def _identity(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "expected a regular file")
    return st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns, st.st_mode


def reviewed(path, trust, *, hardware=None):
    """Require the exact trusted local desktop pair, including its OS provenance."""
    require(
        type(trust) is str and SHA.fullmatch(trust), "supply the reviewed pair SHA-256"
    )
    path = Path(path).absolute()
    p = pair.load(path)
    require(p.artifact == trust, "pair differs from the trusted artifact")
    target, kind = p.spec["target"], p.spec["kind"]
    require(kind in ("image", "console", "canvas"), "local desktop pairs only")
    from . import pair_profile

    hw = pair.probe() if hardware is None else hardware
    require(target == hw["target"], "use a reviewed pair for this machine")
    assessment = pair_profile.eligibility(p, hw)
    require(
        assessment["allowed"],
        "ineligible for this machine. " + ", ".join(assessment.get("reasons", [])),
    )
    app, meta = pair.paths(path, target, kind)
    before = _identity(app), _identity(meta)
    _origin(app)
    _origin(meta)
    require(os.access(app, os.X_OK), "local application lacks execute permission")
    report = pair.verify(p)
    require(
        report.get("verified") is True and report.get("artifact") == trust,
        "the trusted pair failed verification",
    )
    require(
        pair.load(path).artifact == trust
        and before == (_identity(app), _identity(meta)),
        "pair changed during review",
    )
    return p, app


@contextlib.contextmanager
def launch(path, trust):
    """Yield a private byte-for-byte snapshot for a live console or canvas session.

    The editor can publish a replacement while the process runs, including
    on Windows. The desktop image is byte-identical to the reviewed original.
    """
    p, original = reviewed(path, trust)
    require(p.spec["kind"] in ("canvas", "console"), "images have no live session")
    with _snapshot(p, original, path) as app:
        yield p, app


@contextlib.contextmanager
def _snapshot(p, original, path):
    """Make one private executable from the reviewed in-memory bytes."""
    directory = tempfile.TemporaryDirectory(prefix="sweat-local-")
    try:
        app = Path(directory.name).resolve() / ("app.exe" if os.name == "nt" else "app")
        with app.open("xb") as out:
            out.write(p.binary)
        if os.name != "nt":
            app.chmod(0o500)
        require(app.read_bytes() == p.binary, "private application copy changed")
        _origin(original)
        _origin(Path(path).absolute())
        require(
            os.access(original, os.X_OK), "local application lacks execute permission"
        )
        yield app
    finally:
        _cleanup_snapshot(directory)


def _cleanup_snapshot(directory):
    # Windows can briefly lock the image even after the child has been reaped.
    # cleanup() detaches the finalizer on its first attempt, even on failure.
    for attempt, delay in enumerate((0.01, 0.02, 0.04, 0.08, 0.16, 0.32, None)):
        try:
            if attempt:
                shutil.rmtree(directory.name)
            else:
                directory.cleanup()
            return
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def _windows_job(proc):
    """Group helpers where the Windows host permits nested jobs."""
    import ctypes as c

    win = c.WinDLL("kernel32", use_last_error=True)
    win.CreateJobObjectW.restype = c.c_void_p
    job = c.c_void_p(win.CreateJobObjectW(None, None))
    if job:
        # Popen owns a process handle on Windows. Do not reopen by PID.
        if win.AssignProcessToJobObject(job, c.c_void_p(int(proc._handle))):
            return win, job
        win.CloseHandle(job)
    return None


def _stop(proc, job):
    if job is not None:
        win, handle = job
        try:
            win.TerminateJobObject(handle, 1)
        finally:
            win.CloseHandle(handle)
    elif os.name == "posix" and proc.returncode is None:
        # The child started a new session. Its unreaped PID identifies only
        # this launch's process group, including helpers retaining our pipes.
        # macOS may report EPERM when the only member has already exited.
        # Always follow up with direct-child polling and reaping.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=2)


@contextlib.contextmanager
def _child(app, args, *, interactive=False):
    """Keep synchronous pipe I/O off the control thread, with bounded shutdown.

    An inherited pipe may remain open even after the child exits. Only the
    worker owns pipe reads, writes and closes. A delayed or detached helper
    cannot hold the supervisor in a blocking close or interpreter shutdown.
    """
    proc = subprocess.Popen(
        [app, *args],
        stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=app.parent,
        start_new_session=os.name == "posix",
    )
    tasks = queue.SimpleQueue()

    def close_pipes():
        for stream in (proc.stdin, proc.stdout):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()

    def work():
        try:
            while True:
                task = tasks.get()
                if task is None:
                    return
                future, callback, values = task
                try:
                    future.set_result(callback(proc, *values))
                except BaseException as exc:
                    future.set_exception(exc)
        finally:
            close_pipes()

    def call(callback, *values, timeout, message):
        future = Future()
        tasks.put((future, callback, values))
        try:
            return future.result(timeout=timeout)
        except CallTimeout as exc:
            raise ValueError(message) from exc

    job = None
    worker = threading.Thread(target=work, daemon=True, name="sweat-pipes")
    try:
        if os.name == "nt":
            job = _windows_job(proc)
        worker.start()
        yield call
    finally:
        tasks.put(None)
        try:
            _stop(proc, job)
        finally:
            if worker.ident is not None:
                worker.join(timeout=0.25)
            else:
                close_pipes()


@contextlib.contextmanager
def _session(app):
    """Keep the native --session child alive across calls with a bounded reply time."""
    with _child(app, ["--session"], interactive=True) as submit:

        def exchange(proc, frame, buttons, state):
            proc.stdin.write(struct.pack("<QQQ", frame, buttons, len(state)))
            proc.stdin.write(state)
            proc.stdin.flush()
            data = proc.stdout.read(8 + len(state))
            require(
                len(data) == 8 + len(state),
                "native session ended before a complete frame",
            )
            return struct.unpack_from("<Q", data)[0], data[8:]

        def call(frame, buttons, state):
            return submit(
                exchange,
                frame,
                buttons,
                state,
                timeout=CALL_TIMEOUT,
                message="native session stopped responding",
            )

        yield call


def _layout(p):
    memory = sorted(
        (row["name"], row["offset"], row["size"])
        for row in p.spec["ranges"]
        if row["kind"] == "memory"
    )
    fields = ("project", "origin", "target", "kind", "width", "height", "span")
    return tuple(p.spec[key] for key in fields), memory


def _rgb(p, state):
    count = p.spec["width"] * p.spec["height"]
    data = bytearray(count * 3)
    for channel in range(3):
        data[channel::3] = state[channel : count * 4 : 4]
    return bytes(data)


class Preview:
    """One trusted program, its current buffer and explicit per-revision approvals."""

    def __init__(self, path, trust):
        self.path = Path(path).absolute()
        with contextlib.ExitStack() as stack:
            self.active, app = stack.enter_context(launch(self.path, trust))
            self.state = bytes(self.active.spec["span"])
            self._call = stack.enter_context(_session(app))
            self._stack = stack.pop_all()
        self.frames = self.swaps = self.rejected = self.value = 0

    def close(self):
        self._stack.close()

    def _approve(self, trust, frame, buttons):
        with contextlib.ExitStack() as candidate:
            p, app = candidate.enter_context(launch(self.path, trust))
            require(
                _layout(p) == _layout(self.active),
                "incompatible live layout, restart required",
            )
            if p.binary == self.active.binary:
                self.active = p
                return None
            call = candidate.enter_context(_session(app))
            # The old process and buffer stay untouched until a full reply arrives.
            value, state = call(frame, buttons, self.state)
            old = self._stack
            self.active, self._call = p, call
            self._stack = candidate.pop_all()
            self.swaps += 1
            old.close()
            return value, state

    def tick(self, buttons=0, approval=None):
        number(buttons, (1 << 64) - 1, "invalid buttons")
        frame = self.frames + 1
        result = None
        if approval is not None:
            try:
                result = self._approve(approval, frame, buttons)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                self.rejected += 1
                event = {"rejected": str(exc), "active": self.active.artifact}
            else:
                event = {"approved": self.active.artifact, "frame": frame}
            print(json.dumps(event), file=sys.stderr, flush=True)
        if result is None:
            result = self._call(frame, buttons, self.state)
        self.value, self.state = result
        self.frames = frame

    def result(self):
        data = {
            "target": self.active.spec["target"],
            "artifact": self.active.artifact,
            "frames": self.frames,
            "swaps": self.swaps,
            "rejected": self.rejected,
            "value": self.value,
            "state_sha256": sha(self.state),
        }
        if self.active.spec["kind"] == "canvas":
            data["rgb_sha256"] = sha(_rgb(self.active, self.state))
        return data


def _read_ready(fd):
    """Nonblocking terminal/pipe reads. Empty bytes indicate a closed stream."""
    if os.name != "nt":
        return os.read(fd, 256) if select.select([fd], [], [], 0)[0] else None
    import msvcrt

    if os.isatty(fd):
        if not msvcrt.kbhit():
            return None
        key = msvcrt.getwche()
        return b"\n" if key == "\r" else key.encode("ascii", "replace")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        import ctypes as c

        size = c.c_ulong()
        handle = c.c_void_p(msvcrt.get_osfhandle(fd))
        if not c.windll.kernel32.PeekNamedPipe(
            handle, None, 0, None, c.byref(size), None
        ):
            return b""
        if not size.value:
            return None
    return os.read(fd, 256)


class _Approvals:
    """Only complete, newline-terminated approvals count. No background stdin reader."""

    def __init__(self):
        try:
            self.fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            self.fd = None
        self.pending = b""

    def poll(self):
        if self.fd is None:
            return None
        if b"\n" not in self.pending:
            try:
                chunk = _read_ready(self.fd)
            except (OSError, ValueError):
                chunk = b""
            if chunk is None:
                return None
            if not chunk:
                self.fd = None
                return None
            if chunk == b"\b" and os.name == "nt" and os.isatty(self.fd):
                self.pending = self.pending[:-1]
            else:
                self.pending += chunk
        line, end, rest = self.pending.partition(b"\n")
        if not end:
            # Oversized input stays invalid until its newline, without growing indefinitely.
            self.pending = line[:66]
            return None
        self.pending = rest
        return line.removesuffix(b"\r").decode("ascii", "replace")


def _window(session, approvals, frames, fps):
    try:
        import tkinter as tk
    except ImportError as exc:
        raise ValueError(
            "install Tk for a visible live preview or use --headless"
        ) from exc
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise ValueError("live preview needs a desktop or --headless") from exc
    spec = session.active.spec
    header = f"P6\n{spec['width']} {spec['height']}\n255\n".encode()
    root.title(spec["title"] or session.path.stem)
    view = tk.Label(root, borderwidth=0, padx=0, pady=0)
    view.pack()
    held = set()
    root.bind("<KeyPress>", lambda event: held.add(event.keysym))
    root.bind("<KeyRelease>", lambda event: held.discard(event.keysym))
    root.bind("<FocusOut>", lambda event: held.clear())
    root.bind("<Escape>", lambda event: root.quit())
    root.protocol("WM_DELETE_WINDOW", root.quit)
    failures = []

    def step():
        start = time.monotonic()
        try:
            command = approvals.poll()
            if command == "quit":
                root.quit()
                return
            session.tick(sum(BUTTONS.get(key, 0) for key in held), command)
            image = header + _rgb(session.active, session.state)
            view.image = tk.PhotoImage(data=image, format="PPM")
            view.configure(image=view.image)
            if frames and session.frames >= frames:
                root.after_idle(root.quit)
            else:
                delay = 1 / fps - (time.monotonic() - start)
                root.after(max(1, round(delay * 1000)), step)
        except (
            OSError,
            RuntimeError,
            ValueError,
            tk.TclError,
            subprocess.SubprocessError,
        ) as exc:
            failures.append(exc)
            root.quit()

    root.after_idle(step)
    try:
        root.mainloop()
    finally:
        root.destroy()
    if failures:
        raise failures[0]


def run(path, trust, frames=0, fps=60, headless=False):
    """Run a local preview. Type a reviewed pair digest to swap, or quit to stop."""
    number(frames, 100000, "frames must be in 0..100000")
    number(fps, 240, "fps must be in 1..240", 1)
    require(type(headless) is bool, "headless must be boolean")
    with contextlib.closing(Preview(path, trust)) as session:
        approvals = _Approvals()
        if approvals.fd is not None and os.isatty(approvals.fd):
            print(
                "Enter a reviewed pair SHA-256 to reload, or quit to stop.",
                file=sys.stderr,
            )
        if session.active.spec["kind"] == "canvas" and not headless:
            _window(session, approvals, frames, fps)
        else:
            while not frames or session.frames < frames:
                start = time.monotonic()
                command = approvals.poll()
                if command == "quit":
                    break
                session.tick(approval=command)
                if session.frames != frames:
                    time.sleep(max(0, 1 / fps - (time.monotonic() - start)))
        return session.result()

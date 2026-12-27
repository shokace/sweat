"""Local native calls, fixture replay and hot replacement with a persistent memory window."""

import contextlib
import json
import os
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from pathlib import Path

from .images import readfile
from .modules import MAX_SPAN, check, number
from .native import extract, plan, stage
from .sim import simulate


def local_variant(c, hw):
    """Reuse the saved encoding when compatible. Always regenerate from records."""
    if c.target == hw["target"] and c.image is not None:
        from .tuning import available

        if c.image.variant in available(hw):
            return c.image.variant
    return None


def execute(c, hw, args):
    check("--session" not in args, "reserved private protocol")
    options = plan(c.index, hw["target"], hw, local_variant(c, hw))
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / ("local.exe" if os.name == "nt" else "local.swt")
        stage(path, c.index, hw["target"], options["variant"])
        return sp.run(
            [str(path), *args],
            timeout=None if (c.index.controls or c.index.canvas) and not args else 30,
        ).returncode


class Worker:
    def __init__(self, index, hw, variant=None):
        options = plan(index, hw["target"], hw, variant)
        self.variant = options["variant"]
        self.index = index
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / ("local.exe" if os.name == "nt" else "local.swt")
        try:
            self.data = stage(path, index, hw["target"], options["variant"])
            self.p = sp.Popen(
                [str(path), "--session"], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL
            )
        except BaseException:
            self.tmp.cleanup()
            raise

    def send(self, a, b, data, timeout=5):
        check(
            self.index.span <= len(data) <= MAX_SPAN, "input shorter than memory span or over 8 MiB"
        )
        msg = struct.pack("<3Q", number(a), number(b), len(data))
        # A native loop must not hold the supervisor open indefinitely.
        timer = threading.Timer(timeout, self.p.kill)
        timer.daemon = True
        timer.start()
        try:
            self.p.stdin.write(msg)
            self.p.stdin.write(data)
            self.p.stdin.flush()
            reply = self.p.stdout.read(8 + len(data))
            check(len(reply) == 8 + len(data), "native call stopped or exceeded its time limit")
            return int.from_bytes(reply[:8], "little"), reply[8:]
        finally:
            timer.cancel()
            timer.join()

    def close(self):
        with contextlib.suppress(OSError):
            self.p.stdin.close()
        try:
            self.p.wait(timeout=1)
        except sp.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()
        self.tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def cases(index, hw, variant=None):
    check(index.cases, "no case records; add a vector using sweat edit")
    results = []
    with Worker(index, hw, variant) as worker:
        for v in index.cases:
            a, b, data, expected, after = v.args
            sim = simulate(index, a, b, data)
            n, out = worker.send(a, b, data)
            match = n == int(sim["result"]) and out == sim["memory"]
            ok = match and n == expected and (not after or after == out)
            check(
                ok,
                f"{v.name} failed: got {n}, expected {expected}, memory match={not after or after == out}, simulator match={match}",
            )
            results.append(dict(case=v.name, result=str(n), bytes=len(out), steps=sim["steps"]))
    return dict(
        passed=len(results),
        revision=index.p.revision(),
        target=hw["target"],
        variant=worker.variant,
        cases=results,
    )


def signature(idx):
    return (
        idx.p.project,
        idx.p.bits,
        {v.name: v.args for v in idx.p.items if v.op == "field"},
        [(v.name, v.op, v.args) for v in idx.controls],
        idx.title,
        idx.canvas.args if idx.canvas else None,
    )


class Live:
    def __init__(self, path, hw):
        self.path = path
        self.hw = hw
        self.key = self.stat()
        self.current = extract(readfile(path))
        self.worker = Worker(self.current.index, hw, local_variant(self.current, hw))
        self.pending = None
        self.count = 0
        self.swaps = 0
        self.memory = bytearray(self.current.index.span)
        for v in self.current.index.controls:
            if v.op in ("toggle", "slider", "number"):
                self.set_control(v, v.args[4])

    def set_control(self, v, n):
        off = self.current.index.by[v.args[0]].args[0]
        struct.pack_into("<I", self.memory, off, n)

    def stat(self):
        s = self.path.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    def poll(self):
        # GETs can see new assets without invoking a stateful function. Test a new
        # worker with the next real input before retiring the known-good one.
        try:
            key = self.stat()
            if key != self.key:
                self.key = key
                self.pending = None
                change = extract(readfile(self.path))
                if change.p != self.current.p or local_variant(change, self.hw) != local_variant(
                    self.current, self.hw
                ):
                    check(
                        signature(change.index) == signature(self.current.index),
                        "incompatible project, word size, fields or panel",
                    )
                    check(not change.index.opaque, "opaque code cannot be hot loaded")
                    self.pending = change
        except (ValueError, OSError) as err:
            print(json.dumps(dict(rejected=str(err))), file=sys.stderr, flush=True)
        return self.pending or self.current

    def send(self, a, b, data=None):
        stateful = data is None
        if stateful:
            data = bytes(self.memory)
        change = self.poll()
        candidate = None
        if self.pending:
            self.pending = None
            try:
                candidate = Worker(change.index, self.hw, local_variant(change, self.hw))
                value, out = candidate.send(a, b, data)
            except (ValueError, OSError, sp.SubprocessError) as err:
                if candidate:
                    candidate.close()
                candidate = None
                print(json.dumps(dict(rejected=str(err))), file=sys.stderr, flush=True)
            else:
                previous = self.worker
                self.current = change
                self.worker = candidate
                self.swaps += 1
                if previous:
                    previous.close()
        if candidate is None:
            if self.worker is None:
                self.worker = Worker(
                    self.current.index, self.hw, local_variant(self.current, self.hw)
                )
            try:
                value, out = self.worker.send(a, b, data)
            except (OSError, ValueError, sp.SubprocessError):
                if self.worker.p.poll() is not None:
                    self.worker.close()
                    self.worker = None
                raise
        if stateful:
            self.memory[:] = out
        self.count += 1
        return value, out

    def action(self, row=None, value=None):
        # Keep the last accepted window intact on input or worker failure.
        a = b = 0
        saved = bytes(self.memory)
        if row is not None:
            controls = self.current.index.controls
            check(type(row) is int and 0 <= row < len(controls), "unknown control")
            v = controls[row]
            check(v.op in ("button", "toggle", "slider", "number"), "read-only control")
            a = v.args[1]
            if v.op == "button":
                b = 1
            else:
                check(
                    type(value) is int and v.args[2] <= value <= v.args[3], "out of control range"
                )
                b = value
                self.set_control(v, b)
        try:
            return self.send(a, b)
        except BaseException:
            self.memory[:] = saved
            raise

    def values(self):
        idx = self.current.index
        return [
            struct.unpack_from("<I", self.memory, idx.by[v.args[0]].args[0])[0]
            for v in idx.controls
        ]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.worker:
            self.worker.close()


def panel(session):
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError as e:
        raise ValueError("editor panels need Tk") from e
    try:
        root = tk.Tk()
    except tk.TclError as e:
        raise ValueError("desktop required for panel") from e
    idx = session.current.index
    root.title(idx.title)
    body = ttk.Frame(root, padding=20)
    body.grid(sticky="nsew")
    widgets = {}
    busy = False

    def change(v=None):
        nonlocal busy
        if busy:
            return
        busy = True
        try:
            n = None
            if v and v.op != "button":
                try:
                    n = min(v.args[3], max(v.args[2], int(float(widgets[v.name].get()))))
                except (ValueError, OverflowError):
                    return
            session.action(idx.controls.index(v) if v else None, n)
            for item, value in zip(idx.controls, session.values()):
                if item.op != "button":
                    widgets[item.name].set(value)
        finally:
            busy = False

    for j, v in enumerate(idx.controls):
        field, event, lo, hi, initial, title = v.args
        var = tk.StringVar(value=str(initial))
        widgets[v.name] = var
        cmd = lambda *args, v=v: change(v)
        if v.op == "button":
            widget = ttk.Button(body, text=title, command=cmd)
        elif v.op == "toggle":
            widget = ttk.Checkbutton(body, text=title, variable=var, command=cmd)
        else:
            ttk.Label(body, text=title).grid(column=0, row=j, sticky="w", padx=8)
            if v.op == "slider":
                widget = ttk.Scale(body, from_=lo, to=hi, length=180, variable=var, command=cmd)
            elif v.op == "progress":
                widget = ttk.Progressbar(body, maximum=hi, variable=var)
            elif v.op == "number":
                widget = ttk.Spinbox(body, from_=lo, to=hi, textvariable=var, command=cmd)
                widget.bind("<Return>", cmd)
            else:
                widget = ttk.Label(body, textvariable=var)
        widget.grid(column=1, row=j, sticky="ew", pady=6)
    change()

    def poll():
        try:
            if session.stat() != session.key:
                change()
        except OSError:
            pass
        root.after(100, poll)

    poll()
    root.mainloop()


class CanvasSession:
    """Present live worker frames through the same desktop preview as SWT4."""

    def __init__(self, session):
        self.worker_session = session
        self.path = session.path
        width, height, _ = session.current.index.canvas.args
        self.bytes = width * height * 4
        self.header = f"P6\n{width} {height}\n255\n".encode()

    @property
    def frames(self):
        return self.worker_session.count

    def tick(self, _number, buttons):
        _, rgba = self.worker_session.send(self.frames + 1, buttons)
        rgb = bytearray(self.bytes // 4 * 3)
        for plane in range(3):
            rgb[plane::3] = rgba[plane : self.bytes : 4]
        return self.header + rgb


def live(a, hw):
    check(0 <= a.frames and 1 <= a.fps <= 240, "invalid timing")
    with Live(a.file, hw) as session:
        if session.current.index.canvas and not a.headless:
            from .session import window

            window(CanvasSession(session), a)
        elif session.current.index.controls and not a.headless:
            panel(session)
        else:
            while not a.frames or session.count < a.frames:
                start = time.monotonic()
                word = session.count + 1 if session.current.index.canvas else a.number
                value, data = session.send(word, a.buttons)
                print(
                    json.dumps(
                        dict(
                            frame=session.count,
                            result=str(value),
                            revision=session.current.revision,
                            swaps=session.swaps,
                        )
                    ),
                    flush=True,
                )
                if session.count != a.frames:
                    time.sleep(max(0, 1 / a.fps - (time.monotonic() - start)))

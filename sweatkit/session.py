"""Continuous local previews use a fresh trusted host, never an incoming executable."""

import contextlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .images import plan, readfile, stage
from .model import check, extract, page


def _compatible(a, b):
    check(a.project == b.project, "different project")
    check(
        (a.graph.width, a.graph.height) == (b.graph.width, b.graph.height),
        "canvas changed, restart",
    )
    check(
        all(
            v.op not in ("length", "byte", "sum8", "le32", "be32", "stdout_byte")
            for v in b.graph.nodes.values()
        ),
        "use standalone execution for byte streams",
    )
    for k, v in a.graph.nodes.items():
        if v.op == "state":
            new = b.graph.nodes.get(k)
            check(
                new and new.op == "state" and new.label == v.label,
                f"state {k} incompatible, restart",
            )


class Preview:
    def __init__(self, source, hw, tmp):
        self.path = Path(source)
        self.target = hw["target"]
        self.stat = None
        chain = extract(readfile(self.path))[0]
        self.active = chain[0]
        _compatible(self.active, self.active)
        g = self.active.graph
        self.width, self.height = g.width, g.height
        settings = plan(hw, g, self.target, "cpu", False)
        exe = Path(tmp) / ("play.exe" if os.name == "nt" else "play.swt")
        stage(exe, chain, self.target, settings["kernel"], False)
        self.p = subprocess.Popen(
            [str(exe), "--session"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self.swaps = 0
        self.frames = 0

    def tick(self, number=0, buttons=0):
        payload = b""
        pending = None
        try:
            s = self.path.stat()
            key = (s.st_ino, s.st_mtime_ns, s.st_size)
            if self.stat != key:
                self.stat = key
                chain = extract(readfile(self.path))[0]
                if chain[0].id != self.active.id:
                    _compatible(self.active, chain[0])
                    payload = page(chain, self.target, 0, False)
                    pending = chain[0]
        except (ValueError, OSError) as err:
            print(json.dumps(dict(rejected=str(err))), file=sys.stderr, flush=True)
        self.p.stdin.write(
            (b"\2" if payload else b"\1") + payload + struct.pack("<QQ", number, buttons)
        )
        self.p.stdin.flush()
        if self.width:
            prefix = f"P6\n{self.width} {self.height}\n255\n".encode()
            length = len(prefix) + self.width * self.height * 3
            value = self.p.stdout.read(length)
            check(len(value) == length and value.startswith(prefix), "invalid preview frame")
        else:
            value = int(self.p.stdout.readline())
        if pending:
            self.active = pending
            self.swaps += 1
        self.frames += 1
        return value

    def close(self):
        with contextlib.suppress(OSError):
            self.p.stdin.close()
        try:
            self.p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()


def window(session, a):
    try:
        import tkinter as tk
    except ImportError as e:
        raise ValueError("interactive live windows need Tk; use --headless for tests") from e
    try:
        root = tk.Tk()
    except tk.TclError as e:
        raise ValueError("no desktop for live preview") from e
    root.title("Sweat · " + session.path.name)
    view = tk.Label(root, padx=0, pady=0, borderwidth=0)
    view.pack()
    held = set()
    bits = {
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
    root.bind("<KeyPress>", lambda e: held.add(e.keysym))
    root.bind("<KeyRelease>", lambda e: held.discard(e.keysym))
    root.bind("<Escape>", lambda e: root.destroy())
    root.bind("<FocusOut>", lambda e: held.clear())
    errors = []

    def tick():
        start = time.perf_counter()
        try:
            ppm = session.tick(a.number, a.buttons | sum(bits.get(k, 0) for k in held))
            view.image = tk.PhotoImage(data=ppm, format="PPM")
            view.configure(image=view.image)
            if a.frames and session.frames >= a.frames:
                root.after(1, root.destroy)
            else:
                root.after(max(1, int(1000 / a.fps - (time.perf_counter() - start) * 1000)), tick)
        except Exception as e:
            errors.append(e)
            root.destroy()

    root.after(0, tick)
    root.mainloop()
    if errors:
        raise errors[0]


def live(a, hw):
    check(0 <= a.frames <= 100000 and 1 <= a.fps <= 240, "invalid frame limit or frame rate")
    check(0 <= a.number < 2**64 and 0 <= a.buttons < 2**64, "input outside u64 range")
    with tempfile.TemporaryDirectory() as tmp:
        with contextlib.closing(Preview(a.file, hw, tmp)) as session:
            if session.width and not a.headless:
                window(session, a)
            else:
                from .images import digest

                while not a.frames or session.frames < a.frames:
                    result = session.tick(a.number, a.buttons)
                    print(
                        json.dumps(
                            dict(
                                frame=session.frames,
                                revision=session.active.id,
                                value=digest(result) if isinstance(result, bytes) else str(result),
                            )
                        ),
                        flush=True,
                    )
                    if session.frames != a.frames:
                        time.sleep(1 / a.fps)
            return dict(
                revision=session.active.id,
                frames=session.frames,
                swaps=session.swaps,
                pid=session.p.pid,
            )

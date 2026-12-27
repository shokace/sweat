"""Sweat agent and human interface. Protocol output is JSON."""

import argparse
import dataclasses
import json
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

from . import (
    device,
    esp_probe,
    history,
    mcp_env,
    modules,
    native_cli,
    onboard,
    platforms,
    reactor,
    register_maps,
    target_profile,
)
from .hardware import probe
from .images import (
    KERNELS,
    PACKS,
    calibrate,
    digest,
    plan,
    profile,
    publish,
    readfile,
    stage,
    template,
    verified,
)
from .model import (
    CAPACITY,
    OPS,
    RECORD,
    SPEC,
    TARGETS,
    ZERO,
    Graph,
    Node,
    catalog,
    changes,
    check,
    create,
    evolve,
    extract,
    merge,
)


def integer(s):
    return int(s, 0)


def canvas(s):
    try:
        a, b = map(int, s.lower().split("x"))
        return a, b
    except ValueError:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT")


def parser():
    p = argparse.ArgumentParser(prog="sweat", description="Edit native and portable Sweat binaries")
    p.add_argument(
        "--version",
        action="version",
        version=f"sweat {modules.VERSION} (SWT5 native modules + SWT4 ABI 1)",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    maintenance = sub.add_parser("update", allow_abbrev=False, help="update the installed Sweat kit")
    mode = maintenance.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="report the current release without installing it")
    mode.add_argument("--expect", metavar="SHA256", help="install only the previously reviewed archive")
    mode.add_argument("--rollback", action="store_true", help="return to the preceding verified kit offline")
    native_cli.options(sub)
    mcp_env.options(sub)
    device.options(sub)
    esp_probe.options(sub)
    onboard.options(sub)
    platforms.options(sub)
    register_maps.options(sub)
    reactor.options(sub)
    profile = sub.add_parser(
        "assess",
        allow_abbrev=False,
        help="check a researched target profile against the ABI and a program",
    )
    profile.add_argument("profile", type=Path, help="local evidence JSON, up to 32 KiB")
    profile.add_argument("--file", type=Path, help="dry-encode a selected SWT5 program")
    profile.add_argument(
        "--source",
        action="append",
        metavar="ID=LOCAL_PATH",
        help="check a cited SHA-256 against a local document (repeat for each source)",
    )
    sub.add_parser("hardware", help="measure host device capabilities and budgets")
    sub.add_parser("api", help="discover binary node operations")
    sub.add_parser("targets", help="list installed adapters")
    live = sub.add_parser("live", help="preserve state while previewing binary revisions")
    live.add_argument("file", type=Path)
    live.add_argument("--frames", type=int, default=0)
    live.add_argument("--fps", type=int, default=60)
    live.add_argument("--headless", action="store_true")
    live.add_argument("--number", type=integer, default=0)
    live.add_argument("--buttons", type=integer, default=0)
    tune = sub.add_parser("tune", help="measure and cache native byte-sum choices")

    def sample_size(parser):
        parser.add_argument(
            "--sample-bytes",
            type=int,
            metavar="N",
            help="SWT5 sum8 calibration input, 1..8388608 bytes (default 1 MiB)",
        )

    sample_size(tune)
    tune.add_argument("--trials", type=int, default=7)
    tune.add_argument("--native", action="store_true", help="measure SWT5 vector variants")
    for key in (
        "init",
        "inspect",
        "verify",
        "history",
        "trace",
        "pick",
        "plan",
        "adapt",
        "optimize",
        "set",
        "node",
        "drop",
        "batch",
        "restore",
        "merge",
        "diff",
        "fork",
        "records",
        "checkpoint",
        "run",
    ):
        q = sub.add_parser(key)
        q.add_argument("file", type=Path)
        if key in ("adapt", "fork", "checkpoint"):
            q.add_argument("out", type=Path)
        if key in ("init", "adapt", "fork", "checkpoint", "plan"):
            q.add_argument(
                "--target", choices=TARGETS if key == "init" else native_cli.TARGET_CHOICES
            )
        if key in ("init", "adapt", "fork", "checkpoint", "plan", "optimize"):
            q.add_argument("--renderer", choices=["auto", "cpu", "metal"], default="auto")
        if key in ("node", "set", "drop", "trace"):
            q.add_argument("id", type=str if key in ("trace", "set") else integer)
        if key in ("node", "init"):
            if key == "node":
                q.add_argument("op", choices=OPS)
            else:
                q.add_argument("--op", default="input", choices=OPS)
                q.add_argument("--canvas", type=canvas, default=(0, 0))
            q.add_argument("--value", type=integer, default=0)
            q.add_argument("--label", default="")
        if key == "node":
            q.add_argument("--inputs", type=integer, nargs="*", default=[])
            q.add_argument("--output", action="store_true")
        if key == "run":
            q.add_argument("args", nargs=argparse.REMAINDER)
        if key == "optimize":
            sample_size(q)
            q.add_argument(
                "--watch",
                type=int,
                metavar="SECONDS",
                help="repeat in foreground until interrupted",
            )
        if key == "batch":
            q.add_argument(
                "--replace", action="store_true", help="replace all records in a single revision"
            )
            q.add_argument("--output", type=integer)
            q.add_argument("--canvas", type=canvas)
        if key == "set":
            q.add_argument("value", type=integer)
        if key == "pick":
            q.add_argument("x", type=int)
            q.add_argument("y", type=int)
            q.add_argument("--frame", type=int, default=1)
            q.add_argument("--buttons", type=integer, default=0)
        if key == "restore":
            q.add_argument("revision")
        if key in ("merge", "diff"):
            q.add_argument("other", type=Path)
        if key in ("node", "set", "drop", "batch", "restore", "merge", "optimize"):
            q.add_argument("--base", required=True)
            q.add_argument("--artifact", help="optional target-specific concurrency guard")
    return p


def describe(raw):
    chain, t, k, g, off = extract(raw)
    head = chain[0]
    graph = head.graph
    nodes = []
    for i, node in enumerate(sorted(graph.nodes.values(), key=lambda n: n.id)):
        start = off + 160 + i * 64
        nodes.append(
            dict(
                id=node.id,
                op=node.op,
                label=node.label,
                value=str(node.value),
                inputs=dict(zip(SPEC[OPS[node.op]][1].split(), node.inputs)),
                consumers=[v.id for v in graph.nodes.values() if node.id in v.inputs],
                record_offset=start,
                immediate_offset=start + 32 if node.op in ("constant", "state") else None,
            )
        )
    return dict(
        format="SWT4",
        revision=head.id,
        project=head.project.hex(),
        artifact=digest(raw),
        target=t,
        renderer="metal" if g else "cpu" if graph.width else "none",
        kernel=KERNELS[k],
        canvas=[graph.width, graph.height],
        output=graph.output,
        previous_revisions=len(chain) - 1,
        history="embedded-legacy" if history.is_legacy(chain) else history.mode(),
        free_bytes=CAPACITY - 64 - int.from_bytes(raw[off + 28 : off + 32], "little"),
        nodes=nodes,
        validation="portable data only",
    )


def trace(raw, key):
    graph = describe(raw)
    nodes = {n["id"]: n for n in graph["nodes"]}
    check(key in nodes, "no matching semantic node")

    def closure(up):
        seen = set()
        todo = [key]
        while todo:
            k = todo.pop()
            if k in seen:
                continue
            seen.add(k)
            v = nodes[k]
            todo.extend(v["inputs"].values() if up else v["consumers"])
        return [nodes[k] for k in sorted(seen - {key})]

    return dict(
        revision=graph["revision"],
        selected=nodes[key],
        dependencies=closure(True),
        affected=closure(False),
    )


def replay(chain, hw, a):
    graph = chain[0].graph
    check(
        0 <= a.x < graph.width and 0 <= a.y < graph.height and 1 <= a.frame <= 10000,
        "point or frame outside limits",
    )
    check(0 <= a.buttons < 2**64, "bad button mask")
    check(graph.width * graph.height * a.frame <= 500_000_000, "replay budget exceeded")
    settings = plan(hw, graph, hw["target"], "cpu", False)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / ("replay.exe" if sys.platform == "win32" else "replay.swt")
        blob = stage(path, chain, hw["target"], settings["kernel"], False)
        hit = int(
            sp.check_output(
                [
                    str(path),
                    "--frame",
                    str(a.frame),
                    "--buttons",
                    str(a.buttons),
                    "--pick",
                    str(a.x),
                    str(a.y),
                ],
                stdin=sp.DEVNULL,
                timeout=10,
            )
        )
        info = trace(blob, hit) if hit else dict(selected=None, revision=chain[0].id)
        return dict(point=[a.x, a.y], frame=a.frame, offset_scope="local replay", **info)


def apply_change(chain, a):
    g = chain[0].graph
    nodes = dict(g.nodes)
    output = g.output
    w, h = g.width, g.height
    if a.cmd == "restore":
        match = next(
            (
                r
                for r in chain
                if r.id == a.revision or getattr(r, "event", {}).get("legacy") == a.revision
            ),
            None,
        )
        check(match, "revision absent")
        return evolve(chain, match.graph)
    if a.cmd == "merge":
        return merge(chain, history.load(a.other, extract(readfile(a.other))[0]))
    if a.cmd == "set":
        check(
            a.id in nodes and nodes[a.id].op in ("constant", "state"),
            "expected a constant or initial state",
        )
        nodes[a.id] = dataclasses.replace(nodes[a.id], value=a.value)
    if a.cmd == "node":
        nodes[a.id] = Node(a.id, a.op, tuple(a.inputs), a.value, a.label)
        if a.output:
            output = a.id
    if a.cmd == "drop":
        check(a.id in nodes, "missing node")
        del nodes[a.id]
    if a.cmd == "batch":
        if a.replace:
            nodes.clear()
        raw = sys.stdin.buffer.read(64 * 256 + 1)
        check(len(raw) % 64 == 0 and len(raw) <= 64 * 256, "expected at most 256 binary records")
        seen = set()
        for pos in range(0, len(raw), 64):
            n = Node.decode(raw[pos : pos + 64])
            check(n.id not in seen, "duplicate patch ID")
            seen.add(n.id)
            nodes[n.id] = n
        if a.output is not None:
            output = a.output
        if a.canvas is not None:
            w, h = a.canvas
    return evolve(chain, Graph(nodes, output, w, h))


def execute(a):
    cmd = a.cmd
    if cmd == "update":
        from .updates import update

        return update(PACKS.parent, modules.VERSION, a.check, a.rollback, a.expect)
    if cmd in ("mcp", "code", "direct"):
        return mcp_env.execute(a)
    if cmd in ("devices", "bridge", "bus"):
        return device.execute(a)
    if cmd in ("esp", "ram"):
        return esp_probe.execute(a)
    if cmd in ("onboard", "recover"):
        return onboard.execute(a)
    if cmd in ("platforms", "platform", "handoff"):
        return platforms.execute(a)
    if cmd == "svd":
        return register_maps.execute(a)
    if cmd == "interact":
        return reactor.execute(a)
    if cmd == "assess":
        from . import native

        check(a.profile.is_file(), "expected a regular target dossier")
        with a.profile.open("rb") as stream:
            data = stream.read(target_profile.MAX_BYTES + 1)
        check(len(data) <= target_profile.MAX_BYTES, "target profile exceeds 32 KiB")
        dossier = native_cli.read_json(data.decode("utf-8"))
        index = native.extract(readfile(a.file)).index if a.file else None
        return target_profile.audit_local(dossier, a.source, index)
    if cmd == "new":
        return native_cli.initial(a)
    if cmd == "templates":
        return native_cli.TEMPLATES
    if cmd == "api":
        return dict(
            version=modules.VERSION,
            native=modules.api(),
            record=RECORD.format,
            opcodes=catalog(),
            targets=TARGETS,
            numeric="u64 little endian, decimal strings for immediate fields",
            abi=1,
        )
    if cmd == "targets":
        installed = []
        for t in TARGETS:
            if (PACKS / t).exists():
                installed.append(dict(target=t, sha256=digest(template(t)[0])))
        return dict(
            installed=installed,
            native=[t for t in TARGETS if (PACKS / "native" / (t + "-0")).is_file()],
            freestanding=modules.DEVICES,
        )
    if cmd == "hardware":
        hw = probe()
        return dict(**hw, calibration=profile(hw) if (PACKS / hw["target"]).exists() else None)
    if cmd == "tune":
        if a.native:
            from .tuning import measure

            return measure(probe(), a.trials, sample_bytes=a.sample_bytes)
        check(a.sample_bytes is None, "--sample-bytes requires tune --native")
        return calibrate(probe(), a.trials)
    if cmd != "init":
        raw = readfile(a.file)
        if modules.MAGIC in raw and not (
            b"SWT4:PORTABLE:v1" in raw and raw.index(b"SWT4:PORTABLE:v1") < raw.index(modules.MAGIC)
        ):
            return native_cli.execute(a, raw)
        check(cmd not in native_cli.COMMANDS, "expected SWT5 module program")
        if cmd in ("trace", "set"):
            a.id = integer(a.id)
        if cmd == "live":
            from .session import live

            return live(a, probe())
        if hasattr(a, "target"):
            check(not a.target or a.target in TARGETS, "SWT4 requires a desktop target")
    if cmd in (
        "init",
        "adapt",
        "optimize",
        "plan",
        "pick",
        "fork",
        "checkpoint",
        "run",
        "set",
        "node",
        "drop",
        "restore",
        "batch",
        "merge",
    ):
        hw = probe()
    if cmd == "init":
        n = Node(1, a.op, (), a.value, a.label)
        chain = create(Graph({1: n}, 1, *a.canvas))
        chain[0].graph.encode()
        return publish(
            a.file, chain, plan(hw, chain[0].graph, a.target or hw["target"], a.renderer)
        )
    if cmd == "inspect":
        return describe(raw)
    if cmd == "trace":
        return trace(raw, a.id)
    if cmd == "verify":
        checked = verified(raw)[0]
        return dict(
            verified=True,
            checkpoint=checked[-1].parent != ZERO,
            scope="exact local host and portable data",
            revision=checked[0].id,
            artifact=digest(raw),
        )
    chain, t, k, g, _ = extract(raw)
    head = chain[0]
    if cmd == "records":
        sys.stdout.buffer.write(head.graph.encode()[16:])
        return
    if cmd == "run":
        # Temporary local execution discards foreign code, including native headers.
        check("--session" not in a.args, "reserved host option")
        settings = plan(hw, head.graph, hw["target"])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ("local.swt.exe" if sys.platform == "win32" else "local.swt")
            stage(path, chain, hw["target"], settings["kernel"], settings["renderer"] == "metal")
            return sp.run([str(path), *a.args]).returncode
    if cmd == "history":
        legacy = history.is_legacy(chain)
        chain = history.load(a.file, chain)
        return dict(
            storage="embedded-legacy" if legacy else history.mode(),
            project=head.project.hex(),
            checkpoint=chain[-1].parent != ZERO
            if legacy
            else getattr(chain[-1], "event", {}).get("checkpoint", False),
            revisions=[
                dict(
                    revision=r.id,
                    event=getattr(r, "event", {}).get("event"),
                    time_ns=getattr(r, "event", {}).get("time_ns"),
                    legacy_revision=getattr(r, "event", {}).get("legacy"),
                    parent=chain[i + 1].id
                    if i + 1 < len(chain)
                    else (r.parent.hex() if legacy and r.parent != ZERO else None),
                    merged=r.merged.hex() if r.merged != ZERO else None,
                    changed=changes(r.graph, chain[i + 1].graph)
                    if i + 1 < len(chain)
                    else sorted(r.graph.nodes),
                )
                for i, r in enumerate(chain)
            ],
        )
    if cmd == "diff":
        other_raw = readfile(a.other)
        other = extract(other_raw)[0][0]
        return dict(
            same_project=head.project == other.project,
            same_revision=head.id == other.id,
            same_artifact=raw == other_raw,
            nodes=changes(head.graph, other.graph),
            outputChanged=head.graph.output != other.graph.output,
            canvasChanged=(head.graph.width, head.graph.height)
            != (other.graph.width, other.graph.height),
        )
    if cmd == "pick":
        return replay(chain, hw, a)
    if cmd in ("plan", "adapt", "fork", "checkpoint"):
        settings = plan(hw, head.graph, a.target or hw["target"], a.renderer, cmd != "plan")
        if cmd == "plan":
            return dict(source=t, revision=head.id, hardware=hw, **settings)
        if cmd == "fork":
            chain = create(head.graph)
        return publish(a.out, chain, settings, source=a.file, checkpoint=cmd == "checkpoint")
    check(a.base == head.id, "stale semantic revision")
    check(not a.artifact or a.artifact == digest(raw), "stale target artifact")
    verified(raw)
    if cmd == "optimize":
        check(a.sample_bytes is None, "--sample-bytes requires an SWT5 sum8 workload")
        check(t == hw["target"], "adapt to this device first")
        measurable = any(n.op == "sum8" for n in head.graph.nodes.values())
        if a.watch is not None:
            check(a.watch >= 1 and measurable, "watch needs a sum8 node and positive interval")
        expected = digest(raw)
        while True:
            report = calibrate(hw) if measurable else None
            settings = plan(hw, head.graph, t, a.renderer)
            new = (settings["kernel"], settings["renderer"] == "metal")
            if new != (k, bool(g)):
                result = publish(a.file, chain, settings, expected)
                k, g = new
                expected = result["artifact"]
            else:
                check(digest(readfile(a.file)) == expected, "file changed during optimization")
                result = dict(file=str(a.file), artifact=expected, revision=head.id, **settings)
            if report:
                result["median_ms"] = report["median_ms"]
            if not a.watch:
                return result
            print(json.dumps(result), flush=True)
            time.sleep(a.watch)
            check(digest(readfile(a.file)) == expected, "file changed during optimization")
            hw = probe()
            check(hw["target"] == t, "target changed, adapt first")
    else:
        if cmd in ("restore", "merge"):
            chain = history.load(a.file, chain)
        chain = apply_change(chain, a)
        chain[0].graph.encode()
        settings = plan(hw, chain[0].graph, t, "auto" if g or not head.graph.width else "cpu")
    return publish(a.file, chain, settings, digest(raw))


def main():
    try:
        result = execute(parser().parse_args())
        if type(result) is int:
            return result
        if result is not None:
            print(json.dumps(result, separators=(",", ":")))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, sp.SubprocessError) as err:
        print(json.dumps(dict(error=str(err))), file=sys.stderr)
        return 1
    return 0

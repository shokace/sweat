"""The Tears CLI. Only direct machine bytes enter a program."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import VERSION, pair, pair_host, pair_io, updates
from . import pair_format as fmt
from .pair_format import require


def uint(s):
    v = int(s, 0)
    if v < 0:
        raise argparse.ArgumentTypeError("expected an unsigned value")
    return v


def parser():
    cli = argparse.ArgumentParser(
        prog="tears",
        description="Recover .trs maps, edit binary copies and open existing .swt maps",
        allow_abbrev=False,
    )
    cli.add_argument(
        "--version",
        action="version",
        version=f"tears {VERSION} (SWT6 executable + map)",
    )
    sub = cli.add_subparsers(dest="cmd", required=True)

    def command(name, helptext):
        return sub.add_parser(name, help=helptext, allow_abbrev=False)

    for name, helptext in (
        ("hardware", "inspect the current machine"),
        ("targets", "list supported hosts and bare targets"),
        ("selftest", "run the kit's fixed native self-test"),
    ):
        command(name, helptext)
    command("abi", "show native register and OS contracts").add_argument("target")
    q = command("identify", "inspect binary format and architecture without a map or launch")
    q.add_argument("binary", type=Path)
    q = command("text", "find literal text directly in a binary without requiring a map")
    q.add_argument("binary", type=Path)
    q.add_argument("text", help="case-sensitive literal text")
    q.add_argument("--encoding", choices=("auto", "utf-8", "utf-16le", "utf-16be"), default="auto")
    q.add_argument("--start", type=uint, default=0, help="file byte offset or the previous next value")
    q.add_argument("--limit", type=uint, default=12)
    q = command("recover", "preview or save a missing .trs map from a surviving file")
    q.add_argument("binary", type=Path, help="existing program file, left unchanged")
    q.add_argument("--expect", metavar="SHA256", help="reviewed binary SHA-256, required to save")
    q.add_argument("--save", metavar="SHA256", help="save only the map with this preview digest")
    q.add_argument("--from-map", type=Path, help="restore a matching .trs or .swt backup verbatim")
    q.add_argument("--legacy-swt", action="store_true", help="use .swt for an older two-file editor")
    q.add_argument("--target", choices=fmt.DEVICES, help="explicit device target for a bare .bin")
    q.add_argument("--load-address", type=uint, help="known bare image address, decimal or 0x hex")
    q = command("launch", "run a trusted native Linux ELF with a reviewed SWTR1 map")
    q.add_argument("binary", type=Path, help="local executable to run with your permissions")
    q.add_argument("--trust", required=True, metavar="SHA256", help="reviewed map artifact")
    q.add_argument("--expect", required=True, metavar="SHA256", help="reviewed binary SHA-256")
    q.add_argument("--arg", action="append", default=[], help="literal program argument, repeat --arg=VALUE")
    q = command("variant", "copy a reviewed same-target pair for independent edits")
    q.add_argument("original", type=Path)
    q.add_argument("file", type=Path)
    q.add_argument("--source", required=True, help="reviewed baseline artifact")
    q = command("tune", "time approved local pairs against identical checks")
    q.add_argument("files", type=Path, nargs="+")
    q.add_argument(
        "--trust",
        action="append",
        required=True,
        help="one reviewed artifact for every path in order",
    )
    q.add_argument("--rounds", type=uint, default=9)
    q.add_argument(
        "--save", type=Path, help="write a new selected pair with measurement evidence"
    )
    for mode in ("create", "port", "revise"):
        q = command(
            mode,
            {
                "create": "write complete native bytes and a descriptive map",
                "port": "install a reviewed port using new destination bytes",
                "revise": "replace a complete application with new native bytes",
            }[mode],
        )
        if mode == "port":
            q.add_argument("original", type=Path)
            q.add_argument(
                "--source", required=True, help="reviewed artifact of original pair"
            )
        q.add_argument("file", type=Path)
        if mode == "revise":
            q.add_argument("--base", required=True)
        else:
            q.add_argument("--target")
        code = q.add_mutually_exclusive_group(required=True)
        if mode == "create":
            code.add_argument(
                "--example",
                action="store_true",
                help="copy the complete native example and map",
            )
        code.add_argument(
            "--bytes", type=Path, help="raw native bytes on disk, or - for stdin"
        )
        code.add_argument("--hex", help="exact program bytes in hexadecimal")
        q.add_argument(
            "--spec",
            type=Path,
            required=mode != "create",
            help="descriptive JSON map fields, or - for stdin",
        )
    for name, helptext in (
        ("inspect", "summarize the executable and its separate map"),
        ("verify", "check integrity and layout without execution"),
        ("context", "trace a feature, byte or address to its mapped neighbors"),
        ("read", "read a bounded window of application bytes"),
        ("plan", "compare the source pair with the local or requested target"),
        ("patch", "replace exact application bytes in a reviewed pair"),
        ("test", "execute reviewed local test vectors"),
        ("live", "approve and preview compatible local canvas revisions"),
        ("compare", "review a destination against a pinned original pair"),
        ("diff", "compare native bytes and map descriptions"),
    ):
        q = command(name, helptext)
        q.add_argument("file", type=Path)
        if name == "inspect":
            q.add_argument(
                "--map-only",
                action="store_true",
                help="read unverified descriptions only",
            )
            q.add_argument(
                "--spec", action="store_true", help="print complete map fields"
            )
        if name == "verify":
            q.add_argument(
                "--expect", help="expected pair SHA-256 from a separate trusted channel"
            )
        if name == "plan":
            q.add_argument("--target")
        if name in ("diff", "compare"):
            q.add_argument("other", type=Path)
        if name == "compare":
            q.add_argument(
                "--source", required=True, help="reviewed original pair artifact"
            )
        if name in ("context", "diff", "compare"):
            q.add_argument("--start", type=uint, default=0)
            q.add_argument("--limit", type=uint, default=8 if name == "compare" else 12)
        if name == "context":
            q.add_argument("name", nargs="?")
            q.add_argument("--search")
            q.add_argument("--depth", type=uint, default=0)
        if name in ("context", "patch", "read"):
            g = q.add_mutually_exclusive_group()
            g.add_argument(
                "--offset", type=uint, help="offset from the first application byte"
            )
            g.add_argument(
                "--address", type=uint, help="preferred virtual address, before ASLR"
            )
            g.add_argument(
                "--file-offset", type=uint, help="byte position within the executable"
            )
        if name == "read":
            q.add_argument("--size", type=uint, default=64)
            display = q.add_mutually_exclusive_group()
            display.add_argument("--strings", action="store_true", help="show printable labels within this window")
            display.add_argument("--text", action="store_true", help="decode a complete UTF-8 window")
        if name == "patch":
            q.add_argument("--base", required=True, help="reviewed pair artifact")
            q.add_argument("--expect", help="exact old bytes in hex")
            q.add_argument("--hex", help="replacement bytes in hex")
            q.add_argument(
                "--spec", type=Path, help="complete revised annotations and tests"
            )
            q.add_argument("--preview", action="store_true")
        if name in ("test", "live"):
            q.add_argument(
                "--trust",
                required=True,
                help="reviewed local pair artifact. Executes native software",
            )
        if name == "test":
            q.add_argument("--case")
        if name == "live":
            q.add_argument("--headless", action="store_true")
            q.add_argument("--frames", type=uint, default=0)
            q.add_argument("--fps", type=uint, default=60)
    for name in ("mcp", "direct"):
        q = command(
            name,
            "serve local search and execute over stdio"
            if name == "mcp"
            else "apply one bounded MCP transaction from stdin",
        )
        q.add_argument("--root", type=Path)
        q.add_argument("--write", action="store_true")
        if name == "mcp":
            q.add_argument(
                "--setup",
                action="store_true",
                help="prepare a local, dependency-free environment",
            )
            q.add_argument(
                "--env", type=Path, help="select a managed local environment"
            )
            q.add_argument("--config", action="store_true")
            q.add_argument(
                "--direct",
                action="store_true",
                help="use the current interpreter without a separate environment",
            )
        else:
            q.add_argument("--file")
            q.add_argument("--commit")
            q.add_argument("--search")
    g = command(
        "update", "check, apply or roll back the website kit"
    ).add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--expect")
    g.add_argument("--rollback", action="store_true")
    return cli


def _input(path, maximum):
    if str(path) == "-":
        data = sys.stdin.buffer.read(maximum + 1)
        require(len(data) <= maximum, "input too large")
        return data
    return pair_io.read(path, maximum)


def _json(path):
    from .mcp_stdio import _integer, _number, _object

    return json.loads(
        _input(path, fmt.MAX_MAP).decode(),
        parse_int=_integer,
        parse_float=_number,
        parse_constant=_number,
        object_pairs_hook=_object,
    )


def _target(target):
    return pair.probe()["target"] if target == "local" else target


def _offset(p, a):
    if a.file_offset is not None:
        return a.file_offset - p.start
    if a.address is not None:
        require(p.address is not None, "use a file offset with a descriptive map")
        return a.address - p.address
    return a.offset


def _publish(path, p, base, guard=None):
    pair.publish(path, p, base, guard=guard)
    app, _ = pair.paths(path, p.spec["target"], p.spec["kind"])
    return dict(p.info(), executable=str(app), map=str(path), status="saved")


def _make(a):
    if a.cmd == "create" and a.example:
        require(a.spec is None, "an example already includes its own map")
        return _publish(a.file, pair.example(_target(a.target or "local")), "new")
    spec = _json(a.spec) if a.spec else {}
    require(type(spec) is dict, "use a map object")
    if a.cmd != "revise":
        target = _target(a.target or spec.get("target") or "local")
        require(spec.get("target") in (None, "local", target), "conflicting targets")
        spec["target"] = target
        if target in fmt.DEVICES:
            spec.setdefault("kind", "bare")
    code = pair._hex(a.hex) if a.hex is not None else _input(a.bytes, pair.MAX_CODE)
    if a.cmd == "port":
        original = pair.load(a.original)

        def guard():
            require(pair.load(a.original).artifact == a.source, "port source changed")

        require(original.artifact == a.source, "port source changed")
        return _publish(a.file, pair.port(original, code, spec), "new", guard)
    if a.cmd == "revise":
        current = pair.load(a.file)
        require(a.base == current.artifact, "pair changed since review")
        return _publish(a.file, pair.revise(current, code, spec), a.base)
    require(not spec.get("origin"), "use port for a source-linked pair")
    return _publish(a.file, pair.create(code, spec), "new")


def _variant(a):
    from . import pair_profile

    def guard():
        original = pair.load(a.original)
        require(original.artifact == a.source, "variant source changed")
        pair_profile.check_copy(a.original, original)
        return original

    return _publish(a.file, pair.variant(guard()), "new", guard)


def _tune(a):
    from . import pair_profile, pair_tune

    hw = pair.probe()
    if a.save:
        require(not a.save.exists(), "destination already exists")
        base = pair.load(a.files[0])
        out, _ = pair.paths(a.save, base.spec["target"], base.spec["kind"])
        require(not out.exists(), "destination executable already exists")
    report = pair_tune.measure(a.files, a.trust, a.rounds)
    report["class_id"] = hw["class_id"]
    require(
        pair.probe()["class_id"] == hw["class_id"],
        "hardware profile changed during measurement",
    )
    if a.save:

        def guard():
            for path, digest in zip(a.files, a.trust):
                p = pair.load(path)
                require(p.artifact == digest, "input changed after measurement")
                pair_profile.check_copy(path, p)

        guard()
        selected = pair.load(a.files[report["selected"]])
        proposed = pair_profile.attach(selected, report, hw)
        report["saved"] = _publish(a.save, proposed, "new", guard)
    return report


def execute(a):
    cmd = a.cmd
    if cmd == "identify":
        from . import pair_recover

        return pair_recover.search_text(a.binary)
    if cmd == "text":
        from . import pair_recover

        return pair_recover.search_text(a.binary, a.text, encoding=a.encoding,
                                        start=a.start, limit=a.limit)
    if cmd == "recover":
        from . import pair_recover

        return pair_recover.execute(a)
    if cmd == "launch":
        from . import pair_launch

        return pair_launch.launch(a.binary, a.trust, a.expect, a.arg)
    if cmd == "variant":
        return _variant(a)
    if cmd == "tune":
        return _tune(a)
    if cmd == "hardware":
        return pair.probe()
    if cmd == "targets":
        return pair.targets()
    if cmd == "abi":
        return pair.abi(_target(a.target))
    if cmd == "update":
        return updates.update(pair_host.HOME, VERSION, a.check, a.rollback, a.expect)
    if cmd == "selftest":
        from .pair_checks import selftest

        return selftest()
    if cmd in ("mcp", "direct"):
        from . import pair_mcp

        if cmd == "mcp" and a.setup:
            from . import pair_env

            require(
                not (a.direct or a.config or a.root or a.write),
                "use --setup separately",
            )
            return pair_env.setup(a.env)
        if cmd == "direct" and a.search is not None:
            return pair_mcp.search(a.search)
        require(a.root is not None, "use --root with a dedicated workspace")
        root = a.root.expanduser().resolve(strict=True)
        require(root.is_dir(), "expected a workspace directory")
        if cmd == "direct":
            return pair_mcp.direct(root, a.file, a.commit, a.write)
        from . import pair_env

        selected = pair_env.select(a.env, a.direct)
        if a.config:
            entry = updates.stable_entry(str(Path(sys.argv[0]).resolve(strict=True)))
            mode = (
                ["--direct"]
                if a.direct or (str(selected) == sys.executable and not a.env)
                else ["--env", str(Path(selected).parent.parent)]
            )
            args = ["-EB", "-s", entry, "mcp", *mode, "--root", str(root)]
            if a.write:
                args.append("--write")
            return {"mcpServers": {"tears": {"command": sys.executable, "args": args}}}
        delegated = pair_env.dispatch(selected, sys.argv)
        if delegated is not None:
            return delegated
        return pair_mcp.serve(root, a.write)
    if cmd in ("create", "port", "revise"):
        return _make(a)
    if cmd == "inspect" and a.map_only:
        from . import recover_record

        raw = pair_io.read(a.file, pair.MAX_MAP)
        if raw.startswith(recover_record.MAGIC):
            values = recover_record.decode(raw)
            spec = recover_record.spec(values)
            return dict(verified=False, format="SWTR1", binary_required=True,
                        expected_sha256=values["sha256"], artifact=fmt.sha(raw),
                        spec=spec if a.spec else dict(kind="observed",
                            file_format=values["format"], ranges=len(spec["ranges"])))
        spec, _, start, length, address, digest = fmt.decode(raw)
        return {
            "verified": False,
            "format": "SWT6",
            "binary_required": True,
            "expected_sha256": digest,
            "artifact": fmt.sha(raw),
            "code_file_offset": start,
            "native_bytes": length,
            "preferred_address": address,
            "spec": spec
            if a.spec
            else {
                "target": spec["target"],
                "project": spec["project"],
                "ranges": len(spec["ranges"]),
                "checks": len(spec["checks"]),
            },
        }
    p = pair_io.load(a.file, observations=cmd in ("inspect", "verify", "context", "read"))
    if cmd == "inspect":
        return p.spec if a.spec else p.info()
    if cmd == "verify":
        require(a.expect is None or a.expect == p.artifact, "unexpected pair artifact")
        return pair.verify(p) if isinstance(p, pair.Pair) else p.verify()
    if cmd == "context":
        return pair.context(
            p,
            a.name,
            search=a.search,
            offset=_offset(p, a),
            depth=a.depth,
            start=a.start,
            limit=a.limit,
        )
    if cmd == "compare":
        from .pair_review import compare

        return compare(p, pair.load(a.other), a.source, start=a.start, limit=a.limit)
    if cmd == "diff":
        return pair.diff(p, pair.load(a.other), a.start, a.limit)
    if cmd == "plan":
        return pair.plan(p, a.target)
    if cmd == "read":
        offset = _offset(p, a) or 0
        require(0 <= offset < p.length and 1 <= a.size <= 4096, "invalid read window")
        data = p.code[offset : offset + a.size]
        if a.text:
            return dict(artifact=p.artifact, offset=offset, file_offset=p.start + offset,
                        text=data.decode("utf-8"))
        if a.strings:
            import re

            labels = []
            for pattern, encoding in ((rb"[ -~]{4,}", "ascii"), (rb"(?:[ -~]\0){4,}", "utf-16LE")):
                for match in re.finditer(pattern, data):
                    labels.append(dict(offset=offset + match.start(), encoding=encoding,
                                       text=match[0].decode(encoding)))
            return dict(artifact=p.artifact, strings=sorted(labels, key=lambda row: row["offset"]))
        return {
            "offset": offset,
            "file_offset": p.start + offset,
            "address": None if p.address is None else p.address + offset,
            "hex": data.hex(),
            "size": len(data),
            "artifact": p.artifact,
        }
    if cmd == "patch":
        require(p.artifact == a.base, "pair changed since review")
        offset = _offset(p, a)
        if offset is not None or a.hex is not None or a.expect is not None:
            changes = [{"offset": offset, "expect": a.expect, "hex": a.hex}]
        else:
            require(
                str(a.spec) != "-",
                "use a file for the spec when reading changes on stdin",
            )
            changes = _json("-")
        new = pair.edit(p, changes, _json(a.spec) if a.spec else None)
        report = pair.diff(p, new)
        if a.preview:
            return {
                "status": "preview",
                "diff": report,
                "artifact": p.artifact,
                "preview": new.artifact,
            }
        return dict(_publish(a.file, new, a.base), diff=report)
    if cmd == "test":
        from .pair_checks import test

        return test(a.file, a.trust, a.case)
    if cmd == "live":
        from .pair_live import run

        return run(a.file, a.trust, a.frames, a.fps, a.headless)
    raise ValueError("unsupported operation")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "init":
        print(
            f"Tears {VERSION} uses separate maps. Install from https://tears-lang.org/install/ to switch formats. Keep 0.7.1 for earlier projects.",
            file=sys.stderr,
        )
        return 1
    try:
        args = parser().parse_args()
        result = execute(args)
        if args.cmd == "mcp" and not (args.config or args.setup):
            return result or 0
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))
        return 1 if args.cmd == "test" and not result["passed"] else 0
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError) as exc:
        print(
            json.dumps({"error": str(exc) or "invalid input"}, ensure_ascii=True),
            file=sys.stderr,
        )
        return 1

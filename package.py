"""Create an editor-only release. Never scan the workspace for programs."""

import gzip
import hashlib
import tarfile

from sweatkit.distribution import (
    DATA,
    DOCS,
    PYTHON,
    RESULTS,
    SKILL,
    SOURCES,
    packs,
    relative,
)
from sweatkit.images import HOME


def package():
    _, hosts = packs()
    files = [*PYTHON, *DATA, *SKILL, *DOCS, *SOURCES, *RESULTS, *hosts]
    if len(set(files)) != len(files):
        raise SystemExit("duplicate release input")
    label = "sweat"
    out = HOME / "releases" / (label + ".tar.gz")
    out.parent.mkdir(exist_ok=True)

    def metadata(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        info.mode = 0o755 if info.name.endswith("/sweat") else 0o644
        return info

    with (
        out.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream,
        tarfile.open(fileobj=stream, mode="w") as archive,
    ):
        for f in sorted(files):
            src = relative(f)
            archive.add(src, arcname=label + "/" + f, filter=metadata, recursive=False)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_suffix(".gz.sha256").write_text(digest + "  " + out.name + "\n")
    print(out, digest)


if __name__ == "__main__":
    package()

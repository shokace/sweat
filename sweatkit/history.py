"""Bridge between the CLI and the independent binary store. No native hosts saved."""

import os
from dataclasses import dataclass

from .model import ZERO, Revision, check, unpack


def mode():
    return "off" if os.environ.get("SWEAT_HISTORY", "").lower() == "off" else "external"


def open_store(write=False):
    from .vault import open_store as connect

    return connect(write=write)


def current(r):
    return Revision(r.project, r.graph)


@dataclass(frozen=True)
class Snapshot:
    revision: Revision
    merged: bytes
    event: dict

    @property
    def digest(self):
        return self.revision.digest

    @property
    def id(self):
        return self.revision.id

    @property
    def project(self):
        return self.revision.project

    @property
    def graph(self):
        return self.revision.graph


def is_legacy(chain):
    return len(chain) > 1 or chain[0].parent != ZERO or chain[0].merged != ZERO


def load(path, chain):
    if mode() == "off" or is_legacy(chain):
        return chain
    head = chain[0]
    project = head.project.hex()
    with open_store() as store:
        if not store:
            return chain
        tip = store.tip(project, path, head.id)
        result = []
        for event in store.timeline(project, tip):
            kind, data = store.read(event["revision"])
            snapshot = unpack(data)
            check(
                kind == "swt" and not is_legacy(snapshot) and snapshot[0].project == head.project,
                "invalid local snapshot",
            )
            result.append(
                Snapshot(
                    snapshot[0], bytes.fromhex(event["merged"]) if event["merged"] else ZERO, event
                )
            )
    return result or chain


def record(path, chain, source=None, checkpoint=False):
    """Durably save the old snapshot before the new image can replace it."""
    head = current(chain[0])
    project = head.project.hex()
    with open_store(write=True) as db:
        tip = None
        if is_legacy(chain):
            # Import an existing journal, including truncated legacy checkpoints.
            for old in reversed(chain):
                tip = db.append(
                    project,
                    "swt",
                    current(old).encode(),
                    tip,
                    old.merged.hex() if old.merged != ZERO else None,
                    cut=tip is None and old.parent != ZERO,
                    legacy=old.id,
                )
        else:
            tip = db.tip(project, source or path, head.id)
            if tip is None:
                tip = db.append(project, "swt", head.encode())
            else:
                db.read(head.id)
        if checkpoint:
            tip = db.append(project, "swt", head.encode(), cut=True)
        db.point(project, path, tip)


def edit(path, old, updated):
    original = current(old[0])
    project = original.project.hex()
    if is_legacy(old):
        record(path, old)
    with open_store(write=True) as db:
        parent = db.tip(project, path, original.id)
        if parent is None:
            parent = db.append(project, "swt", original.encode())
        else:
            db.read(original.id)
        # Reattach the incoming suffix to our own event, even when the
        # other branch began at a checkpoint with the same content.
        prefix = []
        for revision in updated:
            if revision.id == old[0].id:
                break
            prefix.append(revision)
        tip = parent
        for revision in reversed(prefix):
            tip = db.append(
                project,
                "swt",
                current(revision).encode(),
                tip,
                revision.merged.hex() if revision.merged != ZERO else None,
            )
        db.point(project, path, tip)

"""Standalone Sweat History storage. Only Python's standard library is required."""

import contextlib
import hashlib
import os
import sqlite3
import time
from pathlib import Path


def location():
    return (
        Path(os.environ.get("SWEAT_HISTORY_DIR", Path.home() / ".local/share/sweat-history"))
        .expanduser()
        .absolute()
    )


def identity(kind, data):
    return hashlib.sha256((b"SWT4:logical\0" if kind == "swt" else b"raw\0") + data).hexdigest()


def key(path):
    return hashlib.sha256(os.fsencode(os.path.normcase(os.path.abspath(path)))).hexdigest()


class Store:
    def __init__(self, db):
        self.db = db

    def tip(self, project, path, revision=None):
        row = self.db.execute(
            "SELECT e.id,e.rev FROM heads h JOIN events e ON h.tip=e.id "
            "WHERE h.project=? AND h.path=? AND e.project=h.project",
            (project, key(path)),
        ).fetchone()
        if row and (revision is None or revision == row[1]):
            return row[0]
        if revision is not None:
            row = self.db.execute(
                "SELECT id FROM events WHERE project=? AND rev=? ORDER BY id DESC LIMIT 1",
                (project, revision),
            ).fetchone()
            if row:
                return row[0]

    def append(self, project, kind, data, parent=None, merged=None, cut=False, legacy=None):
        revision = identity(kind, data)
        self.db.execute("INSERT OR IGNORE INTO objects VALUES(?,?,?)", (revision, kind, data))
        if self.read(revision) != (kind, data):
            raise ValueError("stored snapshot mismatch")
        return self.db.execute(
            "INSERT INTO events(project,rev,prev,merged,created,cut,legacy) VALUES(?,?,?,?,?,?,?)",
            (project, revision, parent, merged, time.time_ns(), int(cut), legacy),
        ).lastrowid

    def point(self, project, path, tip):
        self.db.execute("INSERT OR REPLACE INTO heads VALUES(?,?,?)", (project, key(path), tip))

    def read(self, revision):
        row = self.db.execute("SELECT kind,body FROM objects WHERE rev=?", (revision,)).fetchone()
        if not row or identity(*row) != revision:
            raise ValueError("missing or corrupt history object")
        return row

    def timeline(self, project, tip):
        while tip is not None:
            row = self.db.execute(
                "SELECT rev,prev,merged,created,cut,legacy FROM events WHERE project=? AND id=?",
                (project, tip),
            ).fetchone()
            if not row or (row[1] is not None and row[1] >= tip):
                raise ValueError("invalid history chain")
            yield dict(
                event=tip,
                revision=row[0],
                merged=row[2],
                time_ns=row[3],
                checkpoint=bool(row[4]),
                legacy=row[5],
            )
            tip = row[1]


@contextlib.contextmanager
def open_store(write=False):
    root = location()
    file = root / "history.sqlite3"
    if not write and not file.exists():
        yield None
        return
    if write:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if file.is_symlink() or root.is_symlink():
        raise ValueError("refusing symlink history location")
    try:
        db = (
            sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
            if not write
            else sqlite3.connect(file)
        )
        with contextlib.closing(db), db:
            if write:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS objects(rev TEXT PRIMARY KEY,kind TEXT,body BLOB)"
                )
                db.execute(
                    "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,project TEXT,rev TEXT,"
                    "prev INTEGER,merged TEXT,created INTEGER,cut INTEGER,legacy TEXT)"
                )
                db.execute("CREATE INDEX IF NOT EXISTS revisions ON events(project,rev,id)")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS heads(project TEXT,path TEXT,tip INTEGER,PRIMARY KEY(project,path))"
                )
            yield Store(db)
    except sqlite3.Error as error:
        raise ValueError("history store: " + str(error)) from error

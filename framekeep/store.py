import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from pathlib import Path


def data_dir():
    if override := os.environ.get("FRAMEKEEP_DATA_DIR"):
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Framekeep"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Framekeep"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "framekeep"


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, photographer TEXT NOT NULL,
    scan_state TEXT NOT NULL DEFAULT 'ready', message TEXT NOT NULL DEFAULT '',
    groups_found INTEGER NOT NULL DEFAULT 0, files_found INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
    parent TEXT NOT NULL, stem TEXT NOT NULL, unidentified INTEGER NOT NULL DEFAULT 0,
    photographer TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unpicked',
    primary_event INTEGER REFERENCES events(id),
    UNIQUE(source_id, parent, stem, unidentified)
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id),
    relative TEXT NOT NULL, extension TEXT NOT NULL, kind TEXT NOT NULL,
    bytes INTEGER NOT NULL, mtime INTEGER NOT NULL, taken TEXT,
    present INTEGER NOT NULL DEFAULT 1, scan_id TEXT NOT NULL,
    UNIQUE(photo_id, relative)
);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS photo_events (
    photo_id INTEGER NOT NULL REFERENCES photos(id), event_id INTEGER NOT NULL REFERENCES events(id),
    PRIMARY KEY(photo_id, event_id)
);
CREATE TABLE IF NOT EXISTS tags (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS photo_tags (
    photo_id INTEGER NOT NULL REFERENCES photos(id), tag_id INTEGER NOT NULL REFERENCES tags(id),
    PRIMARY KEY(photo_id, tag_id)
);
CREATE INDEX IF NOT EXISTS photo_tags_tag ON photo_tags(tag_id, photo_id);
CREATE INDEX IF NOT EXISTS photos_status_id ON photos(status, id);
CREATE INDEX IF NOT EXISTS photos_photographer_id ON photos(photographer, id);
CREATE INDEX IF NOT EXISTS photo_events_event ON photo_events(event_id, photo_id);
CREATE TABLE IF NOT EXISTS undo_log (id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS preview_job (
    id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL, total INTEGER NOT NULL,
    generated INTEGER NOT NULL DEFAULT 0, reused INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0, errors TEXT NOT NULL DEFAULT '[]',
    last_photo INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
    id TEXT PRIMARY KEY, target TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'draft',
    issues TEXT NOT NULL, photo_count INTEGER NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS export_files (
    id INTEGER PRIMARY KEY, export_id TEXT NOT NULL REFERENCES exports(id),
    photo_id INTEGER NOT NULL, source_id INTEGER NOT NULL, relative TEXT NOT NULL,
    initial_source TEXT NOT NULL, name TEXT NOT NULL, sequence INTEGER NOT NULL,
    bytes INTEGER NOT NULL, mtime INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
    error TEXT, digest TEXT
);
CREATE INDEX IF NOT EXISTS export_files_plan ON export_files(export_id, id);
"""


class Store:
    def __init__(self, directory):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.cache = directory / "previews"
        self.cache.mkdir(exist_ok=True)
        self._preview_condition = threading.Condition()
        self._preview_readers = 0
        self._preview_clearing = False
        self.database = directory / "framekeep.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("UPDATE sources SET scan_state='interrupted', message='扫描已中断，可以重新扫描' WHERE scan_state='scanning'")
            db.execute("UPDATE preview_job SET state='interrupted' WHERE state='running'")
            db.execute("UPDATE exports SET state='interrupted' WHERE state='running'")

    @contextmanager
    def preview_access(self, exclusive=False):
        with self._preview_condition:
            self._preview_condition.wait_for(lambda: not self._preview_clearing)
            if exclusive:
                self._preview_clearing = True
                self._preview_condition.wait_for(lambda: self._preview_readers == 0)
            else:
                self._preview_readers += 1
        try:
            yield
        finally:
            with self._preview_condition:
                if exclusive:
                    self._preview_clearing = False
                else:
                    self._preview_readers -= 1
                self._preview_condition.notify_all()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

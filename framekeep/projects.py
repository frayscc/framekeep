import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager

from .store import Store


class Projects:
    def __init__(self, directory):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.database = directory / "projects.sqlite3"
        self._stores = {}
        self._lock = threading.Lock()
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE
            )""")
            legacy = directory / "framekeep.sqlite3"
            if legacy.is_file() and not db.execute("SELECT 1 FROM projects WHERE id='legacy'").fetchone():
                store = Store(directory)
                with store.connect() as old:
                    has_sources = old.execute("SELECT 1 FROM sources LIMIT 1").fetchone()
                if has_sources:
                    db.execute("INSERT INTO projects VALUES('legacy','原有照片库')")
                    self._stores["legacy"] = store

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=20)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def list(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT id,name FROM projects ORDER BY rowid")]

    def create(self, name):
        key = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO projects VALUES(?,?)", (key, name))
        return {"id": key, "name": name}

    def rename(self, key, name):
        with self.connect() as db:
            result = db.execute("UPDATE projects SET name=? WHERE id=?", (name, key))
            if not result.rowcount:
                raise ValueError("找不到项目")
        return {"id": key, "name": name}

    def get_store(self, key):
        with self._lock:
            if key not in self._stores:
                with self.connect() as db:
                    exists = db.execute("SELECT 1 FROM projects WHERE id=?", (key,)).fetchone()
                if not exists:
                    return None
                path = self.directory if key == "legacy" else self.directory / "projects" / key
                self._stores[key] = Store(path)
            return self._stores[key]

    def source_roots(self, excluding):
        paths = set()
        for project in self.list():
            if project["id"] == excluding:
                continue
            store = self.get_store(project["id"])
            with store.connect() as db:
                paths.update(row["path"] for row in db.execute("SELECT path FROM sources"))
        return paths

import json
import os
import re
import uuid
from pathlib import Path

from .media import JPG, RAW, capture_time, confirmed_raw, raw_dates

STATUSES = ("unpicked", "keep", "maybe", "reject")


def directory(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("请输入目录的绝对路径")
    path = path.resolve(strict=True)
    with os.scandir(path) as items:
        next(items, None)
    return path


def within(path, root):
    if path.is_relative_to(root):
        return True
    # samefile also recognizes aliases with different casing on macOS volumes.
    for ancestor in (path, *path.parents):
        try:
            if ancestor.samefile(root):
                return True
        except OSError:
            return False
    return False


def scan(store, source_id):
    token = uuid.uuid4().hex
    with store.connect() as db:
        source = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        row = db.execute("SELECT value FROM settings WHERE key='raw'").fetchone()
        extensions = RAW | set(json.loads(row["value"]) if row else [])
        previous = {item["relative"]: item for item in db.execute(
            """SELECT f.* FROM files f JOIN photos p ON p.id=f.photo_id
               WHERE p.source_id=? AND f.present=1""", (source_id,),
        )}
    groups, count, batch, errors = set(), 0, [], []

    def save():
        raw_paths = [item[0] for item in batch if item[1] == "raw" and not item[3]]
        dates = raw_dates(raw_paths)
        with store.connect() as db:
            for path, kind, stat, prior in batch:
                relative = path.relative_to(root).as_posix()
                parent = Path(relative).parent.as_posix()
                stem = path.stem
                key = (source_id, parent, stem, int(kind == "unknown"))
                db.execute("""INSERT INTO photos(source_id,parent,stem,unidentified,photographer)
                              VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
                           (*key, source["photographer"]))
                photo = db.execute("""SELECT id FROM photos WHERE
                    source_id=? AND parent=? AND stem=? AND unidentified=?""", key).fetchone()[0]
                groups.add(photo)
                taken = prior["taken"] if prior else dates.get(str(path)) or capture_time(path)
                db.execute(
                    """INSERT INTO files(photo_id,relative,extension,kind,bytes,mtime,taken,scan_id)
                    VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(photo_id,relative) DO UPDATE SET
                    extension=excluded.extension, kind=excluded.kind, bytes=excluded.bytes,
                    mtime=excluded.mtime,taken=excluded.taken,present=1,scan_id=excluded.scan_id""",
                    (photo, relative, path.suffix, kind, stat.st_size, stat.st_mtime_ns, taken, token),
                )
            db.execute("UPDATE sources SET groups_found=?,files_found=? WHERE id=?",
                       (len(groups), count, source_id))
        batch.clear()

    try:
        root = directory(source["path"])
        for parent, dirs, files in os.walk(root, onerror=lambda exc: errors.append(str(exc))):
            dirs[:] = sorted(name for name in dirs if not (Path(parent) / name).is_symlink())
            for name in sorted(files):
                path = Path(parent) / name
                extension = path.suffix.lower()
                if extension not in JPG and extension not in extensions:
                    continue
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    stat = path.stat()
                    with path.open("rb"):
                        pass
                except OSError as exc:
                    errors.append(str(exc))
                    continue
                prior = previous.get(path.relative_to(root).as_posix())
                if prior and (prior["bytes"], prior["mtime"]) != (stat.st_size, stat.st_mtime_ns):
                    prior = None
                kind = "jpg" if extension in JPG else "raw"
                if extension == ".raw":
                    kind = prior["kind"] if prior and prior["kind"] == "raw" else (
                        "raw" if confirmed_raw(path) else "unknown"
                    )
                batch.append((path, kind, stat, prior))
                count += 1
                if len(batch) == 64:
                    save()
        if batch:
            save()
        directory(source["path"])
        with store.connect() as db:
            if not errors:
                db.execute("""UPDATE files SET present=0 WHERE scan_id<>?
                    AND photo_id IN (SELECT id FROM photos WHERE source_id=?)""", (token, source_id))
            message = f"{len(errors)} 项读取失败 · {errors[0]}" if errors else ""
            db.execute("UPDATE sources SET scan_state=?,message=? WHERE id=?",
                       ("partial" if errors else "ready", message, source_id))
    except Exception as exc:
        with store.connect() as db:
            db.execute("UPDATE sources SET scan_state='offline',message=? WHERE id=?",
                       (str(exc), source_id))


def filter_query(status=None, photographer=None, event=None, source=None, tag=None, event_presence=None):
    parts, params = [], []
    for column, value in (("status", status), ("photographer", photographer), ("source_id", source)):
        if value is not None:
            parts.append(f"p.{column}=?")
            params.append(value)
    if event is not None:
        parts.append("p.id IN (SELECT photo_id FROM photo_events WHERE event_id=?)")
        params.append(event)
    if event_presence == "tagged":
        parts.append("EXISTS (SELECT 1 FROM photo_events pe WHERE pe.photo_id=p.id)")
    if event_presence == "untagged":
        parts.append("NOT EXISTS (SELECT 1 FROM photo_events pe WHERE pe.photo_id=p.id)")
    if tag is not None:
        parts.append("p.id IN (SELECT photo_id FROM photo_tags WHERE tag_id=?)")
        params.append(tag)
    return " AND ".join(parts) or "1=1", params


def photo_ids(db, filters, offset, limit):
    where, params = filter_query(**filters)
    rows = db.execute(
        f"SELECT p.id FROM photos p WHERE {where} ORDER BY p.id LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return [row[0] for row in rows]


def photo_position(db, filters, photo_id):
    where, params = filter_query(**filters)
    exists = db.execute(f"SELECT 1 FROM photos p WHERE {where} AND p.id=?", (*params, photo_id))
    if exists.fetchone() is None:
        return None
    return db.execute(
        f"SELECT count(*) FROM photos p WHERE {where} AND p.id < ?", (*params, photo_id),
    ).fetchone()[0]


def photo_rows(db, filters, offset=0, limit=60):
    where, params = filter_query(**filters)
    base = f"FROM photos p JOIN sources s ON s.id=p.source_id WHERE {where}"
    total = db.execute(f"SELECT count(*) {base}", params).fetchone()[0]
    rows = db.execute(
        f"""SELECT p.*,s.path,
        (SELECT json_group_array(json_object('id',e.id,'name',e.name)) FROM photo_events pe
        JOIN events e ON e.id=pe.event_id WHERE pe.photo_id=p.id) AS events,
        (SELECT json_group_array(json_object('id',t.id,'name',t.name)) FROM photo_tags pt
        JOIN tags t ON t.id=pt.tag_id WHERE pt.photo_id=p.id) AS tags,
        (SELECT json_group_array(json_object('relative',f.relative,'kind',f.kind,'present',f.present,
        'mtime',f.mtime,'bytes',f.bytes)) FROM files f WHERE f.photo_id=p.id) AS files
        {base} ORDER BY p.id LIMIT ? OFFSET ?""", (*params, limit, offset),
    )
    items = []
    online = {}
    for row in rows:
        photo = dict(row)
        photo["events"] = json.loads(row["events"])
        photo["tags"] = json.loads(row["tags"])
        photo["files"] = json.loads(row["files"])
        kinds = [item["kind"] for item in photo["files"] if item["present"]]
        kinds = kinds or [item["kind"] for item in photo["files"]]
        photo["badge"] = (
            "待识别" if row["unidentified"] else "JPG+RAW" if "jpg" in kinds and "raw" in kinds
            else "JPG" if "jpg" in kinds else "RAW"
        )
        photo["ambiguous"] = kinds.count("jpg") > 1 or kinds.count("raw") > 1
        if photo["path"] not in online:
            online[photo["path"]] = Path(photo["path"]).is_dir()
        photo["availability"] = (
            "offline" if not online[photo["path"]] else
            "missing" if any(not item["present"] for item in photo["files"]) else "online"
        )
        items.append(photo)
    return {"total": total, "items": items}


def update_photos(db, ids, changes):
    db.execute("BEGIN IMMEDIATE")
    snapshot = []
    primary_event = changes.get("primary_event")
    if primary_event is not None and not db.execute(
        "SELECT 1 FROM events WHERE id=?", (primary_event,),
    ).fetchone():
        raise ValueError("找不到所选事件")
    db.executemany("INSERT OR IGNORE INTO tags(name) VALUES(?)",
                   ((name,) for name in changes.get("tag_names", [])))
    additions = [db.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()[0]
                 for name in changes.get("tag_names", [])]
    for photo_id in dict.fromkeys(ids):
        row = db.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
        if row is None:
            raise ValueError("照片已不存在")
        events = [item[0] for item in db.execute(
            "SELECT event_id FROM photo_events WHERE photo_id=?", (photo_id,),
        )]
        tags = [item[0] for item in db.execute(
            "SELECT tag_id FROM photo_tags WHERE photo_id=?", (photo_id,),
        )]
        snapshot.append([photo_id, row["status"], row["photographer"], row["primary_event"], events, tags])
        db.executemany("INSERT OR IGNORE INTO photo_tags VALUES(?,?)",
                       ((photo_id, tag_id) for tag_id in additions))
        for name in changes.get("event_names", []):
            db.execute("INSERT OR IGNORE INTO events(name) VALUES(?)", (name,))
            event_id = db.execute("SELECT id FROM events WHERE name=?", (name,)).fetchone()[0]
            db.execute("INSERT OR IGNORE INTO photo_events VALUES(?,?)", (photo_id, event_id))
        if primary_event is not None:
            db.execute("INSERT OR IGNORE INTO photo_events VALUES(?,?)", (photo_id, primary_event))
        db.execute("""UPDATE photos SET status=?, photographer=?, primary_event=? WHERE id=?""", (
            changes.get("status", row["status"]), changes.get("photographer", row["photographer"]),
            changes.get("primary_event", row["primary_event"]), photo_id,
        ))
    db.execute("INSERT INTO undo_log(snapshot) VALUES(?)", (json.dumps(snapshot),))


def undo(db):
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM undo_log ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return []
    restored = json.loads(row["snapshot"])
    for photo, status, photographer, primary, events, *tag_snapshot in restored:
        db.execute("UPDATE photos SET status=?,photographer=?,primary_event=? WHERE id=?",
                   (status, photographer, primary, photo))
        db.execute("DELETE FROM photo_events WHERE photo_id=?", (photo,))
        db.executemany("INSERT INTO photo_events VALUES(?,?)", ((photo, event) for event in events))
        if tag_snapshot:
            db.execute("DELETE FROM photo_tags WHERE photo_id=?", (photo,))
            db.executemany("INSERT INTO photo_tags VALUES(?,?)",
                           ((photo, tag) for tag in tag_snapshot[0]))
    db.execute("DELETE FROM undo_log WHERE id=?", (row["id"],))
    return [item[0] for item in restored]


def custom_extensions(values):
    clean = set()
    for value in values:
        suffix = "." + value.strip().lower().lstrip(".")
        if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) or suffix in JPG:
            raise ValueError(f"无效的 RAW 后缀：{value}")
        clean.add(suffix)
    return sorted(clean)

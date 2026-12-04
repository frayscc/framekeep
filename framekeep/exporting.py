import ctypes
import errno
import hashlib
import json
import os
import re
import sys
import unicodedata
import uuid
from collections import Counter
from pathlib import Path

from .library import directory, filter_query, within
from .media import source_file

ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)


def clean_name(value):
    value = ILLEGAL.sub("_", unicodedata.normalize("NFC", value)).strip(" .") or "_"
    if RESERVED.match(value):
        value = "_" + value
    return value


def name_key(name):
    return unicodedata.normalize("NFC", name).casefold().rstrip(" .")


def target_directory(db, value, data_dir, other_roots=()):
    target = directory(value)
    roots = [Path(row[0]).resolve() for row in db.execute("SELECT path FROM sources")]
    roots.extend(Path(root).resolve() for root in other_roots)
    if any(within(target, root) for root in roots) or within(target, data_dir):
        raise ValueError("目标目录必须位于所有来源目录和应用数据目录之外")
    if not os.access(target, os.W_OK):
        raise ValueError("目标目录不可写")
    return target


def plan(db, destination, filters, data_dir, other_roots=()):
    target = target_directory(db, destination, data_dir, other_roots)
    occupied = {name_key(path.name) for path in target.iterdir()}
    filters = {**filters, "status": "keep"}
    where, params = filter_query(**filters)
    rows = db.execute(f"""SELECT p.*,s.path,
        (SELECT min(taken) FROM files f WHERE f.photo_id=p.id AND present=1 AND kind='jpg') AS jpg_time,
        (SELECT min(taken) FROM files f WHERE f.photo_id=p.id AND present=1) AS file_time,
        coalesce(p.primary_event, (SELECT CASE WHEN count(*)=1 THEN min(event_id) END
            FROM photo_events WHERE photo_id=p.id)) AS event_id
        FROM photos p JOIN sources s ON s.id=p.source_id WHERE {where}
        ORDER BY coalesce(jpg_time,file_time) IS NULL, coalesce(jpg_time,file_time),
                 source_id,parent,stem,p.id""", params).fetchall()
    issues, entries, used = [], [], set()
    counts = Counter()
    events = {row["id"]: row["name"] for row in db.execute("SELECT * FROM events")}
    if not rows:
        issues.append("筛选范围内没有留用照片")
    for photo in rows:
        files = db.execute("SELECT * FROM files WHERE photo_id=? ORDER BY relative", (photo["id"],)).fetchall()
        event = events.get(photo["event_id"])
        photographer = photo["photographer"]
        label = str(Path(photo["path"]) / photo["parent"] / photo["stem"])
        if not event:
            issues.append(f"{label} · 缺少主事件")
        if not photographer:
            issues.append(f"{label} · 缺少摄影师")
        if not files:
            issues.append(f"{label} · 缺少源文件")
        group = (photo["event_id"], photographer)
        counts[group] += 1
        sequence = counts[group]
        stem = f"{clean_name(event or '缺主事件')}_{clean_name(photographer or '缺摄影师')}_{sequence:03d}"
        for file in files:
            original = str(Path(photo["path"]) / file["relative"])
            name = stem + file["extension"]
            key = name_key(name)
            if len(name.encode("utf-8")) > 255:
                issues.append(f"文件名过长 · {name}")
            if key in used:
                issues.append(f"计划内命名冲突 · {name}")
            if key in occupied:
                issues.append(f"目标文件已存在 · {name}")
            try:
                path = source_file(photo["path"], file["relative"])
                stat = path.stat()
                if not file["present"] or (stat.st_size, stat.st_mtime_ns) != (file["bytes"], file["mtime"]):
                    raise OSError("文件已变化，请重新扫描")
                with path.open("rb"):
                    pass
            except OSError as exc:
                issues.append(f"源文件离线、缺失或不可读 · {original} · {exc}")
            used.add(key)
            entries.append((photo["id"], photo["source_id"], file["relative"], original,
                            name, sequence, file["bytes"], file["mtime"]))
    export_id = uuid.uuid4().hex
    db.execute("INSERT INTO exports(id,target,issues,photo_count) VALUES(?,?,?,?)",
               (export_id, str(target), json.dumps(issues), len(rows)))
    db.executemany("""INSERT INTO export_files(export_id,photo_id,source_id,relative,initial_source,
                   name,sequence,bytes,mtime) VALUES(?,?,?,?,?,?,?,?,?)""",
                   ((export_id, *entry) for entry in entries))
    return export_id


def export_info(db, export_id, offset=0, limit=40):
    row = db.execute("SELECT * FROM exports WHERE id=?", (export_id,)).fetchone()
    if not row:
        raise ValueError("找不到导出计划")
    result = dict(row)
    result["issues"] = json.loads(row["issues"])
    result["counts"] = {state: count for state, count in db.execute(
        "SELECT state,count(*) FROM export_files WHERE export_id=? GROUP BY state", (export_id,),
    )}
    result["total"] = sum(result["counts"].values())
    result["files"] = [dict(entry) for entry in db.execute(
        """SELECT initial_source,name,state,error,sequence FROM export_files
           WHERE export_id=? ORDER BY id LIMIT ? OFFSET ?""", (export_id, limit, offset),
    )]
    return result


def commit_without_replace(temp, final):
    # Windows rename and macOS RENAME_EXCL both protect the destination on exFAT.
    if os.name == "nt":
        os.rename(temp, final)
    elif sys.platform == "darwin":
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(os.fsencode(temp), os.fsencode(final), 4):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(final))
    else:
        os.link(temp, final)


def fingerprint(path):
    stat = path.stat()
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def copy_one(store, row, root, temp, final, occupied):
    journal = row["digest"]
    if journal and final.is_file() and not final.is_symlink():
        identity, digest = journal.split("/", 1)
        if fingerprint(final) == identity and file_digest(final) == digest:
            return
    if name_key(final.name) in occupied or os.path.lexists(final):
        raise FileExistsError(errno.EEXIST, "目标文件已存在", str(final))
    source = source_file(root, row["relative"])
    digest = hashlib.sha256()
    with source.open("rb") as incoming:
        before = os.fstat(incoming.fileno())
        if (before.st_size, before.st_mtime_ns) != (row["bytes"], row["mtime"]):
            raise OSError("源文件已变化")
        temp.unlink(missing_ok=True)
        with temp.open("xb") as outgoing:
            for block in iter(lambda: incoming.read(1024 * 1024), b""):
                outgoing.write(block)
                digest.update(block)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        after = os.fstat(incoming.fileno())
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise OSError("复制期间源文件发生变化")
    with store.connect() as db:
        db.execute("UPDATE export_files SET digest=? WHERE id=?",
                   (f"{fingerprint(temp)}/{digest.hexdigest()}", row["id"]))
    commit_without_replace(temp, final)
    if os.name != "nt":
        # Some removable filesystems do not expose directory fsync.
        try:
            descriptor = os.open(final.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError:
            pass


def run_export(store, export_id, data_root, other_roots):
    try:
        with store.connect() as db:
            value = db.execute("SELECT target FROM exports WHERE id=?", (export_id,)).fetchone()[0]
            target = target_directory(db, value, data_root, other_roots)
            if str(target) != value:
                raise ValueError("目标目录路径已改变")
            rows = db.execute("""SELECT ef.*,s.path FROM export_files ef JOIN sources s ON s.id=ef.source_id
                WHERE export_id=? AND state<>'done' ORDER BY ef.id""", (export_id,)).fetchall()
        occupied = {name_key(path.name) for path in target.iterdir()}
        for row in rows:
            final = target / row["name"]
            temp = target / f".framekeep-{export_id}-{row['id']}.part"
            try:
                copy_one(store, row, row["path"], temp, final, occupied)
                state, error = "done", None
                occupied.add(name_key(final.name))
            except (OSError, ValueError) as exc:
                state, error = "failed", str(exc)
            with store.connect() as db:
                db.execute("UPDATE export_files SET state=?,error=? WHERE id=?", (state, error, row["id"]))
            temp.unlink(missing_ok=True)
        with store.connect() as db:
            remaining = db.execute("SELECT 1 FROM export_files WHERE export_id=? AND state<>'done'",
                                   (export_id,)).fetchone()
            db.execute("UPDATE exports SET state=? WHERE id=?",
                       ("partial" if remaining else "done", export_id))
    except Exception as exc:
        with store.connect() as db:
            db.execute("UPDATE exports SET state='interrupted' WHERE id=?", (export_id,))
            db.execute("UPDATE export_files SET error=? WHERE export_id=? AND state<>'done'",
                       (str(exc), export_id))

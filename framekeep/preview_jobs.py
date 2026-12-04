import json
from itertools import groupby
from time import monotonic

from .media import PREVIEW_SIZES, group_previews

SOURCES = """SELECT p.id AS photo_id,p.stem,s.path,f.relative,f.kind,f.bytes,f.mtime
             FROM photos p JOIN sources s ON s.id=p.source_id
             LEFT JOIN files f ON p.id=f.photo_id AND f.present=1"""


def preview_sources(db, photo_id):
    return db.execute(
        SOURCES + " WHERE p.id=? AND f.relative IS NOT NULL ORDER BY f.kind<>'jpg', f.relative",
        (photo_id,),
    ).fetchall()


def job_info(db):
    row = db.execute("SELECT state,total,generated,reused,failed,errors FROM preview_job").fetchone()
    if not row:
        return {"state": "idle"}
    result = dict(row)
    result["errors"] = json.loads(row["errors"])
    return result


def queue_preview_job(db):
    db.execute("BEGIN IMMEDIATE")
    previous = job_info(db)
    if previous["state"] == "running":
        return previous, False
    total, last_photo = db.execute("SELECT count(*), max(id) FROM photos").fetchone()
    if not total:
        raise ValueError("请先导入照片")
    db.execute("INSERT OR REPLACE INTO preview_job(id,state,total,last_photo) VALUES(1,'running',?,?)",
               (total, last_photo))
    return job_info(db), True


def run_preview_job(store):
    generated = reused = failed = 0
    errors = []

    def save(state):
        with store.connect() as db:
            db.execute("""UPDATE preview_job SET state=?,generated=?,reused=?,failed=?,errors=?
                WHERE id=1""", (state, generated, reused, failed, json.dumps(errors)))

    try:
        with store.connect() as db:
            last = db.execute("SELECT last_photo FROM preview_job WHERE id=1").fetchone()[0]
            rows = db.execute(
                SOURCES + " WHERE p.id<=? ORDER BY p.id, f.kind<>'jpg', f.relative", (last,),
            ).fetchall()
        last_update = monotonic()
        for _, group in groupby(rows, key=lambda row: row["photo_id"]):
            files = list(group)
            try:
                candidates = [item for item in files if item["relative"] is not None]
                _, built = group_previews(store.cache, candidates, PREVIEW_SIZES.values(), retry_errors=True)
                if built:
                    generated += 1
                else:
                    reused += 1
            except (OSError, ValueError) as exc:
                failed += 1
                if len(errors) < 12:
                    errors.append({"photo": files[0]["relative"] or files[0]["stem"], "reason": str(exc)})
            if monotonic() - last_update >= .45:
                save("running")
                last_update = monotonic()
        save("partial" if failed else "done")
    except Exception as exc:
        errors.append({"photo": "预览任务", "reason": str(exc)})
        save("interrupted")


def clear_preview_cache(store):
    removed = released = 0
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if job_info(db)["state"] == "running":
            raise ValueError("预览仍在生成，完成后即可清空")
        with store.preview_access(exclusive=True):
            if store.cache.is_symlink() or store.cache.resolve().parent != store.directory:
                raise ValueError("无法安全清理预览缓存目录")
            for preview in store.cache.iterdir():
                if preview.is_dir() and not preview.is_symlink():
                    continue
                size = preview.lstat().st_size
                preview.unlink()
                removed += 1
                released += size
            db.execute("DELETE FROM preview_job")
    return {"removed": removed, "bytes": released}

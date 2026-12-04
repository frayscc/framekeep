import hashlib
import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .directories import browse_directory
from .exporting import export_info, plan, run_export, target_directory
from .library import custom_extensions, directory, photo_ids, photo_position, photo_rows, scan, undo, update_photos, within
from .media import PREVIEW_SIZES, group_previews, preview_revision
from .preview_jobs import clear_preview_cache, job_info, preview_sources, queue_preview_job, run_preview_job
from .projects import Projects
from .store import data_dir

Status = Literal["unpicked", "keep", "maybe", "reject"]
WEB = Path(__file__).parent / "web"


class ProjectName(BaseModel):
    name: str


class ImportRequest(BaseModel):
    path: str
    photographer: str


class RelocateRequest(BaseModel):
    path: str


class Settings(BaseModel):
    extensions: list[str] = Field(max_length=100)


class Filters(BaseModel):
    status: Status | None = None
    photographer: str | None = None
    event: int | None = None
    source: int | None = None
    tag: int | None = None
    event_presence: Literal["tagged", "untagged"] | None = None


class Edit(BaseModel):
    ids: list[int] = Field(min_length=1)
    status: Status | None = None
    photographer: str | None = None
    event_names: list[str] = Field(default_factory=list, max_length=30)
    tag_names: list[str] = Field(default_factory=list, max_length=30)
    primary_event: int | None = None


class ExportRequest(BaseModel):
    target: str
    filters: Filters = Field(default_factory=Filters)


def profile_key(directory):
    return hashlib.sha256(str(directory.resolve()).encode()).hexdigest()[:20]


def make_app(workspace=None, desktop=False):
    @asynccontextmanager
    async def lifespan(app):
        app.state.projects = Projects((workspace or data_dir()).resolve())
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.middleware("http")
    async def local_only(request, call_next):
        origin = request.headers.get("origin")
        host = request.headers.get("host", "")
        allowed = request.url.hostname in {"127.0.0.1", "localhost", "::1", "testserver"}
        if not allowed or (origin and origin not in {f"http://{host}", f"https://{host}"}):
            return JSONResponse({"detail": "仅允许本机页面访问"}, status_code=403)
        path = request.url.path
        if path.startswith("/api/") and path not in {
            "/api/directories", "/api/app-status", "/api/desktop/quit",
        } and not (
            path == "/api/projects" or path.startswith("/api/projects/")
        ):
            key = request.headers.get("x-framekeep-project") or request.query_params.get("project")
            store = await run_in_threadpool(request.app.state.projects.get_store, key) if key else None
            if store is None:
                return JSONResponse({"detail": "请选择项目"}, status_code=404)
            request.state.store = store
            request.state.project_id = key
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    @app.exception_handler(sqlite3.IntegrityError)
    async def handled_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/api/app-status")
    def app_status(request: Request):
        return {"application": "Framekeep", "profile": profile_key(request.app.state.projects.directory),
                "desktop": desktop}

    @app.post("/api/desktop/quit")
    def quit_desktop(request: Request, tasks: BackgroundTasks):
        if not desktop or request.headers.get("x-framekeep-desktop") != "1":
            raise HTTPException(404)
        tasks.add_task(app.state.quit_desktop)
        return {"ok": True}

    def project_name(body):
        name = body.name.strip()
        if not name or len(name) > 80:
            raise ValueError("请输入项目名称（最多 80 字符）")
        return name

    @app.get("/api/projects")
    def projects(request: Request):
        return request.app.state.projects.list()

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectName, request: Request):
        try:
            return request.app.state.projects.create(project_name(body))
        except sqlite3.IntegrityError as exc:
            raise ValueError("已有同名项目") from exc

    @app.patch("/api/projects/{key}")
    def rename_project(key: str, body: ProjectName, request: Request):
        try:
            return request.app.state.projects.rename(key, project_name(body))
        except sqlite3.IntegrityError as exc:
            raise ValueError("已有同名项目") from exc

    @app.get("/api/directories")
    def directories(path: str | None = None, show_hidden: bool = False):
        return browse_directory(path, show_hidden)

    @app.get("/api/library")
    def library(request: Request):
        with request.state.store.connect() as db:
            sources = []
            for row in db.execute("SELECT * FROM sources ORDER BY id"):
                item = dict(row)
                if row["scan_state"] != "scanning" and not Path(row["path"]).is_dir():
                    item["scan_state"] = "offline"
                sources.append(item)
            counts = dict(db.execute("SELECT status,count(*) FROM photos GROUP BY status"))
            assigned = db.execute("SELECT count(DISTINCT photo_id) FROM photo_events").fetchone()[0]
            event_counts = {"tagged": assigned, "untagged": sum(counts.values()) - assigned}
            photographers = [row[0] for row in db.execute(
                """SELECT photographer FROM sources UNION SELECT photographer FROM photos
                   WHERE photographer<>'' ORDER BY photographer"""
            )]
            events = [dict(row) for row in db.execute("SELECT * FROM events ORDER BY name")]
            tags = [dict(row) for row in db.execute("SELECT * FROM tags ORDER BY name")]
            files = db.execute("SELECT count(*) FROM files WHERE present=1").fetchone()[0]
            extensions = db.execute("SELECT value FROM settings WHERE key='raw'").fetchone()
            return {"sources": sources, "counts": counts, "event_counts": event_counts, "photographers": photographers,
                    "events": events, "tags": tags, "files": files,
                    "extensions": json.loads(extensions[0]) if extensions else [],
                    "preview_revision": preview_revision()}

    def queue_scan(db, source_id):
        updated = db.execute("""UPDATE sources SET scan_state='scanning', message='',
            groups_found=0, files_found=0 WHERE id=? AND scan_state<>'scanning'""", (source_id,))
        if not updated.rowcount:
            raise ValueError("来源不存在或正在扫描")

    @app.post("/api/sources", status_code=202)
    def add_source(body: ImportRequest, request: Request, tasks: BackgroundTasks):
        store = request.state.store
        path = directory(body.path)
        if within(path, request.app.state.projects.directory) or within(request.app.state.projects.directory, path):
            raise ValueError("来源目录必须与应用数据目录分开")
        photographer = body.photographer.strip()
        if not photographer or len(photographer) > 120:
            raise ValueError("请输入摄影师（最多 120 字符）")
        with store.connect() as db:
            source = db.execute("SELECT id FROM sources WHERE path=?", (str(path),)).fetchone()
            source_id = source[0] if source else db.execute(
                "INSERT INTO sources(path,photographer) VALUES(?,?)", (str(path), photographer),
            ).lastrowid
            queue_scan(db, source_id)
        tasks.add_task(scan, store, source_id)
        return {"id": source_id}

    @app.post("/api/sources/{source_id}/scan", status_code=202)
    def rescan(source_id: int, request: Request, tasks: BackgroundTasks):
        store = request.state.store
        with store.connect() as db:
            queue_scan(db, source_id)
        tasks.add_task(scan, store, source_id)
        return {"id": source_id}

    @app.post("/api/sources/{source_id}/relocate", status_code=202)
    def relocate(source_id: int, body: RelocateRequest, request: Request, tasks: BackgroundTasks):
        store = request.state.store
        path = directory(body.path)
        if within(path, request.app.state.projects.directory) or within(request.app.state.projects.directory, path):
            raise ValueError("来源目录必须与应用数据目录分开")
        with store.connect() as db:
            queue_scan(db, source_id)
            db.execute("UPDATE sources SET path=? WHERE id=?", (str(path), source_id))
        tasks.add_task(scan, store, source_id)
        return {"id": source_id}

    @app.put("/api/settings")
    def settings(body: Settings, request: Request):
        extensions = custom_extensions(body.extensions)
        with request.state.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES('raw',?)", (json.dumps(extensions),))
        return {"extensions": extensions}

    @app.get("/api/photos")
    def photos(request: Request, filters: Filters = Depends(), offset: int = Query(0, ge=0),
               limit: int = Query(60, ge=1, le=120)):
        with request.state.store.connect() as db:
            return photo_rows(db, filters.model_dump(), offset, limit)

    @app.get("/api/photos/range")
    def photos_range(request: Request, filters: Filters = Depends(),
                     offset: int = Query(0, ge=0), limit: int | None = Query(None, ge=1)):
        with request.state.store.connect() as db:
            return {"ids": photo_ids(db, filters.model_dump(), offset, limit if limit is not None else -1)}

    @app.get("/api/photos/position")
    def position(request: Request, photo_id: int, filters: Filters = Depends()):
        with request.state.store.connect() as db:
            return {"index": photo_position(db, filters.model_dump(), photo_id)}

    @app.patch("/api/photos")
    def edit(body: Edit, request: Request):
        changes = body.model_dump(exclude_unset=True, exclude={"ids"})
        if "status" in changes and changes["status"] is None:
            raise ValueError("请选择选片状态")
        if "photographer" in changes:
            changes["photographer"] = (changes["photographer"] or "").strip()
            if not changes["photographer"] or len(changes["photographer"]) > 120:
                raise ValueError("请输入摄影师（最多 120 字符）")
        if "event_names" in changes:
            changes["event_names"] = [name.strip() for name in changes["event_names"] if name.strip()]
            if any(len(name) > 150 for name in changes["event_names"]):
                raise ValueError("事件名称最多 150 字符")
        if "tag_names" in changes:
            changes["tag_names"] = list(dict.fromkeys(name.strip() for name in changes["tag_names"] if name.strip()))
            if any(len(name) > 150 for name in changes["tag_names"]):
                raise ValueError("标签名称最多 150 字符")
        with request.state.store.connect() as db:
            update_photos(db, body.ids, changes)
        return {"ok": True}

    @app.post("/api/undo")
    def undo_edit(request: Request):
        with request.state.store.connect() as db:
            return {"ids": undo(db)}

    @app.get("/api/photos/{photo_id}/preview")
    def image(photo_id: int, request: Request, size: Literal["thumb", "large"] = "thumb"):
        store = request.state.store
        with store.connect() as db:
            rows = preview_sources(db, photo_id)
        pixels = PREVIEW_SIZES[size]
        try:
            with store.preview_access():
                paths, _ = group_previews(store.cache, rows, [pixels])
                payload = paths[pixels].read_bytes()
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(payload, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=1800"})

    @app.delete("/api/preview-cache")
    def clear_previews(request: Request):
        return clear_preview_cache(request.state.store)

    @app.get("/api/preview-job")
    def preview_job(request: Request):
        with request.state.store.connect() as db:
            return job_info(db)

    @app.post("/api/preview-job", status_code=202)
    def start_preview_job(request: Request, tasks: BackgroundTasks):
        store = request.state.store
        with store.connect() as db:
            result, started = queue_preview_job(db)
        if started:
            tasks.add_task(run_preview_job, store)
        return result

    @app.post("/api/exports")
    def create_export(body: ExportRequest, request: Request):
        store = request.state.store
        projects = request.app.state.projects
        other_roots = projects.source_roots(request.state.project_id)
        with store.connect() as db:
            export_id = plan(db, body.target, body.filters.model_dump(), projects.directory, other_roots)
            return export_info(db, export_id)

    @app.get("/api/exports")
    def exports(request: Request):
        with request.state.store.connect() as db:
            return [dict(row) for row in db.execute(
                """SELECT id,target,state,photo_count,created FROM exports
                   WHERE state<>'draft' ORDER BY created DESC,rowid DESC"""
            )]

    @app.get("/api/exports/{export_id}")
    def get_export(export_id: str, request: Request, offset: int = Query(0, ge=0)):
        with request.state.store.connect() as db:
            return export_info(db, export_id, offset)

    @app.post("/api/exports/{export_id}/run", status_code=202)
    def start_export(export_id: str, request: Request, tasks: BackgroundTasks):
        store = request.state.store
        projects = request.app.state.projects
        other_roots = projects.source_roots(request.state.project_id)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = export_info(db, export_id, limit=0)
            if existing["issues"] or existing["state"] not in {"draft", "partial", "interrupted"}:
                raise ValueError("此计划当前无法执行")
            target_directory(db, existing["target"], projects.directory, other_roots)
            db.execute("UPDATE exports SET state='running' WHERE id=?", (export_id,))
        tasks.add_task(run_export, store, export_id, projects.directory, other_roots)
        return {"id": export_id}

    return app


app = make_app()

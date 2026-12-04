import os
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageOps

from framekeep.app import make_app
from framekeep import exporting, media


@contextmanager
def project_client(app):
    with TestClient(app) as client:
        projects = client.get("/api/projects").json()
        project = projects[0] if projects else client.post("/api/projects", json={"name": "测试项目"}).json()
        client.headers["x-framekeep-project"] = project["id"]
        app.state.store = app.state.projects.get_store(project["id"])
        yield client


def jpg(path, when="2026:11:20 09:30:00"):
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    exif[36867] = when
    Image.new("RGB", (120, 80), "#576ab0").save(path, exif=exif)


def import_source(client, path, photographer):
    response = client.post("/api/sources", json={"path": str(path), "photographer": photographer})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def patch(client, photos, **changes):
    response = client.patch("/api/photos", json={"ids": [item["id"] for item in photos], **changes})
    assert response.status_code == 200, response.text


def new_export(client, target, filters=None):
    response = client.post("/api/exports", json={"target": str(target), "filters": filters or {}})
    assert response.status_code == 200, response.text
    return response.json()


def run(client, plan):
    response = client.post(f"/api/exports/{plan['id']}/run")
    assert response.status_code == 202, response.text
    return client.get(f"/api/exports/{plan['id']}").json()


def snapshot(root):
    return {str(item.relative_to(root)): item.read_bytes() for item in root.rglob("*") if item.is_file()}


def test_four_sources_pairing_rescan_and_relocation(tmp_path):
    paths = [tmp_path / f"cam{index}" for index in range(4)]
    for path in paths:
        jpg(path / "跑步.01.JPG")
    jpg(paths[0] / "子目录" / "跑步.01.JPG")
    jpg(paths[0] / "跑步.01.jpeg")
    (paths[0] / "跑步.01.3FR").write_bytes(b"dummy Hasselblad")
    (paths[0] / "跑步.01.NEF").write_bytes(b"second raw")
    (paths[0] / "跑步.01.RAW").write_bytes(b"unrelated binary")
    (paths[1] / "only.ArW").write_bytes(b"dummy Sony")
    (paths[2] / "extra.CAM").write_bytes(b"custom raw")
    app = make_app(tmp_path / "app")
    with project_client(app) as client:
        assert client.put("/api/settings", json={"extensions": ["CAM"]}).json() == {"extensions": [".cam"]}
        ids = [import_source(client, path, f"摄影师{index}") for index, path in enumerate(paths)]
        result = client.get("/api/photos").json()
        assert result["total"] == 8
        assert client.get("/api/library").json()["files"] == 11
        paired = next(photo for photo in result["items"] if photo["badge"] == "JPG+RAW")
        assert len(paired["files"]) == 4 and paired["ambiguous"]
        assert len([row for row in result["items"] if row["badge"] == "待识别"]) == 1
        assert len([row for row in result["items"] if row["badge"] == "RAW"]) == 2
        assert client.get(f"/api/photos/{paired['id']}/preview").status_code == 200
        raw = next(photo for photo in result["items"] if photo["stem"] == "only")
        assert client.get(f"/api/photos/{raw['id']}/preview").status_code == 404
        patch(client, [paired], status="keep", event_names=["立定跳远"], photographer="摄影师修正")
        assert client.post(f"/api/sources/{ids[0]}/scan").status_code == 202
        relocated = paths[0].rename(tmp_path / "移动硬盘")
        assert client.get("/api/library").json()["sources"][0]["scan_state"] == "offline"
        assert client.post(f"/api/sources/{ids[0]}/relocate", json={"path": str(relocated)}).status_code == 202
        preserved = client.get("/api/photos?status=keep").json()["items"][0]
        assert preserved["id"] == paired["id"]
        assert preserved["events"][0]["name"] == "立定跳远"
        assert preserved["photographer"] == "摄影师修正"
        (relocated / "跑步.01.NEF").unlink()
        client.post(f"/api/sources/{ids[0]}/scan")
        assert client.get("/api/photos?status=keep").json()["items"][0]["availability"] == "missing"
    with project_client(make_app(tmp_path / "app")) as client:
        assert client.get("/api/photos?status=keep").json()["total"] == 1
        assert client.post("/api/undo").json()["ids"] == [paired["id"]]
        assert client.get("/api/photos?status=keep").json()["total"] == 0


def test_export_conflict_and_resume(tmp_path, monkeypatch):
    root_a = tmp_path / "摄影师A"
    root_b = tmp_path / "摄影师B"
    for root in (root_a, root_b):
        jpg(root / "later.JPG", "2026:11:20 10:30:00")
        jpg(root / "early.JPG", "2026:11:20 09:30:00")
        jpg(root / "relay.JPG")
    (root_a / "early.3FR").write_bytes(b"dummy raw but byte exact")
    destination = tmp_path / "目标"
    destination.mkdir()
    source_state = snapshot(tmp_path)
    database_dir = tmp_path / "app"

    with project_client(make_app(database_dir)) as client:
        import_source(client, root_a, root_a.name)
        import_source(client, root_b, root_b.name)
        rows = client.get("/api/photos").json()["items"]
        patch(client, [p for p in rows if p["stem"] != "relay"], status="keep", event_names=["立定跳远"])
        patch(client, [p for p in rows if p["stem"] == "relay"], status="keep", event_names=["接力"])
        patch(client, [rows[0]], event_names=["其他"])
        assert any("缺少主事件" in problem for problem in new_export(client, destination)["issues"])
        events = client.get("/api/library").json()["events"]
        ids = {event["name"]: event["id"] for event in events}
        patch(client, [rows[0]], primary_event=ids["立定跳远"])
        occupied = destination / "立定跳远_摄影师A_001.JPG"
        occupied.write_bytes(b"protected")
        assert any("已存在" in problem for problem in new_export(client, destination)["issues"])
        assert occupied.read_bytes() == b"protected"
        occupied.unlink()
        assert client.post("/api/exports", json={"target": str(root_a)}).status_code == 400
        offline = root_b.rename(tmp_path / "offline")
        assert any("离线" in problem for problem in new_export(client, destination)["issues"])
        offline.rename(root_b)
        filtered = new_export(client, destination, {"event": ids["接力"], "photographer": "摄影师B"})
        assert (filtered["photo_count"], filtered["total"]) == (1, 1)
        plan = new_export(client, destination)
        assert not plan["issues"]
        assert (plan["photo_count"], plan["total"]) == (6, 7)

        commit = exporting.commit_without_replace
        def interrupt_on_pair(temp, final):
            if final.name == "立定跳远_摄影师A_001.JPG":
                raise RuntimeError("injected interruption before final rename")
            commit(temp, final)
        monkeypatch.setattr(exporting, "commit_without_replace", interrupt_on_pair)
        assert run(client, plan)["state"] == "interrupted"
        completed = destination / "立定跳远_摄影师A_001.3FR"
        assert completed.read_bytes() == (root_a / "early.3FR").read_bytes()
        before = completed.stat().st_ino

    with project_client(make_app(database_dir)) as client:
        paths = []
        def trace(temp, final):
            paths.append(final.name)
            commit(temp, final)
        monkeypatch.setattr(exporting, "commit_without_replace", trace)
        final = run(client, plan)
        assert final["counts"] == {"done": 7}
        assert completed.stat().st_ino == before
        assert completed.name not in paths
        assert {item.name for item in destination.iterdir()} == {
            "立定跳远_摄影师A_001.JPG", "立定跳远_摄影师A_001.3FR", "立定跳远_摄影师A_002.JPG",
            "立定跳远_摄影师B_001.JPG", "立定跳远_摄影师B_002.JPG", "接力_摄影师A_001.JPG", "接力_摄影师B_001.JPG",
        }
        assert {name: payload for name, payload in snapshot(tmp_path).items() if name in source_state} == source_state
        for entry in final["files"]:
            assert (destination / entry["name"]).read_bytes() == Path(entry["initial_source"]).read_bytes()


def test_collision_and_commit_crash_window(tmp_path, monkeypatch):
    source = tmp_path / "source"
    jpg(source / "a.JPG")
    jpg(source / "b.JPG")
    target = tmp_path / "target"
    target.mkdir()
    with project_client(make_app(tmp_path / "app")) as client:
        import_source(client, source, "摄影师")
        a, b = client.get("/api/photos").json()["items"]
        patch(client, [a], status="keep", event_names=["项目/一"])
        patch(client, [b], status="keep", event_names=["项目:一"])
        assert any("命名冲突" in issue for issue in new_export(client, target)["issues"])
        patch(client, [b], status="maybe")
        plan = new_export(client, target)
        final = target / plan["files"][0]["name"]
        final.write_bytes(b"created after preview")
        assert run(client, plan)["counts"] == {"failed": 1}
        assert final.read_bytes() == b"created after preview"
        final.unlink()

        commit = exporting.commit_without_replace
        def crash_after_commit(temp, final):
            commit(temp, final)
            raise RuntimeError("injected interruption after rename, before SQLite success")
        monkeypatch.setattr(exporting, "commit_without_replace", crash_after_commit)
        assert run(client, plan)["state"] == "interrupted"
        final = target / plan["files"][0]["name"]
        original = final.stat().st_ino
        monkeypatch.setattr(exporting, "commit_without_replace", commit)
        assert run(client, plan)["counts"] == {"done": 1}
        assert final.stat().st_ino == original


def test_9000_records_index_and_filter(tmp_path):
    app = make_app(tmp_path / "app")
    with project_client(app) as client:
        with app.state.store.connect() as db:
            db.execute("INSERT INTO sources(id,path,photographer) VALUES(1,?,'A')", (str(tmp_path),))
            db.execute("INSERT INTO events(id,name) VALUES(1,'接力')")
            db.executemany("INSERT INTO photos(id,source_id,parent,stem,photographer,status) VALUES(?,1,'.',?,?,?)", (
                (index, f"IMG{index:05}", "ABCD"[index % 4], "keep" if index % 2 == 0 else "reject")
                for index in range(1, 9001)
            ))
            db.executemany("INSERT INTO photo_events VALUES(?,1)", ((i,) for i in range(4, 9001, 4)))
            db.executemany("""INSERT INTO files(photo_id,relative,extension,kind,bytes,mtime,scan_id)
                VALUES(?,? ,'.JPG','jpg',128,0,'simulation')""",
                ((i, f"IMG{i:05}.JPG") for i in range(1, 9001)))
            query = db.execute("EXPLAIN QUERY PLAN SELECT id FROM photos WHERE status='keep' ORDER BY id").fetchone()[3]
            assert "photos_status_id" in query
            query = db.execute("EXPLAIN QUERY PLAN SELECT photo_id FROM photo_events WHERE event_id=1").fetchone()[3]
            assert "photo_events_event" in query
        timings = []
        for query, total, length in [
            ("offset=8940", 9000, 60), ("status=keep&photographer=A&event=1&offset=2220", 2250, 30),
        ]:
            start = perf_counter()
            result = client.get("/api/photos?" + query).json()
            timings.append(round((perf_counter() - start) * 1000, 1))
            assert result["total"] == total and len(result["items"]) == length
        print(f"9000 simulated photo/file rows, API requests in ms: {timings}")


def test_real_3fr(tmp_path, monkeypatch):
    sample = os.environ.get("FRAMEKEEP_TEST_3FR")
    if not sample:
        pytest.skip("set FRAMEKEEP_TEST_3FR to a genuine Hasselblad sample")
    rawpy = pytest.importorskip("rawpy")
    src = tmp_path / "来源"
    src.mkdir()
    payload = Path(sample).read_bytes()
    (src / "pure.3FR").write_bytes(payload)
    (src / "pair.3FR").write_bytes(payload)
    with rawpy.imread(sample) as raw:
        thumbnail = raw.extract_thumb()
        assert thumbnail.data is not None
    with rawpy.imread(sample) as raw:
        decoded = Image.fromarray(raw.postprocess(half_size=True, use_camera_wb=True))
        ImageOps.fit(decoded, (120, 80)).save(src / "pair.JPG")
    target = tmp_path / "导出"
    target.mkdir()
    with project_client(make_app(tmp_path / "app")) as client:
        import_source(client, src, "摄影师A")
        pair, pure = client.get("/api/photos").json()["items"]
        assert pair["badge"] == "JPG+RAW" and pure["badge"] == "RAW"
        assert client.post("/api/preview-job").status_code == 202
        state = client.get("/api/preview-job").json()
        assert (state["state"], state["generated"], state["failed"]) == ("done", 2, 0)
        from io import BytesIO
        for photo in (pair, pure):
            for size in ("thumb", "large"):
                result = client.get(f"/api/photos/{photo['id']}/preview?size={size}")
                assert result.status_code == 200, result.text[:100]
                with Image.open(BytesIO(result.content)) as image:
                    assert image.format == "JPEG"
                    if photo["id"] == pair["id"]:
                        assert image.size == (120, 80)
        monkeypatch.setattr(media, "EXIFTOOL", None)
        from contextlib import contextmanager

        original = rawpy.imread

        class WithoutThumbnail:
            def __init__(self, raw):
                self.postprocess = raw.postprocess

            def extract_thumb(self):
                raise rawpy.LibRawNoThumbnailError("forced for decode fallback test")

        @contextmanager
        def without_thumbnail(path):
            with original(path) as raw:
                yield WithoutThumbnail(raw)

        monkeypatch.setattr(rawpy, "imread", without_thumbnail)
        new = src / "fallback.3FR"
        new.write_bytes(payload)
        client.post("/api/sources/1/scan")
        fallback_photo = client.get("/api/photos").json()["items"][-1]
        assert client.get(f"/api/photos/{fallback_photo['id']}/preview").status_code == 200
        monkeypatch.setattr(rawpy, "imread", original)
        patch(client, [pair, pure], status="keep", event_names=["立定跳远"])
        plan = new_export(client, target)
        assert (plan["photo_count"], plan["total"]) == (2, 3)
        assert run(client, plan)["counts"] == {"done": 3}
        pair_name = next(file["name"] for file in plan["files"] if file["initial_source"].endswith("pair.JPG"))
        assert (target / Path(pair_name).with_suffix(".3FR")).read_bytes() == payload
        assert all(path.read_bytes() == payload for path in target.glob("*.3FR"))


def test_directory_picker_lists_only_directories_and_optional_hidden_entries(tmp_path):
    for name in ("运动会", ".hidden", "B"):
        (tmp_path / name).mkdir()
    (tmp_path / "照片.JPG").touch()
    with project_client(make_app(tmp_path / "app")) as client:
        result = client.get("/api/directories", params={"path": str(tmp_path)}).json()
        assert result["path"] == str(tmp_path.resolve())
        assert result["parent"] == str(tmp_path.resolve().parent)
        assert [entry["label"] for entry in result["folders"]] == ["app", "B", "运动会"]
        assert result["folders"][-1]["path"] == str(tmp_path.resolve() / "运动会")
        params = {"path": str(tmp_path), "show_hidden": True}
        assert client.get("/api/directories", params=params).json()["folders"][0]["label"] == ".hidden"
        for invalid in ("relative/path", str(tmp_path / "missing"), str(tmp_path / "照片.JPG")):
            assert client.get("/api/directories", params={"path": invalid}).status_code == 400


def test_tags_and_events_are_independent_with_legacy_undo(tmp_path):
    root = tmp_path / "photos"
    jpg(root / "A.JPG")
    jpg(root / "B.JPG")
    out = tmp_path / "exports"
    out.mkdir()
    app = make_app(tmp_path / "app")
    with project_client(app) as client:
        import_source(client, root, "摄影师A")
        a, b = client.get("/api/photos").json()["items"]
        patch(client, [a], status="keep", event_names=["同名"])
        with app.state.store.connect() as db:
            db.execute("UPDATE undo_log SET snapshot=json_remove(snapshot, '$[0][5]')")
        patch(client, [a, b], tag_names=["同名", "精彩瞬间", "同名"])
        library = client.get("/api/library").json()
        assert len(library["tags"]) == 2
        assert len(library["events"]) == 1
        tag = next(item["id"] for item in library["tags"] if item["name"] == "同名")
        event = library["events"][0]["id"]
        assert client.get(f"/api/photos?tag={tag}").json()["total"] == 2
        assert client.get(f"/api/photos?tag={tag}&event={event}").json()["total"] == 1
        result = new_export(client, out, {"tag": tag})
        assert result["files"][0]["name"] == "同名_摄影师A_001.JPG"
        assert client.post("/api/undo").json()["ids"] == [a["id"], b["id"]]
        assert client.get(f"/api/photos?tag={tag}").json()["total"] == 0
        assert client.get(f"/api/photos?event={event}").json()["total"] == 1
        assert client.post("/api/undo").json()["ids"] == [a["id"]]
        assert client.get(f"/api/photos?event={event}").json()["total"] == 0


def test_bulk_previews_are_reused_offline_and_resumable(tmp_path, monkeypatch):
    from io import BytesIO

    root = tmp_path / "source"
    root.mkdir()
    Image.new("RGB", (2450, 1400), "#576ab0").save(root / "pair.JPG")
    (root / "pair.3FR").write_bytes(b"paired RAW")
    (root / "broken.3FR").write_bytes(b"unreadable RAW")
    original = snapshot(root)
    data = tmp_path / "data"
    with project_client(make_app(data)) as client:
        import_source(client, root, "摄影师A")
        pair = next(item for item in client.get("/api/photos").json()["items"] if item["stem"] == "pair")
        accesses = []
        open_source = media.source_file

        def track(path, filename):
            accesses.append(filename)
            return open_source(path, filename)

        monkeypatch.setattr(media, "source_file", track)
        assert client.post("/api/preview-job").status_code == 202
        status = client.get("/api/preview-job").json()
        assert (status["state"], status["generated"], status["reused"], status["failed"]) == ("partial", 1, 0, 1)
        assert status["errors"][0]["photo"] == "broken.3FR"
        assert accesses.count("pair.JPG") == 1
        assert "pair.3FR" not in accesses
        patch(client, [pair], status="keep", event_names=["跳远"])
        target = tmp_path / "target"
        target.mkdir()
        result = run(client, new_export(client, target))
        assert result["state"] == "done"
        assert (target / "跳远_摄影师A_001.3FR").read_bytes() == original["pair.3FR"]
        assert (target / "跳远_摄影师A_001.JPG").read_bytes() == original["pair.JPG"]
        assert snapshot(root) == original
        root.rename(tmp_path / "offline")

        for size, bound in (("thumb", 480), ("large", 1920)):
            response = client.get(f"/api/photos/{pair['id']}/preview?size={size}")
            assert response.status_code == 200
            with Image.open(BytesIO(response.content)) as image:
                assert image.format == "JPEG"
                assert max(image.size) == bound
        assert accesses.count("pair.JPG") == 1
        store = client.app.state.store
        with store.connect() as db:
            db.execute("UPDATE preview_job SET state='running'")

    with project_client(make_app(data)) as client:
        assert client.get("/api/preview-job").json()["state"] == "interrupted"
        assert client.post("/api/preview-job").status_code == 202
        status = client.get("/api/preview-job").json()
        assert (status["generated"], status["reused"], status["failed"]) == (0, 1, 1)
        assert accesses.count("pair.JPG") == 1
        other = client.post("/api/projects", json={"name": "另一个项目"}).json()
        store = client.app.state.store
        other_store = client.app.state.projects.get_store(other["id"])
        other_preview = other_store.cache / "fixture.jpg"
        other_preview.write_bytes(b"other project")
        with store.connect() as db:
            db.execute("UPDATE preview_job SET state='running'")
        assert client.delete("/api/preview-cache").status_code == 400
        with store.connect() as db:
            db.execute("UPDATE preview_job SET state='partial'")
        cleanup = client.delete("/api/preview-cache")
        assert cleanup.status_code == 200
        assert cleanup.json()["removed"] >= 2 and cleanup.json()["bytes"] > 0
        assert not list(store.cache.iterdir())
        assert other_preview.read_bytes() == b"other project"
        assert client.get("/api/preview-job").json() == {"state": "idle"}
        assert client.get("/api/photos?status=keep").json()["items"][0]["events"][0]["name"] == "跳远"
        assert client.get("/api/exports").json()[0]["state"] == "done"


def test_previous_library_becomes_renameable_project(tmp_path):
    from framekeep.store import Store

    legacy = tmp_path / "data"
    old = Store(legacy)
    root = tmp_path / "source"
    jpg(root / "运动会.JPG")
    with old.connect() as db:
        db.execute("INSERT INTO sources(id,path,photographer) VALUES(1,?,'A')", (str(root),))
        db.execute("""INSERT INTO photos(id,source_id,parent,stem,photographer,status)
            VALUES(1,1,'.','运动会','A','keep')""")
        db.execute("INSERT INTO events(id,name) VALUES(1,'接力')")
        db.execute("INSERT INTO photo_events VALUES(1,1)")
    with TestClient(make_app(legacy)) as client:
        assert client.get("/api/projects").json() == [{"id": "legacy", "name": "原有照片库"}]
        assert client.get("/api/photos").status_code == 404
        assert client.patch("/api/projects/legacy", json={"name": "去年的运动会"}).status_code == 200
        result = client.post("/api/projects", json={"name": "今年的运动会"})
        assert result.status_code == 201
        fresh = {"x-framekeep-project": result.json()["id"]}
        old_header = {"x-framekeep-project": "legacy"}
        assert client.get("/api/photos", headers=fresh).json()["total"] == 0
        kept = client.get("/api/photos?status=keep", headers=old_header).json()["items"][0]
        assert kept["events"][0]["name"] == "接力"
        assert client.post("/api/exports", headers=fresh, json={"target": str(root)}).status_code == 400
        assert client.post("/api/projects", json={"name": "今年的运动会"}).status_code == 400
    with TestClient(make_app(legacy)) as client:
        assert [project["name"] for project in client.get("/api/projects").json()] == ["去年的运动会", "今年的运动会"]


def test_primary_event_adds_membership_and_undo_restores_it(tmp_path):
    root = tmp_path / "photos"
    jpg(root / "A.JPG")
    jpg(root / "B.JPG")
    with project_client(make_app(tmp_path / "data")) as client:
        import_source(client, root, "摄影师")
        a, b = client.get("/api/photos").json()["items"]
        patch(client, [a], event_names=["接力"])
        patch(client, [b], event_names=["跳远"])
        event = next(item["id"] for item in client.get("/api/library").json()["events"]
                     if item["name"] == "接力")
        patch(client, [a, b], primary_event=event)
        rows = client.get(f"/api/photos?event={event}").json()["items"]
        assert [row["primary_event"] for row in rows] == [event, event]
        assert {item["name"] for item in rows[1]["events"]} == {"接力", "跳远"}
        client.post("/api/undo")
        assert client.get(f"/api/photos?event={event}").json()["total"] == 1
        restored = client.get("/api/photos").json()["items"][1]
        assert restored["primary_event"] is None
        assert [item["name"] for item in restored["events"]] == ["跳远"]


def test_event_progress_filters_ignore_general_tags(tmp_path):
    source = tmp_path / "source"
    jpg(source / "a.JPG")
    jpg(source / "b.JPG")
    out = tmp_path / "out"
    out.mkdir()
    with project_client(make_app(tmp_path / "data")) as client:
        import_source(client, source, "摄影师A")
        a, b = client.get("/api/photos?event_presence=untagged").json()["items"]
        patch(client, [a, b], status="keep", tag_names=["精彩瞬间"])
        patch(client, [a], event_names=["接力"])
        assert client.get("/api/library").json()["event_counts"] == {"tagged": 1, "untagged": 1}
        tagged = client.get("/api/photos?event_presence=tagged&photographer=摄影师A&status=keep").json()
        assert [photo["id"] for photo in tagged["items"]] == [a["id"]]
        untagged = client.get("/api/photos?event_presence=untagged").json()
        assert [photo["id"] for photo in untagged["items"]] == [b["id"]]
        result = new_export(client, out, {"event_presence": "tagged"})
        assert not result["issues"] and result["photo_count"] == 1

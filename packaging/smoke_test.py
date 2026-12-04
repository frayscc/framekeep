import argparse
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from io import BytesIO
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from PIL import Image


def wait_for(action, condition, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = action()
            if condition(result):
                return result
        except (OSError, URLError):
            pass
        time.sleep(.15)
    raise RuntimeError("Timed out waiting for Framekeep")


def smoke_test(executable, raw_sample):
    with tempfile.TemporaryDirectory(prefix="framekeep-test-") as name:
        root = Path(name)
        data = root / "data"
        media = root / "photos"
        media.mkdir()
        Image.new("RGB", (1000, 700), "#5939c6").save(media / "测试.JPG")
        if raw_sample:
            shutil.copyfile(raw_sample, media / "Hasselblad.3FR")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        project = None

        def request(path, method="GET", payload=None, headers=None):
            selected = {"X-Framekeep-Project": project} if project else {}
            if payload is not None:
                selected["Content-Type"] = "application/json"
            selected.update(headers or {})
            body = json.dumps(payload).encode() if payload is not None else None
            with urlopen(Request(base + path, body, selected, method=method), timeout=3) as response:
                content = response.read()
                return json.loads(content) if response.headers.get_content_type() == "application/json" else content

        args = [str(executable.resolve()), "--port", str(port), "--no-browser"]
        env = {**os.environ, "FRAMEKEEP_DATA_DIR": str(data)}
        service = subprocess.Popen(args, env=env)
        try:
            wait_for(lambda: request("/api/app-status"), lambda result: result["desktop"], timeout=75)
            assert b"Framekeep" in request("/")
            assert b"loadProject" in request("/assets/app.js")
            # Another double-click returns to the running local instance.
            duplicate = subprocess.run(args, env=env, timeout=60)
            assert duplicate.returncode == 0
            project = request("/api/projects", "POST", {"name": "安装包验证"})["id"]
            request("/api/sources", "POST", {"path": str(media), "photographer": "摄影师"})
            wait_for(lambda: request("/api/library"),
                     lambda result: result["sources"] and result["sources"][0]["scan_state"] == "ready")
            photos = request("/api/photos")["items"]
            assert len(photos) == (2 if raw_sample else 1)
            assert request("/api/photos?event_presence=untagged")["total"] == len(photos)
            request("/api/photos", "PATCH", {"ids": [photos[0]["id"]], "event_names": ["接力"]})
            assert request("/api/photos?event_presence=tagged")["total"] == 1
            assert request("/api/photos/range?event_presence=tagged")["ids"] == [photos[0]["id"]]
            request("/api/preview-job", "POST")
            status = wait_for(lambda: request("/api/preview-job"), lambda result: result["state"] != "running")
            assert status["state"] == "done", status
            for photo in photos:
                with Image.open(BytesIO(request(f"/api/photos/{photo['id']}/preview?size=thumb"))) as image:
                    assert image.format == "JPEG" and max(image.size) <= 480
            assert request("/api/preview-cache", "DELETE")["removed"] >= len(photos) * 2
            assert request("/api/preview-job")["state"] == "idle"
            assert request("/api/photos")["total"] == len(photos)
            request("/api/desktop/quit", "POST", headers={"X-Framekeep-Desktop": "1"})
            assert service.wait(timeout=40) == 0
            print(f"Verified {executable.name}: startup, duplicate launch, project, filters, previews and exit.")
        except Exception:
            log = data / "desktop.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8"))
            raise
        finally:
            if service.poll() is None:
                service.terminate()
                service.wait(timeout=20)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("--raw-sample", type=Path)
    args = parser.parse_args()
    smoke_test(args.executable, args.raw_sample)

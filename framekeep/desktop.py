import argparse
import json
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from urllib.error import URLError
from urllib.request import urlopen

import uvicorn

from framekeep.app import make_app, profile_key
from framekeep.store import data_dir

HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def running_here(url, profile):
    try:
        with urlopen(f"{url}/api/app-status", timeout=0.35) as response:
            status = json.load(response)
        return isinstance(status, dict) and status.get("application") == "Framekeep" and status.get("profile") == profile
    except (OSError, ValueError, URLError):
        return False


def select_endpoint(base_port, profile):
    for port in range(base_port, min(base_port + 16, 65536)):
        url = f"http://{HOST}:{port}"
        listener = socket.socket()
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((HOST, port))
        except OSError:
            listener.close()
            # Another launch may still be starting on the first available port.
            for _ in range(4):
                if running_here(url, profile):
                    return url, None
                time.sleep(.15)
        else:
            return url, listener
    raise RuntimeError("找不到可用的本地端口")


def open_browser(url):
    if os.name == "nt":
        os.startfile(url)
    elif not webbrowser.open_new_tab(url):
        raise OSError(f"无法打开默认浏览器，请访问 {url}")
    logging.info("已请求打开默认浏览器：%s", url)


def main():
    parser = argparse.ArgumentParser(prog="Framekeep")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")

    root = data_dir().resolve()
    root.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(root / "desktop.log", maxBytes=1024 * 1024, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    try:
        url, listener = select_endpoint(args.port, profile_key(root))
        if listener is None:
            if not args.no_browser:
                open_browser(url)
            return 0
        with listener:
            app = make_app(root, desktop=True)
            config = uvicorn.Config(
                app, host=HOST, port=listener.getsockname()[1], loop="asyncio", http="h11",
                ws="none", access_log=False, log_config=None, timeout_graceful_shutdown=30,
            )
            server = uvicorn.Server(config)
            app.state.quit_desktop = lambda: setattr(server, "should_exit", True)

            def on_ready():
                while not server.started and not server.should_exit:
                    time.sleep(.08)
                if server.started:
                    logging.info("Framekeep %s", url)
                    if not args.no_browser:
                        try:
                            open_browser(url)
                        except OSError:
                            logging.exception("无法打开默认浏览器")

            threading.Thread(target=on_ready, daemon=True).start()
            server.run(sockets=[listener])
            return 0 if server.started else 1
    except Exception:
        logging.exception("Framekeep 启动失败")
        return 1


if __name__ == "__main__":
    sys.exit(main())

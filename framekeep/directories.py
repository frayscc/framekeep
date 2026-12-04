import os
import stat
import sys
from pathlib import Path


def directory_places(home, current):
    candidates = [
        ("用户目录", home),
        ("桌面", home / "Desktop"),
        ("下载", home / "Downloads"),
        ("文稿", home / "Documents"),
        ("图片", home / "Pictures"),
    ]
    if os.name == "nt":
        if hasattr(os, "listdrives"):
            drives = os.listdrives()
        else:
            from ctypes import windll

            mask = windll.kernel32.GetLogicalDrives()
            drives = [f"{letter}:\\" for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                      if mask & (1 << index)]
        # Unavailable drives and removable media can report an error when opened.
        return [
            *({"label": label, "path": str(path)} for label, path in candidates if path.is_dir()),
            *({"label": drive, "path": drive} for drive in drives),
        ]
    candidates.append(("磁盘与挂载点", Path("/Volumes" if sys.platform == "darwin" else "/mnt")))
    candidates.append(("文件系统", Path(current.anchor)))
    return [{"label": label, "path": str(path)} for label, path in candidates if path.is_dir()]


def browse_directory(value=None, show_hidden=False):
    home = Path.home()
    path = Path(value) if value else home
    if not path.is_absolute():
        raise ValueError("请输入目录的绝对路径")
    path = path.resolve(strict=True)
    folders = []
    with os.scandir(path) as children:
        for entry in children:
            try:
                if not entry.is_dir():
                    continue
                if not show_hidden:
                    windows_hidden = os.name == "nt" and (
                        entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN
                    )
                    if entry.name.startswith(".") or windows_hidden:
                        continue
                folders.append({"label": entry.name, "path": entry.path})
            except OSError:
                continue
    folders.sort(key=lambda item: (item["label"].casefold(), item["label"]))
    return {
        "path": str(path),
        "parent": str(path.parent) if path != path.parent else None,
        "places": directory_places(home, path),
        "folders": folders,
    }

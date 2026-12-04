import argparse
import hashlib
import importlib.metadata as metadata
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from urllib.request import urlretrieve

from packaging.requirements import Requirement
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "desktop"
DIST = ROOT / "dist"
VERSION = "0.1.2"


def make_icon(platform_name):
    icon = Image.new("RGBA", (1024, 1024))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((40, 40, 984, 984), radius=238, fill="#5a39c6")
    for segments in (
        [(407, 304), (304, 304), (304, 407)],
        [(617, 304), (720, 304), (720, 407)],
        [(720, 617), (720, 720), (617, 720)],
        [(407, 720), (304, 720), (304, 617)],
    ):
        draw.line(segments, fill="white", width=38, joint="curve")
    draw.ellipse((440, 440, 584, 584), outline="white", width=38)
    target = BUILD / ("Framekeep.icns" if platform_name == "macos" else "Framekeep.ico")
    icon.save(target)
    return target


def collect_notices():
    directory = BUILD / "third-party"
    directory.mkdir(exist_ok=True)
    packages = ["fastapi", "uvicorn", "pillow", "rawpy", "pyinstaller"]
    collected = set()
    overview = ["Third-party components included in Framekeep", ""]
    while packages:
        name = packages.pop()
        if name.lower() in collected:
            continue
        collected.add(name.lower())
        dist = metadata.distribution(name)
        overview.append(f"{dist.metadata['Name']} {dist.version}")
        overview.extend(dist.metadata.get_all("Project-URL") or [])
        overview.append("")
        for file in dist.files or []:
            parts = file.parts
            if not parts[0].endswith(".dist-info"):
                continue
            if "licenses" not in parts and not file.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                continue
            target = directory / name / Path(*parts[1:])
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(dist.locate_file(file), target)
        for spec in dist.requires or []:
            dependency = Requirement(spec)
            if dependency.marker is None or dependency.marker.evaluate({"extra": ""}):
                packages.append(dependency.name)

    release = platform.python_version()
    candidates = (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE",
                  Path(sysconfig.get_path("stdlib")) / "LICENSE.txt")
    output = directory / "Python-LICENSE.txt"
    for path in candidates:
        if path.is_file():
            shutil.copyfile(path, output)
            break
    else:
        urlretrieve(f"https://raw.githubusercontent.com/python/cpython/v{release}/LICENSE", output)
    overview += [f"CPython {release}: https://github.com/python/cpython/tree/v{release}",
                 "rawpy / LibRaw corresponding source and build scripts:",
                 "https://github.com/letmaik/rawpy/tree/v0.28.0",
                 "https://github.com/LibRaw/LibRaw/tree/0.22.2", ""]
    (directory / "NOTICE.txt").write_text("\n".join(overview), encoding="utf-8")
    return directory


def build():
    if sys.platform not in {"darwin", "win32"}:
        raise SystemExit("Build Framekeep on macOS or Windows.")
    mac = sys.platform == "darwin"
    system = "macos" if mac else "windows"
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    icon = make_icon(system)
    notices = collect_notices()
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "Framekeep", "--icon", str(icon),
        "--distpath", str(DIST), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'framekeep' / 'web'}{os.pathsep}framekeep/web",
        "--add-data", f"{notices}{os.pathsep}third-party",
        "--collect-all", "rawpy", "--copy-metadata", "Pillow",
        "--hidden-import", "uvicorn.loops.asyncio", "--hidden-import", "uvicorn.protocols.http.h11_impl",
        "--hidden-import", "uvicorn.lifespan.on",
    ]
    if mac:
        args += ["--onedir", "--osx-bundle-identifier", "io.github.frayscc.framekeep"]
    else:
        args.append("--onefile")
    args.append(str(ROOT / "framekeep" / "desktop.py"))
    subprocess.run(args, cwd=ROOT, check=True)

    if mac:
        app = DIST / "Framekeep.app"
        info_file = app / "Contents" / "Info.plist"
        info = plistlib.loads(info_file.read_bytes())
        info.update(CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION)
        info_file.write_bytes(plistlib.dumps(info))
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        staging = BUILD / "dmg-root"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir()
        subprocess.run(["ditto", str(app), str(staging / app.name)], check=True)
        (staging / "Applications").symlink_to("/Applications")
        shutil.copytree(notices, staging / "第三方许可")
        machine = platform.machine()
        target = DIST / f"Framekeep-{VERSION}-macOS-{machine}.dmg"
        subprocess.run(["hdiutil", "create", "-ov", "-fs", "HFS+", "-format", "UDZO",
                        "-volname", "Framekeep", "-srcfolder", str(staging), str(target)], check=True)
    else:
        target = DIST / f"Framekeep-{VERSION}-Windows-x64.exe"
        (DIST / "Framekeep.exe").replace(target)
    with target.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    (DIST / f"{target.name}.sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build and checksum a native Framekeep release.")
    parser.parse_args()
    build()

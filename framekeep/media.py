import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
from contextlib import nullcontext
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

RAW = frozenset(
    ".arw .sr2 .srf .arq .cr3 .cr2 .crw .nef .nrw .raf .3fr .fff .rw2 .raw "
    ".dng .rwl .orf .pef .x3f .iiq .mos .mef .mfw .srw .mrw .erf "
    ".dcr .kdc .dcs .drf .k25 .gpr".split()
)
JPG = frozenset({".jpg", ".jpeg"})
EXIFTOOL = shutil.which("exiftool")
PREVIEW_SLOTS = threading.BoundedSemaphore(2)
PREVIEW_LOCKS = [threading.Lock() for _ in range(64)]
DATE_PATTERN = re.compile(r"\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}")


@lru_cache(maxsize=1)
def preview_revision():
    try:
        raw_version = version("rawpy")
    except PackageNotFoundError:
        raw_version = "none"
    return f"2:{version('Pillow')}:{raw_version}:{EXIFTOOL}"


def load_image(handle):
    with Image.open(handle) as image:
        image.load()
        return image.copy()


def confirmed_raw(path):
    # LibRaw opening a generic .RAW identifies its container without demosaicing.
    try:
        import rawpy

        with rawpy.imread(str(path)) as raw:
            return raw.sizes.raw_width > 0
    except Exception:
        return False


def capture_time(path):
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            value = exif.get_ifd(34665).get(36867) or exif.get(36867) or exif.get(306)
            return parse_time(value)
    except Exception:
        return None


def parse_time(value):
    if isinstance(value, str) and (match := DATE_PATTERN.match(value)):
        try:
            return datetime.strptime(match[0], "%Y:%m:%d %H:%M:%S").isoformat()
        except ValueError:
            pass
    return None


def raw_dates(paths):
    if not EXIFTOOL or not paths:
        return {}
    import json

    try:
        result = subprocess.run(
            [EXIFTOOL, "-j", "-DateTimeOriginal", *map(str, paths)],
            capture_output=True, timeout=30, check=False,
        )
        return {row["SourceFile"]: parse_time(row.get("DateTimeOriginal"))
                for row in json.loads(result.stdout)}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def raw_image(path):
    details = []
    try:
        import rawpy
    except ImportError:
        rawpy = None
        details.append("未安装 rawpy")
    if rawpy:
        try:
            with rawpy.imread(str(path)) as raw:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    return load_image(io.BytesIO(thumb.data))
                return Image.fromarray(thumb.data)
        except Exception as exc:
            details.append(f"LibRaw 内嵌预览：{exc}")
    if EXIFTOOL:
        for tag in ("PreviewImage", "JpgFromRaw", "OtherImage", "ThumbnailImage"):
            try:
                result = subprocess.run(
                    [EXIFTOOL, "-b", f"-{tag}", str(path)], capture_output=True, timeout=20,
                )
                if result.stdout:
                    return load_image(io.BytesIO(result.stdout))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
        details.append("ExifTool 未提取到可用预览")
    if rawpy:
        try:
            with rawpy.imread(str(path)) as raw:
                return Image.fromarray(raw.postprocess(half_size=True, use_camera_wb=True))
        except Exception as exc:
            details.append(f"LibRaw 解码：{exc}")
    raise ValueError(" / ".join(details))


def source_file(root, relative):
    root = Path(root)
    path = root / relative
    # Stored relative paths never traverse a directory link.
    resolved = path.resolve(strict=True)
    same_path = os.path.normcase(str(resolved)) == os.path.normcase(str(path))
    if not same_path or not resolved.is_relative_to(root) or not resolved.is_file():
        raise OSError("源文件无效或已移动")
    return resolved


PREVIEW_SIZES = {"thumb": 480, "large": 1920}


def write_preview(image, size, target):
    scaled = image.copy()
    try:
        scaled.thumbnail((size, size), Image.Resampling.LANCZOS)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            temp = Path(handle.name)
            try:
                scaled.save(handle, format="JPEG", quality=88)
            except Exception:
                handle.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    finally:
        scaled.close()


def previews(cache, root, item, sizes, retry_errors=False):
    identity = (root, item["relative"], item["bytes"], item["mtime"])
    lock_key = hashlib.sha256(repr(identity).encode()).digest()[0]
    targets = {}
    for size in sizes:
        signature = repr((*identity, size, preview_revision()))
        targets[size] = cache / f"{hashlib.sha256(signature.encode()).hexdigest()}.jpg"

    with PREVIEW_LOCKS[lock_key % len(PREVIEW_LOCKS)]:
        missing = [(size, target) for size, target in targets.items() if not target.is_file()]
        if not missing:
            return targets, False
        if not retry_errors:
            for _, target in missing:
                failed = target.with_suffix(".error")
                if failed.is_file():
                    raise ValueError(failed.read_text(encoding="utf-8"))
        with PREVIEW_SLOTS:
            path = source_file(root, item["relative"])
            metadata = path.stat()
            if (metadata.st_size, metadata.st_mtime_ns) != (item["bytes"], item["mtime"]):
                raise OSError("文件已变化，请重新扫描来源")
            try:
                source = Image.open(path) if item["kind"] == "jpg" else raw_image(path)
                with source:
                    if item["kind"] == "jpg":
                        longest = max(size for size, _ in missing)
                        source.draft("RGB", (longest, longest))
                    with ImageOps.exif_transpose(source) as oriented:
                        rgb = nullcontext(oriented) if oriented.mode == "RGB" else oriented.convert("RGB")
                        with rgb as image:
                            for size, target in missing:
                                write_preview(image, size, target)
                                target.with_suffix(".error").unlink(missing_ok=True)
            except Exception as exc:
                reason = str(exc) or type(exc).__name__
                # Persist decode failures so scrolling over them does not decode repeatedly.
                if not isinstance(exc, OSError) or exc.errno is None:
                    for _, target in missing:
                        if not target.is_file():
                            target.with_suffix(".error").write_text(reason, encoding="utf-8")
                raise ValueError(reason) from exc
    return targets, True


def group_previews(cache, rows, sizes, retry_errors=False):
    failures = []
    for row in rows:
        if row["kind"] == "unknown":
            failures.append("通用 .RAW 后缀待识别")
            continue
        try:
            return previews(cache, row["path"], row, sizes, retry_errors)
        except (OSError, ValueError) as exc:
            failures.append(str(exc))
    raise ValueError(" / ".join(failures) or "来源文件缺失")
